# 0002: SQLite session log and explicit retry keys

Status: implemented for the local first milestone.

Choose SQLite with WAL and synchronous=FULL to avoid a service dependency while
providing transactional ordering. Use separate connections and BEGIN IMMEDIATE
for safe concurrent writers. Store session-local sequence cursors in read results.

Deduplicate logical event writes by (session, operation, kind); event IDs are also
unique. One operation can report multiple distinct phases. A repeated phase with
changed content is a conflict, never an overwrite. Callers allocate new operation
IDs for new attempts. Canonical JSON prevents whitespace-only retry conflicts.

Keep external-action reconciliation in the controller. An event log cannot make a
remote side effect and a local commit atomic. Local SQLite is not a distributed
storage design; revisit storage only when deployment requirements demand it.
