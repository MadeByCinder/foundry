"""Event-sourced task transitions. No model, command execution, or provider imports."""

from dataclasses import asdict, dataclass, replace
from enum import Enum
import json
from typing import Any
from uuid import uuid4

from ..contracts import CheckOutcome, Evidence, SessionEvent, TaskSpec
from ..errors import ConcurrentWrite, EventConflict
from ..ports import SessionStore


class TransitionRejected(ValueError):
    """The requested transition is invalid for the current task."""


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    VERIFICATION = "verification"
    BLOCKED = "blocked"
    COMPLETED = "completed"


@dataclass(frozen=True)
class TaskState:
    revision: int
    spec: TaskSpec
    check_versions: tuple[tuple[str, str], ...]
    max_attempts: int
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    worker_id: str | None = None
    owner_token: str | None = None
    source_snapshot: str | None = None
    evidence: tuple[Evidence, ...] = ()
    reason: str | None = None
    needs_reconciliation: bool = False
    reconciliation_ref: str | None = None


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _spec(raw: dict) -> TaskSpec:
    return TaskSpec(raw["task_id"], raw["requirement_version"], raw["instructions"],
                    tuple(raw["required_check_ids"]))


def _evidence(raw: dict) -> Evidence:
    return Evidence(**{**raw, "outcome": CheckOutcome(raw["outcome"])})


def _decode(raw: dict, revision: int) -> TaskState:
    return TaskState(**{**raw, "revision": revision, "spec": _spec(raw["spec"]),
                        "status": TaskStatus(raw["status"]),
                        "check_versions": tuple(tuple(pair) for pair in raw["check_versions"]),
                        "evidence": tuple(_evidence(item) for item in raw["evidence"])})


def _checks(spec: TaskSpec, versions: dict) -> tuple[tuple[str, str], ...]:
    if not isinstance(versions, dict) or set(versions) != set(spec.required_check_ids):
        raise ValueError("Pin exactly the required check IDs and their versions")
    for value in versions.values():
        _text(value, "check version")
    return tuple(sorted(versions.items()))


class TaskController:
    """Trusted control-plane API; do not expose directly as an agent tool.

    One session per task. Commands are atomically persisted with their resulting
    state. expected_revision fences stale clients. Identical command retries
    return their original receipt, which may be older than current get() state.
    """

    def __init__(self, store: SessionStore):
        self.store = store

    @staticmethod
    def _session(task_id: str) -> str:
        return "foundry.task/" + _text(task_id, "task_id")

    def _history(self, task_id: str):
        rows = self.store.read(self._session(task_id))
        for row in rows:
            body = json.loads(row.event.payload_json)
            if row.event.kind != "task.transition" or body.get("schema_version") != 1:
                raise ValueError("Unsupported task history; refusing to interpret it")
        return rows

    def get(self, task_id: str) -> TaskState:
        rows = self._history(task_id)
        if not rows:
            raise KeyError(task_id)
        return _decode(json.loads(rows[-1].event.payload_json)["state"], rows[-1].sequence)

    def create(self, spec: TaskSpec, check_versions: dict[str, str], *,
               command_id: str, max_attempts: int = 3) -> TaskState:
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        _checks(spec, check_versions)
        return self.command(spec.task_id, command_id=command_id, expected_revision=0,
                            action="create", spec=asdict(spec), check_versions=check_versions,
                            max_attempts=max_attempts)

    def command(self, task_id: str, *, command_id: str, expected_revision: int,
                action: str, **arguments) -> TaskState:
        _text(command_id, "command_id")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("expected_revision must be a nonnegative integer")
        # Own a canonical copy, immune to caller mutation during processing.
        request = json.loads(json.dumps({"action": action, "arguments": arguments,
                                         "expected_revision": expected_revision}, allow_nan=False))
        rows = self._history(task_id)
        for row in rows:
            if row.event.operation_id == command_id:
                body = json.loads(row.event.payload_json)
                if body["request"] != request:
                    raise EventConflict("Command ID already belongs to different input")
                return _decode(body["state"], row.sequence)
        revision = rows[-1].sequence if rows else 0
        if revision != expected_revision:
            raise ConcurrentWrite("Task changed; reload its current revision")
        if action == "revise":
            proposed = request["arguments"].get("spec", {}).get("requirement_version")
            previous = {json.loads(row.event.payload_json)["state"]["spec"]["requirement_version"]
                        for row in rows}
            if proposed in previous:
                raise ValueError("Requirement version was already used; allocate a fresh version")
        state = (_decode(json.loads(rows[-1].event.payload_json)["state"], revision)
                 if rows else None)
        result = self._transition(task_id, state, action, request["arguments"], command_id)
        result = replace(result, revision=revision + 1)
        body = {"schema_version": 1, "request": request, "state": asdict(result)}
        event = SessionEvent(str(uuid4()), self._session(task_id), command_id,
                             "task.transition", json.dumps(body, sort_keys=True, allow_nan=False))
        self.store.append(event, expected_sequence=revision)
        return result

    @staticmethod
    def _owned(state: TaskState, args: dict, status: TaskStatus) -> None:
        if state.status != status:
            raise TransitionRejected(f"Expected {status.value}, got {state.status.value}")
        if not state.owner_token or args.get("owner_token") != state.owner_token:
            raise TransitionRejected("Worker no longer owns this attempt")

    def _transition(self, task_id: str, state: TaskState | None, action: str,
                    args: dict, command_id: str) -> TaskState:
        fields = {
            "create": {"spec", "check_versions", "max_attempts"},
            "claim": {"worker_id"},
            "submit": {"owner_token", "source_snapshot"},
            "verify": {"owner_token", "evidence"},
            "interrupt": {"reason"},
            "resume": {"reconciliation_ref"},
            "revise": {"spec", "check_versions", "reason"},
        }
        if action not in fields or set(args) != fields[action]:
            raise ValueError("Unknown action or unexpected/missing arguments")
        if action == "create":
            if state is not None:
                raise TransitionRejected("Task already exists")
            spec = _spec(args["spec"])
            if spec.task_id != task_id:
                raise ValueError("Task identity mismatch")
            if type(args["max_attempts"]) is not int or args["max_attempts"] < 1:
                raise ValueError("max_attempts must be a positive integer")
            return TaskState(0, spec, _checks(spec, args["check_versions"]), args["max_attempts"])
        if state is None:
            raise KeyError(task_id)
        if action == "claim":
            if state.status != TaskStatus.PENDING:
                raise TransitionRejected("Only a pending task can be claimed")
            worker = _text(args["worker_id"], "worker_id")
            if state.attempts >= state.max_attempts:
                return replace(state, status=TaskStatus.BLOCKED, reason="Attempt budget exhausted")
            return replace(state, status=TaskStatus.RUNNING, attempts=state.attempts + 1,
                           worker_id=worker, owner_token=command_id, reason=None)
        if action == "submit":
            self._owned(state, args, TaskStatus.RUNNING)
            snapshot = _text(args["source_snapshot"], "source_snapshot")
            return replace(state, status=TaskStatus.VERIFICATION,
                           source_snapshot=snapshot, evidence=())
        if action == "verify":
            self._owned(state, args, TaskStatus.VERIFICATION)
            if not isinstance(args["evidence"], list):
                raise ValueError("Evidence must be a list of serialized Evidence records")
            evidence = tuple(_evidence(raw) for raw in args["evidence"])
            required = dict(state.check_versions)
            seen = set()
            for item in evidence:
                if item.check_id in seen:
                    raise ValueError("Duplicate check evidence is ambiguous")
                seen.add(item.check_id)
                if (item.task_id != state.spec.task_id
                    or item.requirement_version != state.spec.requirement_version
                    or item.source_snapshot != state.source_snapshot
                    or required.get(item.check_id) != item.check_version):
                    raise ValueError("Evidence does not match this task, snapshot, or check contract")
            passed = seen == set(required) and all(e.outcome == CheckOutcome.PASSED for e in evidence)
            return replace(state, status=TaskStatus.COMPLETED if passed else TaskStatus.BLOCKED,
                           evidence=evidence, worker_id=None, owner_token=None,
                           reason=None if passed else "Required verification missing or not passed")
        if action == "interrupt":
            if state.status not in (TaskStatus.RUNNING, TaskStatus.VERIFICATION):
                raise TransitionRejected("Only active work can be interrupted")
            reason = _text(args["reason"], "reason")
            return replace(state, status=TaskStatus.BLOCKED, reason=reason,
                           worker_id=None, owner_token=None, needs_reconciliation=True)
        if action == "resume":
            if state.status != TaskStatus.BLOCKED:
                raise TransitionRejected("Only blocked work can be resumed")
            if state.attempts >= state.max_attempts:
                raise TransitionRejected("Attempt budget exhausted; task remains blocked")
            reference = args["reconciliation_ref"]
            if state.needs_reconciliation:
                _text(reference, "reconciliation_ref")
            elif reference is not None:
                _text(reference, "reconciliation_ref")
            return replace(state, status=TaskStatus.PENDING, worker_id=None, owner_token=None,
                           source_snapshot=None, evidence=(), reason=None,
                           needs_reconciliation=False, reconciliation_ref=reference)
        # Explicit approved requirement revision. Never silently revise active work.
        if state.status in (TaskStatus.RUNNING, TaskStatus.VERIFICATION) or state.needs_reconciliation:
            raise TransitionRejected("Stop and reconcile active work before revising requirements")
        spec = _spec(args["spec"])
        if spec.task_id != task_id or spec.requirement_version == state.spec.requirement_version:
            raise ValueError("Revision must preserve task ID and use a new requirement version")
        reason = _text(args["reason"], "reason")
        return replace(state, spec=spec, check_versions=_checks(spec, args["check_versions"]),
                       status=TaskStatus.PENDING, source_snapshot=None, evidence=(),
                       worker_id=None, owner_token=None, reason=reason)
