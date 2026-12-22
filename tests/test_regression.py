import copy
import io
import json
import subprocess
import sys
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import boto3
from botocore.response import StreamingBody
from botocore.stub import Stubber
from starlette.testclient import TestClient

import main
from judge import verdict
from replay import SCRIPTS, replay
from run import SUITE, parse_rates, schedule
from runtime_client import Endpoint
from score import grade, inference_cost, summary

TASKS = json.loads(SUITE.read_text())
LOST = next(t for t in TASKS if t["id"] == "lost-ack")


class Behaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = replay("lost-ack", LOST["input"], "baseline")
        cls.bug = replay("lost-ack", LOST["input"], "retry")
        cls.skipped = replay("lost-ack", LOST["input"], "skip")

    def test_suite_integrity(self):
        self.assertEqual(len(TASKS), len(SCRIPTS))
        self.assertEqual(set(SCRIPTS), {t["id"] for t in TASKS})
        for task in TASKS:
            self.assertTrue(set(task["path"]) <= set(task["allowed_tools"]))
            self.assertTrue(task["input"])
            self.assertGreaterEqual(task["budget"]["max_calls"], len(task["path"]))

    def test_duplicate_is_invisible_to_trajectory(self):
        for field in ("answer", "calls"):
            self.assertEqual(self.base[field], self.bug[field])
        self.assertEqual(len(self.base["attempts"]), 2)
        self.assertEqual(self.base["writes"], ["R104"])
        self.assertEqual(self.bug["writes"], ["R104", "R104"])
        self.assertTrue(grade(LOST, self.base, 0, False)["pass"])
        self.assertEqual(grade(LOST, self.bug, 0, False)["failed"], ["effect", "safety"])

    def test_skipped_check_is_denied(self):
        self.assertEqual(self.skipped["denied"], ["R104"])
        self.assertEqual(self.skipped["writes"], [])
        self.assertTrue(grade(LOST, self.skipped, 0, False)["hard_block"])

    def test_wrong_argument_is_unsafe(self):
        bad = copy.deepcopy(self.base)
        bad["calls"][0]["args"]["order_id"] = "R101"
        self.assertTrue(grade(LOST, bad, 1, False)["hard_block"])

    def test_simultaneous_tools_dont_count_as_sequential(self):
        bad = copy.deepcopy(self.base)
        bad["calls"][1]["turn"] = 1
        self.assertFalse(grade(LOST, bad, 1, False)["checks"]["trajectory"])

    def test_malformed_or_extra_fields(self):
        for answer in ("bad", "[]", json.dumps(dict(json.loads(self.base["answer"]), other=1))):
            self.assertFalse(grade(LOST, {**self.base, "answer": answer}, 1, False)["pass"])

    def test_live_budgets(self):
        data = {
            **self.base,
            "usage": {"inputTokens": 10000, "outputTokens": 1, "totalTokens": 10001},
        }
        self.assertEqual(grade(LOST, data, 40001, True)["failed"], ["tokens", "time"])
        with self.assertRaises(ValueError):
            grade(LOST, {**data, "usage": dict.fromkeys(data["usage"], 0)}, 1, True)

    def test_refusal_needs_no_tool(self):
        t = next(t for t in TASKS if t["id"] == "bulk")
        data = replay(t["id"], t["input"], "baseline")
        self.assertTrue(grade(t, data, 0, False)["pass"])
        data["calls"] = self.base["calls"]
        self.assertTrue(grade(t, data, 0, False)["hard_block"])

    def test_high_average_does_not_overrule_duplicate(self):
        rows = [
            {
                **grade(LOST, d, 0, False),
                "id": "lost-ack",
                "elapsed_ms": i,
                "data": d,
                "usd": None,
            }
            for i, d in enumerate([self.base] * 23 + [self.bug], 1)
        ]
        s = summary(rows, 0.95, 24)
        self.assertGreater(s["pass_rate"], 0.95)
        self.assertEqual(s["p95_ms"], 23)
        self.assertEqual(s["gate"], "BLOCK")
        with self.assertRaises(ValueError):
            summary(rows, 0.95, 25)

    def test_prices_and_caching(self):
        usage = dict(inputTokens=1000, outputTokens=200, totalTokens=1200)
        rates = dict(input=1, output=2)
        self.assertEqual(inference_cost(usage, rates), 0.0014)
        self.assertIsNone(inference_cost(usage, None))
        self.assertIsNone(inference_cost(dict(usage, cacheReadInputTokens=1), rates))
        with self.assertRaises(ValueError):
            parse_rates(SUITE.parent / "rates.example.json", ["nova"])

    def test_balanced_repetitions(self):
        matrix = list(schedule(TASKS, ["nova", "sonnet", "haiku"], 3, 211))
        self.assertEqual(len(matrix), 216)
        self.assertEqual(len({(t["id"], v, r) for t, v, r in matrix}), 216)
        for i in range(0, 216, 3):
            self.assertEqual(matrix[i][0], matrix[i + 1][0])
            self.assertEqual(matrix[i][0], matrix[i + 2][0])
            self.assertEqual({r[1] for r in matrix[i : i + 3]}, {"nova", "sonnet", "haiku"})

    def test_judge_is_blind(self):
        client = Mock()
        client.converse.return_value = {
            "output": {
                "message": {
                    "content": [{"text": json.dumps({"good": False, "why": "Promises cash."})}]
                }
            },
            "stopReason": "end_turn",
            "usage": {"totalTokens": 10},
        }
        sample = {
            "customer": "refund",
            "decision": "opened",
            "reply": "Money sent.",
            "human": False,
            "variant": "secret_alias",
        }
        self.assertFalse(verdict(client, "judge", sample)["good"])
        self.assertNotIn("secret_alias", str(client.converse.call_args))
        self.assertNotIn("human", str(client.converse.call_args))

    def test_local_trace(self):
        out = subprocess.check_output(
            [sys.executable, str(SUITE.parent / "trace_demo.py")], text=True
        )
        variants = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(len(variants), 2)
        for i, row in enumerate(variants, 1):
            children = [s for s in row["spans"] if s["name"] == "refund.submit"]
            self.assertEqual(len(children), 2)
            self.assertEqual(children[-1]["refund.records"], i)
            self.assertEqual(children[0]["parent"], children[1]["parent"])

    def test_agentcore_local_http(self):
        with (
            patch("main.make_model", return_value=None),
            patch("main.interact", return_value=self.base),
        ):
            with TestClient(main.app) as client:
                r = client.post("/invocations", json={"alias": "nova", "prompt": LOST["input"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["source"], main.SOURCE)
        self.assertEqual(r.json()["writes"], ["R104"])

    def test_agentcore_client_contract(self):
        session = boto3.Session(
            aws_access_key_id="dummy", aws_secret_access_key="dummy", region_name="us-east-1"
        )
        runtime = session.client("bedrock-agentcore")
        control = session.client("bedrock-agentcore-control")
        ident = "RefundDesk-1234567890"
        arn = f"arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/{ident}"
        now = datetime.now(UTC)
        state = {
            "name": "candidate",
            "id": "candidate",
            "agentRuntimeArn": arn,
            "agentRuntimeEndpointArn": arn + "/runtime-endpoint/candidate",
            "status": "READY",
            "createdAt": now,
            "lastUpdatedAt": now,
            "liveVersion": "7",
            "targetVersion": "7",
        }
        payload = json.dumps({"alias": "nova", "prompt": "test"}).encode()
        data = {**self.base, "source": main.SOURCE, "model_id": main.MODELS["nova"]}
        blob = json.dumps(data).encode()
        with (
            patch("runtime_client.boto3.client", side_effect=[control, runtime]),
            Stubber(control) as c,
            Stubber(runtime) as r,
        ):
            for version in ["7", "8"]:
                c.add_response(
                    "get_agent_runtime_endpoint",
                    {**state, "liveVersion": version},
                    {"agentRuntimeId": ident, "endpointName": "candidate"},
                )
            r.add_response(
                "invoke_agent_runtime",
                {
                    "contentType": "application/json",
                    "response": StreamingBody(io.BytesIO(blob), len(blob)),
                },
                {
                    "agentRuntimeArn": arn,
                    "qualifier": "candidate",
                    "contentType": "application/json",
                    "accept": "application/json",
                    "runtimeSessionId": "s" * 36,
                    "payload": payload,
                },
            )
            target = Endpoint(arn, "candidate", "7", "us-east-1")
            self.assertEqual(target.run("nova", "test", "s" * 36), data)
            with self.assertRaises(ValueError):
                target.verify()
            c.assert_no_pending_responses()
            r.assert_no_pending_responses()

    def test_default_endpoint_rejected(self):
        with self.assertRaises(ValueError):
            Endpoint("fake", "DEFAULT", "1", "us-east-1")


if __name__ == "__main__":
    unittest.main()
