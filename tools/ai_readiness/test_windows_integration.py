"""Opt-in acceptance test: real Windows az.exe, never a synthetic CLI fixture."""

import hashlib
import json
import os
from pathlib import Path
import unittest

from tools.ai_readiness import run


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


if __name__ == "__main__":
    unittest.main()
