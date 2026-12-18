from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from foundry.contracts import TaskSpec
from foundry.errors import ConcurrentWrite, EventConflict, RuntimeIncomplete
from foundry.orchestration import TaskController, TaskStatus, TransitionRejected
from foundry.orchestration.runner import TaskRunner
from foundry.persistence import SQLiteSessionStore
from foundry.runtimes import CodexRuntime, codex_command
from foundry.runtimes.stdio import StdioClient, RpcError, TransportError

FIXTURE = Path(__file__).parent / 'fixtures/fake_app_server.py'

class Workspaces:
    def __init__(self, root):
        self.root = root
        self.snapshots = 0
    def reopen(self, identity):
        if identity != 'workspace': raise ValueError('unknown workspace')
        return str(self.root)
    def snapshot(self, identity):
        self.snapshots += 1
        return 'source-snapshot'


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.cwd = self.root/'checkout';self.cwd.mkdir()
        self.store = SQLiteSessionStore(self.root/'events.db')
        self.workspaces = Workspaces(self.cwd)
        self.task = TaskSpec('task','requirements-1','Change the fixture',('acceptance',))

    def runtime(self, mode='normal', **kwargs):
        return CodexRuntime(self.store, self.workspaces,
            command=(sys.executable,str(FIXTURE),mode), request_timeout=1,
            turn_timeout=kwargs.pop('turn_timeout',2), **kwargs)

    def execute(self, runtime, session='run', **kwargs):
        return runtime.execute(self.task,'workspace',session,**kwargs)

    def calls(self):
        return [json.loads(line)['method'] for line in (self.cwd/'calls.jsonl').read_text().splitlines()]

    def test_completed_receipt_deduplicates_even_after_workspace_cleanup(self):
        runtime=self.runtime();proposal=self.execute(runtime)
        before=self.calls()
        with patch.object(self.workspaces,'reopen',side_effect=AssertionError('reopened')):
            self.assertEqual(proposal,self.execute(runtime))
        self.assertEqual(before,self.calls())
        self.assertEqual(self.workspaces.snapshots,1)
        self.assertTrue(runtime.get('run')['shutdown_confirmed'])

    def test_conflicting_session_input_is_rejected(self):
        runtime=self.runtime();self.execute(runtime)
        with self.assertRaises(EventConflict):
            runtime.execute(TaskSpec('task','requirements-2','Different',('acceptance',)),'workspace','run')
        self.assertEqual(self.calls().count('turn/start'),1)

    def test_terminal_before_start_response_is_not_lost(self):
        proposal=self.execute(self.runtime('early-terminal'))
        self.assertEqual(proposal.summary,'Public proposal')

    def test_event_log_and_callback_exclude_private_and_tool_payloads(self):
        events=[];self.execute(self.runtime(on_event=events.append))
        raw=''.join(row.event.payload_json for row in self.store.read('foundry.runtime/run'))
        for marker in ('PRIVATE_SENTINEL','SECRET_COMMAND','SECRET_REASON'):
            self.assertNotIn(marker,raw);self.assertNotIn(marker,json.dumps(events))
        self.assertIn('Public proposal',raw)
        self.assertTrue(any(e.get('item_type')=='commandExecution' for e in events))

    def test_server_requests_are_denied_or_rejected(self):
        for mode in ('approval','permission','unknown-request'):
            with self.subTest(mode=mode):
                self.execute(self.runtime(mode),session=mode)
        responses=[json.loads(line) for line in (self.cwd/'responses.jsonl').read_text().splitlines()]
        self.assertEqual(responses[0]['result'],{'decision':'decline'})
        self.assertEqual(responses[1]['result'],{'permissions':{},'scope':'turn'})
        self.assertEqual(responses[2]['error']['code'],-32601)

    def test_failed_unknown_and_mismatched_turns_cannot_propose(self):
        for mode in ('failed','unknown-status','wrong-turn'):
            with self.subTest(mode=mode),self.assertRaises(RuntimeIncomplete):
                self.execute(self.runtime(mode),session=mode)
        self.assertEqual(self.workspaces.snapshots,0)

    def test_lost_ack_is_not_retried(self):
        runtime=self.runtime('lost-ack')
        for _ in range(2):
            with self.assertRaises(RuntimeIncomplete): self.execute(runtime)
        self.assertEqual(self.calls().count('turn/start'),1)
        self.assertEqual((self.cwd/'side-effect').read_text(),'executed once')
        self.assertIsNone(runtime.get('run')['turn_id'])
        self.assertEqual(runtime.inspect('run')['turn_status'],'unknown')

    def test_timeout_and_protocol_faults_close_without_snapshot(self):
        for mode in ('timeout','malformed','wrong-response','unsafe-policy'):
            with self.subTest(mode=mode),self.assertRaises(RuntimeIncomplete):
                self.execute(self.runtime(mode,turn_timeout=.2),session=mode)
        self.assertEqual(self.workspaces.snapshots,0)

    def test_cancellation_waits_for_terminal_then_shutdown(self):
        cancellation=threading.Event()
        def event(value):
            if value.get('item_type')=='commandExecution': cancellation.set()
        runtime=self.runtime('wait-cancel',on_event=event)
        with self.assertRaises(RuntimeIncomplete) as caught:
            self.execute(runtime,cancellation=cancellation)
        self.assertEqual(caught.exception.status,'interrupted')
        self.assertIn('turn/interrupt',self.calls())
        self.assertTrue(runtime.get('run')['shutdown_confirmed'])
        self.assertEqual(self.workspaces.snapshots,0)

    def test_preexisting_cancellation_does_not_launch(self):
        cancellation=threading.Event();cancellation.set()
        with self.assertRaises(RuntimeIncomplete):
            self.execute(self.runtime(),cancellation=cancellation)
        self.assertFalse((self.cwd/'calls.jsonl').exists())

    def test_resume_requires_reconciliation_and_preserves_thread(self):
        runtime=self.runtime();self.execute(runtime)
        with self.assertRaises(ValueError):
            runtime.resume(self.task,'workspace','resume',previous_session_id='run',reconciliation_ref='')
        result=runtime.resume(self.task,'workspace','resume',previous_session_id='run',reconciliation_ref='host-checked-1')
        self.assertEqual(result.source_snapshot,'source-snapshot')
        self.assertEqual(runtime.get('run')['thread_id'],runtime.get('resume')['thread_id'])
        self.assertEqual(self.calls().count('thread/start'),1)
        self.assertEqual(self.calls().count('thread/resume'),1)
        before=self.calls()
        runtime.resume(self.task,'workspace','resume',previous_session_id='run',reconciliation_ref='host-checked-1')
        self.assertEqual(before,self.calls())

    def test_inspection_does_not_start_inference(self):
        runtime=self.runtime();self.execute(runtime)
        before=self.calls().count('turn/start')
        self.assertEqual(runtime.inspect('run')['turn_status'],'completed')
        self.assertEqual(self.calls().count('turn/start'),before)

    def test_resume_refuses_saved_inprogress_turn(self):
        runtime=self.runtime('running-history');self.execute(runtime)
        with self.assertRaises(RuntimeIncomplete):
            runtime.resume(self.task,'workspace','resume',previous_session_id='run',reconciliation_ref='host-check')
        self.assertEqual(self.calls().count('turn/start'),1)

    def test_snapshot_failure_is_not_runtime_success(self):
        runtime=self.runtime()
        with patch.object(self.workspaces,'snapshot',side_effect=OSError('disk full')):
            with self.assertRaises(RuntimeIncomplete):self.execute(runtime)
        self.assertEqual(runtime.get('run')['status'],'uncertain')
        self.assertTrue(runtime.get('run')['shutdown_confirmed'])

    def test_runner_proposes_verification_never_completion(self):
        controller=TaskController(self.store)
        controller.create(self.task,{'acceptance':'v1'},command_id='create')
        state=TaskRunner(controller,self.runtime()).run('task','workspace',command_id='claim',worker_id='worker')
        self.assertEqual(state.status,TaskStatus.VERIFICATION)
        self.assertEqual(state.source_snapshot,'source-snapshot')
        self.assertEqual(state.evidence,())

    def test_runner_failure_blocks_and_requires_reconciliation(self):
        controller=TaskController(self.store)
        controller.create(self.task,{'acceptance':'v1'},command_id='create')
        with self.assertRaises(RuntimeIncomplete):
            TaskRunner(controller,self.runtime('lost-ack')).run('task','workspace',command_id='claim',worker_id='worker')
        state=controller.get('task')
        self.assertEqual(state.status,TaskStatus.BLOCKED)
        self.assertTrue(state.needs_reconciliation)

    def test_stale_runtime_cannot_submit(self):
        controller=TaskController(self.store)
        controller.create(self.task,{'acceptance':'v1'},command_id='create')
        def event(value):
            current=controller.get('task')
            if current.status==TaskStatus.RUNNING:
                controller.command('task',command_id='stop',expected_revision=current.revision,
                                   action='interrupt',reason='new host decision')
        with self.assertRaises(ConcurrentWrite):
            TaskRunner(controller,self.runtime(on_event=event)).run('task','workspace',command_id='claim',worker_id='worker')
        self.assertEqual(controller.get('task').status,TaskStatus.BLOCKED)

    def test_rpc_error_does_not_expose_server_payload(self):
        client=StdioClient((sys.executable,str(FIXTURE),'normal'),str(self.cwd),request_timeout=1)
        try:
            client.initialize()
            with self.assertRaises(RpcError) as caught:client.rpc('unknown',{})
            self.assertNotIn('SECRET_ERROR',str(caught.exception))
        finally:client.close()

    def test_launcher_uses_literal_cli_paths_and_rejects_ambiguous_names(self):
        self.assertIn('mcp_servers.node_repl.enabled=false',codex_command(disabled_mcp_servers=('node_repl',)))
        with self.assertRaises(ValueError): codex_command(disabled_mcp_servers=('with.dot',))

    def test_runner_resumes_only_with_controller_reconciliation(self):
        controller=TaskController(self.store)
        controller.create(self.task,{'acceptance':'v1'},command_id='create')
        cancellation=threading.Event()
        def event(value):
            if value.get('item_type')=='commandExecution': cancellation.set()
        runtime=self.runtime('wait-cancel',on_event=event)
        runner=TaskRunner(controller,runtime)
        with self.assertRaises(RuntimeIncomplete):
            runner.run('task','workspace',command_id='first',worker_id='worker',cancellation=cancellation)
        blocked=controller.get('task')
        controller.command('task',command_id='resume',expected_revision=blocked.revision,
                           action='resume',reconciliation_ref='host-confirmed-stop')
        resumed=TaskRunner(controller,self.runtime()).run('task','workspace',command_id='second',
                           worker_id='worker',previous_session_id='task/first')
        self.assertEqual(resumed.status,TaskStatus.VERIFICATION)
        self.assertEqual(resumed.attempts,2)
        self.assertEqual(self.calls().count('thread/start'),1)
        self.assertEqual(self.calls().count('thread/resume'),1)

    def test_event_store_failure_prevents_inference(self):
        with patch.object(self.store,'append',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.execute(self.runtime())
        self.assertFalse((self.cwd/'calls.jsonl').exists())

    def test_unconfirmed_shutdown_prevents_snapshot(self):
        # Preserve actual process cleanup while simulating inability to confirm it.
        real_close = StdioClient.close
        def uncertain(client):
            real_close(client)
            return False
        with patch.object(StdioClient,'close',uncertain):
            with self.assertRaises(RuntimeIncomplete):self.execute(self.runtime())
        self.assertEqual(self.workspaces.snapshots,0)

    def test_concurrent_calls_send_at_most_one_turn(self):
        runtime=self.runtime()
        def attempt(_):
            try:return self.execute(runtime)
            except (ConcurrentWrite,RuntimeIncomplete):return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(attempt,range(2)))
        self.assertTrue(any(result is not None for result in results))
        self.assertEqual(self.calls().count('turn/start'),1)

    def test_abrupt_host_exit_leaves_attempt_nonreplayable(self):
        script = f"""
import os,sys
from pathlib import Path
sys.path.insert(0,{str(Path(__file__).resolve().parents[1]/'src')!r})
from foundry.contracts import TaskSpec
from foundry.persistence import SQLiteSessionStore
from foundry.runtimes import CodexRuntime
class Workspaces:
 def reopen(self,identity):return {str(self.cwd)!r}
 def snapshot(self,identity):raise AssertionError('snapshot after crash')
runtime=CodexRuntime(SQLiteSessionStore({str(self.root/'events.db')!r}),Workspaces(),
 command=({sys.executable!r},{str(FIXTURE)!r},'normal'),request_timeout=1,turn_timeout=2,
 on_event=lambda event:os._exit(73))
runtime.execute(TaskSpec('task','requirements-1','Change the fixture',('acceptance',)),'workspace','run')
"""
        result=subprocess.run([sys.executable,'-c',script],capture_output=True)
        self.assertEqual(result.returncode,73,result.stderr.decode())
        with self.assertRaises(RuntimeIncomplete):self.execute(self.runtime())
        self.assertEqual(self.calls().count('turn/start'),1)
        self.assertEqual(self.workspaces.snapshots,0)

    def test_oversized_frame_fails_closed(self):
        client=StdioClient((sys.executable,str(FIXTURE),'oversized'),str(self.cwd),
                           request_timeout=1,max_message_bytes=512)
        try:
            client.initialize()
            with self.assertRaises(TransportError):client.rpc('thread/start',{})
        finally:client.close()

    def test_requested_model_mismatch_prevents_turn(self):
        with self.assertRaises(RuntimeIncomplete):
            self.execute(self.runtime(model='explicit-model'))
        self.assertNotIn('turn/start',self.calls())

    def test_disconnected_detached_effect_does_not_authorize_replay(self):
        runtime=self.runtime('detached-side-effect')
        with self.assertRaises(RuntimeIncomplete):self.execute(runtime)
        deadline=time.monotonic()+3
        while not (self.cwd/'late-effect').exists() and time.monotonic()<deadline:
            time.sleep(.02)
        self.assertTrue((self.cwd/'late-effect').exists())
        with self.assertRaises(RuntimeIncomplete):self.execute(runtime)
        self.assertEqual(runtime.get('run')['status'],'uncertain')
        self.assertEqual(self.workspaces.snapshots,0)
        self.assertEqual(self.calls().count('turn/start'),1)
