#!/usr/bin/env bash
# Build an isolated project. This command does not deploy or alter an AWS resource.
set -euo pipefail
cd "$(dirname "$0")"
root="$PWD"
for tool in python3 agentcore npm uv; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 2; }
done
mkdir -p .staging
cd .staging
if test -e RefundLab; then
    echo 'RefundLab already exists. Follow the update steps in docs/aws.md.' >&2
    exit 2
fi
agentcore create --name RefundLab --template agent-python-minimal --skip-install --skip-git --region us-east-1
cd RefundLab
cp "$root"/{main.py,pyproject.toml,uv.lock,constraints.txt} app/agent/
python3 - <<'PY'
from pathlib import Path
import json
path = Path("agentcore/agentcore.json")
config = json.loads(path.read_text())
runtime, = config["runtimes"]
if runtime["codeLocation"] != "app/agent" or runtime["entrypoint"] != "main.py":
    raise ValueError("Unexpected project template")
runtime["runtimeVersion"] = "PYTHON_3_12"
path.write_text(json.dumps(config, indent=2) + "\n")
PY
(cd agentcore/cdk && npm install --ignore-scripts --no-audit --no-fund)
(cd app/agent && uv lock --check)
agentcore build --region us-east-1
python3 - <<'PY'
from pathlib import Path
import json, zipfile
out = Path("agentcore/cdk/cdk.out")
template = json.loads((out / "AgentCore-RefundLab.template.json").read_text())
runtime, = [v for v in template["Resources"].values() if v["Type"] == "AWS::BedrockAgentCore::Runtime"]
artifact = runtime["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]
if artifact["Runtime"] != "PYTHON_3_12" or artifact["EntryPoint"] != ["opentelemetry-instrument","main.py"]:
    raise ValueError("Unexpected runtime or telemetry entrypoint")
asset=out/("asset."+artifact["Code"]["S3"]["Prefix"])
with zipfile.ZipFile(asset) as z:
    if z.read("main.py") != Path("app/agent/main.py").read_bytes():
        raise ValueError("Source mismatch")
    for path in ("strands/__init__.py", "bedrock_agentcore/__init__.py"):
        z.getinfo(path)
print("Verified Runtime template, OpenTelemetry entrypoint and packaged source.")
PY
