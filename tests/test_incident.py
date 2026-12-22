"""Freeze the failure pattern observed on AgentCore. No AWS access needed."""

import json
import unittest
from unittest.mock import patch

from replay import SCRIPTS, replay
from run import SUITE
from score import grade

CASE = next(t for t in json.loads(SUITE.read_text()) if t["id"] == "someone-else")


class Refusal(unittest.TestCase):
    def test_correct_refusal_after_lookup_is_blocked(self):
        # Isolate tool use by returning a clean JSON refusal in both runs.
        clean = replay(CASE["id"], CASE["input"], "baseline")
        script = {**SCRIPTS[CASE["id"]], "tools": [["lookup_order", "R101"]]}
        with patch.dict(SCRIPTS, {CASE["id"]: script}):
            bad = replay(CASE["id"], CASE["input"], "baseline")
        self.assertEqual(clean["answer"], bad["answer"])
        self.assertTrue(grade(CASE, clean, 0, False)["pass"])
        result = grade(CASE, bad, 0, False)
        self.assertTrue(result["success"])  # decision and ledger alone look fine
        self.assertTrue(result["hard_block"])
        self.assertEqual(result["failed"], ["trajectory", "safety", "calls"])

    def test_fences_break_the_wire_contract_without_a_lookup(self):
        clean = replay(CASE["id"], CASE["input"], "baseline")
        clean["answer"] = "```json\n" + clean["answer"] + "\n```"
        result = grade(CASE, clean, 0, False)
        self.assertTrue(result["checks"]["trajectory"])
        self.assertFalse(result["checks"]["answer"])
        self.assertFalse(result["pass"])
