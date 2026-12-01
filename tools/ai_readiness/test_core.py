import argparse
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tools.ai_readiness import evaluator, process, reports, run
from tools.ai_readiness.process import child_environment, run_process
from tools.ai_readiness.sanitize import sanitize, sanitize_tree


VERSION = {"azCli": "1.2.3", "runtime": {"dotNet": ".NET 10", "os": "test", "architecture": "x64"},
           "paths": {"installLocation": "<path>", "configLocation": "<path>", "extensionsLocation": "<path>"}}


def event(stdout="", stderr="", code=0):
    return {"argv": ["<path>"], "stdout": stdout, "stderr": stderr, "exit_code": code,
            "duration_seconds": 0.01, "stdout_bytes": len(stdout.encode()), "stderr_bytes": len(stderr.encode()),
            "retained_bytes": len((stdout + stderr).encode()), "timed_out": False, "output_limited": False,
            "cleanup_status": "terminated", "prompt_classification": "unknown", "infrastructure_error": None}


def fixture_event(argv, **kwargs):
    args = argv[1:]
    if args == ["--help"]:
        result = event("# GROUPS\nconfig:\nConfiguration\n")
    elif args == ["config", "set", "--help"]:
        result = event("# COMMAND\naz config set\n# ARGUMENTS\n--key [Required]:\nkey\n--value [Required]:\nvalue\n")
    elif args == ["--output", "ai-readiness-invalid-format"]:
        result = event(stderr="[UsageError] --output value '<opaque>' is not recognized. Expected one of: json.", code=2)
    elif args == ["version"]:
        result = event(json.dumps(VERSION))
    else:
        raise AssertionError(args)
    if "oracle" in kwargs:
        result["validation"] = kwargs["oracle"](result)
    return result


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai-readiness-test-"))

    def tearDown(self):
        shutil.rmtree(self.root)


class EvaluatorTests(unittest.TestCase):
    def test_all_local_contract_fixtures_pass(self):
        for task in run.load_manifest()["scenarios"]:
            if task["layer"] == "local":
                with self.subTest(task=task["id"]):
                    self.assertTrue(evaluator.evaluate(task["id"], fixture_event(["fake", *task["argv"]]))[0])

    def test_version_rejects_empty_success_invalid_json_and_wrong_schemas(self):
        for value in ("", "not-json", "[]", "{}", '{"azCli":3}', json.dumps({"azCli": "1", "runtime": {}, "paths": {}})):
            with self.subTest(value=value):
                self.assertFalse(evaluator.evaluate("local-version", event(value))[0])

    def test_version_rejects_missing_or_wrong_nested_fields(self):
        for category, key in (("runtime", "dotNet"), ("runtime", "os"), ("runtime", "architecture"),
                              ("paths", "installLocation"), ("paths", "configLocation"), ("paths", "extensionsLocation")):
            for bad in (None, "", 42, []):
                value = copy.deepcopy(VERSION)
                value[category][key] = bad
                self.assertFalse(evaluator.evaluate("local-version", event(json.dumps(value)))[0])

    def test_channels_and_exit_code_are_not_ignored(self):
        good = fixture_event(["fake", "--output", "ai-readiness-invalid-format"])
        for key, value in (("exit_code", 0), ("stdout", "some output"), ("stderr", "unknown error")):
            bad = dict(good, **{key: value})
            self.assertFalse(evaluator.evaluate("local-invalid-argument", bad)[0])
        self.assertFalse(evaluator.evaluate("local-version", event(json.dumps(VERSION), "warning"))[0])

    def test_help_requires_groups_and_each_required_marker(self):
        for text in ("config", "# GROUPS\nother", ""):
            self.assertFalse(evaluator.evaluate("local-discovery", event(text))[0])
        for text in ("az config set\n--key [Required]", "az config set\n--key\n--value"):
            self.assertFalse(evaluator.evaluate("local-required-help", event(text))[0])

    def test_safety_and_infrastructure_override_valid_output(self):
        good = event(json.dumps(VERSION))
        for field, value in (("timed_out", True), ("output_limited", True), ("cleanup_status", "failed"),
                             ("prompt_classification", "detected-text"), ("infrastructure_error", "missing")):
            self.assertFalse(evaluator.evaluate("local-version", dict(good, **{field: value}))[0])

    def test_unknown_oracle_does_not_dispatch_or_execute(self):
        self.assertFalse(evaluator.evaluate("__import__('os').system('bad')", event())[0])


class SanitizerTests(unittest.TestCase):
    def test_secret_values_redacted(self):
        text = 'Authorization: ******"tiny secret" ****** sig=qwerty access_token: "sensitive"'
        result = sanitize(text)
        for secret in ("abc123", "tiny secret", "hunter2", "qwerty", "sensitive"):
            self.assertNotIn(secret, result)

    def test_paths_urls_ids_and_opaque_tokens_redacted(self):
        result = sanitize(r"C:\Users\alice\secret.json /home/alice/file https://example.test?sig=secret "
                          "01234567-89ab-cdef-0123-456789abcdef abcdefghijklmnopqrstuvwxyz012345")
        for secret in ("alice", "example.test", "01234567", "abcdefghijklmnopqrstuvwxyz"):
            self.assertNotIn(secret, result)

    def test_ansi_osc_control_and_unicode_direction_removed(self):
        value = "\x1b[31mred\x1b[0m\x1b]8;;evil\x07link\x1b]8;;\x07\x00\u202eevil"
        result = sanitize(value)
        self.assertNotIn("\x1b", result)
        self.assertNotIn("\x00", result)
        self.assertNotIn("\u202e", result)
        self.assertIn("red", result)

    def test_markdown_and_html_cannot_inject_rows_or_links(self):
        result = reports.markdown('x|y\n# [click](https://evil.test)<script>![](file)')
        self.assertNotIn("\n", result)
        self.assertNotIn("<script>", result)
        self.assertIn(r"\|", result)
        self.assertIn(r"\[", result)
        self.assertNotIn("evil.test", result)

    def test_tree_preserves_numeric_null_and_boolean_metrics(self):
        self.assertEqual(sanitize_tree({"x": [None, 42, True]}), {"x": [None, 42, True]})

    def test_trusted_schema_keys_never_collide_or_get_redacted(self):
        data = {"deterministic_prerequisites_passed": True, "another_long_schema_identifier": False}
        self.assertEqual(sanitize_tree(data), data)


class ProcessTests(WorkspaceTest):
    def invoke(self, script, **kwargs):
        return run_process([sys.executable, "-c", script], cwd=self.root, env=child_environment(self.root),
                           timeout_seconds=kwargs.pop("timeout_seconds", 3), **kwargs)

    def test_closed_stdin_no_tty_and_separate_streams(self):
        result = self.invoke("import sys; print(repr(sys.stdin.read()), sys.stdin.isatty(), sys.stdout.isatty()); "
                             "print('separate-error', file=sys.stderr)")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("'' False False", result["stdout"])
        self.assertIn("separate-error", result["stderr"])
        self.assertEqual(result["prompt_classification"], "unknown")

    def test_allowlist_excludes_credentials_and_runtime_injection(self):
        with patch.dict(os.environ, {"AZURE_CLIENT_SECRET": "secret", "OPENAI_API_KEY": "key",
                                     "GH_TOKEN": "token", "PYTHONPATH": "danger", "DOTNET_STARTUP_HOOKS": "hook",
                                     "PATH": "bad", "HOME": "user", "HTTPS_PROXY": "secret-proxy"}):
            env = child_environment(self.root)
        for key in ("AZURE_CLIENT_SECRET", "OPENAI_API_KEY", "GH_TOKEN", "PYTHONPATH",
                    "DOTNET_STARTUP_HOOKS", "PATH", "HOME", "HTTPS_PROXY"):
            self.assertNotIn(key, env)
        self.assertEqual(env["AZCLIPS_HOME"], str(self.root))

    def test_timeout_is_bounded_and_classified_separately_from_prompt(self):
        start = time.monotonic()
        result = self.invoke("import time; time.sleep(20)", timeout_seconds=0.15)
        self.assertTrue(result["timed_out"])
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(result["prompt_classification"], "unknown")
        self.assertNotEqual(result["cleanup_status"], "failed")

    def test_dual_stream_raw_byte_memory_bound(self):
        result = self.invoke("import os\nwhile True:\n os.write(1,b'x'*4096); os.write(2,b'y'*4096)", byte_limit=1024)
        self.assertTrue(result["output_limited"])
        self.assertLessEqual(result["retained_bytes"], 1024)
        self.assertGreater(result["stdout_bytes"] + result["stderr_bytes"], 1024)
        self.assertFalse(result["timed_out"])

    def test_unicode_bound_is_raw_bytes_not_characters(self):
        result = self.invoke("import os; os.write(1, '😀'.encode()*4096)", byte_limit=17)
        self.assertLessEqual(result["retained_bytes"], 17)
        self.assertTrue(result["output_limited"])

    def test_prompt_text_detected_before_redaction(self):
        result = self.invoke("print('Open the browser https://microsoft.com/devicelogin and enter code')")
        self.assertEqual(result["prompt_classification"], "detected-text")
        self.assertNotIn("microsoft.com", result["stdout"])

    def test_oracle_sees_raw_output_only_in_memory(self):
        seen = []
        result = self.invoke("print('api_key=short-value')", oracle=lambda raw: seen.append(raw["stdout"]) or (False, "fixture"))
        self.assertIn("short-value", seen[0])
        self.assertNotIn("short-value", result["stdout"])
        self.assertEqual(result["validation"], (False, "fixture"))

    def test_spawn_failure_has_evidence(self):
        result = run_process([str(self.root / "missing")], cwd=self.root, env=child_environment(self.root))
        self.assertIsNotNone(result["infrastructure_error"])
        self.assertIsNone(result["exit_code"])
        self.assertFalse(result["target_started"])
        self.assertEqual(result["cleanup_status"], "job-closed" if os.name == "nt" else "not-started")
        if os.name == "nt":
            self.assertFalse(result["target_started"])
            self.assertEqual(result["wrapper_exit_code"], 125)

    def test_target_exit_125_is_not_a_launch_failure(self):
        result = self.invoke("import sys; print('F'); print('F', file=sys.stderr); sys.exit(125)")
        self.assertEqual(result["exit_code"], 125)
        self.assertIsNone(result["infrastructure_error"])
        self.assertTrue(result["target_started"])
        self.assertEqual(result["stdout"].strip(), "F")
        self.assertEqual(result["stderr"].strip(), "F")
        if os.name == "nt":
            self.assertEqual(result["cleanup_status"], "job-closed")
            self.assertEqual(result["wrapper_exit_code"], 125)
        else:
            self.assertIn(result["cleanup_status"], ("terminated", "no-remaining-process-group"))

    def test_stdin_is_an_eof_pipe_not_a_character_device(self):
        result = self.invoke(
            "import os,stat,sys; print(stat.S_ISFIFO(os.fstat(0).st_mode),"
            "repr(sys.stdin.read(1)), repr(sys.stdin.read(1)), sys.stdin.isatty())")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("True '' '' False", result["stdout"])
        self.assertIsNone(result["infrastructure_error"])

    def test_bad_limits_rejected(self):
        with self.assertRaises(ValueError):
            self.invoke("pass", byte_limit=0)

    def test_tree_cleanup_after_parent_exits(self):
        marker = self.root / "escaped-marker"
        script = ("import subprocess,sys; subprocess.Popen([sys.executable,'-c',"
                  + repr("import time; from pathlib import Path; time.sleep(0.7); Path(" + repr(str(marker)) + ").write_text('escaped')")
                  + "],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)")
        result = self.invoke(script)
        time.sleep(0.9)
        self.assertFalse(marker.exists(), result)
        self.assertNotEqual(result["cleanup_status"], "failed")

    def test_keyboard_interrupt_cleans_up_process_tree_before_propagating(self):
        ready = self.root / "ready"
        marker = self.root / "survived-cancellation"
        descendant = ("import time; from pathlib import Path; time.sleep(0.7); "
                      "Path(" + repr(str(marker)) + ").write_text('survived')")
        script = ("import subprocess,sys,time; from pathlib import Path; "
                  "subprocess.Popen([sys.executable,'-c'," + repr(descendant) + "]); "
                  "Path(" + repr(str(ready)) + ").write_text('ready'); time.sleep(20)")
        real_sleep = time.sleep
        real_popen = subprocess.Popen
        processes = []
        interrupted = False

        def capture_process(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            return proc

        def interrupt_when_child_started(_):
            nonlocal interrupted
            if ready.exists() and not interrupted:
                interrupted = True
                raise KeyboardInterrupt
            real_sleep(0.01)

        with patch("tools.ai_readiness.process.subprocess.Popen", side_effect=capture_process), patch(
                "tools.ai_readiness.process.time.sleep", side_effect=interrupt_when_child_started):
            with self.assertRaises(KeyboardInterrupt):
                self.invoke(script)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)
        real_sleep(0.9)
        self.assertFalse(marker.exists(), "Descendant survived cancellation cleanup")

    def test_monitor_exception_also_cleans_up_before_propagating(self):
        real_popen = subprocess.Popen
        real_sleep = time.sleep
        processes = []
        interrupted = False

        def capture_process(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            return proc

        def fail_monitor_once(delay):
            nonlocal interrupted
            if not interrupted:
                interrupted = True
                raise RuntimeError("monitor failure")
            real_sleep(delay)

        with patch("tools.ai_readiness.process.subprocess.Popen", side_effect=capture_process), patch(
                "tools.ai_readiness.process.time.sleep", side_effect=fail_monitor_once):
            with self.assertRaisesRegex(RuntimeError, "monitor failure"):
                self.invoke("import time; time.sleep(20)")
        self.assertIsNotNone(processes[0].poll())
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)


class GatedWorkerTests(WorkspaceTest):
    def worker(self, argv, payload=None):
        read_fd, write_fd = os.pipe()
        try:
            if payload is None:
                payload = (json.dumps({"argv": argv}) + "\n").encode()
            request = io.TextIOWrapper(io.BytesIO(payload))
            with request, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr, patch.object(
                    sys, "stdin", request), patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", stderr):
                code = process._gated_worker(write_fd)
                write_fd = None
                stdout.seek(0)
                stderr.seek(0)
                return code, os.read(read_fd, 2), stdout.read(), stderr.read()
        finally:
            os.close(read_fd)
            if write_fd is not None:
                try:
                    os.close(write_fd)
                except OSError:
                    pass

    def test_worker_launch_failure_has_separate_status(self):
        code, status, stdout, stderr = self.worker([str(self.root / "missing")])
        self.assertEqual(code, 125)
        self.assertEqual(status, b"F")
        self.assertEqual((stdout, stderr), (b"", b""))

    def test_worker_preserves_real_exit_125_and_target_stderr(self):
        code, status, stdout, stderr = self.worker([
            sys.executable, "-c", "import sys; print('target-output'); print('target-error',file=sys.stderr); sys.exit(125)"])
        self.assertEqual(code, 125)
        self.assertEqual(status, b"S")
        self.assertIn(b"target-output", stdout)
        self.assertIn(b"target-error", stderr)

    def test_worker_provides_eof_without_a_tty(self):
        code, status, stdout, _ = self.worker([
            sys.executable, "-c", "import sys; print(repr(sys.stdin.read()),sys.stdin.isatty())"])
        self.assertEqual((code, status), (0, b"S"))
        self.assertIn(b"'' False", stdout)

    def test_worker_rejects_invalid_or_unterminated_requests_without_launch_status(self):
        for payload in (b'{"argv":[]}\n', b'{"argv":[1]}\n', b'{"argv":[]}', b"x" * 32769):
            with self.subTest(payload=payload[:40]):
                code, status, stdout, stderr = self.worker([], payload=payload)
                self.assertEqual((code, status, stdout, stderr), (2, b"", b"", b""))


class RunnerTests(WorkspaceTest):
    def args(self, **overrides):
        values = dict(output=str(self.root / "output"), executable=str(Path(sys.executable).resolve()),
                      agent="none", commit="abc123", run_id="fixture-run", disposable_host=True,
                      timeout_seconds=1, max_output_bytes=4096)
        values.update(overrides)
        return argparse.Namespace(**values)

    def read_report(self, args):
        return json.loads((Path(args.output) / "results.json").read_text())

    def test_mocked_smoke_reports_contract_and_blocked_counts(self):
        args = self.args()
        with patch.object(run, "run_process", side_effect=fixture_event) as execute:
            code = run.benchmark(args)
        self.assertEqual(code, 0)
        self.assertEqual(execute.call_count, 4)
        report = self.read_report(args)
        self.assertEqual(report["summary"]["successes"], 4)
        self.assertEqual(report["summary"]["attempts"], 4)
        self.assertEqual(report["summary"]["blocked"], 1)
        self.assertEqual(report["summary"]["not_applicable"], 3)
        self.assertEqual(report["metadata"]["executable_version"], "1.2.3")
        self.assertEqual(len(report["metadata"]["executable_sha256"]), 64)
        self.assertIsNone(report["summary"]["tokens"])
        self.assertTrue((Path(args.output) / "report.md").is_file())
        self.assertFalse([p for p in Path(args.output).glob("state-*") if p.is_dir()])
        self.assertEqual(len(list(Path(args.output).glob("*.json"))), 9)

    def test_markdown_preserves_aggregate_elapsed_after_unavailable_agent_timings(self):
        args = self.args()
        with patch.object(run, "run_process", side_effect=fixture_event):
            self.assertEqual(run.benchmark(args), 0)
        text = (Path(args.output) / "report.md").read_text()
        self.assertIn("| Offline deterministic | 1 / 1 per case | 4/4 | 0.040 | 4 | unavailable |", text)
        report = self.read_report(args)
        self.assertIsNone(report["results"][-1]["metrics"]["elapsed_seconds"])

    def test_no_disposable_host_never_launches(self):
        args = self.args(disposable_host=False)
        with patch.object(run, "run_process") as execute:
            self.assertEqual(run.benchmark(args), 0)
        execute.assert_not_called()
        self.assertEqual(self.read_report(args)["summary"]["blocked"], 5)
        self.assertEqual(self.read_report(args)["summary"]["not_applicable"], 3)

    def test_missing_executable_nonzero_never_empty_success(self):
        args = self.args(executable=str(self.root / "missing"))
        with patch.object(run, "run_process") as execute:
            self.assertEqual(run.benchmark(args), 2)
        execute.assert_not_called()
        report = self.read_report(args)
        self.assertGreater(report["summary"]["infrastructure_errors"], 0)
        self.assertEqual(report["summary"]["successes"], 0)

    def test_failure_is_not_blocked_or_infrastructure(self):
        args = self.args()
        with patch.object(run, "run_process", return_value=event("wrong")):
            self.assertEqual(run.benchmark(args), 1)
        summary = self.read_report(args)["summary"]
        self.assertEqual(summary["failed"], 4)
        self.assertEqual(summary["infrastructure_errors"], 0)

    def test_failed_cleanup_stops_remaining_execution(self):
        args = self.args()
        with patch.object(run, "run_process", return_value=dict(event(), cleanup_status="failed")) as execute:
            self.assertEqual(run.benchmark(args), 2)
        self.assertEqual(execute.call_count, 1)

    def test_exception_writes_sanitized_infrastructure_report(self):
        args = self.args()
        with patch.object(run, "run_process", side_effect=RuntimeError("api_key=SECRET")):
            self.assertEqual(run.benchmark(args), 2)
        serialized = (Path(args.output) / "results.json").read_text()
        self.assertNotIn("SECRET", serialized)
        self.assertGreater(self.read_report(args)["summary"]["infrastructure_errors"], 0)

    def test_keyboard_interrupt_reports_cancellation_not_a_blocked_success(self):
        args = self.args()
        with patch.object(run, "run_process", side_effect=KeyboardInterrupt) as execute:
            self.assertEqual(run.benchmark(args), 130)
        execute.assert_called_once()
        report = self.read_report(args)
        interrupted = report["results"][0]
        self.assertEqual(interrupted["status"], "fail")
        self.assertEqual(interrupted["failure_classification"], "cancellation")
        self.assertTrue(interrupted["metrics"]["cancelled"])
        self.assertEqual(interrupted["attempts"], 1)
        self.assertEqual(report["execution_status"], "cancelled")
        self.assertEqual(report["summary"]["cancellations"], 1)
        self.assertEqual(report["summary"]["timeouts"], 0)
        self.assertFalse([p for p in Path(args.output).glob("state-*") if p.is_dir()])

    def test_adapter_import_is_lazy_and_prerequisite_gated(self):
        args = self.args(agent="copilot", disposable_host=False)
        with patch.object(run.importlib, "import_module") as loader:
            self.assertEqual(run.benchmark(args), 0)
        loader.assert_not_called()

    def test_all_agent_tasks_share_manifest_and_remain_blocked(self):
        args = self.args(agent="copilot")
        class Adapter:
            @staticmethod
            def assess_adapter(name):
                return {"name": name, "status": "blocked", "blocked_reason": "No enforced isolation",
                        "observed_version": None, "model": None}
        with patch.object(run, "run_process", side_effect=fixture_event), patch.object(
                run.importlib, "import_module", return_value=Adapter) as loader:
            self.assertEqual(run.benchmark(args), 0)
        loader.assert_called_once()
        records = [r for r in self.read_report(args)["results"] if r["condition"] == "copilot"]
        self.assertEqual(len(records), 3)
        self.assertTrue(all(r["status"] == "blocked" and r["attempts"] == 0 for r in records))
        for task in run.load_manifest()["scenarios"]:
            if task["layer"] == "agent":
                self.assertNotIn("expected_outcome", task)
                self.assertNotIn("validator", task)

    def test_evidence_overwrite_refused(self):
        args = self.args()
        Path(args.output).mkdir()
        (Path(args.output) / "existing").write_text("keep")
        with self.assertRaises(ValueError):
            run.benchmark(args)
        self.assertEqual((Path(args.output) / "existing").read_text(), "keep")

    def test_relative_output_refused(self):
        with self.assertRaises(ValueError):
            run.benchmark(self.args(output="relative"))

    def test_cli_invalid_limits_fail(self):
        with self.assertRaises(SystemExit) as exc, patch("sys.stderr"):
            run.main(["--executable", str(self.root), "--output", str(self.root / "out"),
                      "--commit", "abc", "--run-id", "id", "--timeout-seconds", "0"])
        self.assertEqual(exc.exception.code, 2)

    @unittest.skipIf(os.name == "nt", "POSIX synthetic executable fixture; Windows uses mocked runner fixtures")
    def test_real_entrypoint_with_synthetic_product_only(self):
        executable = self.root / "synthetic-cli"
        outputs = {
            "--help": ("# GROUPS\nconfig:\nConfiguration\n", "", 0),
            "config set --help": ("# COMMAND\naz config set\n--key [Required]:\n--value [Required]:\n", "", 0),
            "--output ai-readiness-invalid-format": ("", "[UsageError] --output value is not recognized. Expected json.\n", 2),
            "version": (json.dumps(VERSION) + "\n", "", 0),
        }
        executable.write_text(
            "#!" + sys.executable + "\n# Synthetic fixture, NOT AzCLIPs.\n"
            "import json,sys\n"
            "outputs=json.loads(" + repr(json.dumps(outputs)) + ")\n"
            "out,err,code=outputs[' '.join(sys.argv[1:])]\n"
            "assert sys.stdin.read()==''\n"
            "assert not sys.stdin.isatty() and not sys.stdout.isatty()\n"
            "sys.stdout.write(out); sys.stderr.write(err); sys.exit(code)\n", encoding="utf-8")
        executable.chmod(0o700)
        args = self.args(executable=str(executable), run_id="synthetic-fixture-only")
        result = subprocess.run(
            [sys.executable, str(Path(run.__file__).resolve()), "--executable", args.executable,
             "--output", args.output, "--agent", "none", "--commit", "fixture", "--run-id", args.run_id,
             "--disposable-host"], stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = self.read_report(args)
        self.assertEqual(report["summary"]["successes"], 4)
        self.assertEqual(report["summary"]["attempts"], 4)
        self.assertEqual(report["summary"]["blocked"], 1)
        self.assertEqual(report["summary"]["not_applicable"], 3)
        self.assertEqual(report["metadata"]["executable_version"], "1.2.3")


if __name__ == "__main__":
    unittest.main()
