# Foundry

Foundry is a project orchestration layer for AI-assisted software development.
It connects requirements to implementation tasks and revision-specific evidence,
using replaceable coding runtimes and isolated execution environments.

## Status

Implemented: SQLite-backed durable session events with ordered writes, retry
deduplication, conflicting-identity rejection, and crash-recovery tests.
No model calls, scheduler, sandbox, deployment, or completion enforcement exists yet.
See [current status](docs/status.md) and [event-store semantics](docs/event-store.md).

## Start here

- [Agent instructions](AGENTS.md)
- [Documentation map](docs/index.md)
- [Architecture](docs/architecture.md)
- [First milestone](docs/milestone-01.md)
- [Research and design rationale](docs/research.md)

## Development

Requires Python 3.11 or newer. Runtime dependencies: none at this stage.

```sh
python3 -m compileall -q src
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Compilation checks syntax only. Tests cover contracts, concurrent event writes,
retry conflicts, and abrupt-process recovery; they do not establish end-to-end coding.
On this Mac, `/opt/homebrew/bin/python3.13` is the validated interpreter; the system
`python3` resolves to 3.9 and does not satisfy this project's minimum version.
Packaging configuration is provided for future editable installs.
Keep project workspaces, credentials, and run artifacts outside this repository.
