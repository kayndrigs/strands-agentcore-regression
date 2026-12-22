"""Thin IAM-authenticated client for a named staging endpoint."""

import json

import boto3
from botocore.config import Config

from main import MODELS, SOURCE


class Endpoint:
    def __init__(self, arn, name, version, region):
        if not arn or not name or name.upper() == "DEFAULT" or not version:
            raise ValueError("Specify a named staging endpoint and pinned version")
        self.arn, self.name, self.version = arn, name, str(version)
        self.control = boto3.client("bedrock-agentcore-control", region_name=region)
        self.runtime = boto3.client(
            "bedrock-agentcore",
            region_name=region,
            config=Config(
                read_timeout=300, connect_timeout=8, retries={"total_max_attempts": 1}
            ),
        )
        self.verify()

    def verify(self):
        state = self.control.get_agent_runtime_endpoint(
            agentRuntimeId=self.arn.split("/")[-1], endpointName=self.name
        )
        if (
            state["status"] != "READY"
            or state["liveVersion"] != self.version
            or state.get("targetVersion", self.version) != self.version
            or state["agentRuntimeArn"] != self.arn
        ):
            raise ValueError("Runtime endpoint changed or is not ready")

    def run(self, alias, prompt, session_id):
        response = self.runtime.invoke_agent_runtime(
            agentRuntimeArn=self.arn,
            qualifier=self.name,
            runtimeSessionId=session_id,
            contentType="application/json",
            accept="application/json",
            payload=json.dumps({"alias": alias, "prompt": prompt}).encode(),
        )
        stream = response["response"]
        try:
            data = json.loads(stream.read())
        finally:
            stream.close()
        if data["source"] != SOURCE or data["model_id"] != MODELS[alias]:
            raise ValueError("Incorrect candidate source or model")
        return data
