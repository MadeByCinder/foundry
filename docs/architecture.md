# Architecture

## Ownership

Foundry owns approved requirements, task dependencies, execution policy, durable
events, evidence applicability, and integration decisions. An existing coding
runtime owns its model/tool loop. Workspaces execute code with scoped access.
Do not implement a second competing model loop around a runtime's internal loop.

## Stable boundaries

1. Session store: ordered, append-only public execution events and recoverable state.
   Never request or store private model reasoning. Store tool activity, observable
   outcomes, decisions, and references to redacted artifacts instead.
2. Agent runtime: accepts a bounded task, returns a proposal and artifacts. The
   Codex app-server adapter persists attempt/thread/turn identities and supports
   inspected continuation. TaskRunner submits proposals to verification, never
   completed status. See runtime.md for process and recovery limits.
3. Workspace provider: prepares and inspects disposable environments, snapshots
   changes, and cleans up. The local provider uses independent clones and durable content snapshots outside
   disposable checkouts (see workspaces.md). A checkout alone is not a security sandbox.
4. Verifier: checks an immutable source snapshot against a versioned acceptance
   contract and emits evidence. Agent-written tests are useful but insufficient alone.
5. Controller: implements versioned task transitions, attempt limits, worker
   ownership, and required-evidence gates. Reconciliation is a trusted caller
   attestation. Runtime interruption and saved-turn inspection are implemented;
   external-effect reconciliation and detached-process supervision are not.
   Monetary/time budgets remain future work.

Core contracts have no provider imports. Concrete adapters will implement ports.
Start with one runtime and one workspace provider; do not implement multiple vendors
just to demonstrate abstraction.

## State and evidence

Durable storage must be outside disposable execution environments. Every run needs
stable project/task/run IDs. Events need stable operation IDs for idempotency.
Record requirement version, source snapshot, check identity/version, configuration,
tool/runtime/model versions, and artifact references with verification results.
The local verifier records these in content-addressed run manifests and executes
host-pinned checks on fresh restorations. See verification.md for trust limits.

A failed, errored, or skipped required check cannot count as passed. Aggregate
verification must check that every required check has evidence for the same snapshot
and contract version. Passing one check does not establish task completion.

After a crash, reconcile unfinished external operations before repeating them.
Restarting inference is not sufficient recovery for a command that already took effect.

## Context and memory

Approved project records are authoritative. Searchable event history provides
provenance. Derived memory is advisory, scoped, versioned, and correctable. Its
contents must not override requirements. Context selection is replaceable independently
of storage. Do not implement automatic memory consolidation in milestone one.

## Execution and integration

Allow continuous execution or decomposition based on task needs and evaluations.
Independent evaluator roles need not mean simultaneous agents. Use deterministic
checks first and calibrated model judgment where necessary. Pin acceptance criteria
before execution; changes are explicit revisions, not an easier route to passing.

The [project runner](milestone-02.md) restores the verified predecessor and
reruns cumulative checks on each candidate. Parallel integration remains future work.
Individual branch success does not imply project integration success.

## Trust

Keep orchestrator secrets and acceptance policy out of writable agent workspaces.
Tools and repository contents are untrusted inputs. Enforce permissions in the
executor and controller, not solely through prompts. Separate proposed changes to
Foundry from the configuration currently governing a run.
