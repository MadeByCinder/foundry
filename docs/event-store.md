# Durable session event store

Implementation: src/foundry/persistence/sqlite.py. SQLite is a standard-library
choice for a single-machine first milestone, not a distributed storage guarantee.

## Usage

Create an existing directory outside the source tree and disposable workspace.

```python
from foundry.contracts import SessionEvent
from foundry.persistence import SQLiteSessionStore

store = SQLiteSessionStore("/absolute/runtime-directory/events.sqlite3")
sequence = store.append(SessionEvent(
    event_id="event-1", session_id="session-1", operation_id="attempt-1",
    kind="started", payload_json='{"task_id":"task-1"}',
))
for stored in store.read("session-1", after_sequence=0):
    print(stored.sequence, stored.event.kind)
```

Reads return StoredEvent records with a sequence cursor and UTC receipt time.
Sequences start at 1 independently in each session. Order is committed write order,
not a claim about causal order among concurrently submitted actions. The future
controller must enforce valid task transitions and concurrency ownership.

## Identity and retries

Event IDs are globally unique. The additional logical deduplication key is
(session_id, operation_id, kind). Retrying that key with identical content returns
its existing sequence even if a transport retry generates a new event ID. The
original event ID remains canonical; alternate retry IDs are not saved as aliases.
Reuse of an existing identity with different content raises EventConflict.

An operation may emit started and completed events. Repeated occurrences of the
same kind require distinct operation IDs (for example, a new attempt or tool call).
JSON objects are canonicalized for key order and whitespace. Malformed objects,
duplicate keys, and non-finite values are rejected. Payloads must be redacted by
callers; this store is not a secret scanner.

## Durability and recovery

BEGIN IMMEDIATE serializes writers before sequence assignment and conflict checks.
WAL plus synchronous=FULL commits before acknowledgment. Each call owns and closes
its connection. A busy writer raises sqlite3.OperationalError after the configured
wait; retry with the same identities. Database triggers reject update/delete,
but database owners can remove these triggers: this is not a tamper-proof audit log.
Schema version 1 is supported; unknown versions and foreign databases are rejected.

Recovery tests exit child processes without cleanup after a commit and during an
uncommitted transaction. Committed history survives; partial history is discarded.
Tests do not simulate disk loss, filesystem corruption, or physical power failure.
Use local storage whose sync semantics are trustworthy. Backups, retention, schema
migrations, and distributed deployments remain future work. Do not copy only the
main SQLite file while it is live; use SQLite's backup mechanism for operational backups.

An event commit is not atomic with an external action. This store cannot alone
provide exactly-once deployment, PR creation, or payment execution. The controller
must reconcile uncertain external outcomes. It also must persist processing cursors
with its state transitions to avoid losing or double-applying derived state.

## Optimistic concurrency

`append(event, expected_sequence=N)` commits a new event only if the session still
has N events. A mismatch raises the provider-independent ConcurrentWrite error.
The check and insertion share a transaction. Identical committed retries still
return the original sequence even if the session has since advanced. This enables
controllers to prevent concurrent decisions from silently overwriting each other.
