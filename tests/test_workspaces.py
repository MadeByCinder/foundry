from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from foundry.workspaces import LocalWorkspaceProvider, WorkspaceError
from foundry.workspaces.local import _git


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        _git('init', str(self.source))
        _git('-C', str(self.source), 'config', 'user.email', 'test@example.invalid')
        _git('-C', str(self.source), 'config', 'user.name', 'Test')
        (self.source / 'tracked').write_text('base')
        (self.source / '.gitignore').write_text('ignored\n')
        _git('-C', str(self.source), 'add', '.')
        _git('-C', str(self.source), 'commit', '-m', 'base')
        self.commit = _git('-C', str(self.source), 'rev-parse', 'HEAD').decode().strip()
        self.storage = self.root / 'provider'
        self.provider = LocalWorkspaceProvider(self.storage)

    def prepare(self, operation='task'):
        return self.provider.prepare(str(self.source), self.commit, operation)

    def checkout(self, identity):
        return Path(self.provider.reopen(identity))

    def crash(self, code):
        script = f'''
import os
from pathlib import Path
from foundry.workspaces import LocalWorkspaceProvider
import foundry.workspaces.local as local
p = LocalWorkspaceProvider({str(self.storage)!r})
source = {str(self.source)!r}
commit = {self.commit!r}
{code}
'''
        result = subprocess.run([sys.executable, '-c', script], env=os.environ.copy(),
                                capture_output=True)
        self.assertEqual(result.returncode, 71, result.stderr.decode())

    def test_independent_workspaces_preserve_source_and_index(self):
        (self.source / 'tracked').write_text('staged')
        _git('-C', str(self.source), 'add', 'tracked')
        (self.source / 'tracked').write_text('unstaged')
        (self.source / 'untracked').write_text('user work')
        before = _git('-C', str(self.source), 'status', '--porcelain=v1', '-z')
        index = (self.source / '.git/index').read_bytes()
        head = (self.source / '.git/HEAD').read_bytes()
        first, second = self.prepare('a'), self.prepare('b')
        self.assertNotEqual(first, second)
        self.assertEqual((self.checkout(first) / 'tracked').read_text(), 'base')
        (self.checkout(first) / 'tracked').write_text('agent')
        self.assertEqual((self.checkout(second) / 'tracked').read_text(), 'base')
        self.assertEqual(before, _git('-C', str(self.source), 'status', '--porcelain=v1', '-z'))
        self.assertEqual(index, (self.source / '.git/index').read_bytes())
        self.assertEqual(head, (self.source / '.git/HEAD').read_bytes())
        self.assertFalse((self.checkout(first) / '.git/objects/info/alternates').exists())

    def test_retries_reopen_and_conflicts(self):
        identity = self.prepare()
        (self.checkout(identity) / 'tracked').write_text('retained')
        self.provider = LocalWorkspaceProvider(self.storage)
        self.assertEqual(identity, self.prepare())
        self.assertEqual((self.checkout(identity) / 'tracked').read_text(), 'retained')
        with self.assertRaises(WorkspaceError):
            self.provider.prepare(str(self.source), 'HEAD', 'task')
        with self.assertRaises(WorkspaceError):
            self.provider.restore('0' * 64, 'task')

    def test_concurrent_identical_preparation(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.prepare(), range(4)))
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(len(list((self.storage / 'workspaces').iterdir())), 1)

    def test_snapshot_roundtrip_all_content_and_cleanup(self):
        identity = self.prepare()
        path = self.checkout(identity)
        (path / 'tracked').write_bytes(b'staged\0bytes')
        _git('-C', str(path), 'add', 'tracked')
        (path / 'tracked').write_bytes(b'actual\0bytes\xff')
        (path / 'ignored').write_text('included')
        (path / 'empty').mkdir()
        (path / 'script').write_text('#!/bin/sh\n')
        (path / 'script').chmod(0o755)
        (path / 'link').symlink_to('/nonexistent/outside')
        snapshot = self.provider.snapshot(identity)
        self.assertEqual(snapshot, self.provider.snapshot(identity))
        self.provider.cleanup(identity)
        self.provider.cleanup(identity)
        self.assertFalse(path.exists())
        self.provider = LocalWorkspaceProvider(self.storage)
        restored = self.provider.restore(snapshot, 'restore')
        self.assertEqual(snapshot, self.provider.snapshot(restored))
        self.assertEqual((self.checkout(restored) / 'tracked').read_bytes(), b'actual\0bytes\xff')
        self.assertTrue((self.checkout(restored) / 'script').stat().st_mode & 0o111)
        self.assertEqual(os.readlink(self.checkout(restored) / 'link'), '/nonexistent/outside')
        self.assertEqual(restored, self.provider.restore(snapshot, 'restore'))
        with self.assertRaises(WorkspaceError):
            self.prepare()

    def test_content_identity_tracks_mode_and_deletion_but_not_index(self):
        identity = self.prepare()
        path = self.checkout(identity)
        a = self.provider.snapshot(identity)
        _git('-C', str(path), 'rm', '--cached', 'tracked')
        self.assertEqual(a, self.provider.snapshot(identity))
        (path / 'tracked').chmod(0o755)
        b = self.provider.snapshot(identity)
        self.assertNotEqual(a, b)
        (path / 'tracked').unlink()
        self.assertNotEqual(b, self.provider.snapshot(identity))

    def test_crash_during_clone_reconciles_pinned_revision(self):
        self.crash('''
original = local._git
def crash(*args):
    result = original(*args)
    if args[0] == 'clone': os._exit(71)
    return result
local._git = crash
p.prepare(source, 'HEAD', 'task')
''')
        (self.source / 'tracked').write_text('new head')
        _git('-C', str(self.source), 'commit', '-am', 'advance')
        identity = self.provider.prepare(str(self.source), 'HEAD', 'task')
        self.assertEqual((self.checkout(identity) / 'tracked').read_text(), 'base')

    def test_crash_after_ready_receipt_preserves_work(self):
        self.crash('''
identity = p.prepare(source, commit, 'task')
(Path(p.reopen(identity)) / 'tracked').write_text('keep')
os._exit(71)
''')
        self.assertEqual((self.checkout(self.prepare()) / 'tracked').read_text(), 'keep')

    def test_crash_cleanup_after_removal_is_retryable(self):
        identity = self.prepare()
        snapshot = self.provider.snapshot(identity)
        self.crash(f'''
original = p._save
def crash(identity, record):
    if record['state'] == 'cleaned': os._exit(71)
    original(identity, record)
p._save = crash
p.cleanup({identity!r})
''')
        self.provider.cleanup(identity)
        self.assertEqual(snapshot, self.provider.snapshot(self.provider.restore(snapshot, 'restored')))

    def test_crash_restore_is_retryable(self):
        snapshot = self.provider.snapshot(self.prepare())
        self.crash(f'''
original = p._materialize
def crash(*args):
    original(*args)
    os._exit(71)
p._materialize = crash
p.restore({snapshot!r}, 'restore')
''')
        restored = self.provider.restore(snapshot, 'restore')
        self.assertEqual(snapshot, self.provider.snapshot(restored))

    def test_cleanup_refuses_unowned_and_replaced_directories(self):
        with self.assertRaises(WorkspaceError):
            self.provider.cleanup('../source')
        with self.assertRaises(WorkspaceError):
            self.provider.cleanup('0' * 64)
        identity = self.prepare()
        container = self.checkout(identity).parent
        moved = container.with_name(container.name + '-moved')
        container.rename(moved)
        container.mkdir()
        (container / 'unrelated').write_text('keep')
        with self.assertRaises(WorkspaceError):
            self.provider.cleanup(identity)
        self.assertTrue((container / 'unrelated').exists())

    def test_cleanup_does_not_follow_external_symlinks(self):
        identity = self.prepare()
        (self.checkout(identity) / 'outside').symlink_to(self.source, target_is_directory=True)
        self.provider.cleanup(identity)
        self.assertEqual((self.source / 'tracked').read_text(), 'base')

    def test_symlinked_container_and_storage_rejected(self):
        identity = self.prepare()
        container = self.checkout(identity).parent
        container.rename(container.with_name('moved'))
        container.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(WorkspaceError):
            self.provider.cleanup(identity)
        alias = self.root / 'alias'
        alias.symlink_to(self.storage, target_is_directory=True)
        with self.assertRaises(WorkspaceError):
            LocalWorkspaceProvider(alias)
        with self.assertRaises(WorkspaceError):
            LocalWorkspaceProvider(self.source)

    def test_unsupported_nested_repositories_special_files_submodules(self):
        identity = self.prepare()
        path = self.checkout(identity)
        (path / 'nested').mkdir()
        (path / 'nested/.git').write_text('gitdir: elsewhere')
        with self.assertRaises(WorkspaceError):
            self.provider.snapshot(identity)
        (path / 'nested/.git').unlink()
        os.mkfifo(path / 'fifo')
        with self.assertRaises(WorkspaceError):
            self.provider.snapshot(identity)
        (path / 'fifo').unlink()
        _git('-C', str(path), 'update-index', '--add', '--cacheinfo', f'160000,{self.commit},sub')
        with self.assertRaises(WorkspaceError):
            self.provider.snapshot(identity)
        _git('-C', str(self.source), 'update-index', '--add', '--cacheinfo', f'160000,{self.commit},sub')
        _git('-C', str(self.source), 'commit', '-m', 'submodule')
        with self.assertRaises(WorkspaceError):
            self.provider.prepare(str(self.source), 'HEAD', 'submodule')

    def test_corrupt_and_unsafe_snapshot_rejected(self):
        snapshot = self.provider.snapshot(self.prepare())
        (self.storage / 'snapshots' / (snapshot + '.json')).write_text('corrupt')
        with self.assertRaises(WorkspaceError):
            self.provider.restore(snapshot, 'restore')
        for entries in ([['../escape', 'dir']], [['link', 'link', '/tmp'], ['link/file', 'dir']]):
            data = json.dumps({'version': 1, 'entries': entries}).encode()
            identity = hashlib.sha256(data).hexdigest()
            (self.storage / 'snapshots' / (identity + '.json')).write_bytes(data)
            with self.assertRaises(WorkspaceError):
                self.provider.restore(identity, identity)

    def test_crash_after_snapshot_publication_keeps_identity(self):
        identity = self.prepare()
        expected = self.provider.snapshot(identity)
        (self.storage / 'snapshots' / (expected + '.json')).unlink()
        self.crash(f"""
original = local._write
def crash(path, data):
    original(path, data)
    if path.parent.name == 'snapshots': os._exit(71)
local._write = crash
p.snapshot({identity!r})
""")
        self.assertEqual(expected, self.provider.snapshot(identity))
        self.assertEqual(expected, self.provider.snapshot(self.provider.restore(expected, 'restore')))

    def test_crash_after_cleanup_intent_recovers(self):
        identity = self.prepare()
        self.crash(f"""
original = p._save
def crash(identity, record):
    original(identity, record)
    if record['state'] == 'cleaning': os._exit(71)
p._save = crash
p.cleanup({identity!r})
""")
        with self.assertRaises(WorkspaceError):
            self.prepare()
        self.provider.cleanup(identity)
        self.assertEqual(self.provider._read(identity)['state'], 'cleaned')

    def test_unrecorded_directories_are_never_swept(self):
        unrelated = self.storage / 'workspaces' / 'unrecorded'
        unrelated.mkdir()
        (unrelated / 'keep').write_text('unrelated')
        self.provider.cleanup(self.prepare())
        self.assertEqual((unrelated / 'keep').read_text(), 'unrelated')

    def test_restore_does_not_need_source_repository(self):
        snapshot = self.provider.snapshot(self.prepare())
        self.source.rename(self.root / 'source-moved')
        restored = self.provider.restore(snapshot, 'restore')
        self.assertEqual(snapshot, self.provider.snapshot(restored))

    def test_capture_race_is_rejected(self):
        identity = self.prepare()
        with patch.object(self.provider, '_capture', side_effect=[[], [['new', 'dir']]]):
            with self.assertRaises(WorkspaceError):
                self.provider.snapshot(identity)


if __name__ == '__main__':
    unittest.main()
