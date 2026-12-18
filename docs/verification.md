# Local verification and run manifests

Implemented with standard-library Python. `LocalVerifier` implements the `Verifier`
port; `VerificationRunner` feeds its evidence through the existing controller.
This executes trusted local checks. It is not a security sandbox.

## Pin acceptance before implementation

Use `pin_check(check_id, argv, tool_version=..., ...)` to create an immutable
`CheckSpec`, then pass `{check.check_id: check.version}` to `controller.create`.
The version is a SHA-256 digest of the complete definition: absolute executable,
executable bytes digest, arguments, host-declared tool version, timeout, explicit
environment, trusted acceptance file paths/digests, and optional skip reason.
Keep acceptance files outside agent-writable workspaces and declare them through
`trusted_files`. Pinning the executable does not pin its libraries or all host state.

```python
from foundry.verification import ArtifactStore, LocalVerifier, pin_check
from foundry.orchestration import VerificationRunner

check = pin_check(
    'addition', ('/absolute/path/to/python3', '-B', '-c',
                 'from calc import add; assert add(2, 3) == 5'),
    tool_version='host-approved Python version',
)
# Create the task with {'addition': check.version} before claiming/running it.
# After TaskRunner submits the source snapshot:
verifier = LocalVerifier(store, workspaces, ArtifactStore('/outside/repo/artifacts'))
state = VerificationRunner(controller, verifier).run(
    task_id, checks=(check,), run_id='unique-verification-attempt',
    runtime_session_id='matching-runtime-attempt',
)
```

Each required check receives a fresh restoration of the exact submitted source
snapshot. The verifier validates its content before execution, validates the
executable and declared acceptance inputs before and after execution, and compares
source content after normal exit. A zero exit code passes only when these checks
and cleanup succeed. Source mutations are errors. Missing definitions and explicit
skips produce skipped evidence; nonzero exit produces failed evidence. The
controller completes only when every required check passes for the pinned task,
requirements, snapshot, and check version.

Commands run directly without a shell. Environment inheritance is disabled; the
base is PATH=/usr/bin:/bin, LC_ALL=C, PYTHONDONTWRITEBYTECODE=1 plus explicitly
approved overrides. TMPDIR is always a fresh scratch directory outside the source.
Each stdout/stderr stream is bounded to a 64 KiB prefix. Output overflow, timeout,
cancellation, signal exit, or uncertain shutdown requires reconciliation. Further
checks are skipped, and uncertain workspaces/scratch are retained. No post-execution
snapshot or cleanup is attempted after such uncertainty. Safe normal cleanup
removes owned checkouts while leaving snapshots and artifacts intact.

## Durable receipts and provenance

Intent is written to `foundry.verification/<run_id>` before any check execution.
The first append uses a sequence guard so competing callers cannot both execute.
Completed retries with identical inputs load the saved receipt and verify artifact
hashes. Different inputs conflict. An unfinished run raises `VerificationIncomplete`;
there is no automatic rerun after a host crash or a lost result write. Inspect and
reconcile processes and external effects before starting a new run ID.

Artifacts use `sha256:<digest>` references: raw bounded output bytes, per-check
JSON results, and a versioned JSON manifest. The manifest records task and
requirement identity, exact snapshot, complete check definitions and versions,
results, timestamps, executor/platform configuration, and reconciliation state.
Result references are checked against the manifest and durable request on load.
Storage must be outside disposable checkouts and Git repositories.

When `runtime_session_id` is supplied, a completed runtime state must match the
exact task and source snapshot. The manifest records its event identity, model,
runtime version, thread and turn IDs, and shutdown field. Otherwise provenance is
explicitly `provided_snapshot`; no model execution is implied. A stored runtime
shutdown field is not proof that all detached descendants have stopped.

`VerificationRunner` uses controller revision/ownership gates. Failed checks block
completion; uncertain results or exceptions interrupt the owned task and require
reconciliation. After successful submission, inspect controller state; calling the
runner again on a completed task is rejected. The underlying verifier receipt can
still be loaded without executing commands again.

## Trust and limitations

Checks and configuration are trusted host policy. Restorations are writable; before
and after hashes detect persistent changes, not temporary changes reverted during
execution. Symlinks escaping restored source are rejected, but arbitrary commands
can access the host, network, and credentials or spawn detached descendants. A new
process group permits bounded shutdown of owned processes, not complete descendant
supervision. Checks must not leave background work running. The caller must ensure
workers are quiescent before submitting a snapshot. There is no unattended recovery.

Artifacts are content-addressed, not signed or authenticated against a malicious
host/store owner. Output is stored verbatim, so trusted checks must avoid printing
secrets. No retention/garbage collection policy deletes artifacts automatically.
There is no container, dependency lock enforcement, resource/money budget, or
claim of hermetic reproducibility. Use separately enforced isolation before
running untrusted code or granting unattended execution.

## Validation

`tests/test_verification.py` runs real subprocess checks in temporary repositories.
It covers pass/fail/controller gates, missing and skipped checks, source mutation,
fresh restoration, acceptance drift, unsafe links, timeouts, output bounds,
binary output and artifact integrity, environment isolation, cleanup failure,
concurrent attempts, stale controller ownership, runtime provenance mismatch,
and abrupt host exit after a real external effect with refusal to replay.
These tests make no model calls; the earlier live runtime experiment remains
recorded separately in `runtime-experiment.md`.
