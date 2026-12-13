# 0001: Small core with replaceable execution

Status: provisional; revisit after the first end-to-end evaluation.

Use Python 3.11+, standard-library contracts, and Protocol interfaces. Python is
our implementation choice, not a recommendation uniquely established by the sources.
We can invoke or integrate another runtime through its supported process/API boundary.

Reuse a coding runtime rather than building a new model/tool loop. Separate session
storage, workspace execution, and verification. Defer provider selection until a
small adapter experiment establishes resume, event, permission, and artifact behavior.

Avoid a mandatory planner/generator/evaluator pipeline. Treat execution strategies
as replaceable and measure added stages against a simpler baseline.

Create modules when they have executable responsibilities. Do not scaffold a large
directory tree of empty planners, memory systems, or specialist agents.

Tradeoff: early interfaces will change as a real runtime reveals integration needs.
These are internal boundaries, not a promised stable public SDK.
