"""Independent local outcome oracles. Never included in agent task prompts."""

import json
import re


EXPECTATIONS = {
    "local-discovery": "Exit 0; stdout documents groups including config; empty stderr.",
    "local-required-help": "Exit 0; stdout documents config set and required key/value; empty stderr.",
    "local-invalid-argument": "Exit 2; no stdout; stderr contains a usage error for output format.",
    "local-version": "Exit 0; stdout is a version object with CLI/runtime/path fields; empty stderr.",
    "state-concurrency": "Verified independent state/identity/extension isolation before coordinated workers.",
    "agent-discovery": "Trace-backed command discovery independently checked against this build.",
    "agent-recovery": "Actual injected failure followed by a verified safe correction.",
    "agent-local-task": "Trace-backed structured local build information, independently validated.",
}


def evaluate(scenario_id, event):
    if event.get("infrastructure_error"):
        return False, "Subprocess infrastructure failure"
    if event.get("timed_out") or event.get("output_limited"):
        return False, "Deadline or output byte bound exceeded"
    if event.get("cleanup_status") == "failed":
        return False, "Process-tree cleanup failed"
    if event.get("prompt_classification") == "detected-text":
        return False, "Interactive prompt text detected (not proof of a browser launch)"
    out, err, code = event.get("stdout", ""), event.get("stderr", ""), event.get("exit_code")
    if scenario_id == "local-discovery":
        ok = code == 0 and not err.strip() and bool(re.search(r"#\s*GROUPS\b", out, re.I)) and bool(
            re.search(r"(?im)^\s*config\s*[:\[]?", out))
    elif scenario_id == "local-required-help":
        ok = code == 0 and not err.strip() and "az config set" in out.lower() and all(
            re.search(rf"(?im)^--{name}\b[^\n]*\[Required\]", out) for name in ("key", "value"))
    elif scenario_id == "local-invalid-argument":
        ok = code == 2 and not out.strip() and bool(re.search(r"\[UsageError\]", err, re.I)) and (
            "output" in err.lower() and ("not recognized" in err.lower() or "format" in err.lower()))
    elif scenario_id == "local-version":
        try:
            value = json.loads(out)
            ok = code == 0 and not err.strip() and isinstance(value, dict) and (
                isinstance(value.get("azCli"), str) and bool(value["azCli"].strip())) and all(
                    isinstance(value.get(key), dict) for key in ("runtime", "paths")) and all(
                        isinstance(value["runtime"].get(key), str) and bool(value["runtime"][key].strip())
                        for key in ("dotNet", "os", "architecture")) and all(
                            isinstance(value["paths"].get(key), str) and bool(value["paths"][key].strip())
                            for key in ("installLocation", "configLocation", "extensionsLocation"))
        except (ValueError, TypeError):
            ok = False
    else:
        return False, "No independent validator for this scenario"
    return bool(ok), "Independent contract matched" if ok else "Independent contract mismatch"
