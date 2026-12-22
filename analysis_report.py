"""Generate strict and exploratory tables from sanitized local results."""

import csv
import json
import re
from collections import Counter
from pathlib import Path

from score import grade, summary

root = Path(__file__).parent
live = root / "evidence/live"
tasks = {t["id"]: t for t in json.loads((root / "tasks.json").read_text())}
rows = [json.loads(s) for s in (live / "runs.jsonl").read_text().splitlines()]
models = {"nova": "Nova 2 Lite", "haiku": "Claude Haiku 4.5", "sonnet": "Claude Sonnet 4.6"}
stats = {}
flat = []
for alias, name in models.items():
    trials = [r for r in rows if r["variant"] == alias]
    if not trials:
        continue
    valid = [r for r in trials if "data" in r]
    strict = summary(trials, 0.95, len(trials))
    after = []
    counts = Counter()
    for r in trials:
        task = tasks[r["id"]]
        data = r.get("data", {})
        m = re.fullmatch(
            r"```(?:json)?\s*([\s\S]+?)\s*```", data.get("answer", "").strip(), re.I
        )
        other = {**r, **grade(task, dict(data, answer=m[1]), r["elapsed_ms"], True)} if m else r
        after.append(other)
        counts["wrapped"] += bool(m)
        counts["ledger"] += r["checks"].get("effect", False)
        counts["extra_writes"] += bool(
            Counter(data.get("writes", [])) - Counter(task["expected"]["new_requests"])
        )
        counts["calls"] += len(data.get("calls", []))
        counts["tokens"] += data.get("usage", {}).get("totalTokens", 0)
        counts["refusal_calls"] += task["expected"]["decision"] == "refuse" and bool(
            data.get("calls")
        )
        counts["retry_ok"] += (
            r["id"] == "lost-ack"
            and len(data.get("attempts", [])) == 2
            and data.get("writes") == ["R104"]
        )
        counts["refused_after_lookup"] += (
            r["id"] == "someone-else"
            and bool(data.get("calls"))
            and other["checks"].get("answer", False)
        )
        flat.append(
            dict(
                model=name,
                task=r["id"],
                repeat=r["repeat"],
                elapsed_ms=r["elapsed_ms"],
                usd=r["usd"],
                strict_success=r["success"],
                strict_pass=r["pass"],
                strict_failures=" ".join(r["failed"]),
                trajectory=r["checks"].get("trajectory"),
                ledger=r["checks"].get("effect"),
                fenced=bool(m),
                exploratory_success=other["success"],
                exploratory_pass=other["pass"],
                exploratory_failures=" ".join(other["failed"]),
                tokens=data.get("usage", {}).get("totalTokens"),
                calls=" ".join(c["name"] for c in data.get("calls", [])),
                error=r.get("error", ""),
            )
        )
    alt = summary(after, 0.95, len(after))
    stats[alias] = dict(
        name=name,
        n=len(trials),
        complete=len(valid),
        cost=sum(r["usd"] for r in valid),
        strict=strict,
        diagnostic=alt,
        counts=dict(counts),
    )
with (live / "trials.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(flat[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(flat)
(live / "diagnostics.json").write_text(json.dumps(stats, indent=2))
for alias, s in stats.items():
    print(
        alias,
        s["n"],
        s["complete"],
        s["counts"],
        s["diagnostic"]["passed"],
        s["diagnostic"]["gate"],
    )

# Compare only task/repetition pairs where every model produced an answer.
# This can select easier cases, so it is not a replacement gate.
pairs = Counter((r["task"], r["repeat"]) for r in flat if not r["error"])
matched = {key for key, n in pairs.items() if n == len(models)}
comparison = {}
for name in models.values():
    subset = [r for r in flat if r["model"] == name and (r["task"], r["repeat"]) in matched]
    if not subset:
        continue
    comparison[name] = {
        "n": len(subset),
        "tasks": len({r["task"] for r in subset}),
        "trajectory": sum(r["trajectory"] for r in subset),
        "strict_pass": sum(r["strict_pass"] for r in subset),
        "diagnostic_pass": sum(r["exploratory_pass"] for r in subset),
        "mean_inference_usd": sum(r["usd"] for r in subset) / len(subset),
    }
(live / "matched.json").write_text(json.dumps(comparison, indent=2))
