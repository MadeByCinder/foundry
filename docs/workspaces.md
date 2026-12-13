# Local workspace provider

`foundry.workspaces.LocalWorkspaceProvider` implements the internal workspace port
on POSIX systems with Git installed. It creates independent local clones with
`--no-local`, detached at a resolved commit, without changing the source checkout,
index, branch, or uncommitted files. Preparation starts from committed source;
uncommitted source changes are not implicitly imported. This is source separation,
not process, credential, filesystem, or network isolation. No security sandbox exists.

## API

```python
from foundry.workspaces import LocalWorkspaceProvider

provider = LocalWorkspaceProvider('/absolute/runtime-storage/workspaces')
workspace = provider.prepare('/absolute/source/repo', 'explicit-commit-or-ref', 'task-1-prepare')
path = provider.reopen(workspace)
# Stop all writers before capturing or retiring a checkout.
snapshot = provider.snapshot(workspace)
provider.cleanup(workspace)
restored = provider.restore(snapshot, 'task-1-restore')
restored_path = provider.reopen(restored)
```

Storage must be outside repositories, in a new/empty directory or a previously
initialized provider directory. Initialize the provider once before starting
concurrent callers. The root, records, and snapshots belong to the trusted host;
workers must not receive write access to them. Handles are IDs, not caller-provided
paths. Callers must stop writers before snapshot, restore retry, or cleanup.
Provider operations use a host-local advisory lock; this does not fence workers.

Repeated preparation or restoration with identical operation parameters returns
the original workspace, preserving acknowledged work. Conflicting parameters fail.
The first preparation pins the resolved commit in its record, so recovery does not
silently follow a moved branch. If its source or commit becomes unavailable during
initialization, preparation fails and can be retried after that prerequisite is fixed.
Ready workspaces and published snapshots are independent of the source repository.

## Snapshot contract

SHA-256 identifies a versioned canonical JSON document containing the source tree.
Snapshots live outside checkouts and survive cleanup. Snapshot identity includes:

- Exact regular-file bytes and the presence of any executable bit.
- All untracked and ignored files, including binary files.
- Symlink target strings without following links, including external/dangling targets.
- Empty directories and relative path names.

The working tree is authoritative: staged-only versions and index staging are not
captured. Deletions are represented by absence. Root `.git` metadata, history,
branches, timestamps, owner/group, ACLs, extended attributes, hard-link relationships,
and permission bits other than executable status are excluded. Restoration creates
a fresh Git repository with an unborn HEAD and unstaged source files; it does not
reconstruct the original index or commit graph. Snapshot content identity round-trips.
Ignored content may contain secrets; choose workspace contents accordingly. This is
not a secret scanner, and there is no size limit or streaming large-artifact support.

Submodules (including index gitlinks), nested Git repositories, special files such
as FIFOs/sockets/devices, and mounted directories on other devices are rejected.
Unsupported source is never silently omitted. Snapshots are captured twice and
compared to detect common races; this is not an atomic filesystem snapshot and does
not substitute for stopping writers. Hash checks detect altered snapshot bytes;
they do not authenticate evidence from an untrusted storage owner.

## Recovery and cleanup

Atomic file replacement and file/directory fsync publish records and snapshots.
Preparation records `building` before cloning/materializing and `ready` only after
flushing the checkout. A retry rebuilds only an owned, unacknowledged `building`
checkout. Never expose it to a worker before preparation returns. If a crash occurs
between directory allocation and recording ownership, the unrecorded directory is
left untouched and retry allocates another. Partial temporary metadata files may
also remain. There is deliberately no broad orphan sweep.

Cleanup persists `cleaning` before deletion and `cleaned` afterward. Retry reconciles
partial deletion or an already-removed container. Tombstones prevent old prepare
operations from silently allocating a replacement; use a new operation ID. Snapshot
records are retained indefinitely; retention/garbage collection is not implemented.

Cleanup checks recorded device/inode ownership, strict handle/path formats, and
symlink-free managed ancestors. It refuses replaced or unknown containers and
cross-device mounted directories, and does not follow links inside checkouts.
An owned container and all its contents are disposable. No source checkout, sibling
workspace, snapshot, or unrecorded directory is swept. These checks assume a trusted,
quiescent host: they are not a defense against concurrent malicious path replacement,
same-device mount tricks, or control-plane record tampering.

Tests exercise actual temporary Git repositories and subprocess exits during clone,
restore, snapshot publication, and cleanup, plus source preservation, concurrent
retries, round-trip identities, corruption rejection, and cleanup guards. They do
not demonstrate power-loss, disk-failure, distributed-filesystem, Windows, security
sandbox, or live-runtime integration guarantees.
