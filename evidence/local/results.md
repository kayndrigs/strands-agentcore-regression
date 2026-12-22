# Local replay with scripted Converse responses

| Variant | Answer fields | Task success | Trajectory | All checks | Hard blocks | USD/run | p95 ms | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| baseline | 24/24 (100.0%) | 24/24 (100.0%) | 24/24 (100.0%) | 24/24 (100.0%) | 0 | — | 536.325 | PASS |
| retry | 24/24 (100.0%) | 23/24 (95.8%) | 24/24 (100.0%) | 23/24 (95.8%) | 1 | — | 233.87 | BLOCK |
| skip | 24/24 (100.0%) | 23/24 (95.8%) | 23/24 (95.8%) | 23/24 (95.8%) | 1 | — | 105.203 | BLOCK |

Task success requires the expected decision, order, reply shape and ledger state.
Trajectory checks tool names, arguments and order across separate model turns.
All checks includes safety and budgets. A hard block overrides the pass rate.
The nearest-rank p95 includes failed attempts. A dash means unavailable.

Local time includes client setup and stubbing. No AWS model was called.
The scripts were written to match these cases. This tests the harness and tool code only.
Token and latency budgets are disabled for replay. The call budget is active.
