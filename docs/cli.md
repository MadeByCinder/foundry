# Local CLI

Use Python 3.11+ on a POSIX host with Git and a configured Codex executable on
PATH. From the project root, use `PYTHONPATH=src python3 -m foundry` or the
installed `foundry` entry point. Choose a private local state directory outside
Git repositories. Reuse it across commands. It holds the SQLite event log,
managed workspaces, snapshots, check output, manifests, and worker locks.

Save a trusted host task file outside the checkout, for example `/private/tmp/add.json`.
Replace the repository and executable paths with local absolute paths.

```json
{
  "repository": "/absolute/path/to/calculator",
  "base_revision": "HEAD",
  "requirement_version": "addition-v1",
  "instructions": "Fix calc.add so it adds two integers.",
  "max_attempts": 3,
  "checks": [
    {
      "check_id": "addition",
      "tool_version": "Python 3.13",
      "argv": ["/opt/homebrew/bin/python3.13", "-B", "-c", "from calc import add; assert add(2, 3) == 5"],
      "timeout_seconds": 15
    }
  ]
}
```

```sh
export PYTHONPATH=src
python3 -m foundry --root "$HOME/.foundry" submit add-1 /private/tmp/add.json
python3 -m foundry --root "$HOME/.foundry" status add-1
python3 -m foundry --root "$HOME/.foundry" evidence add-1
```

The optional task field `model` pins an explicit model for all attempts. If omitted,
the runtime selects its configured default. Submission runs in the foreground and uses the host Codex login. It prepares an
independent checkout of the committed revision, saves pinned definitions before
inference, runs the coding runtime, then verifies the submitted snapshot. A task
ID identifies one submission within a state directory. A repeated identical
submission returns current state after an attempt has started. Changed definitions
require a new ID. Check definitions support the optional environment object,
trusted_files array and skip_reason described in [verification](verification.md).
Use absolute paths for trusted files. Commands and configuration are recorded.
Keep secrets out of task files and check output. Only run trusted source and
checks. Local execution has no general security sandbox.

## Interrupt and recover

From another terminal with the same environment, request cancellation with

```sh
python3 -m foundry --root "$HOME/.foundry" interrupt add-1 --reason "Review external effects"
```

The controller revokes ownership immediately. The active worker polls ownership
and requests cancellation. Wait for it to exit and inspect processes and external
effects before recording reconciliation. A task lock prevents overlapping CLI
workers. A blocked state alone cannot prove all descendants stopped.

```sh
python3 -m foundry --root "$HOME/.foundry" resume add-1 --reconciliation-ref review-123
python3 -m foundry --root "$HOME/.foundry" evidence add-1 --attempt 1
```

Resume starts a new attempt in the retained workspace using saved checks. It
starts a fresh runtime thread by default. Add `--continue-thread` with a reference
to inspect and continue the preceding saved thread. Ordinary failed checks allow
a new attempt without a reference. The original attempt limit still applies.
If a worker dies during running or unfinished verification, Foundry automatically
blocks the attempt and requires reconciliation. Check status and review any
surviving processes and effects before resuming. If verification finished durably
before the controller accepted its results, resume applies the validated receipt
without repeating inference or checks. Pending tasks can resume before launch.

Status returns current controller state and the workspace ID. Evidence validates
the manifest, results, and output hashes for the latest or selected attempt and
prints the manifest and result records. Raw output stays in the artifacts directory
under the hexadecimal part of each SHA-256 reference. An interrupted attempt may
have no finished receipt. Use status to distinguish recorded evidence from a
controller decision.

Successful commands print JSON. Submit and resume return 0 for completion and 1
for a returned incomplete state. Errors including uncertain runtime failures return
2 and report diagnostics on stderr. Inspect status after a failure. Ctrl-C returns
130 when handled directly by the CLI.

## Live demonstration

At commit `48c0814`, Codex CLI 0.179.0-alpha.5.1 with gpt-6-astra fixed a
synthetic Python interval merge function in one attempt. Both host checks failed
on the original fixture. The model sorted inputs, merged touching intervals,
and retained the larger endpoint when intervals overlapped. Both pinned checks
passed on fresh restorations and the controller recorded completed at revision 4.

The audit reopened status and evidence in separate processes, compared result
references, checked the original Git repository was clean, and restored the
submitted snapshot again. It computed the expected union from covered integer
points for every ordered sequence of zero to three intervals with endpoints
from -2 through 3. All 3,616 cases passed. This covers a finite input domain
and one model run. It does not establish comparative performance or crash safety.

- Source snapshot `2de86192ddf7a4bb09c023adcef229028741db3e1458104f9e7d9675047dd133`
- Manifest `sha256:571d901579268e8d277f0badb8343270bd40a84133d84b92e8a4a3ae49e64788`

To reproduce, choose a new directory outside Git. The submit command uses
the host login for live inference. Review the generated code before executing
the independent audit, which runs the restored Python file locally.

```sh
export PYTHONPATH=src
demo_root="$HOME/foundry-interval-demo"
python3 scripts/probe_cli.py prepare "$demo_root"
python3 -m foundry --root "$demo_root/state" submit ranges "$demo_root/task.json"
python3 -m foundry --root "$demo_root/state" evidence ranges
python3 scripts/probe_cli.py audit "$demo_root"
```

## Live crash recovery

At commit `85b1a28`, a fresh copy of the interval fixture failed both baseline
checks. A separate observer launched the CLI with Codex 0.179.0-alpha.5.1
and gpt-6-astra. It waited for the first change to intervals.py while the
runtime state was running, then sent SIGKILL only to its own Foundry child.
The worker exited with signal 9. The host and SQLite storage stayed online.

A new CLI process saw revision 2 still running, with no submitted snapshot or
verification receipt. The checkout retained the edit. An operator issued
`interrupt`, producing blocked revision 3. A plain `resume` exited 2 because
the reconciliation reference was missing. The rejected command consumed no attempt.

The observer tracked the worker, app-server, code execution host and shell.
No tracked processes or corresponding child process groups remained at three
subsequent samples. A later process check and an open-file scan of the checkout
also found none. Saved history showed an interrupted turn and an unloaded
thread. The operator reviewed the diff and confirmed only intervals.py changed,
with the same digest observed at the crash. These checks were specific to a
local fixture without intended external effects. Detached processes can evade
observation. A saved interrupted turn alone cannot establish safe recovery.

After recording that review outside Git, the operator ran
`resume ranges --continue-thread --reconciliation-ref <review-file>` with the
same state root. Task history recorded pending, running, verification, and
completed at revisions 4 through 7. The second attempt used the same workspace
and thread with a distinct turn. The final edit matched the bytes observed at
the crash. Attempt one had no verification events. Attempt two recorded one
execution of each pinned check and both passed. The original repository was
clean and the independent restore passed all 3,616 cases.

- Snapshot `2de86192ddf7a4bb09c023adcef229028741db3e1458104f9e7d9675047dd133`
- Manifest `sha256:0e8d0d3beafd3190dcbdfccc306a85aedb5b5d899d6ca26243dabf1f16b2a415`

This demonstrates operator-assisted recovery from a CLI process crash.
The following experiment added automatic orphan detection. Independent
validation of reconciliation references and power-loss recovery remain unproven.

## Automatic orphan detection

Before each local CLI claim, a separate monitor starts in its own process session.
An unexpected end of its pipe signals worker exit. The monitor acquires the same
exclusive task lock, reloads the controller state and checks the attempt identity
before recording an interrupt. This revokes ownership, retains the workspace and
requires operator reconciliation. A finished verification receipt remains available
for explicit resume without repeating the checks.

If both processes die, status, evidence, submit and resume also check for abandoned
work under the same lock. Consequently status and evidence can record a recovery
transition. An active worker keeps the lock even during a slow or stalled command.
The monitor does not use elapsed time or saved PIDs, kill descendants, clean up
workspaces, retry actions or certify that external effects have stopped. Keep the
state directory and its lock files intact on a local POSIX filesystem.

In a fresh live run of the same interval task, the observer killed the CLI worker
after the first edit. A direct SQLite read before any subsequent CLI invocation
confirmed revision 3 was blocked with command ID `attempt-1/orphan-2`. Ownership
was clear, reconciliation was required, the edit digest was unchanged, and there
was no snapshot, verification event or second attempt. The probe stopped there
to test the automatic boundary. The earlier experiment covered manual continuation.
