"""Local project commands sharing the single-task worker, locks and recovery rules."""

import argparse
import fcntl
import json
from pathlib import Path
from uuid import uuid4

from .contracts import SessionEvent
from .errors import EventConflict
from .orchestration.project import Project, build_plan, checks_for, task_spec
from .verification import ArtifactStore, LocalVerifier, pin_check
from .worker_monitor import detect_orphan, lock_path
from .workspaces import LocalWorkspaceProvider


def add_commands(commands):
    project = commands.add_parser("project", help="create, inspect or advance a project")
    actions = project.add_subparsers(dest="operation", required=True)
    for name in ("create", "status", "run", "brief"):
        command = actions.add_parser(name)
        command.add_argument("project_id")
        if name == "create":
            command.add_argument("file", type=Path)
        if name == "run":
            command.add_argument("--steps", type=int)
            command.add_argument("--retry", metavar="TASK")
            command.add_argument("--reconciliation-ref")


def saved_task(store, task_id):
    rows = store.read("foundry.cli/" + task_id)
    return json.loads(rows[0].event.payload_json) if rows else None


def receipt(store, verifier, state, head):
    task_id = state.spec.task_id
    submission = saved_task(store, task_id)
    if not submission or submission.get("input_snapshot") != head:
        raise EventConflict("Project snapshot chain changed")
    run_id = f"{task_id}/attempt-{state.attempts}"
    rows = store.read("foundry.verification/" + run_id)
    if not rows or rows[-1].event.kind != "verification.finished":
        raise ValueError("Missing verification receipt")
    uri = json.loads(rows[-1].event.payload_json)["manifest_uri"]
    report = verifier.load_report(run_id, uri)
    manifest = json.loads(verifier.artifacts.read(uri))
    if (
        manifest["runtime"].get("session_id") != run_id
        or manifest["source_snapshot"] != state.source_snapshot
        or report.needs_reconciliation
        or report.evidence != state.evidence
    ):
        raise ValueError("Evidence differs from the completed task")
    return uri


def register(project, plan, step, head, providers):
    spec = task_spec(step)
    checks = checks_for(plan, step)
    key = "foundry.cli/" + spec.task_id
    saved = saved_task(project.store, spec.task_id)
    definition = dict(
        version=1,
        task=step["task"],
        model=plan["model"],
        max_attempts=plan["max_attempts"],
        checks=[plan["checks"][k] for k in spec.required_check_ids],
    )
    if saved:
        if saved.get("input_snapshot") != head or saved["definition"] != definition:
            raise EventConflict("Project task input changed")
    else:
        workspace = providers.restore(head, key)
        saved = dict(workspace=workspace, definition=definition, input_snapshot=head)
        project.store.append(
            SessionEvent(str(uuid4()), key, "submission", "cli.submitted", json.dumps(saved)),
            expected_sequence=0,
        )
    project.controller.create(
        spec,
        {c.check_id: c.version for c in checks},
        command_id="create",
        max_attempts=plan["max_attempts"],
    )
    current = project.controller.get(spec.task_id)
    if not current.attempts and providers.snapshot(saved["workspace"]) != head:
        raise EventConflict("Initial workspace differs from verified project input")


def dispatch_project(args, root, store, execute):
    project = Project(store, args.project_id)
    workspaces = LocalWorkspaceProvider(root / "workspaces")
    verifier = LocalVerifier(store, workspaces, ArtifactStore(root / "artifacts"))

    def status():
        return project.status(lambda state, head: receipt(store, verifier, state, head))

    if args.operation == "brief":
        view = status()
        latest = next((task for task in reversed(view["tasks"]) if "manifest_uri" in task), None)
        current = view["current"] or {}
        return dict(
            status=view["status"],
            needs_reconciliation=current.get("needs_reconciliation", False),
            reason=current.get("reason"),
            unverified_checks=current.get("unverified_checks", {}),
            current_task=current.get("task_id"),
            project_id=view["project_id"],
            requirement_version=view["requirement_version"],
            completed_tasks=view["completed_tasks"],
            total_tasks=view["total_tasks"],
            verified_snapshot=view["verified_snapshot"],
            verified_manifest=latest["manifest_uri"] if latest else None,
        )
    if args.operation == "status":
        return status()
    with lock_path(root, project.key).open("a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.operation == "create":
            data = json.loads(args.file.read_text())
            data["repository"] = str(Path(data["repository"]).resolve(strict=True))
            plan = build_plan(args.project_id, pin=pin_check, **data)
            project.create(plan, workspaces)
            return status()
        if args.steps is not None and args.steps < 1:
            raise ValueError("Steps must be positive")
        if args.reconciliation_ref and not args.retry:
            raise ValueError("Name the task to retry")
        plan = project.load()["plan"]
        retry = args.retry
        for _ in range(args.steps or len(plan["steps"])):
            view = status()
            item = view["current"]
            if not item:
                break
            task_id = item["task_id"]
            step = next(s for s in plan["steps"] if s["id"] == item["id"])
            with lock_path(root, task_id).open("a+b") as task_lock:
                fcntl.flock(task_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                detect_orphan(project.controller, task_id)
                item = status()["current"]
                if retry and (item["id"] != retry or item["status"] != "blocked"):
                    raise ValueError("Retry must identify the current blocked task")
                if item["status"] == "blocked" and not retry:
                    break
                register(project, plan, step, item["input_snapshot"], workspaces)
                request = argparse.Namespace(
                    action="resume",
                    task_id=task_id,
                    continue_thread=False,
                    reconciliation_ref=args.reconciliation_ref if retry else None,
                )
                retry = None
                result = execute(request, store, project.controller, workspaces, verifier)
                if result.status.value != "completed":
                    break
        return status()
