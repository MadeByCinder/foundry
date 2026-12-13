# Foundry — session handoff

Prepared December 12, 2026. Start the next session in `/Users/douglasuretsky/Projects/foundry`.

## Objective and next action

Build a dependable AI coding harness for substantial software projects. Foundry
owns requirements, orchestration, durable records, and verification decisions;
an existing coding runtime will own the model/tool loop.

**Next: the supported runtime adapter experiment**, step 4 in `docs/milestone-01.md`.
The workspace provider is now implemented; read `docs/workspaces.md` and decision
0004 for exact semantics and limits. Do not replace the controller or workspace
provider. All controller and workspace changes remain uncommitted.

## Read in this order

1. `AGENTS.md` — development instructions and architectural constraints.
2. `README.md`, `docs/status.md`, `docs/architecture.md`.
3. `docs/milestone-01.md`, `docs/event-store.md`, `docs/controller.md`.
4. `docs/decisions/` and `docs/research.md` for rationale and official sources.
5. `src/foundry/ports.py`, relevant implementation, and tests.

## Implemented and verified

- Provider-independent task, evidence, runtime-proposal, and session-event records.
- SQLite session store in `src/foundry/persistence/sqlite.py`:
  ordered session-local cursors, canonical JSON, idempotent writes, conflicting
  identity rejection, append-only guards, schema version checks, and atomic
  expected-sequence checks.
- Task controller in `src/foundry/orchestration/controller.py`:
  pending/running/verification/blocked/completed transitions, command receipts,
  worker ownership tokens, attempt limits, and persisted state in transition events.
- Completion requires every pinned check to report passed for the exact task,
  requirement version, and source snapshot. Requirement revisions clear evidence,
  cannot reuse old versions, and cannot reset the attempt limit.
- Interruptions invalidate ownership. Resume requires a reconciliation reference
  when external outcomes may be uncertain.

**62 tests pass after workspace implementation (43 prior + 19 workspace tests).** Tests include storage
recovery after abrupt subprocess exits, concurrent claims and retries, failed
commits, stale workers, incomplete or outdated evidence, and attempt exhaustion.

From the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
```

Python 3.11+ is declared; Python 3.13 is the tested local interpreter. System
`python3` resolved to 3.9 during development. Runtime dependencies are currently
standard library only. SQLite uses WAL and synchronous=FULL on local storage.

## Git and working-tree state

HEAD at the original handoff: `7e7adcb` (`second commit`). The controller implementation and
related documentation are **uncommitted**. Preserve tracked modifications and
untracked files. Do not reset, clean, or assume that HEAD contains all completed work.

Original handoff changes: README, architecture/event-store/index/milestone/status docs, SQLite store,
ports, and event-store tests. New: controller docs and decision 0003, `errors.py`,
`orchestration/`, and `tests/test_controller.py`. This handoff is also new.
Workspace additions now include `src/foundry/workspaces/`, `tests/test_workspaces.py`,
`docs/workspaces.md`, and decision 0004, with additive port and documentation updates.
Run `git status --short` for the authoritative current list.

When staging outside the repository for permissions, copy only intended source
files back. **Exclude `.git`**; never copy an entire staged repository over the
working repository. A prior broad copy attempted to overwrite Git metadata;
subsequent `git fsck` passed and source files matched, but do not repeat that method.

## Workspace-provider scope (implemented)

Current port:

```python
prepare(repository: str, base_revision: str, operation_id: str) -> str
snapshot(workspace_id: str) -> str
```

The port now also exposes `reopen(workspace_id) -> str`,
`restore(snapshot_id, operation_id) -> str`, and `cleanup(workspace_id) -> None`.
`LocalWorkspaceProvider` implements all five methods. These remain internal interfaces.

Implemented and tested:

1. Prepare an independent working copy from an explicit Git revision without
   changing the user's source checkout, index, branch, or uncommitted files.
2. Repeated preparation with the same operation ID reuses the original workspace;
   conflicting parameters are rejected. Reconcile interrupted initialization.
3. Produce durable source snapshots whose identities represent the exact captured
   content. Define treatment of staged, unstaged, untracked, ignored files, symlinks,
   executable bits, and submodules; reject unsupported cases rather than omit silently.
4. Reopen and restore captured work after restart. Preserve snapshot data outside
   disposable workspace directories so cleanup does not destroy required evidence.
5. Clean up only explicitly owned workspaces. Guard paths and prevent deletion of
   user repositories or unrelated files.
6. Test multiple task workspaces, safe retries, recovery, snapshot restoration,
   and cleanup preservation using temporary repositories.

A separate checkout is **not a security sandbox**. The provider uses independent
clones and canonical source-content snapshots. Index staging and Git history are
not snapshot data; ignored files are included. Restoration creates a fresh repo.
Unrecorded allocations are preserved rather than swept. Stop workers before capture
or cleanup; see `docs/workspaces.md` for unsupported cases and recovery limits.
Do not claim process, credential, filesystem, or network isolation without enforcement.

## Important semantics and limits

- One controller session per task: `foundry.task/<task_id>`.
- Command retries return the original receipt, possibly older than current state;
  use `get(task_id)` for current state. Expected revisions fence competing updates.
- Event deduplication uses event ID or `(session_id, operation_id, kind)`.
- Worker tokens fence controller writes, not running processes or filesystem writes.
- The controller is a trusted internal API, not directly exposed to agents.
- Evidence and reconciliation references are trusted caller assertions today.
  Artifact authentication, actual check execution, and external reconciliation are
  not implemented. Interrupt does not stop a process.
- Attempt limits exist; monetary/time budgets do not. No runtime adapter, execution
  scheduler, security sandbox, verification runner, CLI, or end-to-end coding eval exists.
- Physical power loss, disk failure, backups, and distributed deployment are not tested.

## Runtime integration and remaining order

Read-only discovery found local `codex-cli 0.163.0-alpha.10.2`. App-server help
advertises stdio and schema generation. No server or model was run; resume,
interrupt, approval, and event semantics remain untested. Do a small supported
runtime experiment before finalizing live-execution behavior. Do not mistake CLI
availability for a validated integration.

After workspace provider: runtime adapter, verification runner/run manifest,
then command-line interface. Reassess interfaces based on actual integration evidence.

## Research principles to preserve

- Separate durable session history, agent runtime, and execution environment.
- Keep orchestration adaptable; do not mandate fixed sprints, context resets,
  multiple agents, or a planner/generator/evaluator pipeline.
- Independently evaluate difficult work, and calibrate evaluators against defects.
- Treat project records as authoritative and derived memory as advisory.
- Evaluate the deployed harness as well as individual components.
- Preserve traceable evidence and turn real failures into regression evaluations.

Official sources and distinctions between findings and our design choices are in
`docs/research.md`. The Python implementation choice is ours, not a vendor mandate.

## Suggested next-session prompt

> Continue Foundry in /Users/douglasuretsky/Projects/foundry. Read AGENTS.md and
> docs/handoff.md. Preserve all uncommitted controller and workspace-provider work.
> Start the supported runtime adapter experiment described in the milestone,
> validating actual resume, interruption, permission, and event semantics before
> finalizing the adapter. Update project status with demonstrated results.
