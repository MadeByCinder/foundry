"""Bounded local command execution. This is not a security sandbox."""

import os
import selectors
import signal
import subprocess
import time


def run_command(argv, cwd, env, timeout, *, cancellation=None, output_limit=65536):
    start = time.monotonic()
    output = {'stdout': bytearray(), 'stderr': bytearray()}
    result = {'exit_code': None, 'reason': None, 'needs_reconciliation': False,
              'output_truncated': False}
    try:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError:
        return {**result, 'reason': 'launch_error', 'stdout': b'', 'stderr': b'', 'duration_seconds': 0.0}
    selector = selectors.DefaultSelector()
    for name, stream in (('stdout', process.stdout), ('stderr', process.stderr)):
        os.set_blocking(stream.fileno(), False)
        selector.register(stream, selectors.EVENT_READ, name)
    try:
        while selector.get_map() or process.poll() is None:
            if cancellation is not None and cancellation.is_set():
                result['reason'] = 'cancelled'
            elif time.monotonic() - start >= timeout:
                result['reason'] = 'timeout'
            if result['reason']:
                result['needs_reconciliation'] = True
                break
            for key, _ in selector.select(timeout=0.05):
                block = os.read(key.fileobj.fileno(), 8192)
                if not block:
                    selector.unregister(key.fileobj)
                    continue
                remaining = output_limit - len(output[key.data])
                output[key.data].extend(block[:max(remaining, 0)])
                if len(block) > remaining:
                    result.update(reason='output_limit', output_truncated=True, needs_reconciliation=True)
                    break
        if result['reason']:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                result['reason'] = 'shutdown_unconfirmed'
        try:
            result['exit_code'] = process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            result.update(reason='shutdown_unconfirmed', needs_reconciliation=True)
        if result['exit_code'] is not None and result['exit_code'] < 0:
            result.update(reason=result['reason'] or 'signal', needs_reconciliation=True)
    finally:
        selector.close()
        # On unexpected host exceptions, stop this live owned group, never a saved PID.
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        process.stdout.close()
        process.stderr.close()
    return {**result, **{name: bytes(value) for name, value in output.items()},
            'duration_seconds': time.monotonic() - start}
