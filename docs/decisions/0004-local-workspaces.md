# 0004: Independent local clones and source-content snapshots

Status: implemented for milestone one.

Use independent Git clones rather than worktrees to avoid modifying the user's
repository metadata and sharing mutable Git objects/configuration. Pin the first
resolved revision in an operation record, serialize host operations with a POSIX
lock, and reconcile explicit building/ready/cleaning/cleaned states after restart.
Keep durable records and content-addressed snapshots outside disposable checkouts.

Snapshots describe working source content rather than Git's staging model. Include
ignored/untracked files, links, executable flags, and empty directories; reject
unsupported nested repositories, submodules, special files, and cross-device mounts.
Restore into a fresh workspace rather than overwriting running or retained work.
This permits restoration without the original repository. Git history/index state,
full filesystem metadata, large-artifact optimization, and snapshot retention are
outside this first implementation.

Conservative ownership guards and durable cleanup intent permit safe cleanup retries.
Unrecorded allocations are left for explicit operator inspection, not automatically
swept. Trusted callers must stop workers first; neither an advisory lock nor a
separate clone is a security sandbox. See ../workspaces.md for precise limits.
