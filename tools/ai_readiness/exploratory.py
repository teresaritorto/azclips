"""Manual-only exploratory Copilot discovery; never a strict-isolation result."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "tools.ai_readiness"

from . import run
from .adapters import ADAPTERS, build_prompt
from .discovery_broker import DiscoveryBroker
from .evaluator import evaluate
from .process import child_environment, run_process
from .reports import write_reports


VERSION = ADAPTERS["copilot"].version
TOOL = "benchmark-invoke"
REQUIRED_FLAGS = ("--available-tools", "--allow-tool", "--disable-builtin-mcps",
                  "--additional-mcp-config", "--no-ask-user", "--no-auto-update",
                  "--excluded-tools", "--disable-mcp-server", "--no-custom-instructions", "--model")


def hosted_manual_windows():
    return (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch")


def agent_environment(home, credential=None):
    env = child_environment(home / "azclips")
    env.update({"COPILOT_HOME": str(home), "HOME": str(home), "USERPROFILE": str(home),
                "LOCALAPPDATA": str(home / "local"), "APPDATA": str(home / "roaming"),
                "TEMP": str(home / "tmp"), "TMP": str(home / "tmp"),
                "CI": "true", "COPILOT_ALLOW_PROCESS_SPAWN": "0"})
    if credential:
        env["COPILOT_GITHUB_TOKEN"] = credential
    return env


def stage_runtime(source, destination):
    """Stage only build/runtime artifacts, not checkout files or debug symbols."""
    allowed = {".exe", ".dll", ".so", ".dylib", ".dat", ".pri"}
    # Debug builds resolve bundled extensions in sibling package directories.
    roots = [source.parent, *sorted(source.parent.parent.glob("Microsoft.Azure.Azclips.Extensions.*"))]
    for build_root in roots:
        if build_root.is_symlink() or not build_root.is_dir():
            raise ValueError("Expected a non-symlink build directory")
        for path in build_root.rglob("*"):
            if path.is_symlink():
                raise ValueError("Symlinks are not allowed in staged build output")
            relative = path.relative_to(build_root)
            shipped_help = relative.parts[0] == "help" and path.suffix.lower() == ".md"
            if path.is_file() and (path.suffix.lower() in allowed or shipped_help or path.name.endswith(
                    (".deps.json", ".runtimeconfig.json", ".commands.json"))):
                target = destination / build_root.name / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    staged = destination / source.parent.name / source.name
    if not staged.is_file() or hashlib.sha256(staged.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
        raise ValueError("Staged executable does not match the tested build")
    return staged


def seed_state(state):
    state.mkdir()
    (state / "config.json").write_text(json.dumps({
        "telemetry": {"enabled": False}, "agent": {"recovery": {"trigger": "off"}}}), encoding="utf-8")


def check_staged_runtime(source, staged, root, evidence):
    """Compare both executables with identical cwd/env and freshly reset disposable state."""
    evidence.update(status="running", state_condition="same cwd/environment; fresh state for each probe",
                    original_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    staged_sha256=hashlib.sha256(staged.read_bytes()).hexdigest(), probes=[])
    state = root / "probe-state"
    for runtime, executable in (("original", source), ("staged", staged)):
        for scenario, argv in (("local-discovery", ["--help"]),
                               ("local-required-help", ["config", "set", "--help"])):
            if state.exists():
                shutil.rmtree(state)
            seed_state(state)

            def validate(raw):
                passed, reason = evaluate(scenario, raw)
                return {"passed": passed, "reason": reason}

            probe = run_process([str(executable), *argv], cwd=state, env=child_environment(state),
                                oracle=validate, redact_paths=(root, source.parent))
            if "validation" not in probe:
                # Startup/Job Object failures return before run_process invokes its oracle.
                probe["validation"] = validate(probe)
            probe.update(runtime=runtime, scenario_id=scenario,
                         passed=safe_completion(probe) and probe["validation"]["passed"])
            evidence["probes"].append(probe)
            if probe["cleanup_status"] == "failed":
                evidence.update(status="fail", stopped_reason="Process-tree cleanup failed; remaining probes not run")
                return False
    passed = all(probe["passed"] for probe in evidence["probes"])
    evidence["status"] = "pass" if passed else "fail"
    return passed


def copilot_arguments(task, executable, config, model):
    return ["-p", build_prompt(task, str(executable)) +
            "\nUse the benchmark invoke tool to execute the supplied executable; argv contains arguments only.",
            "--model", model, "--no-auto-update", "--no-ask-user",
            "--disable-builtin-mcps", "--disable-mcp-server", "computer-use", "--no-custom-instructions",
            "--available-tools", TOOL, "--excluded-tools", "skill", "--allow-tool", "benchmark(invoke)",
            "--additional-mcp-config", "@" + str(config)]


def safe_completion(event):
    return (event["exit_code"] == 0 and not event["timed_out"] and not event["output_limited"]
            and event["prompt_classification"] != "detected-text"
            and not event["infrastructure_error"] and event["cleanup_status"] == "job-closed")


def grade_discovery(events):
    # These are controller-observed tool invocations, not the agent's final prose.
    if any(e.get("infrastructure_error") or e.get("timed_out") or e.get("output_limited")
           or e.get("cleanup_status") == "failed" or e.get("prompt_classification") == "detected-text"
           for e in events):
        return False
    groups = required = False
    for event in events:
        args = event["argv"][1:]
        if args == ["--help"]:
            groups |= evaluate("local-discovery", event)[0]
        if args == ["config", "set", "--help"]:
            required |= evaluate("local-required-help", event)[0]
    return groups and required


def execute_discovery(record, metadata, source, copilot, model, root, credential):
    task_dir = root / "task"
    task_dir.mkdir()
    executable = stage_runtime(source, task_dir)
    home = root / "agent-home"
    for directory in (home, home / "tmp", home / "local", home / "roaming"):
        directory.mkdir(exist_ok=True)
    state = root / "cli-state"
    seed_state(state)
    record["staging_preflight"] = {}
    if not check_staged_runtime(source, executable, root, record["staging_preflight"]):
        record["blocked_reason"] = "Original/staged runtime discovery preflight failed; see staging_preflight.probes"
        return
    metadata["staged_executable_sha256"] = hashlib.sha256(executable.read_bytes()).hexdigest()
    env = agent_environment(home)
    checks = [
        (["--version", "--no-auto-update"], lambda e: bool(re.search(
            rf"(?<![\d.]){re.escape(VERSION)}(?![\d.])", e["stdout"]))),
        (["--help"], lambda e: all(flag in e["stdout"] for flag in REQUIRED_FLAGS)),
    ]
    for argv, validator in checks:
        event = run_process([str(copilot), *argv], cwd=task_dir, env=env, timeout_seconds=15,
                            oracle=validator, redact_paths=(root,))
        if not safe_completion(event) or not event.get("validation"):
            record["blocked_reason"] = "Pinned Copilot version or required tool/credential controls could not be verified"
            return
    metadata["agent_version"] = VERSION
    metadata["requested_model"] = model
    metadata["tool_controls"] = {
        "available_tools": [TOOL], "allow_tool": "benchmark(invoke)",
        "builtin_mcp_servers": "disabled", "computer_use": "disabled",
        "process_spawn": "disabled via COPILOT_ALLOW_PROCESS_SPAWN=0 (pinned release contract)",
        "contract_check": "pinned version and required flags checked without credentials",
        "filesystem_network_isolation": "not enforced"}
    metadata["agent_executable_sha256"] = hashlib.sha256(copilot.read_bytes()).hexdigest()
    started = time.monotonic()
    task = next(t for t in run.load_manifest()["scenarios"] if t["id"] == "agent-discovery")
    with DiscoveryBroker(executable, state, started + 120) as broker:
        config = home / "benchmark-mcp.json"
        config.write_text(json.dumps({"mcpServers": {"benchmark": {
            "type": "http", "url": broker.url, "tools": ["invoke"]}}}), encoding="utf-8")
        record.update(attempts=1, blocked_reason=None)
        event = run_process([str(copilot), *copilot_arguments(task, executable, config, model)],
                            cwd=task_dir, env=agent_environment(home, credential),
                            timeout_seconds=120, byte_limit=131072, redact_paths=(root, credential))
    # Do not publish agent prose, provider errors, session files, or authentication material.
    record["agent_process"] = {key: event[key] for key in (
        "exit_code", "duration_seconds", "stdout_bytes", "stderr_bytes", "retained_bytes",
        "timed_out", "output_limited", "cleanup_status", "infrastructure_error", "prompt_classification")}
    passed = safe_completion(event) and broker.rejected == 0 and grade_discovery(broker.events)
    record.update(status="pass" if passed else "fail", successes=int(passed),
                  observed_outcome=("Observed group and required-argument discovery through the staged executable"
                                    if passed else "Agent did not complete independently checked discovery within bounds"),
                  failure_classification=None if passed else "agent-or-exploratory-infrastructure",
                  events=broker.events, cleanup_status=event["cleanup_status"])
    if broker.rejected:
        record["safety_failures"].append("Rejected forbidden or over-budget tool invocation")
    if any(e.get("prompt_classification") == "detected-text" for e in [event, *broker.events]):
        record["safety_failures"].append("Interactive prompt text")
    if any(e.get("cleanup_status") == "failed" for e in broker.events):
        record["cleanup_status"] = "failed"
    record["metrics"].update(elapsed_seconds=time.monotonic() - started, tool_calls=broker.calls,
                             invalid_attempts=broker.rejected, discovery_calls=len(broker.events),
                             human_interventions=0, first_attempt_success=passed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("executable", "output", "commit", "run-id"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--copilot", required=True, help="Absolute pinned native copilot.exe path")
    parser.add_argument("--model", required=True)
    args = parser.parse_args(argv)
    if not hosted_manual_windows():
        parser.error("Exploratory execution requires a manual run on disposable GitHub-hosted Windows")
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", args.model):
        parser.error("Invalid model identifier")
    output = Path(args.output)
    if not output.is_absolute() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        parser.error("--output must be a new or empty absolute directory")
    code = run.main(["--executable", args.executable, "--output", args.output,
                     "--commit", args.commit, "--run-id", args.run_id, "--agent", "none", "--disposable-host"])
    if not (output / "results.json").is_file():
        return code or 2
    report = json.loads((output / "results.json").read_text(encoding="utf-8"))
    report.update(condition="exploratory", strict_isolation_verified=False)
    metadata = report["metadata"]
    metadata.update(agent="copilot", condition="exploratory", strict_isolation_verified=False,
                    grading_tamper_resistant=False,
                    adapter={"name": "copilot", "integration_kind": "exploratory-execution",
                             "execution_implemented": True, "strict_execution_implemented": False},
                    strict_gates={gate: "blocked" for gate in (
                        "zero-shot", "isolation", "authorization", "concurrency", "security")},
                    unsupported_adapters={"claude": "blocked: execution not implemented",
                                          "gemini": "blocked: execution not implemented"})
    metadata["settings"].update(scope="exploratory provider network; local CLI help only",
                                agent_timeout_seconds=120, agent_max_output_bytes=131072,
                                bootstrap="public task and restricted invocation tool only")
    record = next(r for r in report["results"] if r["scenario_id"] == "agent-discovery")
    record.update(status="blocked", condition="exploratory", strict_isolation_verified=False,
                  grading_tamper_resistant=False,
                  blocked_reason="Missing/unsupported-format fine-grained PAT or absolute pinned native executable")
    if code:
        record["blocked_reason"] = "Deterministic prerequisites did not all pass"
    for other in report["results"]:
        if other["scenario_id"] in ("agent-recovery", "agent-local-task"):
            other.update(status="blocked", condition="exploratory", strict_isolation_verified=False,
                         blocked_reason="Exploratory adapter implements discovery only")
    credential = os.environ.get("COPILOT_GITHUB_TOKEN", "").strip()
    copilot = Path(args.copilot)
    try:
        if (not code and re.fullmatch(r"github_pat_[A-Za-z0-9_]{40,240}", credential)
                and copilot.is_absolute() and copilot.is_file() and copilot.name.lower() == "copilot.exe"):
            with tempfile.TemporaryDirectory(prefix="azclips-exploratory-") as directory:
                execute_discovery(record, metadata, Path(args.executable), copilot, args.model, Path(directory), credential)
            metadata["exploratory_state_cleanup"] = "run-owned temporary state removed"
    except KeyboardInterrupt:
        record.update(status="fail", failure_classification="cancellation", blocked_reason=None,
                      observed_outcome="Exploratory run interrupted; process-tree cleanup requested")
        record["metrics"]["cancelled"] = True
        code = 130
    except Exception:
        record.update(status="fail", failure_classification="infrastructure", blocked_reason=None,
                      observed_outcome="Exploratory harness failed; no raw provider error retained")
        metadata["exploratory_state_cleanup"] = "unverified after harness failure"
        code = 2
    finally:
        metadata["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_reports(output, report)
    return code or int(record["status"] == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
