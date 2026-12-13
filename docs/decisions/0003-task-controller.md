# 0003: Event-sourced task transitions with revision guards

Status: implemented for milestone one.

Keep task state in committed transition events instead of maintaining a second
mutable table. Each command stores input and resulting state together. Recover by
reading the latest state. Atomic expected-sequence checks prevent two workers from
claiming the same revision. Stable command IDs make uncertain acknowledgments safe
to retry; old receipts remain distinguishable from current state.

Pin required check versions when creating/revising tasks. Completion requires a
complete set of passing evidence for the exact requirement and source snapshot.
Check execution and evidence authenticity remain the future runner's responsibility.

Use explicit worker tokens and manual interruption/reconciliation initially.
Automatic lease expiry could start a second worker while the first is still taking
external actions. Defer runtime cancellation and leases until an adapter experiment
establishes their semantics. Attempt limits apply across requirement revisions;
there is no implicit budget reset. Time and monetary budgets are not implemented.

Tradeoff: full state snapshots in events and linear task-history reads favor a small,
auditable first implementation over large-scale efficiency. Optimize after measurement.
