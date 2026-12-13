# Project status

Updated: 2026-12-12

## Implemented

- Provider-independent contracts and integration protocols.
- SQLite durable event store with session-local ordered cursors.
- Deduplication by event ID and session/operation/kind, with conflict rejection.
- JSON-object validation and append-only database guards.
- Fail-closed handling of unsupported schema versions and foreign databases.

## Verified

20 tests passed on Python 3.13, including concurrent writes/retries, busy-writer
recovery, reopen, committed-write survival after abrupt process exit, and rollback
of an interrupted uncommitted transaction. Existing contract tests also pass.

Command (from the repository root):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
```

## Next

Implement the task-state controller: explicit transitions, event/state consistency,
concurrent-worker ownership, bounded retries, and evidence-based completion gates.
Before finalizing runtime-dependent controller behavior, perform a small experiment
with one supported runtime's resume, interrupt, event, and permission interfaces.

No coding runtime, task controller, sandbox, CLI, or end-to-end coding evaluation
is implemented yet. External-action reconciliation and physical disk-failure
resilience have not been demonstrated.
