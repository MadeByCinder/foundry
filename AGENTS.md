# Working on Foundry

## Read first

Read README.md, then docs/architecture.md. Use docs/index.md to find task-specific
guidance. Inspect the relevant module and tests before editing. This file governs
agents developing Foundry; future prompts/ files will govern agents run by Foundry.

## Commands

- Syntax: `python3 -m compileall -q src`
- Tests: `PYTHONPATH=src python3 -m unittest discover -s tests -v`

Run relevant checks and report exactly what ran. Never equate syntax checks,
mocked runtimes, or interface declarations with a working end-to-end harness.

## Boundaries

- contracts.py is provider-independent data; ports.py defines integration interfaces.
- Orchestration will depend on these interfaces, never directly on a provider SDK.
- Session records and privileged credentials must survive independently of sandboxes.
- Agents may propose completion; a separate controller must check required evidence.
- Evidence applies to an explicit source snapshot and acceptance-contract version.
- Changed requirements or source snapshots require reassessing evidence applicability.
- External effects require reconciliation after an uncertain outcome; do not blindly retry.
- Plans and derived memories cannot silently change approved requirements.
- Keep execution strategy configurable. Do not require multiple agents or context resets.

## Editing conventions

Prefer small modules with explicit names and typed boundaries. Add dependencies only
for a concrete need; record architectural changes in docs/decisions/. Keep public
docs and commands current. Do not create empty modules for hypothetical features.
Do not store secrets, customer data, generated logs, or managed checkouts here.
