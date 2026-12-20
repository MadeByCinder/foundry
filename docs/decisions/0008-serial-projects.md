# 0008 Serial project execution on verified snapshots

Store one immutable plan and base snapshot per project in the session store.
Derive progress from the existing task controller and validated verification
receipts. Keep project scheduling independent of provider implementations.
Use one project lock plus existing worker locks. Task IDs use project/ID/name.

A serial topological order gives each task one unambiguous input snapshot.
Compared with independent branches, this avoids merge conflicts and simplifies
restart at the cost of parallelism. Earlier checks run again on each successor.
This adds execution cost and requires persistent acceptance criteria. The last
task adds mandatory integration checks. Project completion therefore depends on
one coherent final evidence set. Derived briefings cannot grant completion.

Revisit parallel branches when independent work dominates elapsed time and
a merge policy can preserve these same evidence and recovery guarantees.
