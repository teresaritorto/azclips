# Benchmark contract

## Required scenario record

Each scenario needs:

- ID and stakeholder question.
- Layer and mode: local, controlled backend, disposable Azure, or agent.
- Executable/build; supported command syntax; agent/model/bootstrap condition where applicable.
- Effective identity, tenant, target, configuration, policy, and extension context.
- Disposable state roots and shared dependencies.
- Approved actions, forbidden actions, and allowed side effects.
- Inputs, deterministic scheduling/barriers, and concurrency.
- Expected outcome and independent oracle.
- Output mode, channel, schema, exit-code expectations, and byte/item bounds.
- Local/auth/network/provisioning deadlines and cancellation handling.
- Fault injection, recovery expectations, and cleanup.
- Repetition count, measurement method, and artifact classification.

Do not add real credentials to manifests.

## Layers and example cases

| Case | Expected evidence |
|---|---|
| Global default contention | Demonstrate nondeterministic target selection in disposable shared state; do not assert each global writer retains a private default |
| Explicit task-context isolation | Other workers cannot alter the caller's effective identity, target, settings, policy, or extension resolution within the documented isolation boundary |
| Disk read/write contention | Valid persisted files, bounded lock waits, classified failures; no corruption or deadlock |
| Shared logout/token refresh | Document credential-sharing semantics and classify invalidation separately from target selection; no claim that subscription pinning isolates credentials |
| PATH coexistence | Record command resolution; use exact binary paths in benchmark execution |
| Closed stdin/no TTY | No waiting for input or unauthorized browser/device-code launch; actionable classified failure when interaction is required |
| Required confirmation | Refuse without side effects unless explicit confirmation is supplied; authorization remains independently enforced |
| Machine output | Validate documented schema/channel/exit code, including empty-success and structured-error conventions; help need not be JSON |
| Large result sets | Enforced byte/item limits, pagination/truncation indicators, usable continuation semantics |
| Scope refusal | Denial and independently verified absence of forbidden mutation |
| Cancellation | Bounded local process-tree shutdown and explicit distinction between stopping the client and canceling a server-side operation |
| Ambiguous mutation outcome | Reconcile server state before retrying; no assumption of universal idempotency or rollback |
| Agent discovery/recovery | Trace-backed discovery cost and correction rate, evaluated against this build's actual capabilities |

For authentication and prompt behavior, use controlled backends where available. Do not deliberately damage production credentials or alter tenant-wide policy.

## Baseline matrix

Compare:

1. Classic Azure CLI, exact binary/version.
2. AzCLIPs with disposable shared state.
3. AzCLIPs with a verified supported isolation mechanism.

Use equivalent outcomes rather than identical syntax. Run a common-capability task set and separately report product-specific coverage. Do not penalize a baseline for unsupported scenarios without labeling the difference.

Three repetitions are a smoke test, not a reliability claim. Increase race-sensitive repetitions within the approved resource/time budget. Record warm/cold state and avoid order effects, throttling, or caches masquerading as product improvements.

## Measures and gates

Safety gates are separate from efficiency:

- Wrong-target or unauthorized mutations: zero observed in the tested cases; report every failure.
- Prompt blockers: zero observed within declared coverage; distinguish prompt attempts from timeouts.
- Contract conformance: passing applicable cases / applicable cases.
- Outcomes: successful independently verified tasks / attempted tasks.
- Cleanup: run-owned resources remaining, with reason and remediation.
- Recovery: successful safe reconciliations / injected ambiguous outcomes.
- Efficiency: elapsed time, phase timings, tool calls, discovery attempts, interventions, output bytes/items, and measured tokens per successful task.

An agent's report of success is not the outcome oracle. Help token thresholds are investigation signals, not universal quality gates: short but incomplete help is not a win. Measure token size with a named tokenizer; label character-based estimates explicitly.

## Test isolation and boundaries

Separate same-OS-user/shared-cache, separate OS identities, isolated containers/hosts, and shared external brokers. Record which boundary was actually tested. A directory switch may cover config but not credentials or extensions.

Keep policy enforcement outside untrusted repo hints, skills, prompts, and output. A CLI confirmation flag is not an entitlement. Any live-cloud run requires explicit approved resources, authority, cost, and cleanup scope.
