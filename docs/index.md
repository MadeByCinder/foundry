# Documentation map

| Need | Read |
| --- | --- |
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
