# Task controller

The controller is a trusted internal library, not an agent-facing endpoint.
It accepts decisions from the host application and records each transition and
resulting state atomically in the event store. TaskRunner connects claimed tasks
to AgentRuntime without adding provider dependencies to the controller.

## Lifecycle

pending -> running -> verification -> completed

Missing, failed, skipped, or errored required checks lead to blocked. A trusted
caller may resume blocked work while attempts remain. Resume clears old snapshot
and evidence; the next claim consumes another attempt. Completed tasks cannot
resume except through an explicit new requirement revision. Requirement revisions
clear evidence and cannot reuse an earlier requirement version or reset the attempt budget.

## Usage

```python
from dataclasses import asdict
from foundry.contracts import TaskSpec, Evidence, CheckOutcome
from foundry.orchestration import TaskController
from foundry.persistence import SQLiteSessionStore

controller = TaskController(SQLiteSessionStore('/absolute/runtime-directory/events.db'))
spec = TaskSpec('task-1', 'requirements-v1', 'Fix duplicate saves', ('acceptance',))
state = controller.create(spec, {'acceptance': 'check-v1'}, command_id='create-1', max_attempts=3)
state = controller.command('task-1', command_id='claim-1', expected_revision=state.revision,
                           action='claim', worker_id='worker-1')
# TaskRunner can now invoke a runtime and submit its source snapshot here.
state = controller.command('task-1', command_id='submit-1', expected_revision=state.revision,
                           action='submit', owner_token=state.owner_token,
                           source_snapshot='immutable-snapshot-1')
# A future trusted verification runner executes checks against this exact snapshot.
# Only call verify with real results, never fabricate them to advance a task.
```

Every command needs a stable command_id and the expected current revision.
An identical retry returns its original receipt. Use get(task_id) to retrieve
current state after retrying an older command. Reusing an ID with changed input
raises EventConflict. Concurrent state changes raise ConcurrentWrite; reload before
making a new decision. A race between two identical commands is safely deduplicated.

## Commands and exact arguments

| Action | Arguments | Restrictions |
| --- | --- | --- |
| claim | worker_id | Pending only; consumes an attempt; command ID becomes ownership token |
| submit | owner_token, source_snapshot | Running; correct owner token required |
| verify | owner_token, evidence | Verification only; host supplies serialized Evidence records |
| interrupt | reason | Active work; blocks and invalidates ownership |
| resume | reconciliation_ref | Blocked and under attempt limit; nonempty reference required after interruption |
| revise | spec, check_versions, reason | Inactive and reconciled; new requirement version mandatory |

Use create() for initial state. Evidence must contain exactly one result for each
required check to complete. IDs, requirement version, snapshot, and pinned check
version must match. Unknown/duplicate evidence is rejected; missing or nonpassing
results are persisted as blocked. No direct complete command exists.

## Recovery and trust

Task state is stored inside each committed transition event. There is no separately
updated task row or cursor that can diverge from the log. Reloading the latest event
recovers state after a crash. A crash after a claim leaves the task running; it does
not automatically retry the external action. Interrupt and reconcile before resuming.

Ownership tokens fence controller updates, not filesystem writes or remote actions.
The controller interrupt command does not kill a process; the runtime adapter
separately supports cancellation and owned-process-group shutdown. The host must stop/reconcile the actual worker,
verify the reconciliation evidence, and then supply its reference. This reference
is currently an attestation; no artifact resolver or external-action inspector exists.

Evidence validity here means matching identity and reported outcome. The controller
cannot yet authenticate artifacts, execute checks, or establish sandbox immutability.
Only trusted control-plane code may call verify/revise/resume or write the task event
namespace. The future runner must own check execution and artifact collection.

State events use schema_version=1 and are rejected when unsupported. Reads scan
one task's history; indexed receipts/checkpoints can be added if measured scale
requires them. Persistence schema remains unchanged at version 1.

See [runtime integration](runtime.md) for TaskRunner, explicit continuation, and
the observed limits of process shutdown after disconnection.
