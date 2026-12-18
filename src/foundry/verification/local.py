"""Pinned local acceptance checks against independently restored source snapshots."""

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import tempfile
from uuid import uuid4

from ..contracts import CheckOutcome, CheckSpec, Evidence, TaskSpec, VerificationReport, SessionEvent
from ..errors import EventConflict, VerificationIncomplete
from ..ports import SessionStore, WorkspaceProvider
from .artifacts import ArtifactStore, digest_file
from .process import run_command


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def pin_check(check_id: str, argv, *, tool_version: str, timeout_seconds=30.0,
              environment=None, trusted_files=(), skip_reason=None) -> CheckSpec:
    """Create this host-approved definition before pinning controller check versions."""
    argv = tuple(argv)
    if not argv or not Path(argv[0]).is_absolute():
        raise ValueError('Use an absolute executable path')
    executable = str(Path(argv[0]).resolve(strict=True))
    files = tuple(sorted((str(Path(path).resolve(strict=True)), digest_file(path)) for path in trusted_files))
    return CheckSpec(check_id, (executable, *argv[1:]), tool_version, digest_file(executable),
                     float(timeout_seconds), tuple(sorted((environment or {}).items())), files, skip_reason)


class LocalVerifier:
    """Trusted checks only: no filesystem, credential, or network security sandbox.

    A finished receipt is reusable. An unfinished run is never automatically replayed.
    Independent workspace restoration prevents one check contaminating another.
    """

    def __init__(self, store: SessionStore, workspaces: WorkspaceProvider, artifacts: ArtifactStore):
        self.store = store
        self.workspaces = workspaces
        self.artifacts = artifacts

    @staticmethod
    def _session(run_id):
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError('Verification run ID is required')
        return 'foundry.verification/' + run_id

    def _append(self, run_id, kind, body, sequence):
        return self.store.append(SessionEvent(str(uuid4()), self._session(run_id), str(uuid4()),
            kind, _json({'version': 1, **body}).decode()), expected_sequence=sequence)

    def _provenance(self, task, source_snapshot, runtime_session_id):
        if runtime_session_id is None:
            return {'origin': 'provided_snapshot'}
        rows = self.store.read('foundry.runtime/' + runtime_session_id)
        state_rows = [row for row in rows if row.event.kind == 'runtime.state']
        if not state_rows:
            raise ValueError('Unknown runtime provenance')
        row = state_rows[-1]
        body = json.loads(row.event.payload_json)
        state = body['state']
        if (body.get('version') != 1 or state['status'] != 'completed'
            or state['snapshot'] != source_snapshot
            or state['request']['task'] != json.loads(_json(asdict(task)))):
            raise ValueError('Runtime provenance does not match the task and snapshot')
        return {'origin': 'runtime', 'session_id': runtime_session_id,
                'event_id': row.event.event_id, 'sequence': row.sequence,
                **{key: state.get(key) for key in ('runtime_version', 'model', 'thread_id', 'turn_id',
                                                  'shutdown_confirmed')}}

    @staticmethod
    def _inputs_match(check):
        if digest_file(check.argv[0]) != check.executable_sha256:
            raise ValueError('Executable changed since check definition was pinned')
        for path, expected in check.trusted_files:
            if digest_file(path) != expected:
                raise ValueError('Acceptance input changed since pinning')

    @staticmethod
    def _safe_links(root):
        for directory, dirs, files in os.walk(root, followlinks=False):
            for name in (*dirs, *files):
                path = Path(directory) / name
                if path.is_symlink():
                    target = path.resolve()
                    if not target.is_relative_to(root) or '.git' in target.relative_to(root).parts:
                        raise ValueError('Snapshot has a symlink outside its restored source')

    def verify(self, task: TaskSpec, source_snapshot: str, *, check_versions: dict[str, str],
               checks: tuple[CheckSpec, ...], run_id: str, runtime_session_id: str | None = None,
               cancellation=None) -> VerificationReport:
        if set(check_versions) != set(task.required_check_ids) or any(not value for value in check_versions.values()):
            raise ValueError('Pin every required check version')
        supplied = {check.check_id: check for check in checks}
        if len(supplied) != len(checks) or set(supplied) - set(task.required_check_ids):
            raise ValueError('Unexpected or duplicate check definition')
        for check_id, check in supplied.items():
            if check.version != check_versions[check_id]:
                raise ValueError('Check configuration does not match its approved version')
        request = json.loads(_json({'task': asdict(task), 'source_snapshot': source_snapshot,
            'check_versions': check_versions, 'checks': {key: asdict(value) for key, value in supplied.items()},
            'runtime_session_id': runtime_session_id}))
        rows = self.store.read(self._session(run_id))
        if rows:
            for row in rows:
                if json.loads(row.event.payload_json).get('version') != 1:
                    raise ValueError('Unknown verification event version')
            first = json.loads(rows[0].event.payload_json)
            if rows[0].event.kind != 'verification.started' or first['request'] != request:
                raise EventConflict('Verification run ID already belongs to different input')
            if rows[-1].event.kind == 'verification.finished':
                return self.load_report(run_id, json.loads(rows[-1].event.payload_json)['manifest_uri'])
            raise VerificationIncomplete('Unfinished verification; reconcile before a new run ID')
        provenance = self._provenance(task, source_snapshot, runtime_session_id)
        sequence = self._append(run_id, 'verification.started', {'request': request}, 0)
        results = []
        uncertain = False
        for check_id in task.required_check_ids:
            check = supplied.get(check_id)
            result = {'check_id': check_id, 'check_version': check_versions[check_id],
                      'outcome': CheckOutcome.SKIPPED.value, 'reason': None, 'workspace_id': None,
                      'exit_code': None, 'needs_reconciliation': False}
            if uncertain:
                result['reason'] = 'prior_check_uncertain'
            elif cancellation is not None and cancellation.is_set():
                result.update(reason='cancelled_before_check', needs_reconciliation=True)
            elif check is None:
                result['reason'] = 'missing_check_definition'
            elif check.skip_reason:
                result['reason'] = check.skip_reason
            else:
                # All execution-affecting intent is durable before restoration or launch.
                sequence = self._append(run_id, 'verification.check_started', {'check_id': check_id}, sequence)
                result = self._run_check(run_id, task, source_snapshot, check, cancellation)
            uncertain = uncertain or result['needs_reconciliation']
            result.update(task_id=task.task_id, requirement_version=task.requirement_version,
                          source_snapshot=source_snapshot)
            result_uri = self.artifacts.put(_json(result))
            sequence = self._append(run_id, 'verification.check_finished',
                                    {'check_id': check_id, 'result_uri': result_uri}, sequence)
            results.append(result_uri)
        manifest = {'schema_version': 1, 'run_id': run_id, 'task': asdict(task),
                    'source_snapshot': source_snapshot, 'check_versions': check_versions,
                    'checks': request['checks'], 'results': results, 'needs_reconciliation': uncertain,
                    'runtime': provenance, 'executor': {'name': 'foundry.local-verifier', 'version': 1,
                    'python': platform.python_version(), 'platform': platform.platform(),
                    'environment_base': {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C',
                                         'PYTHONDONTWRITEBYTECODE': '1'},
                    'output_limit_per_stream': 65536, 'isolation': 'none; trusted local checks only'},
                    'completed_at': datetime.now(timezone.utc).isoformat()}
        manifest_uri = self.artifacts.put(_json(manifest))
        self._append(run_id, 'verification.finished', {'manifest_uri': manifest_uri}, sequence)
        return self.load_report(run_id, manifest_uri)

    def _run_check(self, run_id, task, snapshot, check, cancellation):
        result = {'check_id': check.check_id, 'check_version': check.version,
                  'outcome': CheckOutcome.ERROR.value, 'reason': None, 'workspace_id': None,
                  'exit_code': None, 'needs_reconciliation': False,
                  'started_at': datetime.now(timezone.utc).isoformat()}
        workspace = None
        scratch = None
        execution_started = False
        execution_finished = False
        try:
            self._inputs_match(check)
            operation = 'verification/' + hashlib.sha256(_json([run_id, check.check_id])).hexdigest()
            workspace = self.workspaces.restore(snapshot, operation)
            result['workspace_id'] = workspace
            cwd = Path(self.workspaces.reopen(workspace)).resolve()
            if self.artifacts.root == cwd or cwd in self.artifacts.root.parents:
                raise ValueError('Artifact storage is inside disposable source')
            self._safe_links(cwd)
            if self.workspaces.snapshot(workspace) != snapshot:
                raise ValueError('Restored source does not match the requested snapshot')
            scratch = tempfile.mkdtemp(prefix='foundry-check-')
            environment = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'PYTHONDONTWRITEBYTECODE': '1',
                           **dict(check.environment), 'TMPDIR': scratch}
            result['environment'] = environment
            execution_started = True
            execution = run_command(check.argv, str(cwd), environment, check.timeout_seconds,
                                    cancellation=cancellation)
            execution_finished = True
            stdout, stderr = execution.pop('stdout'), execution.pop('stderr')
            result.update(execution)
            result['stdout_uri'] = self.artifacts.put(stdout)
            result['stderr_uri'] = self.artifacts.put(stderr)
            if not result['needs_reconciliation']:
                self._inputs_match(check)
                self._safe_links(cwd)
                result['post_snapshot'] = self.workspaces.snapshot(workspace)
                if result['post_snapshot'] != snapshot:
                    result['reason'] = result['reason'] or 'source_changed_during_check'
            if not result['reason']:
                result['outcome'] = (CheckOutcome.PASSED if result['exit_code'] == 0 else CheckOutcome.FAILED).value
        except Exception as exc:
            result.update(outcome=CheckOutcome.ERROR.value, reason='check_error', error_type=type(exc).__name__)
            if execution_started and not execution_finished:
                result['needs_reconciliation'] = True
        # Preserve uncertain workspaces for explicit host inspection, not automatic cleanup.
        if workspace is not None and not result['needs_reconciliation']:
            try:
                self.workspaces.cleanup(workspace)
                result['workspace_cleaned'] = True
            except Exception as exc:
                result.update(outcome=CheckOutcome.ERROR.value, reason='cleanup_error',
                              error_type=type(exc).__name__, needs_reconciliation=True)
        if scratch is not None and not result['needs_reconciliation']:
            try:
                shutil.rmtree(scratch)
            except OSError:
                result.update(outcome=CheckOutcome.ERROR.value, reason='scratch_cleanup_error',
                              needs_reconciliation=True)
        result['completed_at'] = datetime.now(timezone.utc).isoformat()
        return result

    def load_report(self, run_id: str, manifest_uri: str) -> VerificationReport:
        """Hash-check the manifest and each result/output before using a receipt."""
        manifest = json.loads(self.artifacts.read(manifest_uri))
        if manifest.get('schema_version') != 1 or manifest['run_id'] != run_id:
            raise ValueError('Manifest identity mismatch')
        rows = self.store.read(self._session(run_id))
        if not rows or rows[0].event.kind != 'verification.started':
            raise ValueError('Manifest has no durable request')
        request = json.loads(rows[0].event.payload_json)['request']
        if any(manifest[key] != request[key] for key in
               ('task', 'source_snapshot', 'check_versions', 'checks')):
            raise ValueError('Manifest does not match its durable request')
        evidence = []
        uncertain = False
        for uri in manifest['results']:
            result = json.loads(self.artifacts.read(uri))
            if (result['task_id'] != manifest['task']['task_id']
                or result['requirement_version'] != manifest['task']['requirement_version']
                or result['source_snapshot'] != manifest['source_snapshot']
                or manifest['check_versions'].get(result['check_id']) != result['check_version']):
                raise ValueError('Result does not match its manifest')
            uncertain = uncertain or result['needs_reconciliation']
            for field in ('stdout_uri', 'stderr_uri'):
                if field in result:
                    self.artifacts.read(result[field])
            evidence.append(Evidence(result['task_id'], result['requirement_version'], result['source_snapshot'],
                result['check_id'], result['check_version'], CheckOutcome(result['outcome']), uri))
        if sorted(e.check_id for e in evidence) != sorted(manifest['task']['required_check_ids']):
            raise ValueError('Manifest does not cover every required check exactly once')
        if uncertain != manifest['needs_reconciliation']:
            raise ValueError('Manifest reconciliation flag does not match results')
        return VerificationReport(run_id, manifest_uri, tuple(evidence), manifest['needs_reconciliation'])
