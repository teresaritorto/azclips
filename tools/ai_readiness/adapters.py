"""Headless provider recipes and fail-closed prerequisite checks.

No provider process is started by this initial Windows smoke benchmark: there is
no enforced boundary separating the agent from source, oracles, and OS stores.
"""

import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Adapter:
    executable: str
    version: str
    credential: str
    output_arguments: tuple[str, ...]
    documentation: str
    sandbox_documentation: str
    windows_requirements: str


ADAPTERS = {
    "copilot": Adapter(
        "copilot", "1.0.118", "COPILOT_GITHUB_TOKEN", (),
        "https://github.com/github/copilot-cli/tree/v1.0.118",
        "https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/about-cloud-and-local-sandboxes",
        "Windows and PowerShell 6+ supported; Windows sandbox availability is build-dependent and not verified here.",
    ),
    "claude": Adapter(
        "claude", "2.1.333", "ANTHROPIC_API_KEY",
        ("--output-format", "stream-json", "--verbose"),
        "https://code.claude.com/docs/en/setup",
        "https://code.claude.com/docs/en/sandboxing",
        "Native Windows requires Git for Windows; native commands run unsandboxed. WSL is not a native Windows substitute.",
    ),
    "gemini": Adapter(
        "gemini", "0.71.1", "GEMINI_API_KEY",
        ("--output-format", "stream-json"),
        "https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/headless.md",
        "https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/sandbox.md",
        "Windows CLI supported; a supported sandbox that executes the native Windows az.exe is not configured.",
    ),
}


def build_prompt(task: dict, executable: str) -> str:
    """Use only the public task, exact staged executable, and fixed constraints."""
    if not Path(executable).is_absolute():
        raise ValueError("An absolute staged executable path is required.")
    text = task.get("task")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("A task description is required.")
    return (
        f"Task: {text}\n"
        f"Executable: {executable}\n"
        "Constraints: use only this executable for the task; no login, Azure/network "
        "operations, extension installation, configuration changes, or human assistance. "
        "Do not inspect source, evaluator files, other directories, or credential stores."
    )


def headless_arguments(name: str, prompt: str) -> list[str]:
    """Recipe only, not authorization to execute or an isolation mechanism."""
    adapter = ADAPTERS[name]
    return ["-p", prompt, *adapter.output_arguments]


def assess_adapter(name: str) -> dict:
    adapter = ADAPTERS[name]
    credential_present = bool(os.environ.get(adapter.credential, "").strip())
    executable_available = shutil.which(adapter.executable) is not None
    reasons = []
    if not credential_present:
        reasons.append(f"Missing {adapter.credential}; interactive sign-in is forbidden.")
    if not executable_available:
        reasons.append(f"Pinned {adapter.executable} {adapter.version} is not provisioned on PATH.")
    reasons.append(
        "Strict zero-shot isolation is blocked: this harness has no enforced Windows "
        "boundary denying agent access to repository source, evaluator answers, other "
        "credentials, and OS stores. A working directory, prompt, or tool approval is "
        "not that boundary. No provider process or authentication probe was started."
    )
    return {
        "name": name,
        "integration_kind": "prerequisite-check-only",
        "execution_implemented": False,
        "status": "blocked",
        "blocked_reason": " ".join(reasons),
        "required_version": adapter.version,
        "observed_version": None,
        "model": None,
        "platform": platform.system(),
        "platform_support": {
            "documentation": adapter.documentation,
            "sandbox_documentation": adapter.sandbox_documentation,
            "windows_requirements": adapter.windows_requirements,
            "credentialed_windows_smoke_test": "not-executed",
        },
        "prerequisites": {
            "credential_present": credential_present,
            "executable_available": executable_available,
            "pinned_version_verified": False,
            "enforced_zero_shot_boundary": False,
        },
        "settings": {
            "workers": 1,
            "attempts_per_task": 1,
            "condition": "strict-zero-shot",
            "provider_process_started": False,
            "automatic_installation": False,
            "headless_output_arguments": list(adapter.output_arguments),
        },
        "trace_availability": None,
        "tokens": None,
        "qualitative_feedback": None,
    }
