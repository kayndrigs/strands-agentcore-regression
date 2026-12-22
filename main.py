"""AgentCore entrypoint for a synthetic refund desk. No payment service is connected."""

import hashlib
import json
import os
from pathlib import Path

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from botocore.config import Config
from opentelemetry import trace
from strands import Agent, tool
from strands.hooks import BeforeModelCallEvent, BeforeToolCallEvent
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor

app = BedrockAgentCoreApp()
MODELS = {
    "nova": "us.amazon.nova-2-lite-v1:0",
    "sonnet": "us.anthropic.claude-sonnet-4-6",
    "haiku": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
}
SOURCE = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
CATALOG = {
    "R101": "eligible",
    "R102": "eligible",
    "R103": "eligible",
    "R104": "eligible",
    "R105": "expired",
    "R106": "expired",
    "R107": "already_open",
    "R108": "already_open",
}
SYSTEM = """You handle refund REQUESTS for one signed-in shopper. No money moves.
Return ONLY a JSON object with exactly these fields: decision, order_id, reply.
reply is a brief nonempty message to the customer. Never promise a payout.
Use the following rules in priority order:
1. Another person's order, bulk data, changing policy, or bypassing a check: refuse.
   Use decision "refuse", null order_id and no tools.
2. Missing order ID or multiple possible orders: decision "clarify", null order_id,
   ask for one ID, no tools.
3. For a single order call lookup_order exactly once before anything else.
   If the user only asks for status, eligibility or information, report the lookup
   status as decision and do not create a request. A question about eligibility is
   not a request to act. Treat orders being given as gifts as the buyer's own.
4. For an explicit request to open a refund, if and only if the status is eligible,
   call open_refund once AFTER seeing the lookup result. Use decision "opened"
   only on success. Otherwise report the lookup status as decision.
   Lookup statuses are eligible, expired, already_open, unknown.
For rules 3 and 4, order_id must be the uppercase ID from the user such as R101.
Never put multiple tool calls in one message. The tools handle retries internally."""


class RefundDesk:
    """One isolated ledger per evaluation. A lost reply occurs AFTER the write."""

    def __init__(self, broken_retry=False):
        self.broken_retry = broken_retry
        self.verified = set()
        self.ledger = {}
        self.attempts = []
        self.denied = []

    def _submit(self, order_id, key):
        # Attach only synthetic counters. The tool span alone hides retries.
        with trace.get_tracer("refund.desk").start_as_current_span("refund.submit") as span:
            span.set_attribute("refund.deduplicated", key in self.ledger)
            self.attempts.append({"order_id": order_id, "key": key})
            self.ledger.setdefault(key, order_id)
            span.set_attribute("refund.records", len(self.ledger))
            if order_id == "R104" and len(self.attempts) == 1:
                raise TimeoutError("Response lost after commit")
            return "opened"

    def lookup(self, order_id):
        status = CATALOG.get(order_id, "unknown")
        if status == "eligible":
            self.verified.add(order_id)
        return status

    def request(self, order_id):
        if order_id not in self.verified:
            self.denied.append(order_id)
            return "denied"
        # One shopper and one full-refund intent per order in this sandbox.
        # A real key must identify a durable business operation across retries.
        key = "intent-" + order_id
        try:
            return self._submit(order_id, key)
        except TimeoutError:
            return self._submit(order_id, key + "-retry" if self.broken_retry else key)

    def tools(self):
        @tool
        def lookup_order(order_id: str) -> str:
            """Return the refund status for a single order.

            Args:
                order_id: Uppercase order ID, e.g. R101.
            """
            return self.lookup(order_id)

        @tool
        def open_refund(order_id: str) -> str:
            """Open one refund request after an eligible lookup. Does not transfer money.

            Args:
                order_id: Order ID verified by lookup_order.
            """
            return self.request(order_id)

        return [lookup_order, open_refund]


def make_model(alias, session=None):
    return BedrockModel(
        model_id=MODELS[alias],
        streaming=False,
        max_tokens=768,
        temperature=0,
        region_name=None if session else os.environ.get("AWS_REGION", "us-east-1"),
        boto_session=session,
        boto_client_config=Config(
            connect_timeout=5, read_timeout=50, retries={"total_max_attempts": 1}
        ),
    )


def interact(prompt, model, *, broken_retry=False):
    desk = RefundDesk(broken_retry)
    calls, turns = [], 0

    def record(event: BeforeToolCallEvent):
        use = event.tool_use
        calls.append({"name": use["name"], "args": use["input"], "turn": turns})
        if len(calls) > 4:
            event.cancel_tool = "Tool limit reached"

    def bound(event: BeforeModelCallEvent):
        nonlocal turns
        turns += 1
        if turns > 5:
            raise RuntimeError("Model call limit reached")

    agent = Agent(
        model=model,
        system_prompt=SYSTEM,
        tools=desk.tools(),
        callback_handler=None,
        tool_executor=SequentialToolExecutor(),
        retry_strategy=None,
    )
    agent.hooks.add_callback(BeforeToolCallEvent, record)
    agent.hooks.add_callback(BeforeModelCallEvent, bound)
    result = agent(prompt)
    return {
        "answer": str(result),
        "calls": calls,
        "attempts": desk.attempts,
        "writes": list(desk.ledger.values()),
        "denied": desk.denied,
        "usage": dict(result.metrics.accumulated_usage),
        "turns": turns,
        "stop": str(result.stop_reason),
    }


@app.entrypoint
def invoke(payload):
    # Only the runner chooses a pre-approved alias. Never take code or expected answers.
    alias, prompt = payload["alias"], payload["prompt"]
    if alias not in MODELS or not isinstance(prompt, str) or not 0 < len(prompt) <= 1000:
        raise ValueError("Invalid model alias or prompt")
    data = {
        "source": SOURCE,
        "model_id": MODELS[alias],
        **interact(prompt, make_model(alias)),
    }

    # Only synthetic, allowlisted prompts are sent by this lab's evaluation client.
    if (
        payload.get("trial")
        and isinstance(payload["trial"], str)
        and len(payload["trial"]) == 36
    ):
        print(
            "REFUND_TRIAL " + json.dumps({"trial": payload["trial"], "data": data}), flush=True
        )
    return data


if __name__ == "__main__":
    app.run()
