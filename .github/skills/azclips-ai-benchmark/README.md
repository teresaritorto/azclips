# AzCLIPs AI benchmark skill

This portable skill defines how an agent should scope, execute, and report an AI-readiness benchmark. It includes a test contract and stakeholder report template. The repository now includes an initial offline harness under `tools/ai_readiness` and the **AI readiness benchmark** workflow for PR validation and manual runs. It includes no credentials and authorizes no live Azure operations.

## Run the offline smoke benchmark first

Required software: the .NET SDK selected by the repository's `global.json` (currently 10.0.404), Python 3.11 or newer (standard library only), and the build's .NET runtime. The workflow uses GitHub-hosted `windows-2022`, its preinstalled Python 3.12 selected explicitly with `py -3.12`, the repository-supported Debug build, and SHA-pinned checkout, setup-dotnet, and artifact Actions. The actual Python version is recorded in results. No additional evaluation framework or agent installation is required.

Use a **fresh disposable Windows VM with no Azure accounts, real user profiles, or token caches**, or the provided GitHub-hosted workflow. Do not run executable cases on a daily-use workstation. `--disposable-host` is the operator's acknowledgement of this prerequisite, not a sandbox or proof of isolation. Without it, executable cases are blocked. Example PowerShell in a disposable VM:

```powershell
$repo = 'C:\src\azclips' # Absolute checkout path in the disposable VM.
Set-Location $repo
dotnet restore "$repo\azclips.slnx" --configfile "$repo\NuGet.config" -p:CopilotSkipCliDownload=true
if ($LASTEXITCODE -ne 0) { throw 'Restore failed; inspect feed/download connectivity before building.' }
dotnet build "$repo\azclips.slnx" --no-restore --configuration Debug -p:CopilotSkipCliDownload=true
if ($LASTEXITCODE -ne 0) { throw 'Build failed; do not claim a benchmark result.' }
py -3.12 -B -m unittest discover -s "$repo\tools\ai_readiness" -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { throw 'Harness tests failed.' }
# Opt in only on the fresh disposable Windows host described above.
$env:AI_READINESS_RUN_WINDOWS_INTEGRATION = '1'
$env:AI_READINESS_DISPOSABLE_HOST = '1'
$env:AI_READINESS_WINDOWS_EXECUTABLE = "$repo\artifacts\Debug\Core.Cli\az.exe"
$env:AI_READINESS_WINDOWS_OUTPUT = Join-Path $env:TEMP ("ai-readiness-" + [guid]::NewGuid().ToString('N'))
$env:AI_READINESS_COMMIT = git -C $repo rev-parse HEAD
$env:AI_READINESS_RUN_ID = 'local-windows-none'
py -3.12 -B -m unittest tools.ai_readiness.test_windows_integration -v
if ($LASTEXITCODE -ne 0) { throw 'Actual Windows binary validation failed; inspect sanitized reports.' }
```

The opt-in acceptance test calls the runner with `agent=none` and the built `az.exe`, without mocked invocation events. It requires Windows and all four local cases to execute and pass, verifies the executable SHA-256, Windows metadata, output/exit/bounds evidence, Job Object cleanup, and the expected blocked/not-applicable counts. It additionally compares original and staged discovery without installing or launching a provider, and checks a deliberately incomplete CLI-only negative control. These probes do not inflate the four baseline successes or agent-attempt counts. Its JSON/Markdown output is the normal benchmark artifact. Ordinary unit-test discovery **skips** this test unless explicitly enabled; that skip and passing synthetic fixtures are **not Windows product validation**. The workflow enables it for every matching PR and manual `none` run. Provider choices remain prerequisite-only unless Copilot exploratory execution is explicitly selected below.

No Azure or provider credentials are needed. The runner invokes the supplied absolute executable, never `az` from PATH. It creates run-owned temporary state using the source-supported `AZCLIPS_HOME`, seeds telemetry and automatic AI recovery off, and removes that state afterwards. This redirects known AzCLIPs persistence; it does **not** isolate OS brokers or arbitrary programs. Local help, required-argument documentation, invalid global arguments, and structured `version` output are independently checked. Help is text, not assumed JSON. All subprocesses have closed stdin, redirected streams/no TTY, a 20-second deadline, and a combined 128-KiB output limit. Child processes are contained/cleaned up by process groups on POSIX and a Job Object on Windows.

Target stdin is a pipe whose writer is immediately closed: reads return EOF and `isatty()` is false, including on Windows (where `NUL` can report true). The Windows gated worker is assigned to its cleanup Job Object before receiving the launch request. A separate inherited pipe reports whether the target launched; the target cannot inherit that status channel. A launch failure has `exit_code: null`, while a genuine target exit of 125 remains 125, not a launch failure. Evidence also records `wrapper_exit_code` and `target_started` (null when launch was not confirmed); wrapper startup does not count as target startup. Cleanup still reports `job-closed` when a wrapper was contained and cleaned up even if the target could not launch.

The two-worker state case is **blocked**: a complete credential/broker/task-context isolation boundary and controlled shared-state backend have not been verified. This is not a simulated contention result. No cloud requests, login, auth fault injection, extension installation, or global-default changes are permitted.

### GitHub Actions

**Validate this PR without merging:** opening, reopening, or pushing updates to a PR targeting `teresaritorto-ai-benchmark-skill` triggers **AI readiness benchmark** when benchmark or build inputs change. The path filter includes the benchmark workflow/skill/harness, solution projects (`src`, `Agent`, `TUI`, `tests`, and the two solution tooling directories), build scripts, solution file, pinned SDK, approved NuGet configuration, and shared MSBuild props/targets. Unrelated documentation/workflow changes do not trigger it. GitHub may require maintainer approval for fork or first-time-contributor Actions runs.

PR runs always use the GitHub-hosted `windows-2022` runner and **force `agent=none`**, including when dispatch inputs are absent. They build the real executable and run the Windows acceptance test; they never select the provider-preflight step or receive provider secrets or Azure credentials. Permissions remain `contents: read`, checkout does not persist credentials, and no `pull_request_target` trigger is used. Artifacts are named `ai-readiness-<run-id>-none`. A queued or skipped run is not passing Windows evidence: inspect the completed acceptance step and its reports.

**Manual selection:** in Actions, choose **AI readiness benchmark**, then **Run workflow**, select the implementation ref and `agent: none` (the default). Without `exploratory: true`, provider choices remain prerequisite-only. Copilot discovery additionally requires explicit exploratory acknowledgement and a model identifier. Only explicit `workflow_dispatch` selection can enter provider steps or receive the selected provider's optional secret; missing/empty inputs fall back to `none`. The normal Run workflow UI requires a `workflow_dispatch` workflow to exist on the repository's default branch. That UI registration constraint does not apply to the PR-triggered validation path and is not a reason to merge this PR.

After workflow registration, an equivalent command is:

```powershell
gh workflow run ai-readiness-benchmark.yml --repo teresaritorto/azclips `
  --ref YOUR_REVIEWED_IMPLEMENTATION_REF -f agent=none
```

The workflow builds once, tests the harness, runs the exact resulting Windows executable, writes a PM/UX job summary, and uploads only `report.md`, `results.json`, and sanitized per-scenario JSON in an `ai-readiness-<run-id>-<agent>` artifact (seven-day retention). Setup/build/runner errors and tested contract failures fail the job; failure artifacts do not claim task success. Blocked scenarios are separate from failures and alone do not fail a run. Raw agent traces, token caches, build logs, and environment dumps are not uploaded.

### Restore diagnosis and outstanding Windows evidence

On 2026-12-01, this Linux coding sandbox reproduced the restore failure with:

```powershell
dotnet restore "$repo\src\CLI\Core.Cli.csproj" --verbosity minimal -p:CopilotSkipCliDownload=true
```

The configured source is `public-nuget-proxy` in the root `NuGet.config`:
`https://pkgs.dev.azure.com/azclitools/public/_packaging/public-nuget-proxy/nuget/v3/index.json`.
An unauthenticated index request returned **HTTP 200**. The exact failing example was **Microsoft.Extensions.Configuration 10.0.0**, whose package endpoint was:

```text
https://pkgs.dev.azure.com/azclitools/5147fa83-336e-44ef-bbe0-c86b8ae86cbb/_packaging/47d2a3fc-f560-4396-832d-938176d14dff/nuget/v3/flat2/microsoft.extensions.configuration/10.0.0/microsoft.extensions.configuration.10.0.0.nupkg
```

That request returned **HTTP 303** to `vm9vsblobprodwus2190.vsblob.vsassets.io`; following the redirect failed with curl error **6: Could not resolve host**. NuGet reported the same host as “Resource temporarily unavailable.” Other packages, including `NuGet.Versioning` 6.13.2 and `System.Reflection.MetadataLoadContext` 9.0.0, failed on other `*.vsblob.vsassets.io` download hosts. This establishes a **network/DNS restriction or resolution failure on the redirected download path in this sandbox**; it is not evidence of a 401/403 feed-authentication problem or a 404/missing package. Complete package availability cannot be certified until the blob download succeeds.

Do not add feed credentials, bypass network controls, replace the approved feed, or disable package/signature validation to work around this. Use an approved environment that can resolve and reach both the configured feed and its redirected package hosts; an authorized environment/network administrator must address sandbox egress restrictions if local restore is required. The workflow now separates restore from `build --no-restore`, so a Windows failure can be attributed to the actual phase. “Offline” describes the credential-free local benchmark tasks after build, not SDK/package installation.

**The real Windows `none` baseline passed:** [run 46667435919, attempt 2](https://github.com/teresaritorto/azclips/actions/runs/46667435919), implementation commit `1a0ab742a49a28ec7fb52e15ad4a9074cd1f43b5`, tested PR merge revision `be21561359712362838a95c692cfdabb2a6178d4`. Infrastructure tests, approved-feed restore, build, and the opt-in actual `az.exe` acceptance all succeeded on `windows-2022`. The acceptance requires four executed passing local cases, bounded evidence, binary SHA-256, and Job Object cleanup. The report artifact is `ai-readiness-46667435919-none`. This does not certify provider execution, strict isolation, concurrency, or reliability. The earlier Linux DNS failure remains an environment-specific diagnosis, not a current Windows blocker.

Preserve this baseline with the unchanged `none` acceptance path on subsequent PR runs. Inspect **AI readiness benchmark** on the PR's Checks tab and approve execution if GitHub requires it. Keep strict agent evaluation and concurrency blocked regardless of exploratory outcomes.

### Staged-runtime discovery diagnostics

The first manual exploratory trial, [run 46688052701](https://github.com/teresaritorto/azclips/actions/runs/46688052701), passed all four original-binary checks but blocked before any agent attempt. Its artifact retained only a generic staging failure, not the failed subprocess evidence; the precise original probe exit/output cannot be reconstructed from that artifact. This is a runtime-preflight blocker, not evidence of a credential, model, or provider-permission failure.

The staging implementation copied only `artifacts/Debug/Core.Cli`. `Shared.props` places extension outputs in sibling `Microsoft.Azure.Azclips.Extensions.*` directories, and `ExtensionDiscoveryPaths.GetBundledRoots` searches that parent directory in Debug builds. Omitting these assemblies and routing sidecars removes the discoverable command groups. Staging also omitted the public help Markdown shipped by `Core.Cli.csproj`; the original executable could fall back to checkout help that is unavailable outside the checkout.

Staging now preserves the CLI/sibling-extension build layout and copies only runtime assemblies/data, dependency/runtime/command JSON, and built `help/**/*.md` assets. Public shipped help is part of the CLI runtime, not benchmark answers added to the prompt. No checkout help fallback, source, evaluator/answers, skills, debug symbols, arbitrary JSON, or unrelated test assemblies are copied.

Before any provider probe, the original and staged executables each run `--help` and `config set --help` with the same cwd, allowlisted environment, deadlines, output bounds, and freshly reset disposable state for **each** probe. All four probes are retained even on a contract mismatch; failed process-tree cleanup stops remaining probes explicitly. `staging_preflight.probes` contains sanitized argv, bounded stdout/stderr, exit and launch status, independent validation result/reason, duration, prompt/bound flags, and process-tree cleanup, including startup failures. It appears in `agent-discovery.json` for exploratory runs, or under metadata in `results.json` for credential-free Windows acceptance; the Markdown report summarizes it. These are preflight invocations, not agent tool calls or attempts.

Credential-free Windows acceptance also records `metadata.staging_negative_control`: a copy with the sibling extensions deliberately omitted, while retaining shipped help. Original discovery must pass and this incomplete copy must fail, separately from the required passing complete-stage probes. The negative control's expected failure is not an agent failure or a failed baseline case. Inspect both sections before requesting another manual exploratory trial. Do not change credentials/model/permissions to address staging failures or automatically rerun a credentialed trial.

## Provider adapters and current blockers

All three choices reuse the same public task manifest and evaluator definitions: discovery, recovery from the same harness-delivered invalid-argument observation before the first agent action, and a safe local build-information task. Evaluator answers are separate from task text. One worker and one attempt per task are configured; agent concurrency is unrelated to the blocked two-worker deterministic case.

**Strict-isolation evaluation remains blocked for all providers.** The Windows runner has no enforced boundary preventing an agent from reading checked-out source/evaluator answers, modifying files, or reaching other OS stores. A working directory, restricted prompt, approval flag, or `AZCLIPS_HOME` is not that boundary. `adapters.py` remains the strict prerequisite-check-only path (`integration_kind: prerequisite-check-only`, `execution_implemented: false`). The separate `exploratory.py` entry point implements **Copilot discovery only**, under the explicitly approved weaker condition below. Claude/Gemini execution and Copilot recovery/local-task execution remain blocked. No Linux/WSL substitution or interactive sign-in is attempted.

### Exploratory Copilot discovery (manual opt-in only)

This is **organizational separation, NOT enforced filesystem isolation**. Results carry `condition: exploratory`, `strict_isolation_verified: false`, and `grading_tamper_resistant: false`. Exploratory successes have their own totals and do not enter deterministic contract totals or pass strict zero-shot, isolation, authorization, concurrency, or security gates. Those gates remain explicitly `blocked` in metadata.

Execution is refused outside manual GitHub-hosted Windows runs (`GITHUB_ACTIONS`, `RUNNER_ENVIRONMENT`, and `GITHUB_EVENT_NAME` are checked as operational guards, not an unforgeable host attestation). Never run it on a persistent/personal host. The workflow pins the native Copilot **1.0.118** archive and SHA-256 from the [official release](https://github.com/github/copilot-cli/releases/tag/v1.0.118). It runs all deterministic prerequisites first; copies the exact `az.exe`, sibling bundled extensions, assemblies, runtime dependency/configuration files, command sidecars, and shipped help into a temporary task directory; checks the staged binary hash and original/staged discovery contracts; and never stages source, evaluator code/answers, debug symbols, or skills. The prompt contains only the shared public discovery task, exact staged executable, and execution/tool constraints.

Before passing credentials to a provider process, credential-free `--version`/`--help` probes must confirm the pinned version and required flags. Copilot receives `--available-tools benchmark-invoke`, `--allow-tool "benchmark(invoke)"`, `--excluded-tools skill`, `--disable-builtin-mcps`, `--disable-mcp-server computer-use`, `--no-custom-instructions`, `--no-auto-update`, `--no-ask-user`, and the operator's explicit `--model`. The pinned release's `COPILOT_ALLOW_PROCESS_SPAWN=0` control prevents Copilot runtime child-process spawning. See the [programmatic reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference), [tool permission reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference), and [HTTP MCP configuration](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers). Unsupported versions/flags block without retrying with broader permissions. No shell, file, web, GitHub, subagent, or skill tools are granted.

A controller-owned loopback HTTP MCP server supplies only `invoke(argv)`. It accepts root help and configuration help only, runs the exact staged executable without a shell or provider credentials, and records actual arguments, separate output channels, exit codes, durations, byte bounds, and cleanup. The evaluator requires observed group help and required-argument help; a successful provider exit or convincing final prose alone cannot pass. Rejected forbidden/over-budget calls are counted as friction and fail the task; deadline/output/cleanup failures cannot be hidden by earlier successful calls. Limits: one agent attempt, 120 seconds, 128 KiB combined provider output, at most eight broker calls, 20 seconds/128 KiB per CLI call. Existing Windows Job Object descendant cleanup applies to provider and CLI calls, including timeout/cancellation. Raw provider stdout/stderr and session logs are discarded, not uploaded; only process metrics and sanitized observed CLI events are retained. Tokens and independently observed model identity remain null; `requested_model` is a setting, not attestation.

**Residual risks:** Copilot still runs under the hosted runner's OS identity. Source, controller/evaluator, results, environment/other processes, and network are not protected by an OS boundary. Tool controls and no-spawn are application-level restrictions, not a security certification. Provider HTTPS traffic is required and not restricted by a firewall; no network isolation, Azure egress blocking, grading tamper resistance, or exhaustive access audit is claimed. Only public/non-sensitive inputs are permitted. No Azure operations are exposed by the broker or authorized. This benchmark does not add a restricted-token launcher, ACL policy, AppContainer, VM, or custom network security infrastructure.

#### Credential setup and run steps

No secrets are configured by this implementation. A repository maintainer who approves exploratory residual risks must:

1. Use a Copilot-enabled account allowed by applicable organization/enterprise policy. Create a short-lived **fine-grained PAT**, with only the account-level **Copilot Requests** permission and **no repository write permissions or unnecessary repository access**. Do not use a classic PAT, Actions `GITHUB_TOKEN`, broad personal token, Azure credential, or another provider's credential. See [official authentication guidance](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli).
2. Save it as the Actions secret `AI_BENCHMARK_COPILOT_TOKEN`. Grant no additional permissions merely to eliminate a blocked result. The adapter accepts only the fine-grained PAT format, passes it only as `COPILOT_GITHUB_TOKEN` to the actual Copilot invocation, and does not forward `GH_TOKEN`, `GITHUB_TOKEN`, Azure/provider credentials, proxies, PATH, or runtime injection variables. Token scopes/entitlement cannot be established from its format: the maintainer must verify them. Missing/unsupported-format credentials remain blocked without a login attempt.
3. Manually dispatch the reviewed implementation ref with `agent=copilot`, `exploratory=true`, and an explicit model identifier available to that account:

   ```powershell
   gh workflow run ai-readiness-benchmark.yml --repo teresaritorto/azclips `
     --ref YOUR_REVIEWED_IMPLEMENTATION_REF -f agent=copilot -f exploratory=true -f model=YOUR_SUPPORTED_MODEL
   ```

   If dispatch registration/permissions prevent this, keep the run blocked; do not merge, change triggers to expose secrets, or use `pull_request_target` as a workaround. PR runs remain credential-free `none`. Provisioning downloads the pinned archive without provider credentials; only the manual exploratory step receives this one provider secret.
4. Inspect the sanitized `ai-readiness-<run-id>-copilot` artifact and separate exploratory outcome counts. A prerequisite-only blocked run is not an executed agent trial. No credentialed Copilot trial was performed while implementing this path; the first approved trial must verify pinned Windows/MCP compatibility and tool behavior. Failures must not be bypassed with `--allow-all` or broader tools. Revoke the short-lived PAT afterwards.

| Choice | Pinned CLI | Optional workflow secret → adapter environment | Official Windows/platform reference |
|---|---|---|---|
| `copilot` | GitHub Copilot CLI 1.0.118 | `AI_BENCHMARK_COPILOT_TOKEN` → `COPILOT_GITHUB_TOKEN` | [Windows, PowerShell 6+, subscription and PAT requirements](https://github.com/github/copilot-cli/tree/v1.0.118) |
| `claude` | Claude Code 2.1.333 | `AI_BENCHMARK_ANTHROPIC_API_KEY` → `ANTHROPIC_API_KEY` | [Native Windows and Git for Windows setup](https://code.claude.com/docs/en/setup), [headless usage](https://code.claude.com/docs/en/headless) |
| `gemini` | Gemini CLI 0.71.1 | `AI_BENCHMARK_GEMINI_API_KEY` → `GEMINI_API_KEY` | [Windows installation](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/get-started/installation.md), [headless usage](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/headless.md) |

Claude/Gemini are reviewed version requirements, not automatic installations or execution adapters. Copilot installation occurs only for explicit manual exploratory selection; the strict preflight does not install or launch it. Claude supports an Anthropic API key; interactive subscription sign-in/OAuth, Bedrock, and Vertex are not configured here. Gemini supports a Gemini API key; interactive Google sign-in and Vertex credentials are not configured here. PR runs receive no provider secrets, and no provider credentials are forwarded to deterministic CLI children. Do not use the workflow's repository token as the Copilot credential.

Platform checks are documentation-backed, not credentialed execution evidence: [Copilot's Windows sandbox is build-dependent](https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/about-cloud-and-local-sandboxes); [Claude's native Windows commands run unsandboxed](https://code.claude.com/docs/en/sandboxing); and [Gemini's sandbox mechanisms](https://github.com/google-gemini/gemini-cli/blob/v0.71.1/docs/cli/sandbox.md) do not supply a verified native-Windows executable/source separation in this harness. Provider approval settings alone are not OS enforcement.

Do not configure secrets merely to remove a blocked strict result. Before **strict-isolation trials**, engineering must supply an enforced Windows execution boundary, stage only the executable and required runtime files inside it, deny access to source/oracles and unrelated credentials, permit only task-required tools, verify the pinned agent and model, and implement/test actual invocation-event capture. These remain strict blockers, not safety claims made by the exploratory harness.

Enabling **strict evaluation** is an implementation task, not a credential toggle. For **each** provider it still requires:

1. A verified disposable native-Windows boundary (for example a separately provisioned isolated VM with evaluator/source outside it), enforced filesystem/credential restrictions, and separately controlled provider-only network access. The current workflow does not provision this.
2. A real headless process-launch adapter with verified pinned version/model, minimal tool permissions, closed stdin/no TTY, deadlines, output bounds, and descendant cleanup. The present `headless_arguments()` function only constructs an unused command recipe.
3. Provider-specific event ingestion or a trusted command broker that observes actual AzCLIPs invocations, including arguments, exit codes, output, duration, cancellation, and exposed usage metrics. Final agent prose is not trace evidence.
4. An enforced common task protocol, including the actual injected error delivered before the first recovery action, independent evaluator execution outside the agent boundary, and tests for missing credentials, denied access, timeouts, traces, and recovery outcomes.
5. Only after those gates, separately approved provider access and a bounded Windows smoke trial. Copilot needs Copilot entitlement/Requests permission; Claude needs the chosen Anthropic access method; Gemini needs the chosen Gemini API access method. Credentials alone do not implement any of the preceding gates.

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
