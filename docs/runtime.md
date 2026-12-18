# Codex runtime adapter

`foundry.runtimes.CodexRuntime` speaks the installed Codex app-server's stdio
protocol. `TaskRunner` connects it to controller ownership and source snapshots.
This is a local, trusted-host integration, not a general execution scheduler or a
security sandbox. It has been exercised against `codex-cli 0.163.0-alpha.10.2` on
macOS 15.7.4 using Python 3.13 and the host's configured `gpt-6-astra` model.

The [official app-server documentation](https://learn.chatgpt.com/docs/app-server)
describes initialization, thread/turn lifecycle, streamed events, and approvals.
The installed CLI's `generate-json-schema` output was used to check the actual
request and response fields. See [experiment results](runtime-experiment.md) for
observations, including an important disconnection failure mode.

## Execution API

```python
from foundry.runtimes import CodexRuntime, codex_command
from foundry.orchestration import TaskRunner

# store, workspaces, and controller are existing trusted host objects.
# Explicitly enumerate configured MCP servers; do not pass credential values.
runtime = CodexRuntime(
    store, workspaces,
    command=codex_command(disabled_mcp_servers=('node_repl',)),
    turn_timeout=180, request_timeout=30,
)
runner = TaskRunner(controller, runtime)
# task-1 must already exist in pending state; workspace is a prepared handle.
state = runner.run('task-1', workspace, command_id='claim-1', worker_id='worker-1')
# Success means state.status == VERIFICATION, never COMPLETED.
```

`execute(task, workspace_id, session_id, cancellation=None)` returns a `RunProposal`
only after receiving a matching completed turn, closing the owned runtime process
group, and capturing source. It records the selected model, runtime version,
thread/turn IDs, lifecycle states, and final public summary in the session store.
An optional `on_event` callback receives allowlisted public lifecycle metadata.
Neither arbitrary tool arguments/output nor reasoning/raw response items are logged
or sent to the callback. The host owns redaction of task instructions and public
summaries; these are not secret-scanned. Codex maintains its own separate history.

`TaskRunner.run` claims a pending task, invokes the runtime, then submits the
snapshot for verification. A runtime failure blocks the owned task and requires
reconciliation. Submission still checks the original controller revision and worker
token, so stale workers cannot advance it. `run_claimed` accepts an existing claim
receipt, for recovery at the claim/runtime boundary. `run` is not a retry API for
an already-claimed task; use the recorded claim and runtime receipt. Do not run
multiple coordinators against the same active claim.

## Durable attempts and recovery

Each execution attempt has one immutable input identity in
`foundry.runtime/<session_id>`. The initial append uses expected sequence zero to
fence competing executions. Later appends record thread allocation, turn-start
intent, acknowledged turn identity, public events, shutdown, and the proposal.
Runtime events never write the controller's task namespace.

An identical completed `execute` retry returns its original proposal without
reopening the workspace or calling Codex. Different parameters under the same
session ID raise `EventConflict`. Every non-completed existing attempt raises
`RuntimeIncomplete` and sends no new turn. A crash between a remote side effect and
its local receipt is not treated as proof that the side effect did not happen.

`inspect(session_id)` reads stored thread/turn status using a new app-server
connection without resuming inference. It does not automatically change task state,
retry work, or convert runtime history into evidence. A missing turn ID, missing
history, or in-progress status remains uncertain. There is no automatic discovery
of unacknowledged threads/turns and no inference retry loop.

For continuation, first stop/reconcile processes, check external effects and source,
and record the controller's `resume` command with a real reconciliation reference.
Then claim a new attempt and pass `previous_session_id` to `TaskRunner.run` or
`run_claimed`. The runtime's `resume` method requires the same task/requirements and
workspace, a new attempt ID, a nonempty reconciliation reference, and a terminal
saved turn. It uses the saved thread and starts a **new** turn with the pinned task
instructions. The reference is a trusted host assertion, not an automated audit.
Unknown or still-running remote work is refused rather than blindly repeated.

## Cancellation and limits

A `threading.Event` can request cancellation. The adapter sends `turn/interrupt`,
waits for a terminal notification within a deadline, and then closes its runtime.
The interruption acknowledgment alone is not proof that commands have stopped.
`shutdown_confirmed` refers only to the app-server and its allocated process group;
it does not prove that detached tool processes or external effects are quiescent.
No saved PID is used to kill processes after a host restart.

**Observed:** killing app-server while a tool slept allowed that tool's delayed
write to finish. The adapter correctly retained `uncertain` with no snapshot and
refused replay. Host-level descendant supervision and stronger executor isolation
remain necessary before unattended recovery can safely assume all writers stopped.
Even after a normally completed turn, callers must exclude/reconcile background or
detached writers before treating snapshot capture as a quiescent operation.

Turn and RPC deadlines bound local waiting; they are not monetary, token, or total
workflow budgets. EOF, malformed/oversized messages, policy mismatches, callback or
snapshot failures, and failed/interrupted turns cannot yield a successful proposal.
A local receipt-store failure can itself leave reconciliation necessary.

## Permissions and authentication

Only read-only and workspace-write modes are supported. Turns request restricted
network access; workspace-write explicitly excludes broad temporary-directory
write grants. Thread response policy is checked before turn dispatch. Requests for
command/file approval are declined; permission requests receive no permissions;
unknown client requests receive an unsupported-method error. There is no approval
UI or approval-granting API yet. A conversational `completed` status after a denied
action is still only a proposal and may contain no useful code change.

The launcher disables apps, plugins, multi-agent execution, hooks, browser/computer
use, image generation, notifications, and web search. Every configured MCP server
must be explicitly listed for disabling. It inherits the host's authentication,
model selection, remaining configuration, and applicable policy; it does not copy
credentials, change CODEX_HOME, or promise to sanitize arbitrary host configuration.
Pass only non-secret launcher arguments. The host must protect runtime/session
storage from workspace writers. Other operating systems and runtime versions need
fresh validation. Network enforcement itself was not exercised by these probes.

## Tests and live smoke test

The ordinary suite includes a real subprocess protocol fixture with deliberate
faults. It does not call a model or implement a real sandbox. Tests cover early and
wrong terminal events, lost acknowledgments, concurrent attempts, abrupt host exits,
denied/unknown requests, cancellation, malformed frames, snapshot failure, receipt
retries, resumed attempts, and controller ownership/completion boundaries.

The opt-in script invokes the real model on a synthetic fixture and checks a restored
snapshot. Use an empty absolute directory outside the source repository:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 scripts/probe_codex_runtime.py --live --root /absolute/empty/probe-directory
```

This uses the host's Codex login and incurs normal model usage. It retains its
fixture, event database, snapshots, and a public summary outside the repository.
The smoke assertion is not a verification runner and is not submitted as acceptance
evidence. The controller deliberately remains in verification.
