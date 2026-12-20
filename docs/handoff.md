# Foundry — session handoff

Prepared December 12, 2026. Start the next session in `/Users/douglasuretsky/Projects/foundry`.

## Current project work

GitHub checkpoint 9f3228b includes the inventory study and decision-support skills.
The project CLI follows that checkpoint. Read [Milestone 02](milestone-02.md)
and decision 0008. The two-step live demonstration recovered from a timeout
after review. Run project brief for a concise evidence view. Keep the plan
immutable and preserve the final cumulative verification gate.

## Objective and next action

Build a dependable AI coding harness for substantial software projects. Foundry
owns requirements, orchestration, durable records, and verification decisions;
an existing coding runtime will own the model/tool loop.

**Evaluate larger project graphs and cumulative verification costs next.**
See [the live inventory study](inventory-benchmark.md) for scope and results. The
[matched pilot](benchmarks.md) completed five pairs and a separate crash pair.
Both paths passed all five. The framework adds optional model pinning and
numeric token usage events. Benchmark directories stay outside the repository. The [live crash experiment](cli.md#live-crash-recovery)
at `85b1a28` reached verified completion after explicit operator reconciliation.
The follow-up [worker monitor](cli.md#automatic-orphan-detection) automatically
blocked a killed live CLI worker before any status command. Operator reconciliation
is still required. The checkpoint before implementation was `c4f9c47`. Read
[CLI usage](cli.md), verification.md, runtime.md, and milestone-01.md. The CLI
tests use a protocol fixture and real subprocess checks. A separate live CLI run completed in one attempt and passed
3,616 independent cases. See docs/cli.md for the procedure and identifiers.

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

**132 tests pass (62 prior + 27 runtime/runner + 24 verification + 9 CLI + 3 benchmark + 7 project tests).** Tests include storage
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

Checkpoint `67ac574` includes runtime and verification. CLI changes were committed as `48c0814`. Run `git status --short` for current changes.
Do not reset, clean, or assume HEAD contains all completed work.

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
  Local verification now executes pinned checks and validates content-addressed
  artifacts. Artifact authentication and external reconciliation are not implemented. Controller interrupt does not stop a process; runtime cancellation
  separately requests interruption and shuts down its owned process group.
- Attempt limits and runtime wait deadlines exist; monetary/token budgets do not.
  Project scheduling is serial. No general security sandbox exists.
- Physical power loss, disk failure, backups, and distributed deployment are not tested.

## Runtime integration and remaining order

The installed codex-cli 0.163.0-alpha.10.2 was exercised over stdio with the
host-configured gpt-6-astra. Live probes covered startup, streaming, resume after
restart, cancellation, approval denial, and basic filesystem permission behavior.
The integrated smoke test fixed a synthetic bug and checked a restored snapshot;
the controller correctly remained in verification.

Critical finding: forced server disconnection left a tool alive long enough to
finish a delayed write. The adapter records uncertain and refuses replay; a saved
interrupted turn is not proof of process quiescence. Reconcile processes and
external effects before continuation. No unattended descendant supervisor exists.

The adapter keeps intent and identities in `foundry.runtime/<session_id>`, outside
the task-controller namespace. It logs allowlisted public metadata and final public
summaries, never raw protocol/reasoning/tool payloads. Completed retries return the
original proposal. All other retries refuse inference. Explicit resume requires a
new attempt ID, terminal saved history, and host reconciliation. Approval requests
are denied; there is no approval-granting UI.

See benchmarks.md for matched runs and interpretation limits.
See `scripts/probe_codex_runtime.py` for the opt-in model-backed smoke test;
ordinary tests use subprocess fixtures and make no model calls.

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

## Verification integration

Pin CheckSpec versions before task creation, then use VerificationRunner after
TaskRunner submits a snapshot. Every check uses its own restored checkout. The
verifier records intent before execution and produces immutable hash-addressed
results/output/manifest outside checkouts. Exact passed evidence completes tasks;
failure/skip blocks them. Uncertain execution blocks with reconciliation required,
retains workspaces, and skips subsequent checks. Unfinished runs refuse replay.

The 24 verification tests use real subprocesses, including an abrupt host exit
after an external effect. They do not call a model. The earlier live smoke script
still stops at verification and is historical evidence for runtime integration;
the separate CLI demonstration reached verified completion. Local checks are trusted:
there is no security sandbox or detached-descendant supervisor. See verification.md.

## Suggested next-session prompt

> Read AGENTS.md, docs/handoff.md and docs/milestone-02.md. Preserve existing
> changes. Evaluate a larger dependency graph, recovery between tasks and
> cumulative check costs before changing execution policy.
