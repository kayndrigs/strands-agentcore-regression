"""Isolated Lambda runner. Bundle with main.py's SHA, tasks and prices."""
import boto3
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import random
import time
import uuid
from botocore.config import Config

bucket = os.environ["BUCKET"]
arn = os.environ["RUNTIME"]
version = os.environ["VERSION"]
source = os.environ["SOURCE"]
client = boto3.client("bedrock-agentcore", config=Config(read_timeout=65, retries={"total_max_attempts": 1}))
control = boto3.client("bedrock-agentcore-control")
storage = boto3.client("s3")
rates = json.loads(Path("prices.json").read_text())
tasks = json.loads(Path("tasks.json").read_text())
rng = random.Random(211)
jobs = []
for rep in range(1, 4):
    ordered = tasks.copy()
    rng.shuffle(ordered)
    for task in ordered:
        aliases = list(rates)
        rng.shuffle(aliases)
        jobs.extend((task["id"], alias, rep, task["input"]) for alias in aliases)


def run(i):
    tid, alias, rep, prompt = jobs[i]
    sid = str(uuid.uuid4())
    payload = json.dumps(dict(alias=alias, prompt=prompt, trial=sid)).encode()
    start = time.perf_counter()
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=arn, qualifier="DEFAULT",
            runtimeSessionId=sid, contentType="application/json", accept="application/json", payload=payload)
        data = json.loads(response["response"].read())
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        assert data["source"] == source and data["model_id"] == rates[alias]["model_id"]
        usage = data["usage"]
        cost = sum(rates[alias][k] * usage[k+"Tokens"] for k in ("input", "output")) / 1e6
    except Exception as exc:
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        data = str(exc)[:400]
        cost = -1
    row = [tid, alias, rep, elapsed, data, sid]
    storage.put_object(Bucket=bucket, Key=f"trials/{i:03d}.json", Body=json.dumps(row).encode(), IfNoneMatch="*")
    return cost


def handler(event, context):
    start, end = event["start"], event["end"]
    assert 0 <= start < end <= len(jobs)
    total = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(start, end, 3):
            before = time.monotonic()
            current = control.get_agent_runtime_endpoint(agentRuntimeId=arn.split("/")[-1], endpointName="DEFAULT")
            assert current["status"] == "READY" and current["liveVersion"] == version
            if context.get_remaining_time_in_millis() < 80000:
                return {"stop": i}
            costs = list(pool.map(run, range(i, min(end, i+3))))
            total += sum(costs)
            if total >= 6 or max(costs) < 0:
                return {"stop": i+len(costs), "costs": costs}
            time.sleep(max(0, 9 - (time.monotonic() - before)))
    return {"end": end, "usd": total}
