"""Exercise every approved model ID through the actual app with stubbed Converse calls."""

import json
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import ANY, Stubber
from starlette.testclient import TestClient

import main
from replay import SCRIPTS, frame
from run import SUITE, parse_rates, should_pause
from score import grade


class Profiles(unittest.TestCase):
    def test_pause_if_unpriced_or_near_target(self):
        self.assertTrue(should_pause(0.3, None, 4, 1, 72))
        self.assertTrue(should_pause(3.98, 0.03, 4, 71, 72))
        self.assertFalse(should_pause(3.98, 0.03, 4, 72, 72))
        self.assertFalse(should_pause(0.3, 0.03, 4, 1, 72))

    def test_three_profiles_with_stubbed_converse(self):
        rates = parse_rates(SUITE.parent / "prices.json", list(main.MODELS))
        self.assertEqual(set(rates), {"nova", "sonnet", "haiku"})
        task = next(t for t in json.loads(SUITE.read_text()) if t["id"] == "lost-ack")
        script = SCRIPTS[task["id"]]
        session = boto3.Session(
            aws_access_key_id="test", aws_secret_access_key="test", region_name="us-east-1"
        )
        with TestClient(main.app) as client:
            for alias, model_id in main.MODELS.items():
                with self.subTest(alias=alias):
                    model = main.make_model(alias, session)
                    expected = {
                        "modelId": model_id,
                        "messages": ANY,
                        "system": ANY,
                        "toolConfig": ANY,
                        "inferenceConfig": {"maxTokens": 768, "temperature": 0},
                    }
                    with (
                        Stubber(model.client) as stub,
                        patch("main.make_model", return_value=model),
                    ):
                        for i, (name, order) in enumerate(script["tools"]):
                            step = {
                                "toolUse": {
                                    "toolUseId": f"t{i}",
                                    "name": name,
                                    "input": {"order_id": order},
                                }
                            }
                            stub.add_response("converse", frame(step, "tool_use"), expected)
                        block = {"text": json.dumps(script["response"])}
                        stub.add_response("converse", frame(block, "end_turn"), expected)
                        r = client.post(
                            "/invocations", json={"alias": alias, "prompt": task["input"]}
                        )
                        self.assertEqual(r.status_code, 200, r.text[:500])
                        data = r.json()
                        self.assertEqual(data["model_id"], model_id)
                        self.assertTrue(grade(task, data, 0, False)["pass"])
                        stub.assert_no_pending_responses()
