import os
import unittest
from unittest.mock import patch

from tools.ai_readiness.adapters import ADAPTERS, assess_adapter, build_prompt, headless_arguments


class AdapterTests(unittest.TestCase):
    def test_missing_credentials_never_start_sign_in(self):
        with patch.dict(os.environ, {}, clear=True), patch("tools.ai_readiness.adapters.shutil.which", return_value=None):
            for name in ADAPTERS:
                with self.subTest(name=name):
                    result = assess_adapter(name)
                    self.assertEqual("blocked", result["status"])
                    self.assertEqual("prerequisite-check-only", result["integration_kind"])
                    self.assertFalse(result["execution_implemented"])
                    self.assertIn("interactive sign-in is forbidden", result["blocked_reason"])
                    self.assertFalse(result["settings"]["provider_process_started"])
                    self.assertIsNone(result["observed_version"])
                    self.assertIsNone(result["tokens"])

    def test_credentials_and_installed_cli_do_not_bypass_isolation(self):
        for name, adapter in ADAPTERS.items():
            with self.subTest(name=name), patch.dict(
                os.environ, {adapter.credential: "test-placeholder-not-a-credential"}, clear=True
            ), patch("tools.ai_readiness.adapters.shutil.which", return_value="/disposable/provider"):
                result = assess_adapter(name)
                self.assertEqual("blocked", result["status"])
                self.assertIn("Strict zero-shot isolation is blocked", result["blocked_reason"])
                self.assertTrue(result["prerequisites"]["credential_present"])
                self.assertFalse(result["prerequisites"]["pinned_version_verified"])
                self.assertNotIn("test-placeholder", str(result))

    def test_prompt_uses_task_not_evaluator_or_manifest_extras(self):
        prompt = build_prompt(
            {"task": "Discover local commands.", "expected": "private-oracle", "validator": "secret-answer"},
            os.path.abspath("staged/az.exe"),
        )
        self.assertIn("Discover local commands.", prompt)
        self.assertNotIn("private-oracle", prompt)
        self.assertNotIn("secret-answer", prompt)
        self.assertNotIn("SKILL.md", prompt)

    def test_prompt_requires_explicit_executable_and_task(self):
        with self.assertRaises(ValueError):
            build_prompt({"task": "Discover"}, "az")
        with self.assertRaises(ValueError):
            build_prompt({}, os.path.abspath("az.exe"))

    def test_all_recipes_are_headless_without_permission_bypass(self):
        for name in ADAPTERS:
            with self.subTest(name=name):
                args = headless_arguments(name, "bounded task")
                self.assertEqual(["-p", "bounded task"], args[:2])
                self.assertNotIn("--yolo", args)
                self.assertNotIn("--allow-all", args)
                self.assertNotIn("--dangerously-skip-permissions", args)

    def test_unknown_adapter_is_rejected(self):
        with self.assertRaises(KeyError):
            assess_adapter("unknown")


if __name__ == "__main__":
    unittest.main()
