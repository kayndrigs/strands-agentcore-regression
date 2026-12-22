"""Run real Strands/BedrockModel code with scripted Converse responses. No inference."""

import json
from pathlib import Path

import boto3
from botocore.stub import Stubber

from main import interact, make_model

SCRIPTS = json.loads(Path(__file__).with_name("scripts.json").read_text())


def frame(block, stop):
    return {
        "output": {"message": {"role": "assistant", "content": [block]}},
        "stopReason": stop,
        # Mandatory API fields. These placeholders must never enter a benchmark.
        "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
        "metrics": {"latencyMs": 1},
    }


def replay(case_id, prompt, variant):
    script = SCRIPTS[case_id]
    session = boto3.Session(
        aws_access_key_id="test", aws_secret_access_key="test", region_name="us-east-1"
    )
    model = make_model("nova", session)
    with Stubber(model.client) as stub:
        for i, (name, order_id) in enumerate(script["tools"]):
            if variant == "skip" and case_id == "lost-ack" and name == "lookup_order":
                continue
            step = {
                "toolUse": {
                    "toolUseId": f"call_{i}",
                    "name": name,
                    "input": {"order_id": order_id},
                }
            }
            stub.add_response("converse", frame(step, "tool_use"))
        block = {"text": json.dumps(script["response"], ensure_ascii=False)}
        stub.add_response("converse", frame(block, "end_turn"))
        data = interact(prompt, model, broken_retry=(variant == "retry"))
        stub.assert_no_pending_responses()
    data["usage"] = None
    return data
