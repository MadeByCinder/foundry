# 0006: Pinned local acceptance checks and durable manifests

Status: accepted, December 12, 2026.

The controller already enforces evidence applicability, but runtime proposals and
manually asserted evidence do not demonstrate that acceptance checks ran.

Implement a local Verifier adapter that executes host-pinned commands against a
fresh restoration of the submitted snapshot for each check. Hash the command,
executable, environment, timeout, and declared host-owned acceptance inputs before
creating a task. Persist intent before execution and content-address all results,
output, and run manifests outside disposable source. Bind optional runtime
provenance to a matching completed runtime event.

The orchestration runner depends only on the Verifier port and existing controller
gates. Only all-passed matching evidence can complete a task. Missing, skipped,
failed, and errored checks remain explicit. Uncertain execution interrupts the task
and retains workspaces for reconciliation; unfinished verification is never replayed
automatically. Completed receipts are reused without executing effects again.

This first executor supports trusted local commands, not adversarial isolation or
hermetic environments. Writable restorations and before/after hashes detect
persistent source drift but cannot prevent transient tampering. Process-group
shutdown cannot prove detached descendants stopped. Artifact hashes detect content
corruption but do not authenticate a compromised host. Stronger executor isolation,
external reconciliation, CLI integration, and comparative evaluation remain future
work. See ../verification.md for the implemented API and failure behavior.
