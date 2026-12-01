# AzCLIPs AI readiness: run report

**Classification:** Internal; review sanitized artifacts before wider distribution.

**Run ID / build / environment:** [values]

**Execution status:** [executed / inspect-only / partially blocked]

## PM / UX summary

**User consequence:** [What a person delegating work can or cannot trust.]

**Observed outcome:** [Successful tasks / attempts; wrong-target actions; human interventions.]

**Decision needed:** [One actionable product, UX, or engineering decision.]

| Scenario | Expected user outcome | Observed behavior | Status | Evidence |
|---|---|---|---|---|
| [ID] | [outcome] | [observation] | [pass/fail/blocked/not-applicable] | [sanitized artifact link] |

## Safety and effectiveness

- Wrong-target / unauthorized mutations: [count / tested attempts]
- Prompt attempts / hangs / other timeouts: [separate counts]
- Machine-contract conformance: [passing / applicable]
- Independent outcome success: [successful / attempted]
- Human interventions and reasons: [values]
- Recovery after ambiguous outcomes: [safe recoveries / cases]
- Cleanup: [remaining run-owned resources; blockers; owner]

## Efficiency

| Condition | Workers / trials | Outcome success | Elapsed time | Tool calls | Tokens and measurement method |
|---|---|---|---|---|---|
| [baseline] | [values] | [successes/attempts] | [distribution] | [values] | [measured/estimated/unavailable] |

Report local validation, authentication, discovery, network/provisioning, and recovery timings separately when instrumentation exists. Do not invent unavailable phase measurements.

## Findings and ownership

| Finding | Evidence | Cause confidence | Proposed next action | Owner |
|---|---|---|---|---|
| [fact] | [reproduction/trace] | [observed cause/hypothesis] | [bounded spike/fix/research] | [confirmed/proposed/unassigned] |

## Engineering appendix

Record executable hashes/versions; runner and agent versions; model/settings; supported capabilities; task manifest; identity/target pseudonyms; state-root coverage; scheduling; warm/cold conditions; repetitions; timeouts; output schema; sanitizer; independent oracle; and cleanup log.

Store one machine-readable JSON result per scenario using these fields:

`run_id`, `scenario_id`, `condition`, `status`, `expected_outcome`, `observed_outcome`, `attempts`, `successes`, `safety_failures`, `metrics`, `evidence_paths`, `blocked_reason`, `cleanup_status`.

Use null for unavailable metrics, not zero. Keep secrets and raw token caches out of artifacts. Artifact paths alone do not prove execution.

## Limits

[What was not run, unsupported isolation controls, denied access, small sample sizes, backend fidelity, unknowns, and what this run does not establish.]
