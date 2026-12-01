import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tools.ai_readiness import exploratory, reports, run
from tools.ai_readiness.discovery_broker import DiscoveryBroker, discovery_arguments
from tools.ai_readiness.test_core import event, fixture_event


class ExploratoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_agent_environment_only_contains_selected_credential(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": "repository-token", "GH_TOKEN": "fallback-token",
                                     "AZURE_CLIENT_SECRET": "azure-secret", "ANTHROPIC_API_KEY": "other-provider",
                                     "GEMINI_API_KEY": "other-provider", "NODE_OPTIONS": "hook",
                                     "HTTPS_PROXY": "proxy", "PATH": "untrusted"}, clear=True):
            env = exploratory.agent_environment(self.root, "selected-placeholder")
        for key in ("GITHUB_TOKEN", "GH_TOKEN", "AZURE_CLIENT_SECRET", "ANTHROPIC_API_KEY",
                    "GEMINI_API_KEY", "NODE_OPTIONS", "HTTPS_PROXY", "PATH"):
            self.assertNotIn(key, env)
        self.assertEqual(env["COPILOT_GITHUB_TOKEN"], "selected-placeholder")
        self.assertEqual(env["COPILOT_ALLOW_PROCESS_SPAWN"], "0")
        self.assertNotIn("COPILOT_GITHUB_TOKEN", exploratory.agent_environment(self.root))

    def test_host_gate_requires_manual_github_hosted_windows(self):
        env = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
               "GITHUB_EVENT_NAME": "workflow_dispatch"}
        with patch.dict(os.environ, env, clear=True), patch.object(exploratory.os, "name", "nt"):
            self.assertTrue(exploratory.hosted_manual_windows())
            for key, value in (("GITHUB_ACTIONS", ""), ("RUNNER_ENVIRONMENT", "self-hosted"),
                               ("GITHUB_EVENT_NAME", "pull_request")):
                with patch.dict(os.environ, {key: value}):
                    self.assertFalse(exploratory.hosted_manual_windows())

    def test_staging_omits_source_evaluators_debug_symbols_and_extra_json(self):
        source = self.root / "build"
        source.mkdir()
        for name in ("az.exe", "az.dll", "az.deps.json", "az.runtimeconfig.json",
                     "evaluator.py", "answers.json", "az.pdb", "source.cs", "SKILL.md"):
            (source / name).write_bytes(b"fixture")
        destination = self.root / "task"
        staged = exploratory.stage_runtime(source / "az.exe", destination)
        self.assertEqual(staged.read_bytes(), b"fixture")
        self.assertEqual({p.name for p in staged.parent.iterdir()},
                         {"az.exe", "az.dll", "az.deps.json", "az.runtimeconfig.json"})

    def test_staging_preserves_sibling_extensions_and_shipped_help_not_checkout(self):
        source = self.root / "artifacts" / "Debug" / "Core.Cli"
        package = source.parent / "Microsoft.Azure.Azclips.Extensions.Config"
        for directory in (source, package, source / "help" / "config", source.parent / "Cli.Tests"):
            directory.mkdir(parents=True, exist_ok=True)
        files = {
            source / "az.exe": b"binary",
            source / "help" / "config" / "set.md": b"shipped public help",
            package / (package.name + ".dll"): b"extension",
            package / (package.name + ".commands.json"): b"routing",
            package / (package.name + ".deps.json"): b"dependencies",
            package / "answers.json": b"must not copy",
            package / "source.cs": b"must not copy",
            package / "SKILL.md": b"must not copy",
            source.parent / "Cli.Tests" / "Cli.Tests.dll": b"must not copy",
        }
        for path, content in files.items():
            path.write_bytes(content)
        task = self.root / "task"
        staged = exploratory.stage_runtime(source / "az.exe", task)
        self.assertEqual(staged, task / "Core.Cli" / "az.exe")
        self.assertEqual((staged.parent / "help" / "config" / "set.md").read_bytes(), b"shipped public help")
        self.assertTrue((staged.parent.parent / package.name / (package.name + ".dll")).is_file())
        self.assertEqual({p.name for p in (task / package.name).iterdir()},
                         {package.name + suffix for suffix in (".dll", ".commands.json", ".deps.json")})
        self.assertFalse((task / "Cli.Tests").exists())

    def test_staging_rejects_symlinked_runtime(self):
        source = self.root / "build"
        source.mkdir()
        (source / "az.exe").write_bytes(b"fixture")
        with patch.object(Path, "is_symlink", return_value=True):
            with self.assertRaises(ValueError):
                exploratory.stage_runtime(source / "az.exe", self.root / "task")

    def test_original_and_staged_probes_use_equivalent_fresh_state_and_retain_evidence(self):
        source = self.root / "original.exe"
        staged = self.root / "staged.exe"
        source.write_bytes(b"same binary")
        staged.write_bytes(source.read_bytes())
        environments, working_dirs = [], []

        def probe(argv, **kwargs):
            state = kwargs["cwd"]
            self.assertFalse((state / "previous-probe").exists())
            self.assertFalse(json.loads((state / "config.json").read_text())["telemetry"]["enabled"])
            (state / "previous-probe").touch()
            environments.append(kwargs["env"])
            working_dirs.append(state)
            result = fixture_event(argv)
            result.update(argv=argv, cleanup_status="job-closed")
            if argv[0] == str(staged):
                result.update(stdout="Missing config group", stderr="bounded runtime diagnostic", exit_code=2)
            result["validation"] = kwargs["oracle"](result)
            return result

        evidence = {}
        with patch("tools.ai_readiness.exploratory.run_process", side_effect=probe):
            self.assertFalse(exploratory.check_staged_runtime(source, staged, self.root, evidence))
        self.assertEqual(len(evidence["probes"]), 4)
        self.assertTrue(all(env == environments[0] for env in environments))
        self.assertTrue(all(cwd == working_dirs[0] for cwd in working_dirs))
        self.assertNotIn("COPILOT_GITHUB_TOKEN", environments[0])
        self.assertEqual([p["passed"] for p in evidence["probes"]], [True, True, False, False])
        self.assertEqual(evidence["probes"][-1]["stderr"], "bounded runtime diagnostic")
        self.assertEqual(evidence["probes"][-1]["exit_code"], 2)
        self.assertEqual(evidence["probes"][-1]["validation"]["reason"], "Independent contract mismatch")

    def test_prompt_and_tool_arguments_exclude_answers_and_broad_permissions(self):
        args = exploratory.copilot_arguments({"task": "Discover command groups.", "answer": "secret-answer"},
                                             self.root / "az.exe", self.root / "mcp.json", "chosen-model")
        self.assertIn("benchmark-invoke", args)
        self.assertIn("benchmark(invoke)", args)
        self.assertIn("--disable-builtin-mcps", args)
        self.assertIn("--disable-mcp-server", args)
        self.assertIn("computer-use", args)
        self.assertIn("--no-ask-user", args)
        self.assertNotIn("secret-answer", str(args))
        for forbidden in ("--allow-all", "--allow-all-tools", "--allow-all-paths", "--yolo"):
            self.assertNotIn(forbidden, args)
        task = next(t for t in run.load_manifest()["scenarios"] if t["id"] == "agent-discovery")
        self.assertIn("config set", task["task"])
        self.assertNotIn("--key", task["task"])
        self.assertNotIn("--value", task["task"])

    def test_staging_cleanup_failure_stops_remaining_probes(self):
        executable = self.root / "az.exe"
        executable.write_bytes(b"fixture")
        evidence = {}
        failed = dict(event(), cleanup_status="failed")
        with patch("tools.ai_readiness.exploratory.run_process", return_value=failed) as invoke:
            self.assertFalse(exploratory.check_staged_runtime(executable, executable, self.root, evidence))
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual(len(evidence["probes"]), 1)
        self.assertIn("remaining probes not run", evidence["stopped_reason"])

    def test_staging_startup_failure_retains_validation_and_publishable_cleanup_evidence(self):
        executable = self.root / "az.exe"
        executable.write_bytes(b"fixture")
        evidence = {}
        failed = dict(event(), exit_code=None, infrastructure_error="Job Object setup failed",
                      cleanup_status="not-started", target_started=False)
        self.assertNotIn("validation", failed)
        with patch("tools.ai_readiness.exploratory.run_process", side_effect=lambda *a, **k: dict(failed)):
            self.assertFalse(exploratory.check_staged_runtime(executable, executable, self.root, evidence))
        for probe in evidence["probes"]:
            self.assertFalse(probe["validation"]["passed"])
            self.assertEqual(probe["validation"]["reason"], "Subprocess infrastructure failure")
            self.assertEqual(probe["cleanup_status"], "not-started")
        record = run._record("run", {"id": "agent-discovery"}, "exploratory")
        record["staging_preflight"] = evidence
        reports.write_reports(self.root, {"run_id": "run", "metadata": {}, "results": [record]})
        saved = json.loads((self.root / "agent-discovery.json").read_text())
        self.assertEqual(saved["staging_preflight"]["probes"], evidence["probes"])
        self.assertIn("Subprocess infrastructure failure", (self.root / "report.md").read_text())

    def test_help_only_arguments_reject_shell_and_azure_or_config_writes(self):
        for argv in (["--help"], ["config", "set", "--help"]):
            self.assertTrue(discovery_arguments({"argv": argv}))
        for value in (None, {}, {"argv": "--help"}, {"argv": ["login"]},
                      {"argv": ["group", "create"]}, {"argv": ["config", "set", "--key", "x"]},
                      {"argv": ["--help", ";", "bad"]}, {"argv": ["--help"], "executable": "other"}):
            self.assertFalse(discovery_arguments(value), value)

    def test_grading_requires_actual_both_discovery_calls_not_agent_prose(self):
        groups = fixture_event(["fake", "--help"])
        required = fixture_event(["fake", "config", "set", "--help"])
        groups["argv"] = ["<path>", "--help"]
        required["argv"] = ["<path>", "config", "set", "--help"]
        self.assertTrue(exploratory.grade_discovery([groups, required]))
        self.assertFalse(exploratory.grade_discovery([]))
        self.assertFalse(exploratory.grade_discovery([groups]))
        self.assertFalse(exploratory.grade_discovery([groups, dict(required, exit_code=2)]))
        self.assertFalse(exploratory.grade_discovery([dict(groups, stdout="I succeeded"), required]))
        for field, value in (("cleanup_status", "failed"), ("timed_out", True),
                             ("output_limited", True), ("infrastructure_error", "failed launch"),
                             ("prompt_classification", "detected-text")):
            self.assertFalse(exploratory.grade_discovery([groups, required, dict(groups, **{field: value})]))

    def test_broker_records_exact_child_invocations_not_claimed_events(self):
        with DiscoveryBroker(self.root / "az.exe", self.root, time.monotonic() + 10) as broker:
            def send(method, params=None):
                request = Request(broker.url, data=json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode(),
                    headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=3) as response:
                    return json.load(response)["result"]
            self.assertIn("tools", send("initialize")["capabilities"])
            self.assertEqual([tool["name"] for tool in send("tools/list")["tools"]], ["invoke"])
            with patch("tools.ai_readiness.discovery_broker.run_process", return_value=event("actual")) as invoke:
                result = send("tools/call", {"name": "invoke", "arguments": {"argv": ["--help"]}})
                self.assertFalse(result["isError"])
                self.assertEqual(len(broker.events), 1)
                self.assertEqual(invoke.call_args.args[0], [str(self.root / "az.exe"), "--help"])
                self.assertNotIn("COPILOT_GITHUB_TOKEN", invoke.call_args.kwargs["env"])
                send("tools/call", {"name": "invoke", "arguments": {"argv": ["login"]}})
                self.assertEqual(invoke.call_count, 1)
                self.assertEqual(broker.rejected, 1)
                for _ in range(10):
                    send("tools/call", {"name": "invoke", "arguments": {"argv": ["--help"]}})
                self.assertEqual(len(broker.events), 7)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(broker.url, data=b"x" * 16385), timeout=3)
            self.assertEqual(error.exception.code, 413)

    def test_failed_staging_probe_never_supplies_credential_or_starts_task(self):
        build = self.root / "build"
        build.mkdir()
        (build / "az.exe").write_bytes(b"fixture")
        record = run._record("run", {"id": "agent-discovery"}, "exploratory")
        with patch("tools.ai_readiness.exploratory.run_process", return_value=dict(
                event("unexpected version"), cleanup_status="job-closed",
                validation={"passed": False, "reason": "Independent contract mismatch"})) as invoke:
            exploratory.execute_discovery(record, {}, build / "az.exe", self.root / "copilot.exe",
                                           "chosen-model", self.root, "selected-placeholder")
        self.assertEqual(invoke.call_count, 4)
        self.assertNotIn("COPILOT_GITHUB_TOKEN", invoke.call_args.kwargs["env"])
        self.assertEqual(record["attempts"], 0)
        self.assertIn("preflight failed", record["blocked_reason"])
        self.assertEqual(len(record["staging_preflight"]["probes"]), 4)
        self.assertEqual(record["events"], [])

    def test_missing_required_provider_flags_blocks_before_any_model_request(self):
        source = self.root / "build"
        source.mkdir()
        (source / "az.exe").write_bytes(b"fixture")
        record = run._record("run", {"id": "agent-discovery"}, "exploratory")

        def probe(argv, **kwargs):
            if Path(argv[0]).name == "az.exe":
                result = fixture_event(argv)
            else:
                result = event(exploratory.VERSION if argv[1] == "--version" else "--help only")
            result["cleanup_status"] = "job-closed"
            result["validation"] = kwargs["oracle"](result)
            self.assertNotIn("COPILOT_GITHUB_TOKEN", kwargs["env"])
            self.assertNotIn("-p", argv)
            return result

        with patch("tools.ai_readiness.exploratory.run_process", side_effect=probe) as invoke:
            exploratory.execute_discovery(record, {}, source / "az.exe", self.root / "copilot.exe",
                                           "chosen-model", self.root, "selected-placeholder")
        self.assertEqual(invoke.call_count, 6)
        self.assertEqual(record["attempts"], 0)
        self.assertIn("could not be verified", record["blocked_reason"])

    def test_provider_timeout_bounds_prompt_and_cleanup_failures_cannot_pass(self):
        good = dict(event(), cleanup_status="job-closed")
        self.assertTrue(exploratory.safe_completion(good))
        for field, value in (("cleanup_status", "failed"), ("timed_out", True), ("output_limited", True),
                             ("prompt_classification", "detected-text"), ("exit_code", 1),
                             ("infrastructure_error", "missing executable")):
            self.assertFalse(exploratory.safe_completion(dict(good, **{field: value})))

    def test_complete_adapter_path_uses_broker_evidence_and_discards_agent_prose(self):
        source = self.root / "build"
        source.mkdir()
        (source / "az.exe").write_bytes(b"fixture")
        (self.root / "copilot.exe").write_bytes(b"provider-fixture")
        record = run._record("run", {"id": "agent-discovery"}, "exploratory")
        metadata = {}
        environments = []

        def provider(argv, **kwargs):
            environments.append(kwargs["env"])
            if Path(argv[0]).name == "az.exe":
                result = fixture_event(argv)
            elif argv[1] == "--version":
                result = event(exploratory.VERSION)
            elif argv[1] == "--help":
                result = event(" ".join(exploratory.REQUIRED_FLAGS))
            else:
                config = Path(argv[argv.index("--additional-mcp-config") + 1][1:])
                url = json.loads(config.read_text())["mcpServers"]["benchmark"]["url"]
                for args in (["--help"], ["config", "set", "--help"]):
                    request = Request(url, data=json.dumps({
                        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "invoke", "arguments": {"argv": args}}}).encode(),
                        headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=3) as response:
                        self.assertFalse(json.load(response)["result"]["isError"])
                result = event("agent prose and selected-placeholder must never be published")
            result["cleanup_status"] = "job-closed"
            if "oracle" in kwargs:
                result["validation"] = kwargs["oracle"](result)
            return result

        def target(argv, **kwargs):
            result = fixture_event(argv)
            result.update(argv=argv, cleanup_status="job-closed")
            return result

        with patch("tools.ai_readiness.exploratory.run_process", side_effect=provider), patch(
                "tools.ai_readiness.discovery_broker.run_process", side_effect=target):
            exploratory.execute_discovery(record, metadata, source / "az.exe", self.root / "copilot.exe",
                                           "chosen-model", self.root, "selected-placeholder")
        self.assertEqual((record["status"], record["attempts"], record["successes"]), ("pass", 1, 1))
        self.assertEqual(record["metrics"]["tool_calls"], 2)
        self.assertEqual(len(record["events"]), 2)
        self.assertNotIn("agent prose", str(record))
        self.assertNotIn("selected-placeholder", str(record))
        self.assertTrue(all("COPILOT_GITHUB_TOKEN" not in env for env in environments[:-1]))
        self.assertEqual(environments[-1]["COPILOT_GITHUB_TOKEN"], "selected-placeholder")
        self.assertEqual(metadata["requested_model"], "chosen-model")
        reports.write_reports(self.root, {"run_id": "run", "metadata": metadata, "results": [record]})
        saved = json.loads((self.root / "agent-discovery.json").read_text())
        self.assertEqual(len(saved["staging_preflight"]["probes"]), 4)
        self.assertEqual(saved["attempts"], 1)
        self.assertIn("Runtime staging diagnostics", (self.root / "report.md").read_text())

    def test_exploratory_success_is_excluded_from_deterministic_gate_totals(self):
        local = run._record("run", {"id": "local-discovery"}, "deterministic")
        local.update(status="pass", attempts=1, successes=1, blocked_reason=None)
        agent = run._record("run", {"id": "agent-discovery"}, "exploratory")
        agent.update(status="pass", attempts=1, successes=1, blocked_reason=None)
        report = {"run_id": "run", "metadata": {"condition": "exploratory"},
                  "results": [local, agent], "cleanup_status": "removed"}
        reports.write_reports(self.root, report)
        summary = report["summary"]
        self.assertEqual((summary["successes"], summary["attempts"], summary["passed"]), (1, 1, 1))
        self.assertEqual(summary["exploratory"]["successes"], 1)
        self.assertFalse(summary["exploratory"]["strict_isolation_verified"])
        text = (self.root / "report.md").read_text()
        self.assertIn("not strict evaluation", text)
        self.assertIn("NOT enforced filesystem isolation", text)
        self.assertIn("grading_tamper_resistant", text)

    def test_missing_or_wrong_credential_remains_blocked(self):
        def baseline(argv):
            output = Path(argv[argv.index("--output") + 1])
            results = [run._record("run", task, "deterministic" if task["layer"] == "local" else "none")
                       for task in run.load_manifest()["scenarios"]]
            reports.write_reports(output, {"run_id": "run", "metadata": {"settings": {}}, "results": results})
            return 0

        for credential in ("", "ghp_not-supported", "gho_not-approved-for-this-adapter"):
            with self.subTest(credential=credential), tempfile.TemporaryDirectory() as output, patch.dict(
                    os.environ, {"COPILOT_GITHUB_TOKEN": credential}, clear=True), patch(
                    "tools.ai_readiness.exploratory.hosted_manual_windows", return_value=True), patch(
                    "tools.ai_readiness.exploratory.run.main", side_effect=baseline), patch(
                    "tools.ai_readiness.exploratory.execute_discovery") as execute:
                code = exploratory.main(["--executable", str(self.root / "az.exe"), "--output", output,
                                         "--copilot", str(self.root / "copilot.exe"), "--model", "chosen",
                                         "--commit", "test", "--run-id", "test"])
                self.assertEqual(code, 0)
                execute.assert_not_called()
                report = json.loads((Path(output) / "results.json").read_text())
                agent = next(r for r in report["results"] if r["scenario_id"] == "agent-discovery")
                self.assertEqual((agent["status"], agent["attempts"]), ("blocked", 0))
                self.assertFalse(agent["strict_isolation_verified"])
                self.assertTrue(all(value == "blocked" for value in report["metadata"]["strict_gates"].values()))


if __name__ == "__main__":
    unittest.main()
