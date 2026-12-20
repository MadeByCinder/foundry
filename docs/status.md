# Project status

Updated: 2026-12-19

## Implemented

- SQLite session events with ordered cursors, idempotent writes, and revision guards.
- Task controller with ownership tokens, attempt limits, reconciliation gates, and
  completion requiring matching evidence for every pinned acceptance check.
- Independent local Git workspaces, durable source snapshots, restoration, and
  guarded cleanup. See [workspace semantics](workspaces.md).
- Codex app-server adapter with durable attempt/thread/turn identities, filtered
  public events, restricted execution, approval denial, cancellation, saved-turn
  inspection, explicit resumed attempts, and completed-receipt reuse.
- TaskRunner connects owned attempts to runtime proposals and submits snapshots
  for verification. Runtime output cannot grant completed status.

- Local verification with pinned acceptance definitions, fresh snapshot restorations,
  bounded subprocess output, content-addressed artifacts/manifests, durable receipts,
  and controller completion/reconciliation gates. See [verification](verification.md).

- The [local CLI](cli.md) runs tasks through verification, supports cross-process
  interruption and reconciled resume, and validates saved evidence.

- [Local project orchestration](milestone-02.md) pins requirements, executes dependent
  tasks serially and rechecks all earlier contracts on the final snapshot.
  The live two-step demonstration recovered from a timeout after explicit review.
  A separate restore passed 10,001 signed total comparisons.

## Verified

132 tests pass on Python 3.13, including nine CLI tests using a subprocess
runtime fixture and real checks. They cover interruption, retry safety, saved
evidence, and host exit after verification but before controller completion. Verification tests execute real local commands and cover
passing/failing evidence, input/source drift, artifacts, cleanup failure, bounded
output, cancellation, concurrency, and refusal to replay after abrupt host exit. The runtime
suite uses real subprocess protocol fixtures, not model calls. It covers lost
acknowledgments, abrupt host exit, concurrent attempts, event ordering and identity,
malformed/oversized messages, private-payload exclusion, denial, cancellation,
resume, snapshot failure, and controller ownership/completion boundaries.

```sh
PYTHONPYCACHEPREFIX=/private/tmp/foundry-verification-pycache /opt/homebrew/bin/python3.13 -m compileall -q src scripts tests
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
```

Live tests used codex-cli 0.163.0-alpha.10.2 and the host-configured gpt-6-astra.
Startup, streaming, restart/resume, interruption, approval denial, and read-only vs
workspace-write behavior were exercised. The adapter/controller smoke test fixed
a synthetic bug, captured and restored its snapshot, and passed a host assertion.
The controller remained in verification. See [experiment results](runtime-experiment.md).

The [live CLI demonstration](cli.md#live-demonstration) at `48c0814` completed
in one attempt with gpt-6-astra and Codex CLI 0.179.0-alpha.5.1. Both checks
failed before the fix and passed on the submitted snapshot. An independent
audit of a fresh restore passed 3,616 cases. The source repository stayed clean.

A [live worker crash](cli.md#live-crash-recovery) at `85b1a28` preserved the
edit and event history. After operator reconciliation the same Codex thread
finished on attempt two. Both checks and 3,616 independent cases passed.
That run required a manual interrupt. With [automatic detection](cli.md#automatic-orphan-detection),
a subsequent live SIGKILL produced a blocked task before any CLI polling. Tests
also cover an unfinished check after an external effect and loss of the monitor.
The worker monitor requires reconciliation and never restarts work on its own.

## Important recovery finding

Forced app-server disconnection allowed an already-started tool to complete a
delayed write. The adapter recorded uncertain, produced no snapshot, and refused
replay. Saved interrupted status does not prove process quiescence. Stronger
descendant supervision and external-effect reconciliation remain prerequisites
for unattended recovery. See [runtime contract](runtime.md).

## Comparative evaluation

The [matched pilot](benchmarks.md) used gpt-6.3-astra on five synthetic tasks
and a separate crash pair. Both paths passed all five shared checks. Foundry
cleared old evidence on revision and blocked the killed attempt. The pilot
cannot establish a speed, cost or quality advantage.

The [inventory benchmark](inventory-benchmark.md) adds a legacy database upgrade,
multi-line orders, transaction races, CLI compatibility, and matched restart trials.

## Next

Evaluate larger dependency graphs and the cost of repeated checks. Strengthen process isolation before unattended execution/recovery.

No general security sandbox, automated external reconciliation, approval-granting
UI or deployment
exists yet. Attempt limits exist; monetary/token budgets do not. Physical disk
failure and cross-version/platform runtime compatibility are not demonstrated.
