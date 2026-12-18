"""Host-owned content-addressed verification artifacts, outside disposable source."""

import hashlib
import os
from pathlib import Path
import re
import tempfile


def digest_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


class ArtifactStore:
    def __init__(self, root: str | Path):
        self.root = Path(os.path.abspath(root))
        self._guard(self.root)
        if any((p/'.git').exists() for p in (self.root, *self.root.parents)):
            raise ValueError('Artifacts must live outside source repositories')
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _guard(path):
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ValueError('Symlink in artifact path')

    def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        target = self.root / digest
        self._guard(target)
        fd, temporary = tempfile.mkstemp(dir=self.root, prefix='.pending-')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                if self.read('sha256:' + digest) != data:
                    raise ValueError('Artifact identity collision')
            directory_fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            os.unlink(temporary)
        return 'sha256:' + digest

    def read(self, uri: str) -> bytes:
        if not isinstance(uri, str) or not re.fullmatch('sha256:[0-9a-f]{64}', uri):
            raise ValueError('Invalid artifact identity')
        path = self.root / uri[7:]
        self._guard(path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != uri[7:]:
            raise ValueError('Artifact integrity check failed')
        return data
