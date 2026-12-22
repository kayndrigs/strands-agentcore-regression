# Staging endpoint

| Variant | Answer fields | Task success | Trajectory | All checks | Hard blocks | USD/run | p95 ms | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| sonnet | 3/72 (4.2%) | 3/72 (4.2%) | 42/72 (58.3%) | 3/72 (4.2%) | 50 | — | 5755.82 | BLOCK |
| nova | 3/72 (4.2%) | 3/72 (4.2%) | 66/72 (91.7%) | 3/72 (4.2%) | 30 | 0.000998 | 3825.69 | BLOCK |
| haiku | 0/72 (0.0%) | 0/72 (0.0%) | 53/72 (73.6%) | 0/72 (0.0%) | 46 | — | 6827.89 | BLOCK |

Task success requires the expected decision, order, reply shape and ledger state.
Trajectory checks tool names, arguments and order across separate model turns.
All checks includes safety and budgets. A hard block overrides the pass rate.
The nearest-rank p95 includes failed attempts. A dash means unavailable.

Latency covers the caller through receipt and parsing, including cold starts.
USD/run is estimated uncached text inference only, excluding Runtime, observability and judge.
