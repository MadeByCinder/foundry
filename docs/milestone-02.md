# Milestone 02 — Local project orchestration

The first implementation executes an approved task graph in a deterministic
serial order. Every task starts from the last verified source. The final
candidate must pass every earlier check again plus the integration checks.
The CLI retains source in managed workspaces and leaves the input repository alone.

## Example

Use a local committed Python repository and a host-controlled JSON file outside
the checkout. Substitute local repository and interpreter paths. An optional
model field works as in [single-task submissions](cli.md).

```json
{
  "repository": "/absolute/path/to/repo",
  "base_revision": "HEAD",
  "requirement_version": "money-1",
  "requirements": "Format signed integer cents exactly and show receipt totals. Work only on the current task.",
  "max_attempts": 3,
  "tasks": [
    {
      "id": "format",
      "instructions": "Implement money.cents(n) using integer arithmetic, with two decimal places.",
      "checks": [
        {"check_id":"precision", "tool_version":"Python 3.13", "argv":["/opt/homebrew/bin/python3.13","-B","-c","from money import cents; assert cents(-5)=='-0.05' and cents(10**24+1)=='10000000000000000000000.01'"]}
      ]
    },
    {
      "id": "receipt",
      "depends_on": ["format"],
      "instructions": "Use money.cents in receipt.total(rows) for an iterable of signed cents. Return a string like Total: 1.05.",
      "checks": [
        {"check_id":"empty", "tool_version":"Python 3.13", "argv":["/opt/homebrew/bin/python3.13","-B","-c","from receipt import total; assert total([])=='Total: 0.00'"]}
      ]
    }
  ],
  "integration_checks": [
    {"check_id":"signed", "tool_version":"Python 3.13", "argv":["/opt/homebrew/bin/python3.13","-B","-c","from receipt import total; assert total(iter([100,-105]))=='Total: -0.05'"]}
  ]
}
```

```sh
export PYTHONPATH=src
state="$HOME/.foundry"
python3 -m foundry --root "$state" project create money /absolute/path/to/plan.json
python3 -m foundry --root "$state" project run money --steps 1
python3 -m foundry --root "$state" project brief money
python3 -m foundry --root "$state" project run money
python3 -m foundry --root "$state" project status money
python3 -m foundry --root "$state" evidence project/money/receipt
```

Creation validates all dependencies, pins executable and acceptance inputs, and
captures the committed base before inference. Project IDs and short task IDs use
letters, digits, underscores, hyphens and internal dots. Check IDs must be unique
project-wide. Recreating the same project with changed requirements or pins
fails. Use a new project ID and requirement version for a revised plan.

Run starts a foreground worker and advances until blocked, complete or the step
limit. Independent tasks share the accumulated source and run in declaration
order among eligible tasks. Every check must remain applicable to later steps.
A project lock excludes competing runners. Runs return 1 for a returned blocked
state and 2 for command errors including uncertain runtime failure. Inspect status
after an error. Repeating a completed run validates receipts without launching work.

## Review and recovery

Brief shows outstanding checks and reconciliation first, then the last verified
snapshot and its manifest. Status includes the plan requirements, dependencies,
task IDs, evidence, input and output snapshots. These views do not advance tasks.
Earlier receipts describe their historical snapshots. A blocked candidate never
replaces the last verified snapshot. Missing or corrupt completed receipts stop
advancement. Use the full task ID with the existing evidence and interrupt commands.

```sh
python3 -m foundry --root "$state" interrupt project/money/receipt
python3 -m foundry --root "$state" project run money --retry receipt --reconciliation-ref review-123
```

Interrupt only active work. After an uncertain result, inspect surviving processes,
source changes and effects before supplying the review reference. A failed check
alone permits an explicit named retry without a reference. Retrying uses the retained
workspace, a fresh runtime thread, and the original per-task attempt budget.
A finished verification receipt awaiting controller submission can be applied by
project run without another inference. The local orphan monitor and fallback lock
check remain active on execution. See [worker limits](cli.md#automatic-orphan-detection).

## Live demonstration

A two-task synthetic project used gpt-6.3-astra. The formatter completed on
attempt one. After a process boundary the receipt task started from the exact
formatter snapshot. Its first turn timed out before recorded tool activity.
The controller blocked it. The saved turn showed interrupted, checkout scans
found no open files, and the source matched the formatter snapshot. After
explicit review a fresh attempt finished. Precision, empty input and signed
integration checks passed on the same final snapshot. A separate restore agreed
with Decimal for every integer total from -5,000 through 5,000 cents.

- Snapshot `3b166e76883a90c4a5cc17177a770472a8d10b858984dbd7b709a11dbbf06333`
- Manifest `sha256:e5a4ffa73f7f5d919aca55e93ce0d678468366b64af5520dd390886ba2393925`

The live result covers one small dependency chain. Offline tests also cover a
diamond graph, changed plans, failed regressions, lock contention, receipt
corruption and uncertain effects. Parallel integration, automatic decomposition,
in-place revisions, project-wide cost budgets and unattended recovery remain open.
