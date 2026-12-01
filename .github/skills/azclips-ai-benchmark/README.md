# AzCLIPs AI benchmark skill

This portable skill defines how an agent should scope, execute, and report an AI-readiness benchmark. It includes a test contract and stakeholder report template. **It does not include an executable benchmark harness, CI workflow, credentials, or agent-host integration.**

## Install and invoke

In a repository using a host that supports repository-local Agent Skills, place this folder at:

`.github\skills\azclips-ai-benchmark\`

Confirm the chosen agent host supports that location and skill format. Other hosts may use a different skill directory. The folder must retain `SKILL.md` and `references`.

Example request:

> Use the azclips-ai-benchmark skill in inspect-only mode. Examine this build and existing tests, identify supported isolation controls, and produce the PM/UX report with blocked cases explicitly marked. Do not modify shared CLI state or create cloud resources.

For execution, provide an exact binary path, disposable state roots, an existing runner, and explicit run scope. Live Azure and real-agent benchmarks additionally need approved identities/resources, permissions, time/cost limits, and cleanup scope.

## Where to run

**Start:** an engineering-owned disposable Windows VM or other isolated Windows environment with the exact AzCLIPs build and supported agent host. This suits Windows executable, filesystem-locking, and auth investigations without risking someone's daily CLI state. A separate workspace alone is not credential/cache isolation.

**Repeatable team execution:** an internal GitHub Actions or Azure Pipelines workflow, backed by an appropriately isolated Windows runner/agent. Provision disposable execution environments where feasible; avoid unattended benchmarks sharing a persistent runner profile. Hosted runners may suit offline tests, while broker/device-specific tests need a suitable controlled host.

The pipeline should eventually invoke the deterministic runner directly; an LLM is optional and confined to the separate agent-benchmark layer. Pin code/build versions and allow only authorized inputs. Do not execute arbitrary prompts, binaries, or branches with privileged Azure credentials.

## How PM / UX can consume it

Use the internal repository as the versioned source of truth. Publish a sanitized HTML/Markdown stakeholder summary and machine-readable results as pipeline artifacts. Link the latest approved report from Teams/SharePoint, with build, run date, coverage, and failed safety gates visible.

For a PM/UX-friendly Run button, add a manually triggered pipeline later with a small approved scenario menu. Start with offline/controlled-backend cases. Keep live-resource permissions and approval checks in engineering-owned pipeline controls, not in the skill text or prompt.

## Suggested rollout

1. Review the skill and scenario contract with Identity, UX, and PM.
2. Implement or connect the two-worker deterministic runner in an isolated coding workspace.
3. Add a manual CI entry point and sanitized report publication.
4. Add approved Azure cases, then real agent traces and larger concurrency.

No CI pipeline has been deployed by this package.
