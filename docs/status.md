# Project status

Updated: 2026-12-12

## Implemented

- SQLite event log: ordered session cursors, retry deduplication, conflict rejection,
  append-only guards, and atomic expected-sequence checks.
- Task controller: pending/running/verification/blocked/completed states,
  persistent command receipts, worker ownership tokens, attempt limits, and recovery.
- Completion gates require all pinned checks to pass on matching source and requirements.
- Requirement revisions invalidate evidence and cannot reset the attempt budget.
- Interruptions invalidate worker ownership and require reconciliation attestation.

- Local workspace provider: independent clones, pinned revisions, operation retry
  records, restart recovery, source-content snapshots, restoration, and guarded cleanup.
- Snapshots and retired-operation tombstones survive checkout cleanup.
  See [workspace guarantees and limits](workspaces.md).

## Verified

62 tests pass on Python 3.13 (43 existing tests and 19 workspace tests). Coverage includes storage crash recovery, concurrent
writes, competing claims, identical command retries, process exit after a claim,
failed commits, stale worker rejection, missing/failing evidence, mismatched snapshots
and versions, requirement revisions, and attempt exhaustion. Workspace tests use
real Git repositories and abrupt subprocess exits during clone, restore, snapshot
publication, and cleanup. They also cover source/index preservation, concurrent
retries, exact source-content round trips, and cleanup ownership/symlink guards.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
```

## Runtime discovery

Read-only inspection found local codex-cli 0.163.0-alpha.10.2. Its app-server help
advertises stdio transport and protocol-schema generation. No server was launched,
no model was called, and resume/interrupt/approval behavior has not been exercised.
This is discovery, not a successful runtime integration experiment.

## Next

Workspace provider work is complete within its documented local, trusted-host scope.
Next: run the planned adapter experiment for supported
session resume, interruption, permissions, and event behavior.

No coding runtime adapter, process cancellation, sandbox, verification runner,
CLI, deployment, or end-to-end coding evaluation exists yet. The controller trusts
its caller's evidence and reconciliation references. It enforces attempt limits,
not monetary/time budgets. Physical disk-failure resilience is not demonstrated.
