"""Project lifecycle through independent CLI processes and real check commands."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from foundry.orchestration.project import ordered
from foundry.workspaces.local import _git


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "state"
        self.source = self.base / "seed"
        self.source.mkdir()
        (self.source / "base.txt").write_text("original")
        _git("init", str(self.source))
        _git("-C", str(self.source), "add", ".")
        _git(
            "-C",
            str(self.source),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "seed",
        )
        self.file = self.base / "project.json"
        self.log = self.base / "starts"
        fixture = Path(__file__).resolve().parent / "fixtures/fake_app_server.py"
        binary = self.base / "codex"
        binary.write_text(f"""#!{sys.executable}
from pathlib import Path
import runpy,sys,os
with Path({str(self.log)!r}).open('a') as stream:
    print(Path.cwd(),file=stream)
if not Path('a').exists():
    Path('a').write_text(Path('base.txt').read_text())
else:
    Path('b').write_text('ok')
    Path('a').write_text('broken' if os.environ.get('BREAK') else 'original')
sys.argv[1]=os.environ.get('MODE','normal')
runpy.run_path({str(fixture)!r})
""")
        binary.chmod(0o700)
        self.env = dict(
            os.environ,
            PATH=str(self.base) + os.pathsep + os.environ["PATH"],
            CODEX_HOME=str(self.base),
        )

        def check(name, code):
            return dict(
                check_id=name, argv=[sys.executable, "-B", "-c", code], tool_version=sys.version
            )

        self.plan = dict(
            repository=str(self.source),
            base_revision="HEAD",
            requirement_version="v1",
            requirements="Keep original text and add a second file",
            max_attempts=2,
            tasks=[
                dict(
                    id="second",
                    depends_on=["first"],
                    instructions="Add b",
                    checks=[check("b", "assert open('b').read()=='ok'")],
                ),
                dict(
                    id="first",
                    instructions="Copy original to a",
                    checks=[check("a", "assert open('a').read()=='original'")],
                ),
            ],
            integration_checks=[
                check("both", "assert open('a').read()+open('b').read()=='originalok'")
            ],
        )

    def invoke(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "foundry", "--root", self.root, *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stderr if code == 2 else result.stdout)

    def create(self, code=0):
        self.file.write_text(json.dumps(self.plan))
        return self.invoke("project", "create", "demo", self.file, code=code)

    def test_restart_snapshot_chain_and_completion_receipt(self):
        initial = self.create()
        self.assertEqual(initial["current"]["id"], "first")
        self.assertEqual(self.create(), initial)
        self.file.unlink()
        (self.source / "base.txt").write_text("uncommitted")
        first = self.invoke("project", "run", "demo", "--steps", "1")
        self.assertEqual(first["current"]["input_snapshot"], first["verified_snapshot"])
        self.assertEqual(first["current"]["id"], "second")
        done = self.invoke("project", "run", "demo")
        self.assertEqual(done["status"], "completed")
        final = done["tasks"][-1]
        self.assertEqual([e["check_id"] for e in final["evidence"]], ["a", "b", "both"])
        self.assertTrue(
            all(e["source_snapshot"] == done["verified_snapshot"] for e in final["evidence"])
        )
        self.assertEqual(self.invoke("project", "run", "demo"), done)
        self.assertEqual(self.invoke("project", "status", "demo"), done)
        self.assertEqual(len(set(self.log.read_text().splitlines())), 2)
        self.assertEqual((self.source / "base.txt").read_text(), "uncommitted")
        self.assertFalse((self.source / "a").exists())

    def test_regression_cannot_promote_snapshot_or_auto_retry(self):
        self.create()
        self.env["BREAK"] = "1"
        state = self.invoke("project", "run", "demo", code=1)
        self.assertEqual(state["current"]["id"], "second")
        brief = self.invoke("project", "brief", "demo")
        self.assertEqual(brief["unverified_checks"], {"a": "failed", "both": "failed"})
        self.assertEqual(brief["verified_manifest"], state["tasks"][0]["manifest_uri"])
        self.assertEqual(state["verified_snapshot"], state["tasks"][0]["source_snapshot"])
        self.assertEqual(
            [e["outcome"] for e in state["current"]["evidence"]], ["failed", "passed", "failed"]
        )
        self.assertEqual(self.invoke("project", "run", "demo", code=1), state)
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.invoke("resume", "project/demo/second", code=2)
        self.invoke("project", "run", "demo", "--retry", "first", code=2)
        del self.env["BREAK"]
        done = self.invoke("project", "run", "demo", "--retry", "second")
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["tasks"][1]["attempts"], 2)

    def test_uncertain_worker_blocks_dependents_and_requires_review(self):
        self.create()
        self.env["MODE"] = "lost-ack"
        self.invoke("project", "run", "demo", code=2)
        view = self.invoke("project", "status", "demo")
        self.assertTrue(view["current"]["needs_reconciliation"])
        self.assertEqual(view["tasks"][1]["status"], "waiting")
        self.assertIsNone(view["verified_snapshot"])
        self.invoke("project", "run", "demo", "--retry", "first", code=2)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        del self.env["MODE"]
        result = self.invoke(
            "project", "run", "demo", "--retry", "first", "--reconciliation-ref", "review-1"
        )
        self.assertEqual(result["status"], "completed")

    def test_corrupt_receipt_prevents_next_launch(self):
        self.create()
        first = self.invoke("project", "run", "demo", "--steps", "1")
        uri = first["tasks"][0]["manifest_uri"]
        (self.root / "artifacts" / uri[7:]).write_bytes(b"corrupt")
        self.invoke("project", "run", "demo", code=2)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_graph_and_pin_conflicts(self):
        for deps in (["unknown"], ["second"], ["first", "first"]):
            self.plan["tasks"][0]["depends_on"] = deps
            self.create(code=2)
        self.plan["tasks"][0]["depends_on"] = ["first"]
        self.plan["tasks"][1]["depends_on"] = ["second"]
        self.create(code=2)
        self.plan["tasks"][1]["depends_on"] = []
        self.create()
        self.plan["requirements"] = "Different"
        self.create(code=2)
        self.assertFalse(self.log.exists())

    def test_diamond_order(self):
        tasks = [
            dict(id="ship", depends_on=["api", "ui"]),
            dict(id="api", depends_on=["db"]),
            dict(id="ui", depends_on=["db"]),
            dict(id="db"),
        ]
        self.assertEqual(ordered(tasks), ["db", "api", "ui", "ship"])

    def test_project_lock_excludes_a_second_runner(self):
        import fcntl
        from foundry.worker_monitor import lock_path

        initial = self.create()
        with lock_path(self.root, "foundry.project/demo").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.invoke("project", "run", "demo", code=2)
            self.assertEqual(self.invoke("project", "status", "demo"), initial)
        self.assertFalse(self.log.exists())
