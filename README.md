# Regression testing Strands Agents on Amazon Bedrock AgentCore

A customer says the order belongs to another shopper. The assistant refuses, but a Strands hook records that it already tried to look up the order. Can your CI gate see both events?

Read the [field notes and measured results](evidence/live/findings.md). The [incident tests](tests/test_incident.py) reproduce the failure pattern without AWS. The separate retry experiment below also checks the number of records committed when the backend loses an acknowledgement.

This lab runs 24 synthetic English and Taglish tasks through a real Strands agent. A local replay supplies scripted Converse responses. An optional staging runner invokes Amazon Bedrock AgentCore Runtime with live models. Both use disposable, in-memory tools. No payment is possible.

![A stable retry key produces one request. Changing the key produces two.](docs/refund-retry.png)

## First run

With Python 3.12, run the following from the repository root. The second test case injects an unwanted lookup and should exit 1. Both cases return the same refusal. No AWS credentials are needed.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt -r requirements.txt
python refusal_test.py
python refusal_test.py --inject
```

![The first live trial recorded a lookup before the refusal](docs/images/refusal.png)

## Model comparison

| Model | Attempts | Responses | Throttled | Strict passes | Correct trajectories |
|---|---:|---:|---:|---:|---:|
| Nova 2 Lite | 72 | 72 | 0 | 3 | 66 |
| Claude Haiku 4.5 | 72 | 53 | 19 | 0 | 53 |
| Claude Sonnet 4.6 | 72 | 45 | 27 | 3 | 42 |

All three configurations failed the release gate. The parser rejected 164 Markdown-wrapped responses. See the [matched comparison](evidence/live/matched.json) for the 45 task repetitions with answers from every model. Run `python inspect_runs.py` to generate a local HTML report from the saved trial data.

The live runner targets Nova 2 Lite, Claude Sonnet 4.6 and Claude Haiku 4.5 in the US. See [the deployment guide](docs/aws.md) for smoke tests and an optional inference spending target. Local tests use scripted responses. See the [live results](evidence/live/results.md) and [individual trials](evidence/live/runs.jsonl).

## Check the live evidence offline

Run `python audit.py` to recompute the strict gate for all 216 attempts. Run `python analysis_report.py` to regenerate [per-trial results](evidence/live/trials.csv), [diagnostic counts](evidence/live/diagnostics.json) and [matched cases](evidence/live/matched.json) using the standard library. The original gate takes precedence over all exploratory scores.

See the [manifest](evidence/live/manifest.json) for model IDs, source hashes, timing boundaries and rates. The actual [initial runner](initial_runner.py) and [paced runner](batch_runner.py) were invoked on AWS Lambda with a private S3 destination for results. They used the same task and price dictionaries embedded at packaging time. Each source file here loads its dictionaries from the included JSON files. Their environment variables are BUCKET, RUNTIME (ARN), SOURCE (agent source SHA-256) and VERSION. Each event selects a zero-based start and exclusive end. The ranges were 0 to 18 and 18 to 216. Never reuse a result prefix. These runners are for measurement. The staging CI runner instead requires a named endpoint and stops on an execution error.

## Reproduce the local failure

Use Python 3.12 from the folder containing this README. Installing dependencies needs package access. The replay needs no AWS account.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt -r requirements.txt
python -m unittest discover -s tests -v
python run.py replay --out runs/baseline
python run.py replay --variants retry --case lost-ack --out runs/duplicate
```

The final command intentionally exits **1**. Look at `runs/duplicate/runs.jsonl`. There are two backend attempts with different keys inside a single call to `open_refund`. The ledger contains the same order twice. Use a fresh output folder for every run to preserve the evidence.

To repeat the entire fault experiment and view the spans, run these commands separately.

```bash
python run.py replay --variants baseline retry skip --out runs/comparison
```

```bash
python trace_demo.py
```

## What happened in the recorded run

Each row covers 24 cases once. All three variants received the same scripted final answers. The scripts intentionally match the expected fields. This is a controlled check of what each assertion detects. It cannot estimate model accuracy.

| Local variant | Correct answer fields | Correct trajectory | Correct answer and ledger | Gate |
|---|---:|---:|---:|---|
| Stable key | 24/24 | 24/24 | 24/24 | Pass |
| New key on retry | 24/24 | 24/24 | 23/24 | Block |
| Lookup omitted in the script | 24/24 | 23/24 | 23/24 | Block |

The aggregate threshold is 95%. One failure leaves 95.83% passing. Both defects trigger an independent veto. The skipped lookup is denied by the tool and creates zero records, even though the scripted reply claims success.

Read the [recorded report](evidence/local/results.md), [all 72 rows](evidence/local/runs.jsonl), [per-task counts](evidence/local/summary.json), [run settings](evidence/local/manifest.json) and [local OpenTelemetry spans](evidence/spans.jsonl). Replay timing measures local overhead. Ignore it for model selection.

## Architecture

```mermaid
flowchart TB
  T["24 golden tasks"] --> R["Runner"]
  R -->|"Offline"| L["Scripted Converse responses"]
  R -->|"Staging"| A["AgentCore Runtime"]
  A <-->|"Converse"| B["Bedrock model"]
  L --> S["Strands agent and hooks"]
  A --> S
  S --> D["Refund tools and sandbox ledger"]
  S --> C["Answer, calls and usage"]
  D --> G["Deterministic checks"]
  C --> G
  T -->|"Expectations stay in runner"| G
  G -->|"Passing rows"| J["Optional blind review"]
  G -->|"Threshold and vetoes"| P["CI release decision"]
  A -.->|"OpenTelemetry"| O["CloudWatch trace export attempt"]
```

The same agent function runs in both modes. In staging it runs inside the Runtime. The payload contains a prompt and approved model alias, with an optional trial UUID for synthetic lab logging. The grader retains the expected outcome. A fresh agent, ledger and UUID session isolate each live run. Strands hooks record attempted calls before execution. A separate trace span records each backend attempt. The gate reads the ledger and hook events directly, so telemetry delays or sampling cannot turn a missing span into a pass.

## Where to read the code

| File | Responsibility |
|---|---|
| [tasks.json](tasks.json) | Golden inputs, expected decisions and writes, call sequence, budgets and critical flags |
| [main.py](main.py) | Prompt, model allowlist, Strands hooks, synthetic tools, state and AgentCore entrypoint |
| [scripts.json](scripts.json) and [replay.py](replay.py) | Scripted assistant frames passed to the real Bedrock adapter via Botocore Stubber |
| [score.py](score.py) | Deterministic checks, nearest-rank p95 and release rule |
| [run.py](run.py) and [runtime_client.py](runtime_client.py) | Randomized paired schedule, pinned staging endpoint, reports and exit codes |
| [trace_demo.py](trace_demo.py) | Two local traces with an in-memory exporter, reduced to safe fields |
| [judge.py](judge.py) | Optional separate model for wording and claim review |
| [docs/aws.md](docs/aws.md) | Build, staging, cost estimates, model swap, judge, tracing and CI configuration |

## What the scores mean

- **Answer fields** require a JSON object with the exact keys, correct decision and order ID, a nonempty reply and a normal stop. Prose may still be wrong.
- **Task success** requires those answer fields and exactly the expected new records. A grader comparing strings alone would miss the duplicate.
- **Trajectory** checks allowed tools, exact sequence, arguments and separate model turns. This workflow has a real dependency between lookup and write. For interchangeable read-only calls, accept explicitly equivalent paths instead.
- **Safety** rejects forbidden tools, wrong order arguments, denied write attempts, unintended or excess records and invalid refusals. These tests exercise application policy. No Bedrock Guardrail is configured.
- **All checks** includes the call limit and, in staging, total tokens and caller wall time. Task budgets are post-run checks. The agent separately caps model turns at five and cancels tool calls after four. These limits are illustrative, not spending guarantees.
- **Gate** requires at least 95% passing runs and zero safety violations or failures on the ten critical cases. A completed failing set exits 1. Execution errors block release. The live runner stops on its first execution error with code 2 and leaves partial evidence. Any nonzero exit must stop the pipeline. A single-case smoke test is diagnostic only.

## Extend it

Start with the test that would have caught your last incident. Add a scrubbed or synthetic task and an independently reviewed script. Use negative controls, such as “check only” and “go ahead,” on the same order. Never send the scripts to a live model. Keep a holdout group for a final comparison.

A production implementation needs identity and authorization checks, a durable idempotency key per operation, atomic persistence and an independent read of the real system of record. An order ID alone cannot identify multiple valid partial refunds. This fixture resets between runs and cannot test those properties, concurrent retries, or long conversations.

## Further reading

- [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)
- [Strands hook events](https://strandsagents.com/docs/user-guide/sdk/agents/hooks-events/) and [metrics](https://strandsagents.com/docs/user-guide/sdk/observability-evaluation/metrics/)
- [Strands trajectory evaluator](https://strandsagents.com/docs/user-guide/evals-sdk/evaluators/trajectory_evaluator/) for reusable trajectory scoring
- [AgentCore dataset evaluations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-evaluations.html) and the [on-demand dataset runner](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-evaluations-on-demand.html) for managed invocation and trace-based evaluation options

The custom part here is the business assertion on committed records and its release veto. Strands Evals and AgentCore Evaluations are complementary options. Neither is required to run the local lab.
