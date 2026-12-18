# Project status

Updated: 2026-12-12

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

## Verified

113 tests pass on Python 3.13: 62 prior tests, 27 runtime/runner tests, and
24 verification tests. Verification tests execute real local commands and cover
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

## Important recovery finding

Forced app-server disconnection allowed an already-started tool to complete a
delayed write. The adapter recorded uncertain, produced no snapshot, and refused
replay. Saved interrupted status does not prove process quiescence. Stronger
descendant supervision and external-effect reconciliation remain prerequisites
for unattended recovery. See [runtime contract](runtime.md).

## Next

Build the CLI for submit, status, interrupt, resume, and evidence inspection.
Then complete end-to-end milestone evaluations and comparison against the runtime
alone. Strengthen process isolation before unattended execution/recovery.

No general security sandbox, automated external reconciliation, approval-granting
UI, CLI, deployment, or end-to-end comparative evaluation
exists yet. Attempt limits exist; monetary/token budgets do not. Physical disk
failure and cross-version/platform runtime compatibility are not demonstrated.
