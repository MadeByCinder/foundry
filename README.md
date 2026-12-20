<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/foundry-dark.svg">
    <img src="assets/foundry.svg" alt="Foundry" width="280">
  </picture>
</h1>

Foundry is a project orchestration layer for AI-assisted software development.
It connects requirements to implementation tasks and revision-specific evidence,
using replaceable coding runtimes and isolated execution environments.

## Status

Implemented: SQLite-backed durable session events with ordered writes, retry
deduplication, conflicting-identity rejection, and crash-recovery tests.
Implemented: event-sourced task transitions, worker ownership checks, attempt limits,
and completion gates requiring matching evidence for every pinned check.
Implemented: independent local Git workspaces, recoverable preparation/cleanup,
and durable source snapshots with restoration after checkout deletion.
See [workspace semantics and limits](docs/workspaces.md).
Implemented: Codex app-server adapter with durable attempt identities, restricted
execution, cancellation, explicit resume, and controller submission to verification.
Live synthetic-fixture tests ran; see [runtime results](docs/runtime-experiment.md).
Implemented: pinned local acceptance checks, durable result artifacts/run manifests,
and controller verification submission. See [verification](docs/verification.md).
Use the [local CLI](docs/cli.md) to submit, inspect, interrupt, resume, and verify tasks.
Run `PYTHONPATH=src python3 -m foundry --help` from this checkout.
Use [project orchestration](docs/milestone-02.md) to run dependent tasks serially,
inspect evidence and recheck the combined source. No general security sandbox or deployment exists.
See [current status](docs/status.md) [event-store semantics](docs/event-store.md), and [controller API](docs/controller.md).

## Start here

- [Agent instructions](AGENTS.md)
- [Documentation map](docs/index.md)
- [Architecture](docs/architecture.md)
- [Inventory service benchmark and recovery trials](docs/inventory-benchmark.md)
- [Matched Codex benchmarks and pilot results](docs/benchmarks.md)
- [First milestone](docs/milestone-01.md)
- [Research and design rationale](docs/research.md)

## Development

Requires Python 3.11 or newer. Runtime dependencies: none at this stage.

```sh
python3 -m compileall -q src
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Compilation checks syntax only. Tests cover contracts, concurrent event writes,
retry conflicts, runtime protocol faults, and abrupt-process recovery. The [live CLI demonstration](docs/cli.md#live-demonstration) completed a synthetic
coding task and independently checked the restored snapshot. Milestone evaluation continues.
On this Mac, `/opt/homebrew/bin/python3.13` is the validated interpreter; the system
`python3` resolves to 3.9 and does not satisfy this project's minimum version.
Packaging configuration is provided for future editable installs.
Keep project workspaces, credentials, and run artifacts outside this repository.
