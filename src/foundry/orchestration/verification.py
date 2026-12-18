"""Submit independently executed check evidence through existing controller gates."""

from dataclasses import asdict

from ..ports import Verifier
from .controller import TaskController, TaskStatus, TransitionRejected


class VerificationRunner:
    def __init__(self, controller: TaskController, verifier: Verifier):
        self.controller = controller
        self.verifier = verifier

    def run(self, task_id: str, *, checks, run_id: str, runtime_session_id=None, cancellation=None):
        state = self.controller.get(task_id)
        if state.status != TaskStatus.VERIFICATION or not state.owner_token or not state.source_snapshot:
            raise TransitionRejected('Only an owned verification attempt can run checks')
        try:
            report = self.verifier.verify(state.spec, state.source_snapshot, check_versions=dict(state.check_versions),
                checks=checks, run_id=run_id, runtime_session_id=runtime_session_id, cancellation=cancellation)
        except BaseException:
            current = self.controller.get(task_id)
            if current.status == TaskStatus.VERIFICATION and current.owner_token == state.owner_token:
                self.controller.command(task_id, command_id=run_id + '/verification-incomplete',
                    expected_revision=current.revision, action='interrupt',
                    reason='Verification incomplete; reconcile commands and effects before retry')
            raise
        if report.needs_reconciliation:
            return self.controller.command(task_id, command_id=run_id + '/verification-uncertain',
                expected_revision=state.revision, action='interrupt',
                reason='Verification requires reconciliation: ' + report.manifest_uri)
        return self.controller.command(task_id, command_id=run_id + '/verification-result',
            expected_revision=state.revision, action='verify', owner_token=state.owner_token,
            evidence=[asdict(item) for item in report.evidence])
