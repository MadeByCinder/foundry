# Inventory service benchmark

This workload extends the [paired pilot](benchmarks.md) with a small synthetic
SQLite application. The existing package has a database initializer, a single-line
order API, a report, a JSON CLI and a legacy unit test. Both clients start from
the same Git commit with the same model, prompt, app-server permissions and
180-second turn deadline. Run one client at a time. The parent limits completed
client runs to 270 seconds. A timed-out or uncertain run requires inspection.

## Protocol

1. Verify the seed passes the legacy test and fails each new check. Pin the same
   five acceptance checks for both conditions. The control uses one fresh turn per
   client, Foundry first.
2. In a fresh pair, start direct Codex first. Kill each benchmark client after an
   observed change to a Python file in the package. Record the retained file hashes,
   observed process groups, and controller state if available. The trigger is the
   first observed edit, so the amount of completed work can differ between clients.
3. Review residual processes, open files, workspace changes and possible effects.
   Resume only after reconciliation. Both clients get the original prompt in a
   fresh thread over their retained workspace, with no grader feedback. This tests
   recovery of source and host state without relying on native thread history.
4. Independently apply the same checks to both candidates, using a restored snapshot
   for Foundry. Compare file scope and run the legacy test. Apply a separate seeded
   250-operation inventory simulation that checks stock and reports after every
   step and reopens the database every 17 steps. Only the five pinned checks
   participate in the Foundry controller decision.

The contract covers legacy data migration, replay of combined lines after
cancellation, all-or-nothing validation and stock updates, CLI error behavior,
and concurrent identical or competing reservations using separate connections.
Race checks are samples, not proofs of correctness under all schedules.

## Reproduce

Run from the repository root with Python 3.11+ and an authenticated local Codex
installation. Use a new private directory outside Git. The three live phases
consume model usage. These are trusted local fixtures with host-side Python grading.
Generated source, databases, receipts and logs stay outside this repository.

```sh
export PYTHONPATH=src
study="$HOME/foundry-inventory-study"
python3 scripts/benchmarks/inventory.py prepare --root "$study" --model gpt-6.3-astra
python3 scripts/benchmarks/inventory.py control --live --root "$study"
python3 scripts/benchmarks/inventory.py interrupt --live --root "$study"
```

Review both interrupted workspaces and record the findings in a file outside
the checkouts. The review reference is a host assertion. A process group sample
alone cannot rule out detached descendants. The interruption phase never sends
a signal to a stored PID. The recovery phase refuses changed source or a second
launch under the same run identity. Use --arm direct or --arm foundry to run one
remaining recovery after a separately reviewed interruption.

```sh
python3 scripts/benchmarks/inventory.py recover --live --root "$study" --review "$study/review.txt"
python3 scripts/benchmarks/inventory.py audit --root "$study"
```

## Live results

The trial used gpt-6.3-astra, Codex CLI 0.179.0-alpha.5.1 and Python 3.13
with seed commit `47f114d3d5926454570e9dd6b0b9e4ee400d4471`.
Each condition had one pair. No grader feedback or implementation help was given.

| Client and condition | Before kill | Final turn and setup | Combined client time | Final turn tokens |
| --- | ---: | ---: | ---: | ---: |
| Foundry control | — | 150.134 s | 150.134 s | 230,423 |
| Direct control | — | 170.554 s | 170.554 s | 273,162 |
| Direct interrupted | 40.272 s | 122.215 s | 162.487 s | 199,776 |
| Foundry interrupted | 37.435 s | 141.045 s | 178.480 s | 180,236 |

All four candidates passed the five acceptance checks, the existing unit test,
and the file-scope check. Each passed the independent 250-operation simulation
and ten additional concurrency runs. Both interrupted clients had changed only
shop/db.py at the trigger. Both retained that migration byte-for-byte through
the end of the second turn.

No tracked descendants remained at the five-second observation. A later scan
found no open files in either checkout. The operator reviewed both diffs and
checked the saved turn for Foundry. Its monitor had recorded blocked, with one
attempt, no evidence and reconciliation required. The resumed attempt produced
a verified completion. Both fresh threads used the retained workspace. This
does not measure native Codex thread continuation.

Elapsed client times include setup and Foundry's internal verification where
applicable. They exclude the observation delay, operator review, and external
scoring. Token counts include cached inputs and cover only completed turns.
The interrupted turns lack comparable final usage, so their total token cost
is unknown. Foundry finished sooner in the control and later after interruption.
With one pair per condition, these timings cannot establish a speed advantage.

Foundry manifests verified during audit:

- Control `sha256:c04fe90796264a7c239ab7e39e8c022cd4c441187f87888bb37610c45dfa1c52`
- Recovered `sha256:9df32a562d4e4f628007e6d42607acdb580871fc96e6edd34e23293c666a67de`
