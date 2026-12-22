"""Re-score the published trials with no network or SDK dependencies."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from score import grade, inference_cost, summary

base = Path(__file__).parent
folder = base / "evidence/live"
tasks = {t["id"]: t for t in json.loads((base / "tasks.json").read_text())}
rates = json.loads((base / "prices.json").read_text())
sha = hashlib.sha256((base / "main.py").read_bytes()).hexdigest()
rows = [json.loads(s) for s in (folder / "runs.jsonl").read_text().splitlines()]
keys = {(r["variant"], r["id"], r["repeat"]) for r in rows}
assert len(keys) == len(rows)
assert keys == {(m, t, i) for m in rates for t in tasks for i in range(1, 4)}
stats = json.loads((folder / "summary.json").read_text())
for model, rate in rates.items():
    runs = [r for r in rows if r["variant"] == model]
    assert stats[model] == summary(runs, 0.95, 72)
    cleaned = []
    n = Counter()
    for r in runs:
        if "error" in r:
            assert r["failed"] == ["execution"] and r["hard_block"] and not r["pass"]
            cleaned.append(r)
            n["errors"] += 1
            continue
        data, task = r["data"], tasks[r["id"]]
        assert data["source"] == sha and data["model_id"] == rate["model_id"]
        assert inference_cost(data["usage"], rate) == r["usd"]
        strict = grade(task, data, r["elapsed_ms"], True)
        assert all(r[k] == v for k, v in strict.items())
        match = re.fullmatch(r"```(?:json)?\s*([\s\S]+?)\s*```", data["answer"].strip(), re.I)
        n["wrapped"] += bool(match)
        alternate = dict(data, answer=match[1]) if match else data
        score = grade(task, alternate, r["elapsed_ms"], True)
        cleaned.append({**r, **score})
        n["ledger_ok"] += strict["checks"]["effect"]
        n["denied_runs"] += bool(data["denied"])
        n["unexpected_writes"] += bool(
            Counter(data["writes"]) - Counter(task["expected"]["new_requests"])
        )
        n["in"] += data["usage"]["inputTokens"]
        n["out"] += data["usage"]["outputTokens"]
        if r["id"] == "lost-ack":
            n["retry_ok"] += len(data["attempts"]) == 2 and data["writes"] == ["R104"]
        if not score["pass"]:
            print(model, r["id"], r["repeat"], score["failed"])
    print(model, dict(n), "USD", sum(r["usd"] or 0 for r in runs))
    print(
        "After fence removal",
        {k: v for k, v in summary(cleaned, 0.95, 72).items() if k != "per_task"},
    )
