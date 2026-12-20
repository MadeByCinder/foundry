# 0007 Local CLI worker monitoring

The first SIGKILL experiment left durable running state after the worker exited.
Use a local child process observing a private pipe, plus the existing per-task
file lock. Start the monitor before claiming. The pipe wakes the monitor on
abrupt exit without a timer. The lock excludes live workers. Check the recorded
CLI owner, attempt and controller revision under that lock to fence stale monitors.
After simultaneous loss of both processes, the next CLI inspection or execution
checks the same invariant.

Only abandoned running and unfinished verification attempts require a new
interrupt. Preserve finished receipts for explicit validation and submission.
The monitor never infers process quiescence from lock release. A live hung worker
still owns the lock. Distributed workers would need a different ownership protocol.
