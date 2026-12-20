"""Local, foreground Foundry commands. Only use trusted task files and checks."""

import argparse
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import tomllib
from uuid import uuid4

from .contracts import CheckSpec, SessionEvent, TaskSpec
from .orchestration import TaskController, TaskRunner, TaskStatus, VerificationRunner
from .persistence import SQLiteSessionStore
from .project_cli import add_commands, dispatch_project
from .orchestration.project import PREFIX
from .runtimes import CodexRuntime, codex_command
from .verification import ArtifactStore, LocalVerifier, pin_check
from .workspaces import LocalWorkspaceProvider
from .worker_monitor import detect_orphan, inspect_idle, lock_path, monitor


def _launcher():
    home = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex'))
    path = home / 'config.toml'
    config = tomllib.loads(path.read_text()) if path.exists() else {}
    return codex_command(disabled_mcp_servers=tuple(config.get('mcp_servers', {})))


def _definition(task_id, path):
    data = json.loads(path.read_text())
    model = data.pop('model', None)
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError('model must be a nonempty name')
    repository = str(Path(data.pop('repository')).resolve(strict=True))
    base = data.pop('base_revision')
    maximum = data.pop('max_attempts', 3)
    if type(maximum) is not int or maximum < 1:
        raise ValueError('max_attempts must be a positive integer')
    checks = tuple(pin_check(**item) for item in data.pop('checks'))
    spec = TaskSpec(task_id=task_id, required_check_ids=tuple(c.check_id for c in checks), **data)
    definition = dict(version=1, repository=repository, base_revision=base,
                      max_attempts=maximum, task=asdict(spec), checks=[asdict(c) for c in checks])
    if model is not None:
        definition['model'] = model
    return json.loads(json.dumps(definition))



def _check(raw):
    return CheckSpec(**{**raw, 'argv': tuple(raw['argv']),
                        'environment': tuple(map(tuple, raw['environment'])),
                        'trusted_files': tuple(map(tuple, raw['trusted_files']))})


class Ownership:
    """A second CLI process can revoke the active worker through the controller."""

    def __init__(self, controller, task_id, token):
        self.controller, self.task_id, self.token = controller, task_id, token

    def is_set(self):
        return self.controller.get(self.task_id).owner_token != self.token


def _session(task_id, attempt):
    return f'{task_id}/attempt-{attempt}'


def _evidence(store, verifier, state, attempt):
    number = state.attempts if attempt is None else attempt
    if not 1 <= number <= state.attempts:
        raise ValueError('No such attempt')
    run_id = _session(state.spec.task_id, number)
    rows = store.read('foundry.verification/' + run_id)
    if not rows or rows[-1].event.kind != 'verification.finished':
        raise ValueError('No finished verification receipt for this attempt')
    uri = json.loads(rows[-1].event.payload_json)['manifest_uri']
    report = verifier.load_report(run_id, uri)
    manifest = json.loads(verifier.artifacts.read(uri))
    if manifest['task']['task_id'] != state.spec.task_id or manifest['runtime']['session_id'] != run_id:
        raise ValueError('Receipt belongs to a different task or attempt')
    return dict(manifest_uri=uri, manifest=manifest,
                results=[json.loads(verifier.artifacts.read(e.artifact_uri)) for e in report.evidence])


def _execute(args, store, controller, workspaces, verifier):
    task_id = args.task_id
    key = 'foundry.cli/' + task_id
    rows = store.read(key)
    saved = json.loads(rows[0].event.payload_json) if rows else None
    if args.action == 'submit':
        definition = _definition(task_id, args.file)
        if saved and saved['definition'] != definition:
            raise ValueError('Task ID already has a different submission')
        if not saved:
            if store.read('foundry.task/' + task_id):
                raise ValueError('Task already exists outside this CLI')
            workspace = workspaces.prepare(definition['repository'], definition['base_revision'], key)
            saved = dict(definition=definition, workspace=workspace)
            store.append(SessionEvent(str(uuid4()), key, 'submission', 'cli.submitted',
                                      json.dumps(saved)), expected_sequence=0)
        spec = TaskSpec(**{**definition['task'],
                           'required_check_ids': tuple(definition['task']['required_check_ids'])})
        versions = {c.check_id: c.version for c in map(_check, definition['checks'])}
        controller.create(spec, versions, command_id='create', max_attempts=definition['max_attempts'])
    if not saved or saved['definition']['version'] != 1:
        raise ValueError('No supported CLI submission for this task')
    state = controller.get(task_id)
    checks = tuple(map(_check, saved['definition']['checks']))
    if state.status == TaskStatus.VERIFICATION and args.action == 'resume':
        session = _session(task_id, state.attempts)
        history = store.read('foundry.verification/' + session)
        if not history or history[-1].event.kind != 'verification.finished':
            raise ValueError('No finished receipt. Interrupt and reconcile this attempt first')
        return VerificationRunner(controller, verifier).run(task_id, checks=checks,
            run_id=session, runtime_session_id=session)
    previous = None
    if args.action == 'resume':
        if args.continue_thread:
            if not args.reconciliation_ref:
                raise ValueError('Continuing a thread requires --reconciliation-ref')
            previous = _session(task_id, state.attempts)
        if state.status != TaskStatus.PENDING:
            state = controller.command(task_id, command_id=str(uuid4()),
                expected_revision=state.revision, action='resume',
                reconciliation_ref=args.reconciliation_ref)
    elif state.attempts:
        return state
    if state.status != TaskStatus.PENDING:
        raise ValueError('Expected a pending task')
    workspace = saved['workspace']
    workspaces.reopen(workspace)
    runtime = CodexRuntime(store, workspaces, command=_launcher(), model=saved['definition'].get('model'))
    token = f'attempt-{state.attempts + 1}'
    session = _session(task_id, state.attempts + 1)
    cancellation = Ownership(controller, task_id, token)
    with monitor(store.path.parent, task_id, state.attempts + 1):
        TaskRunner(controller, runtime).run(task_id, workspace, command_id=token,
            worker_id='local-cli', cancellation=cancellation, previous_session_id=previous)
        return VerificationRunner(controller, verifier).run(task_id, checks=checks,
            run_id=session, runtime_session_id=session, cancellation=cancellation)


def dispatch(args):
    root = args.root.expanduser().resolve()
    if any((parent / '.git').exists() for parent in (root, *root.parents)):
        raise ValueError('Choose a state directory outside Git repositories')
    creating = args.action == 'project' and args.operation == 'create'
    if args.action == 'project':
        args.task_id = args.project_id
    elif args.task_id.startswith(PREFIX) and args.action in ('submit', 'resume'):
        raise ValueError('Use project run to advance project tasks')
    if not args.task_id.strip():
        raise ValueError('Task ID is required')
    if not creating and args.action != 'submit' and not (root / 'events.db').is_file():
        raise ValueError('No Foundry state at this root')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = SQLiteSessionStore(root / 'events.db')
    if args.action == 'project':
        return dispatch_project(args, root, store, _execute)
    controller = TaskController(store)
    if args.action in ('status', 'evidence'):
        inspect_idle(root, controller, args.task_id)
    if args.action == 'status':
        result = asdict(controller.get(args.task_id))
        rows = store.read('foundry.cli/' + args.task_id)
        if rows:
            result['workspace_id'] = json.loads(rows[0].event.payload_json)['workspace']
        return result
    if args.action == 'interrupt':
        current = controller.get(args.task_id)
        return asdict(controller.command(args.task_id, command_id=str(uuid4()),
            expected_revision=current.revision, action='interrupt', reason=args.reason))
    workspaces = LocalWorkspaceProvider(root / 'workspaces')
    verifier = LocalVerifier(store, workspaces, ArtifactStore(root / 'artifacts'))
    if args.action == 'evidence':
        return _evidence(store, verifier, controller.get(args.task_id), args.attempt)
    with lock_path(root, args.task_id).open('a+b') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('A worker is still active for this task') from None
        detect_orphan(controller, args.task_id)
        return asdict(_execute(args, store, controller, workspaces, verifier))


def main(argv=None):
    parser = argparse.ArgumentParser(prog='foundry', description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='durable state outside source')
    commands = parser.add_subparsers(dest='action', required=True)
    for name, help_text in (
        ('submit', 'run a trusted JSON task through verification'),
        ('status', 'show current controller state'),
        ('interrupt', 'revoke ownership and request cancellation'),
        ('resume', 'start another attempt in the saved workspace'),
        ('evidence', 'validate and display manifest and check results'),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('task_id')
        if name == 'submit':
            command.add_argument('file', type=Path)
        elif name == 'interrupt':
            command.add_argument('--reason', default='Interrupted by operator')
        elif name == 'resume':
            command.add_argument('--reconciliation-ref')
            command.add_argument('--continue-thread', action='store_true')
        elif name == 'evidence':
            command.add_argument('--attempt', type=int)
    add_commands(commands)
    args = parser.parse_args(argv)
    try:
        result = dispatch(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, sqlite3.Error) as error:
        print(json.dumps(dict(error=str(error), task_id=args.task_id)), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('Interrupted. Inspect task status before resuming.', file=sys.stderr)
        return 130
    print(json.dumps(result, indent=2))
    if args.action == 'project' and args.operation == 'run' and result['status'] == 'blocked':
        return 1
    if args.action in ('submit', 'resume') and result['status'] != 'completed':
        return 1
    return 0
