# 0005: Stdio app-server with durable execution intent

Status: implemented and exercised locally; revisit with stronger process supervision.

Use Codex app-server behind the provider-independent AgentRuntime port. Keep
Foundry's controller responsible for ownership and evidence gates. The adapter
owns transport, thread/turn identity, cancellation requests, and source proposals.
TaskRunner connects the two without allowing model output to verify its own work.

Persist intent before sending non-idempotent runtime requests. Reuse only completed
receipts automatically; refuse uncertain attempts. Explicit continuation requires
host reconciliation, a new attempt ID, matching task/workspace identity, and terminal
saved runtime history. History is useful for inspection, not proof of external
quiescence: a live disconnection probe left a tool running after the server died.

Use an allowlist for public event metadata; do not save raw protocol, reasoning,
arbitrary command arguments, or tool outputs in the Foundry event log. Retain the
final public summary and task instructions with the host's redaction responsibility.
Keep authentication in the runtime's existing host configuration.

Default to restricted workspace writes, no tool network grant, and denial of all
approval requests. Future approval UI, artifact redaction/authentication, descendant
process supervision, budget accounting, and verification execution need separate
work. A process group is a useful local cleanup mechanism, not a security sandbox.
See ../runtime.md and ../runtime-experiment.md for demonstrated behavior and limits.
