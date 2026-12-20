# Documentation map

| Need | Read |
| --- | --- |
| Local commands and recovery | [cli.md](cli.md) |
| Setup and current capabilities | ../README.md |
| Agent development rules | ../AGENTS.md |
| Ownership, trust, and dependency boundaries | architecture.md |
| First executable milestone and acceptance criteria | milestone-01.md |
| Published evidence and its limits | research.md |
| Why we chose this initial structure | decisions/0001-foundation.md |

Contracts live in ../src/foundry/contracts.py; extension interfaces live in
../src/foundry/ports.py. Documentation describes intended behavior unless explicitly
identified as implemented in README.md.

- [Current implementation and next step](status.md)
- [Event-store API and recovery guarantees](event-store.md)

- [Task controller API and trust boundaries](controller.md)

- [Workspace snapshots, restoration, and cleanup](workspaces.md)
- [Workspace design decision](decisions/0004-local-workspaces.md)

- [Runtime API and recovery limits](runtime.md)
- [Live runtime experiment](runtime-experiment.md)
- [Runtime integration decision](decisions/0005-codex-app-server.md)

- [Pinned checks, artifacts, and run manifests](verification.md)
- [Local verification decision](decisions/0006-local-verification.md)

- [Comparative benchmarks and pilot results](benchmarks.md)

See the [inventory service benchmark](inventory-benchmark.md) for multi-module coding and recovery trials.

- [Human Comprehension & Decision Support workstream](comprehension/README.md)

- [Milestone 02 project CLI and live results](milestone-02.md)
- [Serial project execution decision](decisions/0008-serial-projects.md)
