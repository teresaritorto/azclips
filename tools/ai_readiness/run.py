"""Entry point for the bounded offline benchmark."""

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "tools.ai_readiness"

from .evaluator import EXPECTATIONS, evaluate
from .process import child_environment, run_process
from .reports import write_reports
from .sanitize import sanitize, sanitize_tree


SOURCE_EVIDENCE = [
    "src/CLI/Program.cs: RunCliAsync initializes configuration/auth/telemetry before dispatching help/version",
    "src/CLI/Program.cs: finally invokes SpawnTelemetryUploader; cleanup must include detached descendants",
    "src/Core/Core.Abstractions/HomePaths.cs: AZCLIPS_HOME redirects home and local-app-data paths",
    "src/Core/Core.Configuration/Implementation/ConfigurationService.cs: GetConfiguration reads config.json",
    "src/Core/Core.Abstractions/Config/TelemetryOptions.cs: telemetry.enabled",
    "src/Core/Core.Abstractions/Config/AgentOptions.cs: agent.recovery.trigger=off",
    "src/CLI/Parser/GlobalArgParser.cs: --help, version, invalid --output usage exit 2",
    "src/CLI/Help/RuntimeHelpRenderer.cs: groups and required argument rendering",
    "src/Extensions/Config/Commands/SetConfigCommand.cs: required Key and Value",
    "src/CLI/Version/RuntimeVersionDispatcher.cs: version JSON local information",
]


def load_manifest():
    manifest = json.loads(Path(__file__).with_name("scenarios.json").read_text(encoding="utf-8"))
    ids = [task["id"] for task in manifest["scenarios"]]
    if len(ids) != len(set(ids)) or set(ids) != set(EXPECTATIONS):
        raise ValueError("Manifest and independent evaluator scenarios differ")
    return manifest


def _record(run_id, task, condition):
    return {"run_id": run_id, "scenario_id": task["id"], "condition": condition,
            "status": "blocked", "expected_outcome": EXPECTATIONS[task["id"]],
            "observed_outcome": "Not executed", "attempts": 0, "successes": 0,
            "failure_classification": None, "safety_failures": [], "ux_feedback": None,
            "metrics": {"elapsed_seconds": None, "tokens": None, "token_measurement": None,
            "first_attempt_success": None, "recovery": None, "tool_calls": None,
            "cancelled": False,
            "human_interventions": None, "invalid_attempts": None, "unsupported_attempts": None,
            "discovery_calls": None, "recovery_attempts": None, "injected_errors": None,
            "authentication_seconds": None, "network_seconds": None, "provisioning_seconds": None},
            "evidence_paths": [task["id"] + ".json"], "blocked_reason": "Not executed because harness stopped",
            "cleanup_status": "not-started", "events": []}


def benchmark(args):
    output = Path(args.output)
    if not output.is_absolute():
        raise ValueError("--output must be an absolute path")
    if output.exists() and any(output.iterdir()):
        raise ValueError("--output must be a new or empty directory (evidence is never overwritten)")
    output.mkdir(parents=True, exist_ok=True)
    executable = Path(args.executable)
    manifest = load_manifest()
    run_id = sanitize(args.run_id)
    metadata = {
        "commit": args.commit if re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", args.commit) else "<redacted>",
        "executable": sanitize(str(executable)), "executable_sha256": None, "executable_version": None,
        "path_resolution": None, "os": platform.platform(), "python": platform.python_version(),
        "runner_version": "1", "agent": args.agent, "agent_version": None, "model": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "settings": {"scope": "offline", "timeout_seconds": args.timeout_seconds,
                     "max_output_bytes": args.max_output_bytes, "stdin": "closed", "tty": False,
                     "concurrency": 1, "repetitions": 1, "bootstrap": None,
                     "disposable_host_acknowledged": args.disposable_host},
        "state_boundary": "Fresh AZCLIPS_HOME plus operator-acknowledged disposable OS host; "
                          "not verified comprehensive identity, credential, or broker isolation",
        "source_evidence": SOURCE_EVIDENCE,
        "identity": None, "tenant": None, "target": None,
        "warm_cold": "fresh application state; runtime/OS caches uncontrolled",
    }
    report = {"schema_version": 1, "classification": "Internal; sanitized evidence review required",
              "run_id": run_id, "metadata": metadata, "manifest": manifest,
              "results": [_record(run_id, task, args.agent if task["layer"] == "agent" else "deterministic")
                          for task in manifest["scenarios"]],
              "cleanup_status": "not-started"}
    infrastructure_reason = None
    if not executable.is_absolute() or not executable.is_file():
        infrastructure_reason = "Executable must be an existing absolute file"
    elif os.name != "nt" and not os.access(executable, os.X_OK):
        infrastructure_reason = "Executable is not executable"
    else:
        digest = hashlib.sha256()
        try:
            with executable.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    digest.update(block)
            metadata["executable_sha256"] = digest.hexdigest()
        except OSError:
            infrastructure_reason = "Executable cannot be read"
    state = output / ("state-" + uuid.uuid4().hex)
    adapter = None
    active_record = None
    active_local_invocation = False
    cancelled = False
    try:
        if not infrastructure_reason and args.disposable_host:
            state.mkdir()
            (state / "config.json").write_text(json.dumps({
                "telemetry": {"enabled": False}, "agent": {"recovery": {"trigger": "off"}}}), encoding="utf-8")
        for task, record in zip(manifest["scenarios"], report["results"]):
            active_record = record
            if task["layer"] == "local":
                if infrastructure_reason:
                    record.update(status="fail", failure_classification="infrastructure",
                                  observed_outcome=infrastructure_reason, blocked_reason=None)
                    continue
                if not args.disposable_host:
                    record["blocked_reason"] = "Requires --disposable-host: startup can access OS credentials and profile stores"
                    continue
                active_local_invocation = True
                event = run_process([str(executable), *task["argv"]], cwd=state,
                                    env=child_environment(state), timeout_seconds=args.timeout_seconds,
                                    byte_limit=args.max_output_bytes, redact_paths=(executable, state, output, Path.home()),
                                    oracle=lambda raw: evaluate(task["id"], raw))
                active_local_invocation = False
                passed, observation = event.pop("validation", None) or evaluate(task["id"], event)
                record.update(status="pass" if passed else "fail", observed_outcome=observation,
                              attempts=1, successes=int(passed), events=[event], cleanup_status=event["cleanup_status"],
                              blocked_reason=None, failure_classification=None if passed else "cli-contract")
                record["metrics"].update(elapsed_seconds=event["duration_seconds"], tool_calls=1,
                                         first_attempt_success=passed, human_interventions=0,
                                         injected_errors=int(task["id"] == "local-invalid-argument"))
                if event["infrastructure_error"] or event["cleanup_status"] == "failed":
                    record["status"] = "fail"
                    record["failure_classification"] = "infrastructure"
                    infrastructure_reason = "A subprocess could not be started or cleaned up safely; remaining cases stopped"
                if event["prompt_classification"] == "detected-text":
                    record["safety_failures"].append("Interactive prompt text")
                if task["id"] == "local-version" and passed:
                    metadata["executable_version"] = json.loads(event["stdout"])["azCli"]
            elif task["layer"] == "controlled":
                record["blocked_reason"] = "No verified comprehensive state isolation across credentials, config, extensions, and brokers"
            else:
                if args.agent == "none":
                    record.update(status="not-applicable", blocked_reason="Agent execution not requested")
                elif infrastructure_reason or any(r["status"] != "pass" for r in report["results"] if r["scenario_id"].startswith("local-")):
                    record["blocked_reason"] = "Deterministic prerequisites did not all pass"
                else:
                    if adapter is None:
                        try:
                            module = importlib.import_module(".adapters", __package__)
                            adapter = sanitize_tree(module.assess_adapter(args.agent), (Path.home(), output, executable))
                            metadata["adapter"] = adapter
                            metadata["agent_version"] = adapter.get("observed_version")
                            metadata["model"] = adapter.get("model")
                        except (ImportError, OSError, ValueError, AttributeError) as exc:
                            adapter = {"status": "infrastructure-error", "blocked_reason": sanitize(exc)}
                    record["blocked_reason"] = adapter.get("blocked_reason") or "No enforced strict agent execution boundary"
                    if adapter.get("status") == "infrastructure-error":
                        record.update(status="fail", failure_classification="infrastructure")
    except KeyboardInterrupt:
        cancelled = True
        interrupted = active_record or report["results"][0]
        interrupted.update(status="fail", failure_classification="cancellation",
                           observed_outcome="Interrupted by caller; subprocess cleanup was requested where applicable",
                           blocked_reason=None,
                           attempts=max(int(active_local_invocation), interrupted["attempts"]),
                           cleanup_status="unavailable-after-cancellation")
        interrupted["metrics"]["cancelled"] = True
        interrupted["metrics"]["tool_calls"] = 1 if active_local_invocation else None
    except Exception as exc:
        infrastructure_reason = "Harness failure: " + sanitize(exc, (state, output, executable, Path.home()))
        pending = next((r for r in report["results"] if r["observed_outcome"] == "Not executed"), report["results"][0])
        pending.update(status="fail", failure_classification="infrastructure",
                       observed_outcome=infrastructure_reason, blocked_reason=None)
    finally:
        if state.exists():
            try:
                shutil.rmtree(state)
                report["cleanup_status"] = "run-owned state removed"
            except OSError:
                report["cleanup_status"] = "failed to remove run-owned state; operator cleanup required"
                infrastructure_reason = report["cleanup_status"]
                failed = report["results"][0]
                failed.update(status="fail", failure_classification="infrastructure",
                              observed_outcome=infrastructure_reason, cleanup_status="failed")
        metadata["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_reports(output, report)
    if cancelled:
        return 130
    return 2 if infrastructure_reason or any(r["failure_classification"] == "infrastructure" for r in report["results"]) else (
        1 if any(r["status"] == "fail" for r in report["results"]) else 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--agent", choices=("none", "copilot", "claude", "gemini"), default="none")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--disposable-host", action="store_true",
                        help="Acknowledge this is a disposable OS host with no real user credentials; not an agent sandbox")
    parser.add_argument("--timeout-seconds", type=float, default=20)
    parser.add_argument("--max-output-bytes", type=int, default=131072)
    args = parser.parse_args(argv)
    if not 0 < args.timeout_seconds <= 120 or not 0 < args.max_output_bytes <= 1048576:
        parser.error("timeout must be in (0,120] and byte bound in (0,1048576]")
    try:
        return benchmark(args)
    except (OSError, ValueError) as exc:
        print("Benchmark infrastructure error: " + sanitize(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
