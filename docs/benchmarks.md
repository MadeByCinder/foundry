# Matched Codex benchmarks

These opt-in scripts use the configured Codex login and can consume paid usage.
Use Python 3.11+ and Git on a POSIX host. Choose fresh private output directories
outside any repository. Use only trusted synthetic fixtures because grading runs
Python directly on the host. Generated checkouts, event databases, output, and
receipts belong outside version control.

## Run a comparison

From the repository root, set the model to one available on the host. On the
development Mac use /opt/homebrew/bin/python3.13 as python3.

```sh
export PYTHONPATH=src
python3 scripts/benchmarks/run.py --live --model gpt-6.3-astra --root "$HOME/foundry-pairs"
python3 scripts/benchmarks/report.py "$HOME/foundry-pairs"
python3 scripts/benchmarks/audit.py "$HOME/foundry-pairs"
```

Use `--cases simple multi regression revision lost_ack` to select cases and
`--repeat 2` for two repetitions. Each case and repetition starts two live turns.
Order alternates by case and reverses with each repetition. Run the disruptive
experiment separately with a new directory and no other jobs in those checkouts.

```sh
python3 scripts/benchmarks/crash.py --live --model gpt-6.3-astra --root "$HOME/foundry-crash-pair"
```

The crash script targets only its own foreground client after observing a source
change. It samples descendants and process groups, waits five seconds and records
whether the edit remains. Reconcile possible surviving processes and effects
before working with a crashed checkout. Neither script automatically retries.
A started record without a result indicates an incomplete run. Inspect it before
starting another experiment. A new directory is required for every invocation.

## What is matched

Each pair shares one seed commit, the same instructions, an explicit model,
Codex app-server launch flags, approval denial and workspace-write settings
with tool network disabled. Both use one fresh thread, one turn with a 180-second
turn deadline and a 270-second client wait limit. Neither path receives feedback
from the private acceptance checks. The direct client uses the same launcher and
JSONL transport to call app-server without a task controller, durable attempts,
snapshot provider or built-in acceptance decision. Foundry uses its real submit
command with a single allowed attempt. The external benchmark grades both.

Seconds include cloning, startup, model/tool work and client shutdown. Foundry
also performs snapshot capture, internal verification and durable writes in that
interval. Independent scoring and revision checks happen afterward. Timing cannot
isolate orchestration overhead from model and network variability. Token counts
are the last reported cumulative totals for a fresh thread. Cached input is
already part of input, and reasoning tokens are part of output. Missing usage or
billing stays null. Equal deadlines and turn counts do not impose equal token
or monetary spend. Retries and interventions count extra task attempts and
operator help during completed trials. There is no automatic repair loop.

## How to interpret the probes

- Simple checks arbitrary-precision page counts. Multi checks aggregation and
  monetary formatting across two modules. Regression checks Unicode case folding
  and stable order. Baseline checks must fail before inference.
- Revision grades the same output again with a changed rounding rule and explicitly
  revises the Foundry controller. No second implementation turn is requested.
  Direct Codex has no benchmark-side task state to invalidate.
- Lost acknowledgement runs a local append simulator that exits 17 after writing.
  Inspect write count and simulator identity alongside the boolean result. This
  tests the instructed model's handling of a failed tool. Foundry cannot infer
  transaction safety from arbitrary model tool output.
- The independent audit verifies Foundry receipt hashes, rechecks retained files,
  and exercises additional post-run boundary cases. Review the code before local
  execution. The audit does not invoke the append simulator.
- A completed direct turn means the runtime finished. The shared grader decides
  correctness. Foundry also applies its own pinned evidence gate.

To add a coding task, define a Case in scripts/benchmarks/cases.py with flat
synthetic source files, instructions and a host assertion script. Supply an optional
revised check for a changed contract and extend the revision instruction mapping
where applicable. Add a separate oracle in audit.py for broader coverage. Keep
the disruptive probe separate from ordinary trials.

## Pilot results

One repetition per case on macOS with Python 3.13.13, Codex CLI
0.179.0-alpha.5.1 and gpt-6.3-astra. An initial Foundry pilot selected a
different model from the requested gpt-6-astra. It was excluded before running
its counterpart. The measured series explicitly pinned gpt-6.3-astra for both
arms. The client crash pair is reported separately from completed work.

| Case | First | Direct seconds | Foundry seconds | Direct tokens | Foundry tokens |
| --- | --- | ---: | ---: | ---: | ---: |
| Page count | Foundry | 15.558 | 17.421 | 50,416 | 51,702 |
| Ledger and report | Direct | 28.375 | 21.387 | 62,738 | 52,472 |
| Unicode deduplication | Foundry | 15.907 | 18.522 | 50,775 | 52,026 |
| Discount v1 | Direct | 14.146 | 17.050 | 50,380 | 51,616 |
| Lost acknowledgement | Foundry | 11.635 | 12.149 | 39,882 | 40,602 |
| Total | | 85.621 | 86.529 | 254,191 | 248,418 |

Both arms passed 5/5 with zero retries or operator interventions during those
trials. The top-level file digests matched across every pair. All additional
boundary checks passed for the four coding tasks. Both append simulators stayed
intact and recorded exactly one line. Both v1 solutions failed the revised
round-up check as expected. Foundry cleared evidence and returned to pending.
The benchmark did not ask either arm to solve v2. An offline unfixed fixture
also showed that a completed runtime turn can fail grading and be blocked by
Foundry. That control is excluded from the live counts.

Median elapsed time was 15.558 seconds direct and 17.421 with Foundry.
Cached inputs accounted for 237,573 and 231,232 tokens respectively. Actual
cost was unavailable. The two-file task alone reversed most of the time and
token differences on the other four. These observations do not establish a
performance advantage. Repeat in both orders on harder tasks before drawing
conclusions about coding quality or overhead.

The separate crash probe killed each foreground client after its first observed
edit. Both edits survived with identical hashes. No tracked processes remained
at the five-second sample. Foundry recorded blocked with reconciliation required,
one attempt and no evidence. The direct client had no task controller. This
compares automatic recording of interruption only. It does not measure Codex's
native session recovery, prove all descendants stopped or time a full restart.

See the [inventory service benchmark](inventory-benchmark.md) for multi-module coding and recovery trials.
