"""POSIX local clones with durable content snapshots and conservative cleanup."""

from contextlib import contextmanager
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import uuid


class WorkspaceError(ValueError):
    """Invalid identity, unsupported source, or unsafe workspace operation."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def _sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data):
    fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _plain(path):
    """Reject symlinks in every existing ancestor, rather than resolving them."""
    for part in (path, *path.parents):
        if part.is_symlink():
            raise WorkspaceError(f'Symlink in managed path: {part}')


def _git(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1')
    result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null',
                             '-c', 'core.fsmonitor=false', *args],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise WorkspaceError(result.stderr.decode(errors='replace'))
    return result.stdout


class LocalWorkspaceProvider:
    """Trusted-host API. Stop all workspace writers before snapshot or cleanup."""

    def __init__(self, root: str | Path):
        self.root = Path(os.path.abspath(root))
        _plain(self.root)
        for parent in (self.root, *self.root.parents):
            if (parent / '.git').exists():
                raise WorkspaceError('Provider storage must be outside source repositories')
        self.root.mkdir(parents=True, exist_ok=True)
        # Atomic ownership marker; an unrelated nonempty directory is never adopted.
        marker = self.root / 'provider.json'
        if not marker.exists():
            if any(self.root.iterdir()):
                raise WorkspaceError('Provider root is not empty or owned')
            with marker.open('xb') as stream:
                stream.write(_json({'version': 1}))
                stream.flush()
                os.fsync(stream.fileno())
            _sync(self.root)
        _plain(marker)
        if marker.read_bytes() != _json({'version': 1}):
            raise WorkspaceError('Unknown provider format')
        for name in ('records', 'workspaces', 'snapshots'):
            path = self.root / name
            _plain(path)
            path.mkdir(exist_ok=True)
        _sync(self.root)

    @contextmanager
    def _lock(self):
        _plain(self.root / 'lock')
        with (self.root / 'lock').open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                for name in ('records', 'workspaces', 'snapshots'):
                    _plain(self.root / name)
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _id(self, operation_id):
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise WorkspaceError('A nonempty operation ID is required')
        return hashlib.sha256(operation_id.encode()).hexdigest()

    def _record_path(self, workspace_id):
        if not re.fullmatch('[0-9a-f]{64}', workspace_id):
            raise WorkspaceError('Invalid workspace ID')
        path = self.root / 'records' / (workspace_id + '.json')
        _plain(path)
        return path

    def _read(self, workspace_id):
        try:
            record = json.loads(self._record_path(workspace_id).read_bytes())
        except FileNotFoundError as exc:
            raise WorkspaceError('Unknown workspace') from exc
        if record.get('version') != 1:
            raise WorkspaceError('Unknown workspace record version')
        if record.get('state') not in ('building', 'ready', 'cleaning', 'cleaned'):
            raise WorkspaceError('Unknown workspace state')
        return record

    def _save(self, workspace_id, record):
        _write(self._record_path(workspace_id), _json(record))

    def _container(self, record, missing=False):
        name = record['directory']
        if not re.fullmatch('[0-9a-f]{32}', name):
            raise WorkspaceError('Invalid owned directory')
        path = self.root / 'workspaces' / name
        _plain(path)
        if missing and not path.exists():
            return path
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or [info.st_dev, info.st_ino] != record['owner']:
            raise WorkspaceError('Workspace directory ownership changed')
        return path

    def prepare(self, repository: str, base_revision: str, operation_id: str) -> str:
        repository = str(Path(repository).resolve())
        if not base_revision or base_revision.startswith('-'):
            raise WorkspaceError('An explicit Git revision is required')
        return self._prepare({'kind': 'git', 'repository': repository,
                              'revision': base_revision}, operation_id)

    def restore(self, snapshot_id: str, operation_id: str) -> str:
        """Restore into a new workspace; never overwrite existing work."""
        return self._prepare({'kind': 'snapshot', 'snapshot': snapshot_id}, operation_id)

    def _prepare(self, request, operation_id):
        workspace_id = self._id(operation_id)
        with self._lock():
            record_path = self._record_path(workspace_id)
            if record_path.exists():
                record = self._read(workspace_id)
                if record['request'] != request:
                    raise WorkspaceError('Operation ID reused with different parameters')
                if record['state'] in ('cleaning', 'cleaned'):
                    raise WorkspaceError('Workspace was retired; use a new operation ID')
                self._container(record)
                if record['state'] == 'ready':
                    self._checkout(record)
                    return workspace_id
            else:
                if request['kind'] == 'git':
                    source = Path(request['repository'])
                    if source == self.root or source in self.root.parents or self.root in source.parents:
                        raise WorkspaceError('Source and provider storage must be separate')
                    commit = _git('-C', str(source), 'rev-parse', '--verify',
                                  request['revision'] + '^{commit}').decode().strip()
                    tree = _git('-C', str(source), 'ls-tree', '-r', commit)
                    if any(line.startswith(b'160000 ') for line in tree.splitlines()):
                        raise WorkspaceError('Submodules are unsupported')
                else:
                    self._load_snapshot(request['snapshot'])
                    commit = None
                directory = self.root / 'workspaces' / uuid.uuid4().hex
                directory.mkdir()
                _sync(directory.parent)
                info = directory.stat()
                record = {'version': 1, 'request': request, 'commit': commit,
                          'directory': directory.name, 'owner': [info.st_dev, info.st_ino],
                          'state': 'building'}
                self._save(workspace_id, record)
            container = self._container(record)
            # Only an unacknowledged building workspace may be rebuilt.
            self._empty(container)
            checkout = container / 'checkout'
            if request['kind'] == 'git':
                _git('clone', '--no-local', '--no-checkout', '--', request['repository'], str(checkout))
                _git('-C', str(checkout), 'checkout', '--detach', record['commit'])
            else:
                checkout.mkdir()
                _git('init', str(checkout))
                self._materialize(checkout, self._load_snapshot(request['snapshot']))
            self._flush_tree(container)
            record['state'] = 'ready'
            self._save(workspace_id, record)
            return workspace_id

    def _checkout(self, record):
        if record['state'] != 'ready':
            raise WorkspaceError('Workspace is not ready; retry its original operation')
        path = self._container(record) / 'checkout'
        _plain(path)
        if not path.is_dir():
            raise WorkspaceError('Missing checkout')
        return path

    def reopen(self, workspace_id: str) -> str:
        with self._lock():
            return str(self._checkout(self._read(workspace_id)))

    def snapshot(self, workspace_id: str) -> str:
        with self._lock():
            checkout = self._checkout(self._read(workspace_id))
            _plain(checkout / '.git')
            if not (checkout / '.git').is_dir():
                raise WorkspaceError('Unsupported Git metadata')
            if any(row.startswith(b'160000 ') for row in
                   _git('-C', str(checkout), 'ls-files', '--stage').splitlines()):
                raise WorkspaceError('Submodules are unsupported')
            entries = self._capture(checkout)
            # Detect common races; quiescing writers remains a caller requirement.
            if entries != self._capture(checkout):
                raise WorkspaceError('Workspace changed during capture')
            data = _json({'version': 1, 'entries': entries})
            identity = hashlib.sha256(data).hexdigest()
            path = self.root / 'snapshots' / (identity + '.json')
            _plain(path)
            if path.exists():
                if path.read_bytes() != data:
                    raise WorkspaceError('Snapshot data is corrupt')
            else:
                _write(path, data)
            return identity

    def _capture(self, root):
        entries = []
        def visit(directory):
            for path in sorted(directory.iterdir()):
                if path.name == '.git':
                    if directory == root:
                        continue
                    raise WorkspaceError('Nested Git repositories are unsupported')
                info = path.lstat()
                name = path.relative_to(root).as_posix()
                if stat.S_ISLNK(info.st_mode):
                    entries.append([name, 'link', os.readlink(path)])
                elif stat.S_ISDIR(info.st_mode):
                    if info.st_dev != root.stat().st_dev:
                        raise WorkspaceError('Mounted directories are unsupported')
                    entries.append([name, 'dir'])
                    visit(path)
                elif stat.S_ISREG(info.st_mode):
                    entries.append([name, 'file', bool(info.st_mode & 0o111),
                                    base64.b64encode(path.read_bytes()).decode()])
                else:
                    raise WorkspaceError(f'Unsupported special file: {name}')
        visit(root)
        return entries

    def _load_snapshot(self, identity):
        if not re.fullmatch('[0-9a-f]{64}', identity):
            raise WorkspaceError('Invalid snapshot ID')
        path = self.root / 'snapshots' / (identity + '.json')
        _plain(path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != identity:
            raise WorkspaceError('Snapshot data is corrupt')
        snapshot = json.loads(data)
        if snapshot.get('version') != 1:
            raise WorkspaceError('Unknown snapshot version')
        parents = {''}
        seen = set()
        for entry in snapshot['entries']:
            name, kind, *payload = entry
            parts = name.split('/')
            if any(p in ('', '.', '..', '.git') for p in parts) or name in seen:
                raise WorkspaceError('Unsafe snapshot path')
            parent = '/'.join(parts[:-1])
            if parent not in parents:
                raise WorkspaceError('Snapshot parent is not a directory')
            seen.add(name)
            if kind == 'dir' and not payload:
                parents.add(name)
            elif kind == 'file' and len(payload) == 2 and type(payload[0]) is bool:
                base64.b64decode(payload[1], validate=True)
            elif kind == 'link' and len(payload) == 1 and isinstance(payload[0], str) and '\0' not in payload[0]:
                pass
            else:
                raise WorkspaceError('Invalid snapshot entry')
        return snapshot

    def _materialize(self, root, snapshot):
        for name, kind, *payload in snapshot['entries']:
            path = root / name
            if kind == 'dir':
                path.mkdir()
            elif kind == 'link':
                path.symlink_to(payload[0])
            else:
                path.write_bytes(base64.b64decode(payload[1], validate=True))
                path.chmod(0o755 if payload[0] else 0o644)

    def _flush_tree(self, root):
        for directory, dirs, files in os.walk(root, topdown=False, followlinks=False):
            for name in files:
                path = Path(directory) / name
                if not path.is_symlink():
                    _sync(path)
            _sync(directory)

    def _empty(self, container):
        # Preflight the entire tree before removing anything; never cross mounts.
        for directory, dirs, files in os.walk(container, followlinks=False):
            for name in dirs:
                path = Path(directory) / name
                if not path.is_symlink() and path.stat().st_dev != container.stat().st_dev:
                    raise WorkspaceError('Refusing cleanup across a mount')
        for path in container.iterdir():
            if path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                shutil.rmtree(path)
        _sync(container)

    def cleanup(self, workspace_id: str) -> None:
        """Retire an owned checkout. Snapshots and retry tombstones survive."""
        with self._lock():
            record = self._read(workspace_id)
            if record['state'] == 'cleaned':
                return
            container = self._container(record, missing=record['state'] == 'cleaning')
            record['state'] = 'cleaning'
            self._save(workspace_id, record)
            if container.exists():
                self._empty(container)
                container.rmdir()
                _sync(container.parent)
            record['state'] = 'cleaned'
            self._save(workspace_id, record)
