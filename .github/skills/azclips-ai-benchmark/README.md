# AzCLIPs AI benchmark skill

This portable skill defines how an agent should scope, execute, and report an AI-readiness benchmark. It includes a test contract and stakeholder report template. The repository now includes an initial offline harness under `tools/ai_readiness` and the manually triggered **AI readiness benchmark** workflow. It includes no credentials and authorizes no live Azure operations.

## Run the offline smoke benchmark first

Required software: the .NET SDK selected by the repository's `global.json` (currently 10.0.404), Python 3.11 or newer (standard library only), and the build's .NET runtime. The workflow uses GitHub-hosted `windows-2022`, its preinstalled Python 3.12 selected explicitly with `py -3.12`, the repository-supported Debug build, and SHA-pinned checkout, setup-dotnet, and artifact Actions. The actual Python version is recorded in results. No additional evaluation framework or agent installation is required.

Use a **fresh disposable Windows VM with no Azure accounts, real user profiles, or token caches**, or the provided GitHub-hosted workflow. Do not run executable cases on a daily-use workstation. `--disposable-host` is the operator's acknowledgement of this prerequisite, not a sandbox or proof of isolation. Without it, executable cases are blocked. Example PowerShell in a disposable VM:

```powershell
$repo = 'C:\src\azclips' # Absolute checkout path in the disposable VM.
Set-Location $repo
dotnet build "$repo\azclips.slnx" --configuration Debug -p:CopilotSkipCliDownload=true
if ($LASTEXITCODE -ne 0) { throw 'Build failed; do not claim a benchmark result.' }
python -B -m unittest discover -s "$repo\tools\ai_readiness" -p "test_*.py" -v
python -B "$repo\tools\ai_readiness\run.py" `
  --executable "$repo\artifacts\Debug\Core.Cli\az.exe" `
  --output "$env:TEMP\ai-readiness-results" --agent none `
  --commit (git -C $repo rev-parse HEAD) --run-id local-smoke --disposable-host
```

No Azure or provider credentials are needed. The runner invokes the supplied absolute executable, never `az` from PATH. It creates run-owned temporary state using the source-supported `AZCLIPS_HOME`, seeds telemetry and automatic AI recovery off, and removes that state afterwards. This redirects known AzCLIPs persistence; it does **not** isolate OS brokers or arbitrary programs. Local help, required-argument documentation, invalid global arguments, and structured `version` output are independently checked. Help is text, not assumed JSON. All subprocesses have closed stdin, redirected streams/no TTY, a 20-second deadline, and a combined 128-KiB output limit. Child processes are contained/cleaned up by process groups on POSIX and a Job Object on Windows.

The two-worker state case is **blocked**: a complete credential/broker/task-context isolation boundary and controlled shared-state backend have not been verified. This is not a simulated contention result. No cloud requests, login, auth fault injection, extension installation, or global-default changes are permitted.

### GitHub Actions

In Actions, choose **AI readiness benchmark**, then **Run workflow**, select the implementation ref and `agent: none`. The normal Run workflow UI requires a `workflow_dispatch` workflow to exist on the repository's default branch. Before that, availability of dispatching a non-default ref depends on GitHub workflow registration; this PR does not merge or enable anything automatically.

After workflow registration, an equivalent command is:

```powershell
gh workflow run ai-readiness-benchmark.yml --repo teresaritorto/azclips `
  --ref YOUR_REVIEWED_IMPLEMENTATION_REF -f agent=none
```

The workflow builds once, tests the harness, runs the exact resulting Windows executable, writes a PM/UX job summary, and uploads only `report.md`, `results.json`, and sanitized per-scenario JSON in an `ai-readiness-<run-id>-<agent>` artifact (seven-day retention). Setup/build/runner errors and tested contract failures fail the job; failure artifacts do not claim task success. Blocked scenarios are separate from failures and alone do not fail a run. Raw agent traces, token caches, build logs, and environment dumps are not uploaded.

## Provider adapters and current blockers

All three choices reuse the same public task manifest and evaluator definitions: discovery, recovery from the same harness-delivered invalid-argument observation before the first agent action, and a safe local build-information task. Evaluator answers are separate from task text. One worker and one attempt per task are configured; agent concurrency is unrelated to the blocked two-worker deterministic case.

**Real-agent execution is currently blocked for all providers**, even with credentials. The Windows runner has no enforced boundary preventing an agent from reading checked-out source/evaluator answers, modifying files, or reaching other OS stores. A working directory, restricted prompt, approval flag, or `AZCLIPS_HOME` is not that boundary. No weaker exploratory run, WSL/Linux substitution, credentialed smoke test, provider login, or provider process is silently attempted. Version and model observations therefore remain unavailable. The adapter code provides pinned headless argument recipes and prerequisite reports, not a claim that the integrations were executed.

| Choice | Pinned CLI | Optional workflow secret → adapter environment | Official Windows/platform reference |
|---|---|---|---|
| `copilot` | GitHub Copilot CLI 1.0.118 | `AI_BENCHMARK_COPILOT_TOKEN` → `COPILOT_GITHUB_TOKEN` | [Windows, PowerShell 6+, subscription and PAT requirements](https://github.com/github/copilot-cli/tree/v1.0.118) |
| `claude` | Claude Code 2.1.333 | `AI_BENCHMARK_ANTHROPIC_API_KEY` → `ANTHROPIC_API_KEY` | [Native Windows and Git for Windows setup](https://code.claude.com/docs/en/setup), [headless usage](https://code.claude.com/docs/en/headless) |
| `gemini` | Gemini CLI 0.71.1 | `AI_BENCHMARK_GEMINI_API_KEY` → `GEMINI_API_KEY` | [Windows installation](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/get-started/installation.md), [headless usage](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/headless.md) |

These are reviewed version requirements, not automatic installations. An available executable is not reported as a verified pinned version. Copilot supports a Copilot-enabled account and a fine-grained PAT with **Copilot Requests**, without repository write permissions. Claude supports an Anthropic API key; interactive subscription sign-in/OAuth, Bedrock, and Vertex are not configured here. Gemini supports a Gemini API key; interactive Google sign-in and Vertex credentials are not configured here. Missing credentials block immediately without sign-in. Only the selected provider's secret is exposed to preflight; no provider credentials are forwarded to deterministic CLI children. Do not use the workflow's repository token as the Copilot credential.

Platform checks are documentation-backed, not credentialed execution evidence: [Copilot's Windows sandbox is build-dependent](https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/about-cloud-and-local-sandboxes); [Claude's native Windows commands run unsandboxed](https://code.claude.com/docs/en/sandboxing); and [Gemini's sandbox mechanisms](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/sandbox.md) do not supply a verified native-Windows executable/source separation in this harness. Provider approval settings alone are not OS enforcement.

Do not configure secrets yet merely to remove a blocked result. Before real-agent trials, engineering must supply an enforced Windows execution boundary, stage only the executable and required runtime files inside it, deny access to source/oracles and unrelated credentials, permit only task-required tools, verify the pinned agent and model, and implement/test actual invocation-event capture. Then run a bounded credentialed Windows smoke test. These are remaining blockers, not safety claims made by this harness.

Actions minutes/storage may incur charges under the repository's plan. Future real-agent trials also require separately configured provider access and may consume Copilot premium requests, subscription allowances, or billed API tokens. No subscriptions, secrets, or cloud resources are created by this implementation.

## Interpret the results

`results.json` contains run/build/OS metadata, per-scenario expected and observed outcomes, sanitized invocation evidence, and aggregate counts. `report.md` presents those results in plain language. Review sanitized evidence before redistribution: redaction is defense in depth, not permission to execute sensitive commands.

- **pass**: an executed case met the independent exit/channel/schema/content/bounds checks.
- **fail**: an executed contract violation or infrastructure failure; inspect its classified evidence.
- **blocked**: a prerequisite, safe boundary, provider access, or supported integration is absent; not a pass and not a tested defect.
- **not-applicable**: the selected condition does not execute this layer (for example agent cases in `none`).

Attempts/successes, discovery calls, injected errors versus agent-caused invalid commands, elapsed time/output bytes, and available phase timings are kept distinct. Missing token counts, model identity, prompt detection coverage, agent traces, interventions, and recovery evidence are null/unavailable, not invented zeros. Exiting promptly does not prove no prompt was attempted. Retry classifications require observed invocation events; agent prose is not an outcome oracle. Optional UX feedback is not collected in this slice and has separate unavailable timing/token fields; it is never scored as ground truth.

This is a one-attempt smoke implementation, **not** a reliability certification, live Azure benchmark, or statistically meaningful model ranking. Classic Azure CLI comparison, complete auth isolation, real-agent outcome comparisons, and controlled concurrency remain coverage gaps.

## Install and invoke

In a repository using a host that supports repository-local Agent Skills, place this folder at:

`.github\skills\azclips-ai-benchmark\`

Confirm the chosen agent host supports that location and skill format. Other hosts may use a different skill directory. The folder must retain `SKILL.md` and `references`.

Example request:

> Use the azclips-ai-benchmark skill in inspect-only mode. Examine this build and existing tests, identify supported isolation controls, and produce the PM/UX report with blocked cases explicitly marked. Do not modify shared CLI state or create cloud resources.

For execution, provide an exact binary path, disposable state roots, an existing runner, and explicit run scope. Live Azure and real-agent benchmarks additionally need approved identities/resources, permissions, time/cost limits, and cleanup scope.

## Where to run

**Start:** an engineering-owned disposable Windows VM or other isolated Windows environment with the exact AzCLIPs build and supported agent host. This suits Windows executable, filesystem-locking, and auth investigations without risking someone's daily CLI state. A separate workspace alone is not credential/cache isolation.

**Repeatable team execution:** use the manual GitHub-hosted Windows workflow above for this offline slice. Broker/device-specific tests and real agents need a separately verified execution boundary; avoid unattended benchmarks sharing a persistent runner profile.

The workflow invokes the deterministic runner directly; an LLM is optional and confined to the separately blocked agent layer. Pin code/build versions and allow only authorized inputs. Do not execute arbitrary prompts, binaries, or branches with privileged Azure credentials.

## How PM / UX can consume it

Use the internal repository as the versioned source of truth. Publish a sanitized HTML/Markdown stakeholder summary and machine-readable results as pipeline artifacts. Link the latest approved report from Teams/SharePoint, with build, run date, coverage, and failed safety gates visible.

The manually triggered workflow supplies a PM/UX-friendly Run button once registered on the default branch. Keep any future live-resource permissions and approval checks in engineering-owned pipeline controls, not in the skill text or prompt.

## Suggested rollout

1. Review the skill and scenario contract with Identity, UX, and PM.
2. Implement or connect the two-worker deterministic runner in an isolated coding workspace.
3. Add a manual CI entry point and sanitized report publication.
4. Add approved Azure cases, then real agent traces and larger concurrency.

The offline workflow is supplied for review; this package does not deploy infrastructure, configure secrets, or merge the workflow onto the default branch.
