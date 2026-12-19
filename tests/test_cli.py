"""Run the public entry point across process boundaries with a protocol fixture."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from foundry.workspaces.local import _git


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / 'state'
        self.source = self.base / 'source'
        self.source.mkdir()
        (self.source / 'calc.py').write_text('def add(a,b): return a+b\n')
        _git('init', str(self.source))
        _git('-C', str(self.source), 'add', '.')
        _git('-C', str(self.source), '-c', 'user.name=Test', '-c',
             'user.email=test@example.invalid', 'commit', '-m', 'fixture')
        self.file = self.base / 'task.json'
        self.task = dict(repository=str(self.source), base_revision='HEAD',
                         instructions='Fix addition', requirement_version='v1',
                         checks=[dict(check_id='addition', tool_version=sys.version,
                                      argv=[sys.executable, '-B', '-c',
                                            'from calc import add; assert add(2,3)==5'])])
        self.save()
        fixture = Path(__file__).resolve().parent / 'fixtures/fake_app_server.py'
        binary = self.base / 'codex'
        binary.write_text(f'#!{sys.executable}\nimport sys,os,runpy\n'
                          'sys.argv[1] = os.environ["FIXTURE_MODE"]\n'
                          f'runpy.run_path({str(fixture)!r})\n')
        binary.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.base) + os.pathsep + os.environ['PATH'],
                        CODEX_HOME=str(self.base), FIXTURE_MODE='normal')
        self.cmd = [sys.executable, '-m', 'foundry', '--root', str(self.root)]

    def save(self):
        self.file.write_text(json.dumps(self.task))

    def invoke(self, *args, code=0):
        result = subprocess.run([*self.cmd, *args], env=self.env, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stderr if code == 2 else result.stdout)

    def test_completion_receipt_and_conflict(self):
        state = self.invoke('submit', 'task', self.file)
        self.assertEqual(state['status'], 'completed')
        status = self.invoke('status', 'task')
        self.assertTrue(status.pop('workspace_id'))
        self.assertEqual(status, state)
        self.assertEqual(self.invoke('submit', 'task', self.file), state)
        evidence = self.invoke('evidence', 'task')
        self.assertEqual(evidence['manifest']['runtime']['model'], 'fixture-model')
        self.assertEqual(evidence['results'][0]['post_snapshot'], state['source_snapshot'])
        self.assertEqual(evidence['results'][0]['exit_code'], 0)
        self.task['instructions'] = 'Different task'
        self.save()
        self.invoke('submit', 'task', self.file, code=2)
        self.assertEqual(self.invoke('status', 'task')['attempts'], 1)
        (self.root / 'artifacts' / evidence['manifest_uri'][7:]).write_bytes(b'bad')
        self.assertIn('integrity', self.invoke('evidence', 'task', code=2)['error'])

    def test_failed_checks_and_attempt_limit(self):
        self.task['max_attempts'] = 2
        self.task['checks'][0]['argv'][-1] = 'raise SystemExit(4)'
        self.save()
        self.assertEqual(self.invoke('submit', 'task', self.file, code=1)['status'], 'blocked')
        self.file.unlink()
        self.assertEqual(self.invoke('resume', 'task', code=1)['attempts'], 2)
        self.assertEqual(self.invoke('evidence', 'task', '--attempt', '1')['results'][0]['exit_code'], 4)
        self.assertIn('exhausted', self.invoke('resume', 'task', code=2)['error'])

    def test_interrupt_and_reconciled_resume(self):
        worker = subprocess.Popen([*self.cmd, 'submit', 'task', self.file],
                                  env=dict(self.env, FIXTURE_MODE='wait-cancel'),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 10
            while not any('turn/start' in p.read_text() for p in self.root.rglob('calls.jsonl')):
                if worker.poll() is not None or time.monotonic() > deadline:
                    self.fail('Runtime did not start')
                time.sleep(.05)
            self.assertEqual(self.invoke('status', 'task')['status'], 'running')
            self.invoke('submit', 'task', self.file, code=2)
            self.assertTrue(self.invoke('interrupt', 'task')['needs_reconciliation'])
            worker.communicate(timeout=8)
            self.assertNotEqual(worker.returncode, 0)
            self.assertTrue(any('turn/interrupt' in p.read_text() for p in self.root.rglob('calls.jsonl')))
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()
        self.invoke('resume', 'task', code=2)
        state = self.invoke('resume', 'task', '--reconciliation-ref', 'review-1', '--continue-thread')
        self.assertEqual((state['status'], state['attempts']), ('completed', 2))

    def test_lost_ack_never_replayed(self):
        self.env['FIXTURE_MODE'] = 'lost-ack'
        self.invoke('submit', 'task', self.file, code=2)
        state = self.invoke('submit', 'task', self.file, code=1)
        self.assertTrue(state['needs_reconciliation'])
        self.assertEqual(state['attempts'], 1)
        self.invoke('evidence', 'task', code=2)
        self.assertEqual(sum(p.read_text().count('turn/start') for p in self.root.rglob('calls.jsonl')), 1)

    def test_reject_state_in_source_and_invalid_checks(self):
        self.cmd[-1] = str(self.source / 'state')
        self.invoke('submit', 'task', self.file, code=2)
        self.assertFalse((self.source / 'state').exists())
        self.cmd[-1] = str(self.root)
        self.task['checks'] = []
        self.save()
        self.invoke('submit', 'task', self.file, code=2)
        self.assertFalse(list(self.root.rglob('calls.jsonl')))

    def test_recover_finished_receipt_after_host_exit(self):
        # Simulate losing the host between durable verification and controller submission.
        script = """
import os
from foundry.cli import main
from foundry.orchestration import TaskController
original = TaskController.command
def crash(self, *args, **kwargs):
    if kwargs['action'] == 'verify':
        os._exit(79)
    return original(self, *args, **kwargs)
TaskController.command = crash
raise SystemExit(main())
"""
        counter = self.base / 'counter'
        self.task['checks'][0]['argv'][-1] = f"open({str(counter)!r}, 'a').write('x')"
        self.save()
        result = subprocess.run([sys.executable, '-c', script, '--root', self.root,
                                 'submit', 'task', self.file], env=self.env, timeout=15)
        self.assertEqual(result.returncode, 79)
        self.assertEqual(self.invoke('status', 'task')['status'], 'verification')
        self.assertEqual(self.invoke('resume', 'task')['status'], 'completed')
        self.assertEqual(counter.read_text(), 'x')
