"""Immutable project plans and deterministic serial scheduling over task records."""

from dataclasses import asdict
import json
import re
from uuid import uuid4

from ..contracts import CheckSpec, SessionEvent, TaskSpec
from ..errors import EventConflict
from ..ports import SessionStore, WorkspaceProvider
from .controller import TaskController, TaskStatus


PREFIX = "project/"


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", value):
        raise ValueError("Use simple project and task names without slashes")
    return value


def ordered(tasks):
    """Pick the first ready task in declaration order, rejecting invalid graphs."""
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("A project needs tasks")
    pending = {}
    for task in tasks:
        name = identifier(task["id"])
        if name in pending:
            raise ValueError("Duplicate task ID")
        deps = task.get("depends_on", [])
        if not isinstance(deps, list) or len(set(deps)) != len(deps):
            raise ValueError("Expected a list of unique dependencies")
        pending[name] = set(map(identifier, deps))
    if any(deps - pending.keys() for deps in pending.values()):
        raise ValueError("Unknown dependency")
    result = []
    while pending:
        ready = next((name for name, deps in pending.items() if not deps & pending.keys()), None)
        if ready is None:
            raise ValueError("Dependency cycle")
        result.append(ready)
        del pending[ready]
    return result


def build_plan(
    project_id,
    *,
    repository,
    base_revision,
    requirement_version,
    requirements,
    tasks,
    integration_checks,
    model=None,
    max_attempts=3,
    pin,
):
    identifier(project_id)
    if not requirements.strip() or not base_revision.strip():
        raise ValueError("Provide requirements and a base revision")
    if model is not None and not model.strip():
        raise ValueError("Invalid model")
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("Invalid attempt limit")
    order = ordered(tasks)
    by_name = {t["id"]: t for t in tasks}
    if not integration_checks:
        raise ValueError("At least one integration check is required")
    steps, checks = [], {}
    for name in order:
        item = by_name[name]
        if set(item) - {"id", "depends_on", "instructions", "checks"}:
            raise ValueError("Unknown project task field")
        if not item["instructions"].strip() or not item["checks"]:
            raise ValueError("Every task requires instructions and checks")
        own = [pin(**raw) for raw in item["checks"]]
        if name == order[-1]:
            own.extend(pin(**raw) for raw in integration_checks)
        for check in own:
            if check.check_id in checks:
                raise ValueError("Check IDs must be unique across the project")
            checks[check.check_id] = asdict(check)
        prompt = f"Project requirements:\n{requirements}\n\nCurrent task ({name}):\n{item['instructions']}"
        spec = TaskSpec(f"{PREFIX}{project_id}/{name}", requirement_version, prompt, tuple(checks))
        steps.append(dict(id=name, depends_on=item.get("depends_on", []), task=asdict(spec)))
    return json.loads(
        json.dumps(
            dict(
                version=1,
                project_id=project_id,
                repository=repository,
                base_revision=base_revision,
                requirement_version=requirement_version,
                requirements=requirements,
                model=model,
                max_attempts=max_attempts,
                steps=steps,
                checks=checks,
            )
        )
    )


def task_spec(step):
    raw = step["task"]
    return TaskSpec(**{**raw, "required_check_ids": tuple(raw["required_check_ids"])})


def checks_for(plan, step) -> tuple[CheckSpec, ...]:
    return tuple(
        CheckSpec(
            **{
                **raw,
                "argv": tuple(raw["argv"]),
                "environment": tuple(map(tuple, raw["environment"])),
                "trusted_files": tuple(map(tuple, raw["trusted_files"])),
            }
        )
        for raw in (plan["checks"][key] for key in step["task"]["required_check_ids"])
    )


class Project:
    def __init__(self, store: SessionStore, project_id: str):
        self.store = store
        self.controller = TaskController(store)
        self.key = "foundry.project/" + identifier(project_id)

    def load(self):
        rows = self.store.read(self.key)
        if not rows:
            raise KeyError("Unknown project")
        record = json.loads(rows[0].event.payload_json)
        if (
            len(rows) != 1
            or rows[0].event.kind != "project.created"
            or record["plan"]["version"] != 1
            or self.key != "foundry.project/" + record["plan"]["project_id"]
        ):
            raise ValueError("Unsupported project history")
        return record

    def create(self, plan, workspaces: WorkspaceProvider):
        if self.store.read(self.key):
            if self.load()["plan"] != plan:
                raise EventConflict("Project definition changed. Use a new project ID")
            return
        for step in plan["steps"]:
            task_id = step["task"]["task_id"]
            if any(
                self.store.read(prefix + task_id) for prefix in ("foundry.task/", "foundry.cli/")
            ):
                raise EventConflict("Task identity already in use")
        base = workspaces.prepare(plan["repository"], plan["base_revision"], self.key)
        record = dict(plan=plan, base_snapshot=workspaces.snapshot(base))
        self.store.append(
            SessionEvent(str(uuid4()), self.key, "create", "project.created", json.dumps(record)),
            expected_sequence=0,
        )

    def status(self, receipt):
        record = self.load()
        plan = record["plan"]
        head = record["base_snapshot"]
        tasks = []
        active = None
        for step in plan["steps"]:
            spec = task_spec(step)
            item = dict(
                id=step["id"], task_id=spec.task_id, depends_on=step["depends_on"], status="waiting"
            )
            tasks.append(item)
            if active is not None:
                continue
            item["input_snapshot"] = head
            try:
                state = self.controller.get(spec.task_id)
            except KeyError:
                item["status"] = "ready"
                active = item
                continue
            versions = {c.check_id: c.version for c in checks_for(plan, step)}
            if (
                state.spec != spec
                or dict(state.check_versions) != versions
                or state.max_attempts != plan["max_attempts"]
            ):
                raise EventConflict("Task no longer matches project plan")
            item.update(
                status=state.status.value,
                attempts=state.attempts,
                needs_reconciliation=state.needs_reconciliation,
                reason=state.reason,
                source_snapshot=state.source_snapshot,
                evidence=[asdict(e) for e in state.evidence],
            )
            if state.status == TaskStatus.BLOCKED:
                observed = {e.check_id: e.outcome.value for e in state.evidence}
                item["unverified_checks"] = {
                    key: observed.get(key, "missing")
                    for key in spec.required_check_ids
                    if observed.get(key) != "passed"
                }
            if state.status != TaskStatus.COMPLETED:
                active = item
                continue
            item["manifest_uri"] = receipt(state, head)
            head = state.source_snapshot
        return dict(
            project_id=plan["project_id"],
            requirement_version=plan["requirement_version"],
            status=active["status"] if active else "completed",
            current=active,
            completed_tasks=sum(t["status"] == "completed" for t in tasks),
            total_tasks=len(tasks),
            requirements=plan["requirements"],
            verified_snapshot=head if tasks[0]["status"] == "completed" else None,
            base_snapshot=record["base_snapshot"],
            tasks=tasks,
        )
