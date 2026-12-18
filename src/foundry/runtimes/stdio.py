"""Bounded, single-client JSONL transport for a locally owned app-server process."""

from collections import deque
import json
import os
import queue
import signal
import subprocess
import threading
import time


class TransportError(RuntimeError):
    """The request outcome may be uncertain; never retry writes automatically."""


class RpcError(TransportError):
    def __init__(self, code):
        self.code = code
        super().__init__(f'App-server rejected request (code {code})')


class StdioClient:
    """One calling thread; no raw protocol or stderr is logged.

    Server requests are refused. Notifications received before an RPC reply remain
    queued, including a terminal event that precedes the turn/start response.
    """

    def __init__(self, command, cwd, *, request_timeout=30.0, max_message_bytes=8*1024*1024):
        self.timeout = request_timeout
        self.max_message_bytes = max_message_bytes
        self.messages = queue.Queue(maxsize=256)
        self.notifications = deque()
        self.counter = 0
        self.closed = False
        self.shutdown_confirmed = False
        self.stop_reader = threading.Event()
        self.process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _put(self, value):
        while not self.stop_reader.is_set():
            try:
                self.messages.put(value, timeout=0.1)
                return
            except queue.Full:
                continue

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(self.max_message_bytes + 1)
                if not line:
                    self._put(TransportError('App-server disconnected'))
                    return
                if len(line) > self.max_message_bytes or not line.endswith(b'\n'):
                    self._put(TransportError('Invalid or oversized protocol frame'))
                    return
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError('Protocol message must be an object')
                self._put(message)
        except (ValueError, OSError):
            self._put(TransportError('Invalid app-server stream'))

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message, allow_nan=False).encode() + b'\n')
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise TransportError('App-server write failed; outcome uncertain') from exc

    def _receive(self, timeout):
        try:
            message = self.messages.get(timeout=max(0, timeout))
        except queue.Empty as exc:
            raise TimeoutError('App-server response deadline exceeded') from exc
        if isinstance(message, Exception):
            raise message
        return message

    def _server_request(self, message):
        method = message['method']
        if method in ('item/commandExecution/requestApproval', 'item/fileChange/requestApproval'):
            response = {'result': {'decision': 'decline'}}
        elif method == 'item/permissions/requestApproval':
            response = {'result': {'permissions': {}, 'scope': 'turn'}}
        else:
            response = {'error': {'code': -32601, 'message': 'Unsupported client request'}}
        self.send({'id': message['id'], **response})
        # Only routing metadata leaves this transport; never persist command arguments.
        return {'method': 'foundry/requestDeclined', 'params': {
            k: message.get('params', {}).get(k) for k in ('threadId', 'turnId', 'itemId')
        }}

    def rpc(self, method, params, *, timeout=None):
        self.counter += 1
        request_id = self.counter
        self.send({'id': request_id, 'method': method, 'params': params})
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('App-server response deadline exceeded')
            message = self._receive(deadline - time.monotonic())
            if 'method' in message:
                if 'id' in message:
                    message = self._server_request(message)
                self.notifications.append(message)
                if len(self.notifications) > 1024:
                    raise TransportError('Notification backlog exceeded')
            elif message.get('id') == request_id:
                if 'error' in message:
                    raise RpcError(message['error'].get('code'))
                if 'result' not in message:
                    raise TransportError('Missing RPC result')
                return message['result']
            else:
                raise TransportError('Unexpected RPC response identity')

    def next_notification(self, timeout=0.2):
        if self.notifications:
            return self.notifications.popleft()
        message = self._receive(timeout)
        if 'method' not in message:
            raise TransportError('Unexpected response outside request')
        if 'id' in message:
            return self._server_request(message)
        return message

    def initialize(self):
        result = self.rpc('initialize', {'clientInfo': {
            'name': 'foundry', 'title': 'Foundry', 'version': '0.1.0'}})
        self.send({'method': 'initialized', 'params': {}})
        return result

    def close(self):
        if self.closed:
            return self.shutdown_confirmed
        self.closed = True
        group_signaled = True
        # Signal only the process group allocated by this live client, never a
        # PID loaded from durable records. Detached descendants need reconciliation.
        try:
            os.killpg(self.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            group_signaled = False
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                group_signaled = False
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            group_signaled = False
        self.shutdown_confirmed = group_signaled and self.process.poll() is not None
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.stop_reader.set()
        self.reader.join(timeout=0.5)
        # A detached child may retain stdout; don't block on its reader lock.
        if not self.reader.is_alive():
            self.process.stdout.close()
        return self.shutdown_confirmed
