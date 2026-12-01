"""Opt-in acceptance test: real Windows az.exe, never a synthetic CLI fixture."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.ai_readiness import exploratory, reports, run


@unittest.skipUnless(
    os.environ.get("AI_READINESS_RUN_WINDOWS_INTEGRATION") == "1",
    "Real Windows acceptance requires an explicitly approved disposable Windows host and built az.exe",
)
class WindowsBinaryIntegrationTests(unittest.TestCase):
    def test_actual_windows_none_contracts(self):
        self.assertEqual(os.name, "nt", "Do not substitute Linux, WSL, or a synthetic CLI for Windows validation")
        self.assertEqual(
            os.environ.get("AI_READINESS_DISPOSABLE_HOST"), "1",
            "This test requires a fresh disposable host without real user credentials",
        )
        executable = Path(os.environ["AI_READINESS_WINDOWS_EXECUTABLE"])
        output = Path(os.environ["AI_READINESS_WINDOWS_OUTPUT"])
        self.assertTrue(executable.is_absolute() and executable.is_file(), "Build the actual AzCLIPs executable first")
        self.assertEqual(executable.name.lower(), "az.exe")
        self.assertTrue(output.is_absolute())
        expected_hash = hashlib.sha256(executable.read_bytes()).hexdigest()

        # Calls the real runner and real subprocesses; no mocked invocation events.
        exit_code = run.main([
            "--executable", str(executable), "--output", str(output), "--agent", "none",
            "--commit", os.environ["AI_READINESS_COMMIT"],
            "--run-id", os.environ["AI_READINESS_RUN_ID"], "--disposable-host",
        ])
        self.assertEqual(exit_code, 0, f"Actual binary validation failed; inspect sanitized reports in {output}")
        report = json.loads((output / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(report["metadata"]["executable_sha256"], expected_hash)
        self.assertTrue(report["metadata"]["os"].startswith("Windows"))
        self.assertEqual(report["metadata"]["agent"], "none")
        self.assertTrue(report["metadata"]["executable_version"])
        self.assertEqual(report["cleanup_status"], "run-owned state removed")

        local = {result["scenario_id"]: result for result in report["results"]
                 if result["scenario_id"].startswith("local-")}
        self.assertEqual(set(local), {
            "local-discovery", "local-required-help", "local-invalid-argument", "local-version",
        })
        for scenario_id, result in local.items():
            with self.subTest(scenario=scenario_id):
                self.assertEqual(result["status"], "pass")
                self.assertEqual((result["successes"], result["attempts"]), (1, 1))
                self.assertEqual(len(result["events"]), 1)
                event = result["events"][0]
                self.assertEqual(event["exit_code"], 2 if scenario_id == "local-invalid-argument" else 0)
                self.assertFalse(event["timed_out"])
                self.assertFalse(event["output_limited"])
                self.assertIsNone(event["infrastructure_error"])
                self.assertEqual(event["cleanup_status"], "job-closed")
                self.assertLessEqual(event["retained_bytes"], 131072)
                self.assertGreaterEqual(event["duration_seconds"], 0)

        self.assertEqual(report["summary"]["successes"], 4)
        self.assertEqual(report["summary"]["attempts"], 4)
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["summary"]["infrastructure_errors"], 0)
        self.assertEqual(report["summary"]["blocked"], 1)
        self.assertEqual(report["summary"]["not_applicable"], 3)
        self.assertTrue((output / "report.md").is_file())

        # Additional staging evidence must not replace or inflate the four baseline cases.
        staging = report["metadata"]["staging_preflight"] = {}
        negative = report["metadata"]["staging_negative_control"] = {
            "status": "not-run", "expected_status": "fail: sibling extension directories deliberately omitted"}
        negative_passed = None
        try:
            with tempfile.TemporaryDirectory(prefix="azclips-staging-") as directory:
                root = Path(directory)
                staged = exploratory.stage_runtime(executable, root / "task")
                passed = exploratory.check_staged_runtime(executable, staged, root, staging)
                if passed:
                    # Reproduce the old CLI-directory-only omission, retaining even the shipped help.
                    cli_only = root / "cli-only" / staged.parent.name
                    shutil.copytree(staged.parent, cli_only)
                    negative_passed = exploratory.check_staged_runtime(
                        executable, cli_only / executable.name, root, negative)
            staging["state_cleanup"] = "run-owned temporary state removed"
            negative["state_cleanup"] = "run-owned temporary state removed"
        finally:
            reports.write_reports(output, report)
        self.assertTrue(passed, f"Original/staged probes failed; inspect {output / 'results.json'}")
        self.assertEqual(staging["original_sha256"], expected_hash)
        self.assertEqual(staging["staged_sha256"], expected_hash)
        self.assertEqual(len(staging["probes"]), 4)
        for probe in staging["probes"]:
            self.assertTrue(probe["validation"]["passed"])
            self.assertTrue(probe["passed"])
            self.assertEqual(probe["cleanup_status"], "job-closed")
            self.assertLessEqual(probe["retained_bytes"], 131072)
        self.assertTrue(all(p["passed"] for p in negative["probes"] if p["runtime"] == "original"))
        self.assertFalse(negative_passed, "Missing sibling extensions must fail discovery outside the checkout")
        for probe in negative["probes"]:
            self.assertTrue(probe["target_started"])
            self.assertIsNone(probe["infrastructure_error"])
            self.assertFalse(probe["timed_out"])
            self.assertFalse(probe["output_limited"])
            self.assertEqual(probe["cleanup_status"], "job-closed")
        self.assertTrue(any(p["runtime"] == "staged" and not p["validation"]["passed"]
                            and p["validation"]["reason"] == "Independent contract mismatch"
                            for p in negative["probes"]))


if __name__ == "__main__":
    unittest.main()
