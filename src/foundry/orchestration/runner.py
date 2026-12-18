"""Connect task ownership to a runtime proposal, without granting completion."""

from threading import Event

from ..ports import AgentRuntime
from .controller import TaskController, TaskState, TaskStatus, TransitionRejected


class TaskRunner:
    def __init__(self, controller: TaskController, runtime: AgentRuntime):
        self.controller = controller
        self.runtime = runtime

    def run(self, task_id: str, workspace_id: str, *, command_id: str,
            worker_id: str, cancellation: Event | None = None,
            previous_session_id: str | None = None) -> TaskState:
        # Claim commands use the initial pending revision. A retried claim is
        # recovered from its receipt by the caller using run_claimed instead.
        current = self.controller.get(task_id)
        claimed = self.controller.command(task_id, command_id=command_id,
            expected_revision=current.revision, action='claim', worker_id=worker_id)
        return self.run_claimed(claimed, workspace_id, cancellation=cancellation,
                                previous_session_id=previous_session_id)

    def run_claimed(self, claimed: TaskState, workspace_id: str, *,
                    cancellation: Event | None = None,
                    previous_session_id: str | None = None) -> TaskState:
        if claimed.status != TaskStatus.RUNNING or not claimed.owner_token:
            raise TransitionRejected('Execution requires a running owned attempt')
        current = self.controller.get(claimed.spec.task_id)
        if current.revision != claimed.revision or current.owner_token != claimed.owner_token:
            raise TransitionRejected('Attempt changed before runtime execution')
        session_id = f'{claimed.spec.task_id}/{claimed.owner_token}'
        try:
            if previous_session_id is not None:
                if not claimed.reconciliation_ref:
                    raise ValueError('Controller must record reconciliation before runtime resume')
                proposal = self.runtime.resume(claimed.spec, workspace_id, session_id,
                    previous_session_id=previous_session_id,
                    reconciliation_ref=claimed.reconciliation_ref, cancellation=cancellation)
            else:
                proposal = self.runtime.execute(claimed.spec, workspace_id, session_id,
                                                cancellation=cancellation)
            if proposal.task_id != claimed.spec.task_id or not proposal.source_snapshot:
                raise ValueError('Runtime proposal does not match the claimed task')
        except BaseException:
            current = self.controller.get(claimed.spec.task_id)
            if current.status == TaskStatus.RUNNING and current.owner_token == claimed.owner_token:
                self.controller.command(claimed.spec.task_id,
                    command_id=claimed.owner_token + '/runtime-incomplete',
                    expected_revision=current.revision, action='interrupt',
                    reason='Runtime incomplete; reconcile processes and effects before retry')
            raise
        # Controller revision and ownership checks reject stale runtime workers.
        return self.controller.command(claimed.spec.task_id,
            command_id=claimed.owner_token + '/runtime-submit', expected_revision=claimed.revision,
            action='submit', owner_token=claimed.owner_token,
            source_snapshot=proposal.source_snapshot)
