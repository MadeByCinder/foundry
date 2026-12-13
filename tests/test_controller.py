from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest

from foundry.contracts import CheckOutcome, Evidence, SessionEvent, TaskSpec
from foundry.errors import ConcurrentWrite, EventConflict
from foundry.orchestration import TaskController, TaskStatus, TransitionRejected
from foundry.persistence import SQLiteSessionStore


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'events.db'
        self.store = SQLiteSessionStore(self.path)
        self.controller = TaskController(self.store)
        self.spec = TaskSpec('task-1', 'requirements-v1', 'Fix duplicate saves', ('unit', 'acceptance'))
        self.versions = {'unit': 'v1', 'acceptance': 'v2'}
        self.state = self.controller.create(self.spec, self.versions, command_id='create', max_attempts=2)
        self.counter = 0

    def command(self, action, **args):
        self.counter += 1
        self.state = self.controller.command('task-1', command_id=f'command-{self.counter}',
                                            expected_revision=self.state.revision, action=action, **args)
        return self.state

    def claim(self):
        return self.command('claim', worker_id='worker-1')

    def submit(self):
        return self.command('submit', owner_token=self.state.owner_token, source_snapshot='snapshot-1')

    def evidence(self):
        return [asdict(Evidence('task-1', self.spec.requirement_version, 'snapshot-1', check,
                               version, CheckOutcome.PASSED, f'artifact:{check}'))
                for check, version in self.versions.items()]

    def verify(self, evidence):
        return self.command('verify', owner_token=self.state.owner_token, evidence=evidence)

    def test_complete_only_after_all_required_checks_pass(self):
        self.assertEqual(self.state.status, TaskStatus.PENDING)
        self.claim()
        self.assertEqual(self.state.attempts, 1)
        self.submit()
        self.assertEqual(self.state.status, TaskStatus.VERIFICATION)
        self.verify(self.evidence())
        self.assertEqual(self.state.status, TaskStatus.COMPLETED)
        self.assertIsNone(self.state.owner_token)
        self.assertEqual(TaskController(SQLiteSessionStore(self.path)).get('task-1'), self.state)

    def test_cannot_skip_implementation_or_verification(self):
        for action, args in [('submit', {'owner_token': 'x', 'source_snapshot': 's'}),
                             ('verify', {'owner_token': 'x', 'evidence': self.evidence()})]:
            with self.assertRaises(TransitionRejected):
                self.command(action, **args)
        self.assertEqual(self.controller.get('task-1').revision, 1)

    def test_missing_check_blocks_completion(self):
        self.claim()
        self.submit()
        self.verify(self.evidence()[:1])
        self.assertEqual(self.state.status, TaskStatus.BLOCKED)
        self.assertIsNotNone(self.state.reason)

    def test_failed_error_and_skipped_checks_block_completion(self):
        self.claim()
        self.submit()
        base = self.state
        for outcome in (CheckOutcome.FAILED, CheckOutcome.ERROR, CheckOutcome.SKIPPED):
            with self.subTest(outcome=outcome):
                records = self.evidence()
                records[0]['outcome'] = outcome
                # Fresh database per outcome, preserving the same pre-verification history.
                path = Path(self.temp.name) / f'{outcome.value}.db'
                store = SQLiteSessionStore(path)
                for row in self.store.read('foundry.task/task-1'):
                    store.append(row.event)
                state = TaskController(store).command('task-1', command_id='verify',
                    expected_revision=base.revision, action='verify', owner_token=base.owner_token,
                    evidence=records)
                self.assertEqual(state.status, TaskStatus.BLOCKED)

    def test_evidence_must_match_task_requirements_snapshot_and_check_version(self):
        self.claim()
        self.submit()
        for field, value in [('task_id', 'other'), ('requirement_version', 'old'),
                             ('source_snapshot', 'old'), ('check_version', 'old'),
                             ('check_id', 'unknown')]:
            with self.subTest(field=field):
                records = self.evidence()
                records[0][field] = value
                with self.assertRaises(ValueError):
                    self.verify(records)
        self.assertEqual(self.controller.get('task-1').status, TaskStatus.VERIFICATION)

    def test_duplicate_check_results_are_rejected(self):
        self.claim()
        self.submit()
        with self.assertRaises(ValueError):
            self.verify(self.evidence() + self.evidence()[:1])

    def test_retry_budget_and_evidence_reset(self):
        self.claim()
        self.submit()
        self.verify([])
        self.command('resume', reconciliation_ref=None)
        self.assertEqual(self.state.evidence, ())
        self.assertIsNone(self.state.source_snapshot)
        self.claim()
        self.assertEqual(self.state.attempts, 2)
        self.submit()
        self.verify([])
        with self.assertRaises(TransitionRejected):
            self.command('resume', reconciliation_ref=None)
        self.assertEqual(self.controller.get('task-1').status, TaskStatus.BLOCKED)

    def test_interruption_requires_reconciliation_and_fences_old_worker(self):
        self.claim()
        old_token = self.state.owner_token
        self.command('interrupt', reason='Worker disconnected')
        self.assertTrue(self.state.needs_reconciliation)
        with self.assertRaises(ValueError):
            self.command('resume', reconciliation_ref=None)
        with self.assertRaises(TransitionRejected):
            self.command('revise', spec=asdict(replace(self.spec, requirement_version='v2')),
                         check_versions=self.versions, reason='New requirements')
        self.command('resume', reconciliation_ref='artifact:reconciliation-1')
        self.claim()
        self.assertNotEqual(self.state.owner_token, old_token)
        with self.assertRaises(TransitionRejected):
            self.command('submit', owner_token=old_token, source_snapshot='old-worker-snapshot')
        self.submit()

    def test_stale_revision_is_rejected(self):
        self.claim()
        with self.assertRaises(ConcurrentWrite):
            self.controller.command('task-1', command_id='stale', expected_revision=1,
                                    action='claim', worker_id='other')

    def test_command_retry_returns_original_receipt_without_reapplying(self):
        state = self.claim()
        command_id = state.owner_token
        self.submit()
        retry = self.controller.command('task-1', command_id=command_id, expected_revision=1,
                                        action='claim', worker_id='worker-1')
        self.assertEqual(retry, state)
        self.assertEqual(self.controller.get('task-1'), self.state)
        with self.assertRaises(EventConflict):
            self.controller.command('task-1', command_id=command_id, expected_revision=1,
                                    action='claim', worker_id='different-worker')

    def test_create_retry_and_duplicate_creation(self):
        self.assertEqual(self.controller.create(self.spec, self.versions, command_id='create',
                                               max_attempts=2), self.state)
        with self.assertRaises(ConcurrentWrite):
            self.controller.create(self.spec, self.versions, command_id='new-create')

    def test_requirement_revision_invalidates_completed_evidence(self):
        self.claim()
        self.submit()
        self.verify(self.evidence())
        revised = replace(self.spec, requirement_version='requirements-v2')
        self.command('revise', spec=asdict(revised), check_versions=self.versions,
                     reason='Approved new behavior')
        self.assertEqual(self.state.status, TaskStatus.PENDING)
        self.assertEqual(self.state.evidence, ())
        self.assertIsNone(self.state.source_snapshot)
        self.assertEqual(self.state.attempts, 1)
        self.claim()
        self.submit()
        with self.assertRaises(ValueError):
            self.verify(self.evidence())

    def test_active_requirements_cannot_change(self):
        self.claim()
        with self.assertRaises(TransitionRejected):
            self.command('revise', spec=asdict(replace(self.spec, requirement_version='v2')),
                         check_versions=self.versions, reason='Change')

    def test_requirement_version_cannot_be_reused(self):
        self.command('revise', spec=asdict(replace(self.spec, requirement_version='v2')),
                     check_versions=self.versions, reason='Change')
        with self.assertRaises(ValueError):
            self.command('revise', spec=asdict(self.spec), check_versions=self.versions,
                         reason='Reuse old version')

    def test_old_snapshot_evidence_is_rejected_after_retry(self):
        self.claim()
        self.submit()
        self.verify([])
        self.command('resume', reconciliation_ref=None)
        self.claim()
        self.command('submit', owner_token=self.state.owner_token, source_snapshot='snapshot-2')
        with self.assertRaises(ValueError):
            self.verify(self.evidence())

    def test_failed_event_commit_does_not_change_task_state(self):
        underlying = self.store
        class FailedCommit:
            def read(self, *args, **kwargs):
                return underlying.read(*args, **kwargs)
            def append(self, *args, **kwargs):
                raise OSError('Simulated storage failure before commit')
        with self.assertRaises(OSError):
            TaskController(FailedCommit()).command('task-1', command_id='failed-claim',
                expected_revision=1, action='claim', worker_id='worker')
        self.assertEqual(self.controller.get('task-1'), self.state)
        self.claim()
        self.assertEqual(self.state.attempts, 1)

    def test_revision_cannot_reset_attempt_budget(self):
        for _ in range(2):
            self.claim()
            self.submit()
            self.verify([])
            if self.state.attempts == 1:
                self.command('resume', reconciliation_ref=None)
        self.command('revise', spec=asdict(replace(self.spec, requirement_version='v2')),
                     check_versions=self.versions, reason='Change')
        self.claim()
        self.assertEqual(self.state.status, TaskStatus.BLOCKED)
        self.assertEqual(self.state.reason, 'Attempt budget exhausted')
        self.assertEqual(self.state.attempts, 2)

    def test_pin_checks_and_reject_unknown_commands(self):
        with self.assertRaises(ValueError):
            self.controller.create(replace(self.spec, task_id='task-2'), {'unit': 'v1'}, command_id='x')
        with self.assertRaises(ValueError):
            self.command('complete')
        with self.assertRaises(ValueError):
            self.command('claim', worker_id='worker', bypass_checks=True)

    def race(self, same_command=False):
        barrier = Barrier(2)
        underlying = self.store
        class SynchronizedReads:
            def read(self, *args, **kwargs):
                rows = underlying.read(*args, **kwargs)
                barrier.wait(timeout=5)
                return rows
            def append(self, *args, **kwargs):
                return underlying.append(*args, **kwargs)
        controller = TaskController(SynchronizedReads())
        def claim(number):
            try:
                return controller.command('task-1', command_id='same' if same_command else f'claim-{number}',
                    expected_revision=1, action='claim', worker_id='same' if same_command else f'worker-{number}')
            except ConcurrentWrite as error:
                return error
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(claim, range(2)))

    def test_competing_workers_cannot_both_claim(self):
        results = self.race()
        self.assertEqual(sum(isinstance(x, ConcurrentWrite) for x in results), 1)
        self.assertEqual(self.controller.get('task-1').attempts, 1)
        self.assertEqual(len(self.store.read('foundry.task/task-1')), 2)

    def test_simultaneous_identical_commands_are_idempotent(self):
        first, second = self.race(same_command=True)
        self.assertEqual(first, second)
        self.assertEqual(self.controller.get('task-1').attempts, 1)

    def test_crash_after_transition_recovers_without_duplicate_attempt(self):
        env = os.environ.copy()
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
        code = '''
import os, sys
from foundry.orchestration import TaskController
from foundry.persistence import SQLiteSessionStore
c = TaskController(SQLiteSessionStore(sys.argv[1]))
c.command('task-1', command_id='child-claim', expected_revision=1, action='claim', worker_id='child')
os._exit(23)
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 23, result.stderr)
        controller = TaskController(SQLiteSessionStore(self.path))
        receipt = controller.command('task-1', command_id='child-claim', expected_revision=1,
                                     action='claim', worker_id='child')
        self.assertEqual(receipt.status, TaskStatus.RUNNING)
        self.assertEqual(receipt.attempts, 1)
        self.assertEqual(len(self.store.read('foundry.task/task-1')), 2)

    def test_future_history_fails_closed(self):
        self.store.append(SessionEvent('future', 'foundry.task/task-1', 'future',
                                       'task.transition', '{"schema_version":99}'))
        with self.assertRaises(ValueError):
            self.controller.get('task-1')
