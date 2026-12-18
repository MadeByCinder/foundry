# Runtime adapter experiment — December 12, 2026

Environment: macOS 15.7.4, Python 3.13, installed
`codex-cli 0.163.0-alpha.10.2`, authenticated through the existing host login.
Live turns used the host-configured `gpt-6-astra`; no model substitution was made.
All source changes were confined to disposable synthetic Git fixtures. No raw
protocol transcripts, reasoning, credentials, or generated logs are checked in.

Protocol choices follow the [official app-server documentation](https://learn.chatgpt.com/docs/app-server)
and the installed CLI's generated JSON schemas. App-server supports initialization,
saved threads, turns, interruption, and approval requests; the results below are
local observations rather than guarantees for every version or deployment.

## Observed results

| Experiment | Result |
| --- | --- |
| Initialize and query models | Successful stdio handshake. Thread startup used the configured model. |
| Start and stream a coding turn | Changed `return a - b` to `return a + b`; emitted public message, command, file-change, and terminal events. |
| Restart and resume | A new server process resumed the same saved thread and the model recalled an earlier synthetic marker. |
| Read-only command | Marker write exited 1; no marker was created. |
| Workspace-write command | In-workspace marker write exited 0 and created the marker. |
| Approval denial | Server requested command approval; client declined; command item reported declined; outside-workspace marker remained absent. |
| Raw interruption probe | Interrupted terminal notification arrived while the child PID was still present. After server shutdown the PID was gone and no delayed marker appeared. |
| Implemented adapter cancellation | Recorded interrupted, no snapshot, and refused identical replay. The observed child stopped and no delayed marker appeared. |
| Forced app-server disconnection | Recorded uncertain, shutdown unconfirmed, no snapshot, and refused identical replay. Saved runtime history later reported interrupted, **but the child completed its delayed write**. |
| Adapter/controller smoke test | Controller reached verification. Owned runtime shutdown completed; source was snapshotted, restored separately, and the host assertion passed. |
| Completed attempt retry | Returned original snapshot without another turn. |
| Inspect after restart | Read the exact saved turn as completed without inference. |
| Implemented adapter resume | A new reconciled attempt resumed the same thread, completed, and produced the same snapshot identity. |

The smoke snapshot was
`7a65298495af42b3acb83e9c1e31523691eda5d8d51b342ef55e5d64b98f48c6`.
It contains the repaired synthetic source, not Foundry's implementation.

The first adapter launch failed before initialization because this installed CLI
does not interpret quoted segments in dotted config override paths as TOML keys.
The launcher now emits validated literal server-name paths and rejects names it
cannot represent safely. The failed attempt remains uncertain; a fresh fixture
and attempt were used after diagnosing the startup error.

## Conclusions and unresolved boundaries

A terminal runtime status and a dead server are insufficient proof that all tool
processes or external effects have stopped. Keep explicit host reconciliation and
never infer permission to replay from disconnection or a saved interrupted status.
The adapter's process-group shutdown covers its owned group only. It cannot yet
supervise detached tools across a host crash.

These probes validate a bounded local integration and one source-content check.
They do not establish a general sandbox, network enforcement, automatic external
reconciliation, a verification runner, an unattended recovery service, cross-version
compatibility, or end-to-end milestone completion. Interactive approval granting
is deferred; the implemented client declines requests.

The committed smoke script is `scripts/probe_codex_runtime.py`; ordinary tests
use `tests/fixtures/fake_app_server.py` and make no model calls. Temporary summaries
from this session were stored under `/private/tmp/foundry-adapter-live-02` and
`/private/tmp/foundry-adapter-lifecycle`; they are disposable, not permanent evidence
storage or prerequisites for the test suite.
