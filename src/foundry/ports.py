"""Internal extension points. Concrete implementations will enforce their contracts."""

from collections.abc import Sequence
from threading import Event
from typing import Protocol

from .contracts import CheckSpec, Evidence, RunProposal, SessionEvent, StoredEvent, TaskSpec, VerificationReport


class SessionStore(Protocol):
    def append(self, event: SessionEvent, expected_sequence: int | None = None) -> int:
        """Commit before returning a session-local sequence; reject conflicting retries.

        Deduplicate by event_id or (session_id, operation_id, kind). A logical
        operation can emit different kinds, but only one event of each kind.
        If expected_sequence is set, reject new writes when the session head differs.
        An identical already-committed retry still returns its original sequence.
        """
        ...

    def read(self, session_id: str, after_sequence: int = 0) -> Sequence[StoredEvent]:
        """Read committed events with cursors, exclusively after after_sequence."""
        ...


class WorkspaceProvider(Protocol):
    def prepare(self, repository: str, base_revision: str, operation_id: str) -> str:
        """Return a workspace handle; reconcile repeated operation IDs."""
        ...

    def reopen(self, workspace_id: str) -> str:
        """Return the path of a ready workspace after restart."""
        ...

    def restore(self, snapshot_id: str, operation_id: str) -> str:
        """Restore captured source into a new workspace, with retry identity."""
        ...

    def cleanup(self, workspace_id: str) -> None:
        """Retire only an owned workspace; retain durable snapshots."""
        ...

    def snapshot(self, workspace_id: str) -> str:
        """Persist exact source state and return its immutable identity."""
        ...


class AgentRuntime(Protocol):
    def execute(self, task: TaskSpec, workspace_id: str, session_id: str, *,
                cancellation: Event | None = None) -> RunProposal:
        """Execute one durable attempt; retries must not duplicate uncertain work.

        Cancellation requests interruption, not verified process quiescence.
        A returned proposal identifies captured source, never verified completion.
        """
        ...

    def resume(self, task: TaskSpec, workspace_id: str, session_id: str, *,
               previous_session_id: str, reconciliation_ref: str,
               cancellation: Event | None = None) -> RunProposal:
        """Continue a saved session only after host reconciliation, using a new attempt ID."""
        ...


class Verifier(Protocol):
    def verify(self, task: TaskSpec, source_snapshot: str, *, check_versions: dict[str, str],
               checks: tuple[CheckSpec, ...], run_id: str, runtime_session_id: str | None = None,
               cancellation: Event | None = None) -> VerificationReport:
        """Execute pinned checks on restored source, recording a durable manifest.

        Unfinished attempts must not be automatically replayed. Failed, skipped,
        errored, or uncertain execution must never be upgraded to passing evidence.
        """
        ...
