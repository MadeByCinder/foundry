"""Local CLI worker lifetime monitoring. No PID lookup or process signalling."""

from contextlib import contextmanager
import fcntl
import hashlib
from pathlib import Path
import subprocess
import sys

from .errors import ConcurrentWrite
from .orchestration import TaskController, TaskStatus
from .persistence import SQLiteSessionStore


def lock_path(root, task_id):
    return root / (hashlib.sha256(task_id.encode()).hexdigest() + '.lock')


def detect_orphan(controller, task_id, attempt=None):
    """Caller holds the exclusive CLI task lock. Re-read after locking."""
    store = controller.store
    if not store.read('foundry.cli/' + task_id) or not store.read('foundry.task/' + task_id):
        return
    state = controller.get(task_id)
    if (state.status not in (TaskStatus.RUNNING, TaskStatus.VERIFICATION)
            or state.worker_id != 'local-cli'
            or state.owner_token != f'attempt-{state.attempts}'
            or (attempt is not None and attempt != state.attempts)):
        return
    if state.status == TaskStatus.VERIFICATION:
        rows = store.read(f'foundry.verification/{task_id}/{state.owner_token}')
        if rows and rows[-1].event.kind == 'verification.finished':
            # Resume validates and applies this receipt without launching any work.
            return
    try:
        controller.command(task_id, action='interrupt', expected_revision=state.revision,
                           command_id=f'{state.owner_token}/orphan-{state.revision}',
                           reason=f'Orphaned CLI worker during {state.status.value}. '
                                  'Reconcile processes and effects before resuming.')
    except ConcurrentWrite:
        # An explicit operator transition won the revision race.
        return


def inspect_idle(root, controller, task_id):
    """Fallback if the monitor also died. Never wait for an active worker."""
    path = lock_path(root, task_id)
    if not path.exists():
        return
    with path.open('r+b') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        detect_orphan(controller, task_id)


@contextmanager
def monitor(root, task_id, attempt):
    """Start before claiming. Only this worker holds the pipe's write end."""
    command = [sys.executable, '-m', 'foundry.worker_monitor', str(root), task_id, str(attempt)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as child:
        if child.stdout.readline() != b'ready\n':
            raise RuntimeError('Worker monitor failed to start')
        try:
            yield
        finally:
            # A normal unwind occurs under the task lock. Never wait for a
            # monitor trying to acquire the same lock on this path.
            child.communicate(b'done')


def _watch(root, task_id, attempt):
    with lock_path(root, task_id).open('r+b') as stream:
        print('ready', flush=True)
        if sys.stdin.buffer.read(1):
            return
        # EOF can precede release of the worker's lock during process exit.
        fcntl.flock(stream, fcntl.LOCK_EX)
        controller = TaskController(SQLiteSessionStore(root / 'events.db'))
        detect_orphan(controller, task_id, attempt)


if __name__ == '__main__':
    _watch(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
