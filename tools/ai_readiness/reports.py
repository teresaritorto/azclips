"""Machine evidence and a stakeholder-facing summary without embedded raw output."""

import html
import json
from pathlib import Path

from .sanitize import sanitize


def markdown(value):
    text = html.escape(sanitize(value), quote=True)
    for char in ("\\", "`", "*", "_", "[", "]", "|", "#", "!"):
        text = text.replace(char, "\\" + char)
    return text.replace("\r", " ").replace("\n", " ")


def summarize(results):
    primary = [r for r in results if r["condition"] != "exploratory"]
    exploratory = [r for r in results if r["condition"] == "exploratory"]
    attempted = [r for r in primary if r["attempts"]]
    evidence = [e for r in results for e in r.get("events", [])]
    evidence += [r["agent_process"] for r in results if r.get("agent_process")]
    return {
        "successes": sum(r["successes"] for r in primary),
        "attempts": sum(r["attempts"] for r in primary),
        "passed": sum(r["status"] == "pass" for r in primary),
        "exploratory": {"successes": sum(r["successes"] for r in exploratory),
                        "attempts": sum(r["attempts"] for r in exploratory),
                        "passed": sum(r["status"] == "pass" for r in exploratory),
                        "strict_isolation_verified": False},
        "failed": sum(r["status"] == "fail" and r["failure_classification"] not in
                      ("infrastructure", "cancellation") for r in results),
        "blocked": sum(r["status"] == "blocked" for r in results),
        "not_applicable": sum(r["status"] == "not-applicable" for r in results),
        "infrastructure_errors": sum(r["failure_classification"] == "infrastructure" for r in results),
        "cancellations": sum(r["failure_classification"] == "cancellation" for r in results),
        "prompt_attempts": sum(e["prompt_classification"] == "detected-text" for e in evidence),
        "timeouts": sum(e["timed_out"] for e in evidence),
        "contract_applicable": sum(r["failure_classification"] not in
                                   ("infrastructure", "cancellation") for r in attempted),
        "first_attempt_successes": None,
        "recovery_rate": None,
        "tokens": None,
        "human_interventions": None,
        "wrong_target_mutations": None,
        "unauthorized_mutations": None,
    }


def write_reports(output, report):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    results = report["results"]
    summary = report["summary"] = summarize(results)
    durations = [r["metrics"]["elapsed_seconds"] for r in results
                 if r["condition"] != "exploratory" and r["metrics"]["elapsed_seconds"] is not None]
    total_elapsed = f"{sum(durations):.3f}" if durations else "unavailable"
    report["execution_status"] = "partially blocked" if summary["blocked"] else "executed"
    if summary["infrastructure_errors"]:
        report["execution_status"] = "infrastructure failure"
    if summary["cancellations"]:
        report["execution_status"] = "cancelled"
    for result in results:
        (output / (result["scenario_id"] + ".json")).write_text(
            json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    (output / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    lines = [
        "# AzCLIPs AI readiness: offline smoke report", "",
        "**Classification:** Internal; review sanitized artifacts before wider distribution.", "",
        f"**Run / build:** {markdown(report['run_id'])} / {markdown(report['metadata'].get('commit'))}",
        f"**Execution status:** {markdown(report['execution_status'])}", "",
        "## PM / UX summary", "",
        "**User consequence:** This smoke test samples local discovery and error contracts only. "
        "It does not establish safe autonomous Azure operations or concurrent identity isolation.",
        f"**Observed outcome:** {summary['successes']}/{summary['attempts']} independently verified "
        f"local attempts; {summary['failed']} failures; {summary['blocked']} blocked; "
        f"{summary['not_applicable']} not applicable; {summary['infrastructure_errors']} infrastructure errors; "
        f"{summary['cancellations']} cancellations.",
        "**Decision needed:** Establish enforced agent and comprehensive state isolation before expanding coverage.", "",
        "| Scenario | Expected user outcome | Observed behavior / blocked reason | Status | Elapsed seconds | Evidence |",
        "|---|---|---|---|---|---|",
    ]
    for result in results:
        observed = result["blocked_reason"] or result["observed_outcome"]
        elapsed = result["metrics"]["elapsed_seconds"]
        status = result["status"] + (" (exploratory)" if result["condition"] == "exploratory" else "")
        lines.append("| " + " | ".join(markdown(value) for value in
                     (result["scenario_id"], result["expected_outcome"], observed, status,
                      "unavailable" if elapsed is None else f"{elapsed:.3f}")) +
                     f" | {result['scenario_id']}.json |")
    lines += [
        "", "## Safety and effectiveness", "",
        "- Wrong-target / unauthorized mutations: unavailable; cloud operations were not tested.",
        f"- Prompt text detections: {summary['prompt_attempts']}; timeouts: {summary['timeouts']}. "
        "Absence of detected text is unknown prompt behavior, not proof of no browser/device-code attempt.",
        f"- Local machine-contract conformance: {summary['successes']}/{summary['contract_applicable']}.",
        "- Human interventions, agent first-attempt success, agent recovery, and tokens: unavailable.",
        "- Cancellation stops local process trees; no server-side cancellation was tested.",
        f"- Run-owned state cleanup: {markdown(report.get('cleanup_status'))}.", "",
        "## Efficiency", "",
        "| Condition | Workers / trials | Outcome success | Elapsed seconds | Tool calls | Tokens |",
        "|---|---|---|---|---|---|",
        f"| Offline deterministic | 1 / 1 per case | {summary['successes']}/{summary['attempts']} "
        f"| {total_elapsed} "
        f"| {summary['attempts']} | unavailable |", "",
        "Per-call monotonic elapsed time and bounded raw-byte counts are in scenario JSON. "
        "Authentication, network, provisioning, agent discovery, and recovery timings are unavailable.", "",
        "## Findings and ownership", "",
        "Observed mismatches are CLI-contract findings, not agent reasoning failures. "
        "Root causes and owners are unconfirmed. Blocked isolation and agent coverage are not passes.", "",
        "## Engineering appendix", "",
        "results.json records build/hash, platform, runner version, settings, state boundary, "
        "source evidence, manifest, and per-task events. Only sanitized bounded output is retained. "
        "No agent traces were uploaded.", "",
        "## Limits", "",
        "Single-trial smoke coverage only; no reliability claim, baseline comparison, controlled backend, "
        "cloud request, authorization test, or concurrent state-integrity test. Disposable-host acknowledgement "
        "is not a sandbox. Subprocess cleanup is not an agent permission boundary.",
    ]
    if report["metadata"].get("condition") == "exploratory":
        exploration = summary["exploratory"]
        lines += [
            "", "## Exploratory agent run — not strict evaluation", "",
            f"Exploratory success: {exploration['successes']}/{exploration['attempts']} attempts "
            "(excluded from the deterministic outcome and contract-conformance totals above).",
            "**Condition:** exploratory; **strict_isolation_verified:** false; "
            "**grading_tamper_resistant:** false.",
            "The agent had only a local help-invocation MCP tool, with no shell, file, GitHub, or web tools. "
            "Staging and tool restrictions are organizational/application-level controls, NOT enforced filesystem isolation. "
            "The same OS identity can access source, evaluator files, results, other processes, and network resources. "
            "No claim is made that grading is tamper-resistant or that Azure/network access is OS-blocked.",
            "Only controller-observed staged-executable invocations are graded; agent prose is discarded. "
            "Strict zero-shot, isolation, authorization, concurrency, and security gates remain **blocked**. "
            "Claude/Gemini execution and Copilot recovery/local-task adapters remain **blocked**. "
            "Tokens and observed model identity are unavailable; the configured model is recorded, not independently attested.",
        ]
    preflights = [("Windows acceptance", report["metadata"]["staging_preflight"])] if (
        report["metadata"].get("staging_preflight")) else []
    preflights += [(r["scenario_id"], r["staging_preflight"]) for r in results if r.get("staging_preflight")]
    if report["metadata"].get("staging_negative_control"):
        preflights.append(("CLI-only negative control (expected failure)",
                           report["metadata"]["staging_negative_control"]))
    if preflights:
        lines += [
            "", "## Runtime staging diagnostics", "",
            "Credential-free original/staged probes use the same cwd/environment and freshly reset state. "
            "These are infrastructure probes, not agent attempts or additional deterministic successes. "
            "Sanitized argv, bounded stdout/stderr, exit, validation, duration, and cleanup are retained "
            "in results.json (staging_preflight.probes).", "",
            "| Check | Runtime | Contract | Passed | Exit | Validation | Cleanup |",
            "|---|---|---|---|---|---|---|",
        ]
        for name, preflight in preflights:
            for probe in preflight.get("probes", []):
                lines.append("| " + " | ".join(markdown(value) for value in (
                    name, probe["runtime"], probe["scenario_id"], probe["passed"], probe["exit_code"],
                    probe.get("validation", {}).get("reason", "Validation unavailable"),
                    probe["cleanup_status"])) + " |")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
