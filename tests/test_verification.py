from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from foundry.contracts import CheckOutcome, SessionEvent, TaskSpec
from foundry.errors import ConcurrentWrite, EventConflict, VerificationIncomplete
from foundry.orchestration import TaskController, TaskStatus, VerificationRunner
from foundry.persistence import SQLiteSessionStore
from foundry.verification import ArtifactStore, LocalVerifier, pin_check
from foundry.workspaces import LocalWorkspaceProvider
from foundry.workspaces.local import _git


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        source=self.root/'source';source.mkdir()
        (source/'calc.py').write_text('def add(a, b):\n    return a + b\n')
        _git('init',str(source));_git('-C',str(source),'add','.')
        _git('-C',str(source),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','fixture')
        self.workspaces=LocalWorkspaceProvider(self.root/'workspaces')
        self.workspace=self.workspaces.prepare(str(source),'HEAD','source')
        self.snapshot=self.workspaces.snapshot(self.workspace)
        self.store=SQLiteSessionStore(self.root/'events.db')
        self.artifacts=ArtifactStore(self.root/'artifacts')
        self.verifier=LocalVerifier(self.store,self.workspaces,self.artifacts)
        self.check=self.check_for('from calc import add; assert add(2, 3) == 5')
        self.task=TaskSpec('task','requirements-v1','Fix addition',('acceptance',))

    def check_for(self, code, check_id='acceptance', **kwargs):
        return pin_check(check_id,(sys.executable,'-B','-c',code),tool_version=sys.version,**kwargs)

    def verify(self, check=None, *, checks=None, run_id='run', **kwargs):
        check=check or self.check
        return self.verifier.verify(self.task,self.snapshot,check_versions={'acceptance':check.version},
                                   checks=(check,) if checks is None else checks,run_id=run_id,**kwargs)

    def manifest(self,report):
        return json.loads(self.artifacts.read(report.manifest_uri))

    def result(self,report,index=0):
        return json.loads(self.artifacts.read(report.evidence[index].artifact_uri))

    def controller(self,check=None):
        controller=TaskController(self.store)
        controller.create(self.task,{'acceptance':(check or self.check).version},command_id='create')
        state=controller.get('task')
        state=controller.command('task',command_id='claim',expected_revision=state.revision,
                                 action='claim',worker_id='worker')
        controller.command('task',command_id='submit',expected_revision=state.revision,action='submit',
                           owner_token='claim',source_snapshot=self.snapshot)
        return controller

    def test_passing_command_has_durable_manifest_and_cleaned_restore(self):
        report=self.verify()
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.PASSED)
        result=self.result(report)
        self.assertEqual(result['exit_code'],0)
        self.assertEqual(result['post_snapshot'],self.snapshot)
        self.assertTrue(result['workspace_cleaned'])
        self.assertEqual(self.manifest(report)['checks']['acceptance']['executable_sha256'],self.check.executable_sha256)
        self.workspaces.cleanup(self.workspace)
        self.assertEqual(report,self.verify())

    def test_manifest_cannot_rebind_durable_request(self):
        report = self.verify()
        manifest = self.manifest(report)
        manifest['source_snapshot'] = 'different'
        uri = self.artifacts.put(json.dumps(manifest).encode())
        with self.assertRaisesRegex(ValueError, 'durable request'):
            self.verifier.load_report('run', uri)

    def test_uncertain_command_does_not_capture_another_snapshot(self):
        check = self.check_for('import time; time.sleep(10)', timeout_seconds=0.1)
        with patch.object(self.workspaces, 'snapshot', wraps=self.workspaces.snapshot) as capture:
            report = self.verify(check)
        self.assertTrue(report.needs_reconciliation)
        self.assertEqual(capture.call_count, 1)
        self.assertNotIn('post_snapshot', self.result(report))

    def test_real_failure_blocks_controller_completion(self):
        check=self.check_for('raise SystemExit(3)')
        controller=self.controller(check)
        state=VerificationRunner(controller,self.verifier).run('task',checks=(check,),run_id='run')
        self.assertEqual(state.status,TaskStatus.BLOCKED)
        self.assertEqual(state.evidence[0].outcome,CheckOutcome.FAILED)
        self.assertFalse(state.needs_reconciliation)

    def test_real_pass_completes_only_matching_controller_attempt(self):
        controller=self.controller()
        state=VerificationRunner(controller,self.verifier).run('task',checks=(self.check,),run_id='run')
        self.assertEqual(state.status,TaskStatus.COMPLETED)
        self.assertEqual(state.evidence[0].source_snapshot,self.snapshot)

    def test_missing_or_explicitly_skipped_checks_do_not_pass(self):
        missing=self.verify(checks=())
        self.assertEqual(missing.evidence[0].outcome,CheckOutcome.SKIPPED)
        self.assertEqual(self.result(missing)['reason'],'missing_check_definition')
        skipped=replace(self.check,skip_reason='Dependency unavailable')
        report=self.verify(skipped,run_id='skipped')
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.SKIPPED)

    def test_command_config_is_pinned_before_execution(self):
        for changed in (replace(self.check,argv=(self.check.argv[0],'-c','pass')),
                        replace(self.check,timeout_seconds=1),
                        replace(self.check,environment=(('EXAMPLE','changed'),))):
            with self.assertRaises(ValueError):self.verify(checks=(changed,))
        self.assertEqual(self.store.read('foundry.verification/run'),[])

    def test_changed_host_acceptance_file_errors_before_launch(self):
        path=self.root/'acceptance.py';path.write_text('pass')
        check=pin_check('acceptance',(sys.executable,str(path)),tool_version=sys.version,trusted_files=(path,))
        path.write_text('raise SystemExit(0)')
        report=self.verify(check)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)
        self.assertIsNone(self.result(report)['workspace_id'])

    def test_source_mutation_cannot_pass_and_does_not_change_original(self):
        check=self.check_for("from pathlib import Path; Path('calc.py').write_text('changed')")
        report=self.verify(check)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)
        self.assertEqual(self.result(report)['reason'],'source_changed_during_check')
        self.assertEqual(self.workspaces.snapshot(self.workspace),self.snapshot)

    def test_each_check_gets_a_fresh_restore(self):
        first=self.check_for("from pathlib import Path; Path('calc.py').write_text('broken')",'first')
        second=self.check_for('from calc import add; assert add(2,3)==5','second')
        task=TaskSpec('task','v1','Check isolated source',('first','second'))
        report=self.verifier.verify(task,self.snapshot,check_versions={c.check_id:c.version for c in (first,second)},
            checks=(first,second),run_id='run')
        self.assertEqual([e.outcome for e in report.evidence],[CheckOutcome.ERROR,CheckOutcome.PASSED])
        self.assertNotEqual(self.result(report,0)['workspace_id'],self.result(report,1)['workspace_id'])

    def test_external_snapshot_links_are_rejected(self):
        cwd=Path(self.workspaces.reopen(self.workspace))
        (cwd/'outside').symlink_to('/etc/hosts')
        self.snapshot=self.workspaces.snapshot(self.workspace)
        report=self.verify()
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)

    def test_timeout_requires_reconciliation_and_preserves_workspace(self):
        check=self.check_for('import time; time.sleep(5)',timeout_seconds=.1)
        controller=self.controller(check)
        state=VerificationRunner(controller,self.verifier).run('task',checks=(check,),run_id='run')
        self.assertEqual(state.status,TaskStatus.BLOCKED)
        self.assertTrue(state.needs_reconciliation)
        report=self.verify(check)
        self.assertTrue(report.needs_reconciliation)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)
        self.assertTrue(Path(self.workspaces.reopen(self.result(report)['workspace_id'])).exists())

    def test_output_limit_is_bounded_and_nonpassing(self):
        report=self.verify(self.check_for("print('x'*1000000)"))
        result=self.result(report)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)
        self.assertTrue(result['output_truncated'])
        self.assertLessEqual(len(self.artifacts.read(result['stdout_uri'])),65536)

    def test_output_artifacts_preserve_bytes_and_hash_integrity(self):
        report=self.verify(self.check_for("import os; os.write(1,b'\\x00\\xff'); os.write(2,b'error')"))
        result=self.result(report)
        self.assertEqual(self.artifacts.read(result['stdout_uri']),b'\x00\xff')
        self.assertEqual(self.artifacts.read(result['stderr_uri']),b'error')
        (self.artifacts.root/result['stdout_uri'][7:]).write_bytes(b'tampered')
        with self.assertRaises(ValueError):self.verifier.load_report('run',report.manifest_uri)

    def test_completed_receipt_does_not_repeat_external_effect(self):
        counter=self.root/'counter'
        check=self.check_for(f"from pathlib import Path; p=Path({str(counter)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x')")
        report=self.verify(check)
        self.assertEqual(report,self.verify(check))
        self.assertEqual(counter.read_text(),'x')
        with self.assertRaises(EventConflict):self.verify(replace(check,timeout_seconds=31))

    def test_no_host_credentials_are_inherited(self):
        check=self.check_for("import os; assert 'FOUNDRY_TEST_SECRET' not in os.environ; assert os.environ['EXPLICIT']=='yes'",
                             environment={'EXPLICIT':'yes'})
        with patch.dict(os.environ,{'FOUNDRY_TEST_SECRET':'not-for-checks'}):report=self.verify(check)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.PASSED)
        self.assertNotIn('FOUNDRY_TEST_SECRET',self.result(report)['environment'])

    def test_cancellation_before_execution_skips_and_requires_reconciliation(self):
        cancellation=threading.Event();cancellation.set()
        report=self.verify(cancellation=cancellation)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.SKIPPED)
        self.assertTrue(report.needs_reconciliation)

    def test_missing_executable_is_error_not_pass(self):
        check=replace(self.check,argv=('/does/not/exist','-c','pass'))
        report=self.verify(check)
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)

    def test_cleanup_failure_prevents_success(self):
        with patch.object(self.workspaces,'cleanup',side_effect=OSError('cannot remove')):
            report=self.verify()
        self.assertEqual(report.evidence[0].outcome,CheckOutcome.ERROR)
        self.assertTrue(report.needs_reconciliation)

    def test_stale_verification_cannot_complete_task(self):
        controller=self.controller();original=self.verifier._run_check
        def run(*args):
            result=original(*args)
            current=controller.get('task')
            controller.command('task',command_id='stop',expected_revision=current.revision,
                               action='interrupt',reason='Requirements must be reconciled')
            return result
        with patch.object(self.verifier,'_run_check',side_effect=run):
            with self.assertRaises(ConcurrentWrite):
                VerificationRunner(controller,self.verifier).run('task',checks=(self.check,),run_id='run')
        self.assertEqual(controller.get('task').status,TaskStatus.BLOCKED)

    def test_runtime_provenance_must_match_snapshot(self):
        state={'status':'completed','snapshot':'wrong','request':{'task':asdict(self.task)}}
        self.store.append(SessionEvent('runtime','foundry.runtime/runtime','op','runtime.state',
                                       json.dumps({'version':1,'state':state})))
        with self.assertRaises(ValueError):self.verify(runtime_session_id='runtime')

    def test_concurrent_calls_execute_once(self):
        counter=self.root/'counter'
        check=self.check_for(f"from pathlib import Path; p=Path({str(counter)!r}); p.write_text('once')")
        def attempt(_):
            try:return self.verify(check)
            except (ConcurrentWrite,VerificationIncomplete):return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,range(2)))
        self.assertTrue(any(r is not None for r in results))
        starts=[r for r in self.store.read('foundry.verification/run') if r.event.kind=='verification.check_started']
        self.assertEqual(len(starts),1)

    def test_host_exit_after_check_is_not_replayed(self):
        marker=self.root/'effect'
        check=self.check_for(f"from pathlib import Path; p=Path({str(marker)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x')")
        script=f"""
import sys,os
sys.path.insert(0,{str(Path(__file__).resolve().parents[1]/'src')!r})
from foundry.contracts import TaskSpec
from foundry.verification import ArtifactStore,LocalVerifier,pin_check
from foundry.workspaces import LocalWorkspaceProvider
from foundry.persistence import SQLiteSessionStore
artifacts=ArtifactStore({str(self.artifacts.root)!r})
artifacts.put=lambda data:os._exit(79)
verifier=LocalVerifier(SQLiteSessionStore({str(self.root/'events.db')!r}),LocalWorkspaceProvider({str(self.root/'workspaces')!r}),artifacts)
check=pin_check('acceptance',{check.argv!r},tool_version={sys.version!r})
verifier.verify(TaskSpec('task','requirements-v1','Fix addition',('acceptance',)),{self.snapshot!r},check_versions={{'acceptance':check.version}},checks=(check,),run_id='run')
"""
        result=subprocess.run([sys.executable,'-c',script],capture_output=True)
        self.assertEqual(result.returncode,79,result.stderr.decode())
        with self.assertRaises(VerificationIncomplete):self.verify(check)
        self.assertEqual(marker.read_text(),'x')

    def test_artifact_paths_cannot_escape_store(self):
        with self.assertRaises(ValueError):self.artifacts.read('../outside')
        alias=self.root/'alias';alias.symlink_to(self.artifacts.root)
        with self.assertRaises(ValueError):ArtifactStore(alias)
