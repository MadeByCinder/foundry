"""Codex app-server adapter with persisted identities and conservative retries."""

from dataclasses import asdict
import json
import re
from pathlib import Path
import threading
import time
from uuid import uuid4

from ..contracts import RunProposal, SessionEvent, TaskSpec
from ..errors import EventConflict, RuntimeIncomplete
from ..ports import SessionStore, WorkspaceProvider
from .stdio import StdioClient, TransportError


def codex_command(executable='codex', *, disabled_mcp_servers=()):
    """Explicit launcher for the tested local CLI; authentication remains host-owned.

    Supply every configured MCP server name to disable external connectors. CLI
    config is inherited otherwise; this helper is not an isolation boundary.
    """
    command = [executable, '-c', 'notify=[]', '-c', 'web_search="disabled"']
    for name in disabled_mcp_servers:
        # This CLI splits override paths literally; quoted segments are not TOML keys.
        if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            raise ValueError('MCP server name cannot be safely expressed as a CLI override')
        command += ['-c', f'mcp_servers.{name}.enabled=false']
    for feature in ('apps', 'plugins', 'multi_agent', 'hooks', 'computer_use',
                    'browser_use', 'image_generation'):
        command += ['--disable', feature]
    return (*command, 'app-server', '--listen', 'stdio://')


class CodexRuntime:
    """Trusted synchronous adapter. One durable session ID per execution attempt.

    An identical completed call returns its receipt. Every other retry refuses to
    send new work. Resume requires explicit reconciliation and a terminal saved turn.
    Runtime success proposes a snapshot; it never supplies verification evidence.
    """

    def __init__(self, store: SessionStore, workspaces: WorkspaceProvider, *, command,
                 model: str | None = None, turn_timeout=180.0, request_timeout=30.0,
                 sandbox='workspace-write', on_event=None):
        if sandbox not in ('workspace-write', 'read-only'):
            raise ValueError('Only restricted sandbox modes are supported')
        if turn_timeout <= 0 or request_timeout <= 0 or not command:
            raise ValueError('Positive deadlines and an explicit launch command are required')
        self.store = store
        self.workspaces = workspaces
        self.command = tuple(command)
        self.model = model
        self.turn_timeout = turn_timeout
        self.request_timeout = request_timeout
        self.sandbox = sandbox
        self.on_event = on_event

    @staticmethod
    def _session(session_id):
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError('Runtime session ID must be nonempty')
        return 'foundry.runtime/' + session_id

    def _history(self, session_id):
        rows = self.store.read(self._session(session_id))
        for row in rows:
            body = json.loads(row.event.payload_json)
            if body.get('version') != 1 or row.event.kind not in ('runtime.state', 'runtime.event'):
                raise ValueError('Unsupported runtime history')
        return rows

    def get(self, session_id):
        rows = self._history(session_id)
        for row in reversed(rows):
            if row.event.kind == 'runtime.state':
                return json.loads(row.event.payload_json)['state']
        raise KeyError(session_id)

    def _append(self, session_id, kind, body, sequence):
        return self.store.append(SessionEvent(str(uuid4()), self._session(session_id),
            str(uuid4()), kind, json.dumps({'version': 1, **body}, sort_keys=True)),
            expected_sequence=sequence)

    def _client(self, cwd):
        return StdioClient(self.command, cwd, request_timeout=self.request_timeout)

    def _thread_params(self, cwd):
        params = {'cwd': cwd, 'sandbox': self.sandbox, 'approvalPolicy': 'on-request',
                  'approvalsReviewer': 'user'}
        if self.model is not None:
            params['model'] = self.model
        return params

    def _policy(self, cwd):
        if self.sandbox == 'read-only':
            return {'type': 'readOnly', 'networkAccess': False}
        return {'type': 'workspaceWrite', 'writableRoots': [cwd], 'networkAccess': False,
                'excludeSlashTmp': True, 'excludeTmpdirEnvVar': True}

    def _validate_thread(self, result, cwd):
        sandbox = result.get('sandbox', {})
        expected = 'readOnly' if self.sandbox == 'read-only' else 'workspaceWrite'
        if (result.get('cwd') != cwd or sandbox.get('type') != expected
            or sandbox.get('networkAccess', False) is not False
            or result.get('approvalPolicy') != 'on-request'
            or result.get('approvalsReviewer') != 'user'):
            raise TransportError('Runtime did not accept the requested execution policy')
        if self.model is not None and result.get('model') != self.model:
            raise TransportError('Runtime selected a different model than requested')
        if not result.get('thread', {}).get('id'):
            raise TransportError('Runtime omitted thread identity')

    @staticmethod
    def _public_event(message, thread_id, turn_id):
        """Allowlist metadata, never arbitrary items, raw responses, or reasoning."""
        method = message.get('method')
        params = message.get('params', {})
        if params.get('threadId') != thread_id:
            return None
        if method in ('turn/started', 'turn/completed'):
            turn = params.get('turn', {})
            if turn.get('id') != turn_id:
                return None
            return {'method': method, 'thread_id': thread_id, 'turn_id': turn_id,
                    'status': turn.get('status')}
        if params.get('turnId') != turn_id:
            return None
        if method == 'thread/tokenUsage/updated':
            usage = params.get('tokenUsage')
            total = usage.get('total') if isinstance(usage, dict) else None
            if isinstance(total, dict) and type(total.get('totalTokens')) is int:
                fields = ('inputTokens', 'cachedInputTokens', 'outputTokens',
                          'reasoningOutputTokens', 'totalTokens')
                return {'method': method, 'thread_id': thread_id, 'turn_id': turn_id,
                        'usage': {k: total[k] for k in fields
                                  if type(total.get(k)) is int and total[k] >= 0}}
        if method == 'foundry/requestDeclined':
            return {'method': method, 'thread_id': thread_id, 'turn_id': turn_id}
        if method in ('item/started', 'item/completed'):
            item = params.get('item', {})
            if item.get('type') in ('commandExecution', 'fileChange', 'agentMessage'):
                return {'method': method, 'thread_id': thread_id, 'turn_id': turn_id,
                        'item_id': item.get('id'), 'item_type': item['type'],
                        'status': item.get('status'), 'exit_code': item.get('exitCode')}
        return None

    def execute(self, task: TaskSpec, workspace_id: str, session_id: str, *,
                cancellation: threading.Event | None = None) -> RunProposal:
        return self._execute(task, workspace_id, session_id, cancellation=cancellation)

    def resume(self, task: TaskSpec, workspace_id: str, session_id: str, *,
               previous_session_id: str, reconciliation_ref: str,
               cancellation: threading.Event | None = None) -> RunProposal:
        if not reconciliation_ref or not reconciliation_ref.strip():
            raise ValueError('A host reconciliation reference is required')
        if session_id == previous_session_id:
            raise ValueError('Resume needs a new execution session ID')
        previous = self.get(previous_session_id)
        request = previous['request']
        if request['task'] != json.loads(json.dumps(asdict(task))) or request['workspace_id'] != workspace_id:
            raise ValueError('Resume must preserve task, requirements, and workspace identity')
        # Receipt retries must not reconnect or send inference a second time.
        if not self._history(session_id):
            inspection = self.inspect(previous_session_id)
            if (inspection['turn_status'] not in ('completed', 'failed', 'interrupted')
                or inspection.get('thread_status') == 'active'):
                raise RuntimeIncomplete(previous_session_id, 'uncertain')
        return self._execute(task, workspace_id, session_id, cancellation=cancellation,
                             previous_session_id=previous_session_id,
                             reconciliation_ref=reconciliation_ref,
                             thread_id=previous.get('thread_id'))

    def _execute(self, task, workspace_id, session_id, *, cancellation=None,
                 previous_session_id=None, reconciliation_ref=None, thread_id=None):
        request = json.loads(json.dumps({'task': asdict(task), 'workspace_id': workspace_id,
            'model': self.model, 'sandbox': self.sandbox, 'command': self.command,
            'turn_timeout': self.turn_timeout, 'request_timeout': self.request_timeout,
            'previous_session_id': previous_session_id, 'reconciliation_ref': reconciliation_ref}))
        rows = self._history(session_id)
        if rows:
            state = self.get(session_id)
            if state['request'] != request:
                raise EventConflict('Runtime session ID belongs to different input')
            if state['status'] == 'completed':
                return RunProposal(task.task_id, state['snapshot'], state['summary'])
            raise RuntimeIncomplete(session_id, state['status'])
        cwd = str(Path(self.workspaces.reopen(workspace_id)).resolve())
        state = {'request': request, 'status': 'starting', 'thread_id': thread_id,
                 'turn_id': None, 'shutdown_confirmed': False, 'snapshot': None, 'summary': ''}
        sequence = self._append(session_id, 'runtime.state', {'state': state}, 0)
        def save(status):
            nonlocal sequence
            state['status'] = status
            sequence = self._append(session_id, 'runtime.state', {'state': state}, sequence)
        client = None
        terminal = None
        try:
            if cancellation is not None and cancellation.is_set():
                raise RuntimeIncomplete(session_id, 'interrupted')
            client = self._client(cwd)
            info = client.initialize()
            # Runtime version is public metadata; no auth/config payload is retained.
            state['runtime_version'] = info.get('userAgent', '')
            params = self._thread_params(cwd)
            if thread_id:
                params.update(threadId=thread_id, excludeTurns=True)
                result = client.rpc('thread/resume', params)
                if result['thread']['id'] != thread_id:
                    raise TransportError('Resume returned a different thread')
            else:
                result = client.rpc('thread/start', params)
            self._validate_thread(result, cwd)
            state['thread_id'] = result['thread']['id']
            state['model'] = result['model']
            save('thread_ready')
            # Record intent before a non-idempotent request; no automatic write retries.
            save('turn_starting')
            result = client.rpc('turn/start', {'threadId': state['thread_id'],
                'input': [{'type': 'text', 'text': task.instructions}], 'cwd': cwd,
                'sandboxPolicy': self._policy(cwd), 'approvalPolicy': 'on-request',
                'approvalsReviewer': 'user', 'summary': 'none'})
            state['turn_id'] = result['turn']['id']
            if not state['turn_id']:
                raise TransportError('Missing turn identity')
            save('running')
            deadline = time.monotonic() + self.turn_timeout
            interrupted = False
            while terminal is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Runtime turn deadline exceeded')
                if cancellation is not None and cancellation.is_set() and not interrupted:
                    save('interrupting')
                    client.rpc('turn/interrupt', {'threadId': state['thread_id'],
                                                 'turnId': state['turn_id']})
                    interrupted = True
                    deadline = min(deadline, time.monotonic() + self.request_timeout)
                try:
                    message = client.next_notification(timeout=min(0.2, remaining))
                except TimeoutError:
                    continue
                public = self._public_event(message, state['thread_id'], state['turn_id'])
                if public is None:
                    continue
                sequence = self._append(session_id, 'runtime.event', {'event': public}, sequence)
                if self.on_event:
                    self.on_event(dict(public))
                if public['method'] == 'item/completed' and public['item_type'] == 'agentMessage':
                    state['summary'] = message['params']['item'].get('text', '')
                if public['method'] == 'turn/completed':
                    terminal = public['status']
                    if terminal not in ('completed', 'interrupted', 'failed'):
                        raise TransportError('Unknown terminal status')
            save('turn_' + terminal)
            state['shutdown_confirmed'] = client.close()
            if not state['shutdown_confirmed']:
                raise TransportError('Runtime shutdown could not be confirmed')
            if terminal != 'completed':
                raise RuntimeIncomplete(session_id, terminal)
            # Never capture source while the owned runtime is still alive.
            state['snapshot'] = self.workspaces.snapshot(workspace_id)
            save('completed')
            return RunProposal(task.task_id, state['snapshot'], state['summary'])
        except BaseException as exc:
            if client is not None:
                state['shutdown_confirmed'] = client.close()
            state['failure_type'] = type(exc).__name__
            status = exc.status if isinstance(exc, RuntimeIncomplete) else 'uncertain'
            save(status)
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise RuntimeIncomplete(session_id, status) from exc

    def inspect(self, session_id: str) -> dict:
        """Read the saved runtime turn without starting/resuming inference.

        A missing turn identity or stale inProgress result stays uncertain. The
        host must also reconcile processes and external effects before resume.
        """
        state = self.get(session_id)
        result = {'session_id': session_id, 'thread_id': state['thread_id'],
                  'turn_id': state['turn_id'], 'turn_status': 'unknown'}
        if not state['thread_id'] or not state['turn_id']:
            return result
        cwd = self.workspaces.reopen(state['request']['workspace_id'])
        client = self._client(cwd)
        try:
            client.initialize()
            thread = client.rpc('thread/read', {'threadId': state['thread_id']})['thread']
            result['thread_status'] = thread['status']['type']
            cursor = None
            for _ in range(100):
                params = {'threadId': state['thread_id'], 'limit': 100}
                if cursor is not None:
                    params['cursor'] = cursor
                page = client.rpc('thread/turns/list', params)
                for turn in page['data']:
                    if turn['id'] == state['turn_id']:
                        result['turn_status'] = turn['status']
                        return result
                cursor = page.get('nextCursor')
                if cursor is None:
                    break
            return result
        finally:
            client.close()
