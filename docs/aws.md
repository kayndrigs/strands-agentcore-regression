# From replay to an AgentCore staging comparison

The lab ran on AgentCore Runtime using a direct code deployment in us-east-1. The recorded experiment used DEFAULT with a live version check before each batch and source and model validation on every response. The CLI procedure below is an alternative for reproducing it with a named, pinned endpoint. The GitHub-hosted workflow and optional judge are untested. All orders are synthetic.

## 1. Build locally

Start in the repo root after following the README. Use Python 3.12, Node.js 24, npm, uv and the current AWS CLI v2 for the hosted steps. This example pins the AgentCore CLI to the version used for the local build.

```bash
npm install -g @aws/agentcore@1.7.0
bash prepare_stage.sh
```

The script creates a fresh local project in `.staging/RefundLab`, installs its CDK dependencies, selects `PYTHON_3_12`, verifies the lock, runs `agentcore build` and checks the generated zip. The CLI template default was Python 3.14 when checked. The resulting entrypoint is `["opentelemetry-instrument", "main.py"]`. Inspect the generated CloudFormation template at `.staging/RefundLab/agentcore/cdk/cdk.out/AgentCore-RefundLab.template.json` before deployment.

To rebuild an existing lab after editing the agent, update only your own generated project.

```bash
cp main.py pyproject.toml uv.lock constraints.txt .staging/RefundLab/app/agent/
(cd .staging/RefundLab && agentcore build --region us-east-1)
```

The ZIP contains dependencies for the Runtime platform. Do not commit the generated project or your AWS settings.

## 2. Create an isolated staging candidate

The following steps can create resources and incur charges. Use an authorized sandbox AWS profile. Check your target account with `aws sts get-caller-identity`. Confirm that US cross-region inference is acceptable and that the account can invoke all three listed profiles. Use the AWS and model-provider access process for any missing subscription or entitlement.

| Alias | Model | US geographic inference profile |
|---|---|---|
| nova | [Amazon Nova 2 Lite](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-2-lite.html) | `us.amazon.nova-2-lite-v1:0` |
| sonnet | Claude Sonnet 4.6 | `us.anthropic.claude-sonnet-4-6` |
| haiku | Claude Haiku 4.5 | `us.anthropic.claude-haiku-4-5-20251001-v1:0` |

The CLI deployer needs permission to bootstrap and deploy the sandbox CDK stack. The generated execution role includes model invocation, logging and tracing permissions. Review its broad model resource patterns and the public networking mode against your own requirements. Limit model access to the profiles and their destination resources where feasible. Keep invocation IAM-authorized. This lab exposes diagnostics and relies on simulated ownership. Never connect it to customer accounts.

```bash
export AWS_REGION=us-east-1
(cd .staging/RefundLab && agentcore deploy --region us-east-1)
(cd .staging/RefundLab && agentcore status --region us-east-1)
```

Take the Runtime ARN and exact version from the staging deployment. Use a **new named endpoint** for that version. The automatically updated DEFAULT endpoint is unsuitable for a fixed comparison. Set the two shell variables below from the deployment output.

```bash
export ARN='<staging-runtime-arn>'
export VERSION='<numeric-runtime-version>'
export ENDPOINT="candidateV${VERSION}"
aws bedrock-agentcore-control create-agent-runtime-endpoint \
  --region "$AWS_REGION" --agent-runtime-id "${ARN##*/}" \
  --name "$ENDPOINT" --agent-runtime-version "$VERSION"
aws bedrock-agentcore-control get-agent-runtime-endpoint \
  --region "$AWS_REGION" --agent-runtime-id "${ARN##*/}" \
  --endpoint-name "$ENDPOINT" --query '[status,liveVersion,targetVersion]'
```

Wait for READY and the requested live version before invoking it. Keep the endpoint unchanged throughout the experiment. The runner checks version before and after, checks the model and the SHA-256 of the agent source on every response, and rejects DEFAULT. A separate permissions boundary should prevent the evaluator from retargeting the endpoint.

## 3. Smoke test, then compare

The evaluator needs `bedrock-agentcore:GetAgentRuntimeEndpoint` and `bedrock-agentcore:InvokeAgentRuntime` scoped to the candidate runtime and endpoint as applicable. It does not need to deploy. Use the activated Python environment at the root.

```bash
python run.py runtime --variants nova --case lost-ack --repeats 1 \
  --arn "$ARN" --endpoint "$ENDPOINT" --version "$VERSION" --out runs/smoke
```

Open the resulting JSONL file. Find its session UUID on the CloudWatch GenAI Observability dashboard. Verify that the selected region and trace permissions are correct and follow the [observability setup](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-get-started.html) for account-level prerequisites. For a correct R104 run expect one `execute_tool open_refund` span and two `refund.submit` children. The first attempt times out by design. The second should have `refund.deduplicated=true` and `refund.records=1`. A different tool path is a finding. Record it. Missing telemetry should prompt a check of sampling and ingestion before drawing conclusions.

The included `prices.json` records US standard planning rates in USD per million tokens, dated 2026-12-22. For a fresh inference cost estimate, copy `rates.example.json` to `rates.json`. Enter numeric input and output rates in USD per **million** text tokens, the date checked and a source link for each model. Match [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) to the provider, geography and tier in your account. Omit the rates flag to leave costs unknown. Cache activity or inconsistent totals suppress the estimate. These numbers exclude Runtime, CloudWatch, storage, the judge, taxes, discounts and other costs.

```bash
python run.py runtime --variants nova sonnet haiku --repeats 3 --seed 211 \
  --arn "$ARN" --endpoint "$ENDPOINT" --version "$VERSION" \
  --rates rates.json --inference-target 4 --out runs/paired
```

The example pauses with exit 3 if any estimate is missing, the running inference total reaches USD 4 or another run at the highest observed price would reach USD 4. The check runs after each response. A single expensive request can overshoot. Runtime and logging charges are extra. No incomplete set can pass the gate.

This schedules **216 Runtime invocations**, 72 per model. Each can require several model calls. Setup, smoke and judge requests are additional. Run sequentially, with adjacent models in randomized order per case. The seed fixes the order, never the generation. Every invocation gets a new session, so cold start time may contribute substantially. All profiles use a 768-token per-turn output ceiling and temperature zero. These settings compare deployment configurations, and differences in tokenization and reasoning matter. A fresh ledger serves each attempt. The runner writes rows immediately and aborts on an execution error. Keep partial runs for debugging and label them incomplete.

Inspect `results.md`, `summary.json`, `manifest.json` and `runs.jsonl` under that output path. Compare the paired failures, including refusals, Taglish and negation. Keep counts over runs and over unique tasks separate. Three repetitions provide a first look at instability. A 72-run p95 is the 69th sorted observation, sensitive to a few slow calls. Increase repeats before claiming a reliable latency advantage. Calculate per-run inference cost as the sum across all model turns of input tokens times their rate plus output tokens times their rate, divided by one million. The runner uses Strands' accumulated usage once.

## 4. Optional language review

Have a reviewer mark each `human` field in a private copy of [calibration.json](../calibration.json) as true or false using the rubric in [judge.py](../judge.py). Review the language, factual claims, absence of payout guarantees and next step. Use a bilingual reviewer for Taglish. Keep the labels hidden from the judge. Select a separate Converse model with system prompt support and temperature control, outside all three candidate model families listed in the allowlist. This separate client requires direct Bedrock model invocation access and incurs additional cost.

```bash
cp calibration.json labels.json
# Edit labels.json before running the next command.
export JUDGE_MODEL='<different-supported-bedrock-model-id>'
python judge.py labels.json --model "$JUDGE_MODEL" --out runs/calibration.jsonl
python judge.py runs/paired/runs.jsonl --model "$JUDGE_MODEL" --limit 8 --out runs/review.jsonl
```

Check false passes and false failures independently. Inspect every disagreement and test rubric changes on new examples. The small calibration set cannot certify a judge. Recheck after model or prompt changes. This example samples only deterministic passes and records judge usage separately. It hides alias and labels, provides no tools and never changes a gate. Keep humans responsible for ambiguous replies and high-impact decisions.

## 5. Make the gate a required dependency

[Offline CI](../.github/workflows/replay.yml) runs on pushes and pull requests. The [staging workflow](../.github/workflows/staging.yml) uses a protected GitHub environment named `agent-eval`. Restrict environments to trusted branches, require review where appropriate and scope OIDC role trust to that repository and environment. Configure these environment variables in GitHub Actions.

| Variable | Value |
|---|---|
| EVAL_ROLE_ARN | Short-lived evaluator role via GitHub OIDC |
| RUNTIME_ARN | ARN of this isolated staging Runtime |
| RUNTIME_ENDPOINT | Named staging endpoint |
| RUNTIME_VERSION | Pinned numeric version |

Dispatch for one model or call the workflow from your release workflow. Evidence is uploaded even on failure where available. The source package job requires a successful evaluation. Attach the following dependency to your existing promotion job, keeping its deployment steps and protected production environment. A separate manual run alone cannot prevent an unrelated deployment.

```yaml
jobs:
  regression:
    permissions:
      contents: read
      id-token: write
    uses: ./.github/workflows/staging.yml
    with:
      model: nova
  promote:
    needs: regression
    # Keep the existing release job's runner, environment and steps here.
```

Promote only the reviewed commit and model that passed. This example intentionally contains no production deployment command. Do not promote this sandbox's mock tools into a real payment system. Protect evidence artifacts, check that no trace contains sensitive data, and pin third-party actions to reviewed immutable commits for a production workflow.

## 6. Clean up the lab

After keeping the results, remove only the dedicated named staging endpoint you created. Review the lab's stack and remove its resources using the [direct deployment guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started-code-deploy-python.html) or the CloudFormation console in the same sandbox account. Check retained logs and asset storage. Do not clean up shared infrastructure used by another workload.

## References

- [AgentCore CLI and SDK interfaces](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/develop-agents.html)
- [AgentCore versioning](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agent-runtime-versioning.html) and [create an endpoint](https://docs.aws.amazon.com/cli/latest/reference/bedrock-agentcore-control/create-agent-runtime-endpoint.html)
- [Boto3 invoke_agent_runtime](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-agentcore/client/invoke_agent_runtime.html) and [AgentCore IAM reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_bedrock-agentcore.html)
- [Strands on AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/acv-strands-on-runtime.html) and [observability configuration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [GitHub OIDC credentials action](https://github.com/aws-actions/configure-aws-credentials)
