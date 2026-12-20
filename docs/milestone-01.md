# Milestone 01: One recoverable, verified coding task

Implement one vertical slice before adding automated project decomposition.

Input: a repository, a bounded task, explicit acceptance criteria, and required checks.
Output: a reviewable code snapshot plus recorded check results and honest task status.

## Implementation order

1. **Implemented:** durable event store with ordered writes, idempotent operation IDs, and recovery tests. See status.md.
2. **Implemented:** controller with pending/running/verification/blocked/completed transitions, attempt limits, and evidence gates. External reconciliation execution remains pending.
3. **Implemented:** independent local Git workspace provider with content snapshots, restoration, and guarded cleanup. Checkout separation is not a security sandbox; see workspaces.md.
4. **Implemented locally:** Codex app-server adapter, controller integration, and live lifecycle probes. Detached-process supervision and unattended recovery remain unresolved; see runtime-experiment.md.
5. **Implemented locally:** pinned check runner, durable run manifests, and controller evidence submission. Trusted subprocess tests cover pass/fail and recovery; see verification.md.
6. **Implemented locally** with submit, status, interrupt, resume, and evidence commands. See [CLI](cli.md).

## Required demonstrations

- Demonstrated a live coding task on a synthetic interval bug and verified the resulting snapshot. See [CLI results](cli.md#live-demonstration).
- A failed or skipped required check prevents verified completion.
- Missing check evidence prevents completion even if other checks pass.
- Changing source or acceptance criteria invalidates incompatible evidence.
- Demonstrated [live CLI worker recovery](cli.md#live-crash-recovery) with the original edit and task events intact after SIGKILL.
- An operation with an uncertain outcome is reconciled before being repeated.
- Exhausting retries or budget produces an explicit incomplete result.
- Ran a [matched pilot](benchmarks.md) with the same model, tasks, turn limits and deadlines. Monetary and token caps remain unavailable.

## Deferred

Parallel agents, autonomous requirement expansion, automatic memory consolidation,
deployment, provider switching, and large-project integration scheduling.
