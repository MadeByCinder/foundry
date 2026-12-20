"""Offline benchmark checks. No live inference."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from foundry.runtimes import CodexRuntime

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts' / 'benchmarks'


class BenchmarkTests(unittest.TestCase):
    def test_usage_is_numeric_and_turn_scoped(self):
        params = dict(threadId='t', turnId='a', tokenUsage=dict(total=dict(
            totalTokens=42, inputTokens=40, outputTokens=2, cachedInputTokens='secret',
            reasoningOutputTokens=-1, other='private')))
        message = dict(method='thread/tokenUsage/updated', params=params)
        self.assertIsNone(CodexRuntime._public_event(message, 't', 'other'))
        event = CodexRuntime._public_event(message, 't', 'a')
        self.assertEqual(event['usage'], dict(totalTokens=42, inputTokens=40, outputTokens=2))

    def test_unfixed_fixture_fails_both_arms_and_incomplete_reports_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / 'trial'
            server = Path(__file__).resolve().parent / 'fixtures' / 'fake_app_server.py'
            binary = base / 'codex'
            binary.write_text(f'#!{sys.executable}\nimport runpy,sys\n'
                              'if sys.argv[1] == "--version": print("fixture"); sys.exit()\n'
                              'sys.argv[1]="normal"\n'
                              f'runpy.run_path({str(server)!r})\n')
            binary.chmod(0o700)
            env = dict(os.environ, CODEX_HOME=str(base), PATH=str(base)+os.pathsep+os.environ['PATH'])
            cmd = [sys.executable, SCRIPTS/'run.py', '--live', '--model', 'fixture-model',
                   '--root', root, '--cases', 'simple']
            subprocess.run(cmd, env=env, check=True, timeout=25, capture_output=True)
            report = [sys.executable, SCRIPTS/'report.py', root]
            data = json.loads(subprocess.check_output(report, env=env))
            pair = data['pairs'][0]
            self.assertEqual(pair['direct']['status'], 'completed')
            self.assertEqual(pair['foundry']['status'], 'blocked')
            for arm in ('direct', 'foundry'):
                self.assertFalse(pair[arm]['passed'])
                self.assertIsNone(data['summary'][arm]['total_tokens'])
            self.assertNotEqual(subprocess.run(cmd, env=env, capture_output=True).returncode, 0)
            path = root/'1-simple/direct.json'
            path.write_text(json.dumps({**pair['direct'], 'model': 'different'}))
            self.assertNotEqual(subprocess.run(report, env=env, capture_output=True).returncode, 0)
            path.unlink()
            self.assertNotEqual(subprocess.run(report, env=env, capture_output=True).returncode, 0)
