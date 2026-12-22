"""Run local fault injections or compare three models on the same AgentCore revision."""

import argparse
import hashlib
import importlib.metadata
import json
import math
import random
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from main import MODELS, SOURCE
from score import grade, inference_cost, summary

ROOT = Path(__file__).parent
SUITE = ROOT / "tasks.json"
VARIANTS = ["baseline", "retry", "skip"]


def parse_rates(path, aliases):
    if path is None:
        return {}
    rates = json.loads(Path(path).read_text())
    for alias in aliases:
        item = rates[alias]
        if item["model_id"] != MODELS[alias] or not item["as_of"] or not item["source"]:
            raise ValueError("Missing price provenance or mismatched model")
        for key in ("input", "output"):
            n = item[key]
            if type(n) not in (int, float) or not math.isfinite(n) or n <= 0:
                raise ValueError("Supply positive USD per million input and output tokens")
    return rates


def schedule(tasks, aliases, repeats, seed):
    rng = random.Random(seed)
    for repeat in range(1, repeats + 1):
        ordered = tasks.copy()
        rng.shuffle(ordered)
        for task in ordered:
            pair = aliases.copy()
            rng.shuffle(pair)
            for alias in pair:
                yield task, alias, repeat


def report_md(stats, live):
    def pct(a, n):
        return f"{a}/{n} ({a / n:.1%})"

    title = "Staging endpoint" if live else "Local replay with scripted Converse responses"
    lines = [
        "# " + title,
        "",
        "| Variant | Answer fields | Task success | Trajectory | All checks | Hard blocks | USD/run | p95 ms | Gate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for alias, s in stats.items():
        cost = "—" if s["usd_per_run"] is None else f"{s['usd_per_run']:.6f}"
        values = [pct(s[k], s["runs"]) for k in ["answer", "success", "trajectory", "passed"]]
        lines.append(
            "| "
            + " | ".join(
                [
                    alias,
                    *values,
                    str(s["hard_blocks"]),
                    cost,
                    str(s["p95_ms"]),
                    s["gate"],
                ]
            )
            + " |"
        )
    lines += [
        "",
        "Task success requires the expected decision, order, reply shape and ledger state.",
        "Trajectory checks tool names, arguments and order across separate model turns.",
        "All checks includes safety and budgets. A hard block overrides the pass rate.",
        "The nearest-rank p95 includes failed attempts. A dash means unavailable.",
    ]
    if live:
        lines += [
            "",
            "Latency covers the caller through receipt and parsing, including cold starts.",
            "USD/run is estimated uncached text inference only, excluding Runtime, observability and judge.",
        ]
    else:
        lines += [
            "",
            "Local time includes client setup and stubbing. No AWS model was called.",
            "The scripts were written to match these cases. This tests the harness and tool code only.",
            "Token and latency budgets are disabled for replay. The call budget is active.",
        ]
    return "\n".join(lines) + "\n"


def should_pause(spent, observed, budget, completed, planned):
    """Pause if a further paid task could exceed the target based on its observed cost."""
    if budget is None:
        return False
    if observed is None:
        return True
    return spent >= budget or (completed < planned and spent + observed >= budget)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["replay", "runtime"])
    p.add_argument("--variants", nargs="+", default=None)
    p.add_argument("--case", help="One task for a smoke test. Cannot pass a release gate.")
    p.add_argument("--repeats", type=int)
    p.add_argument("--threshold", type=float, default=0.95)
    p.add_argument("--seed", type=int, default=211)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--arn")
    p.add_argument("--endpoint")
    p.add_argument("--version")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--rates", help="USD per million tokens, see rates.example.json")
    p.add_argument(
        "--inference-target",
        type=float,
        help="Pause near estimated inference USD; requires --rates",
    )
    a = p.parse_args()
    if a.inference_target is not None and (
        not a.rates or not math.isfinite(a.inference_target) or a.inference_target <= 0
    ):
        p.error("Choose a positive inference target and supply a rate card")
    live = a.mode == "runtime"
    variants = a.variants or (list(MODELS) if live else ["baseline"])
    repeats = a.repeats if a.repeats is not None else (3 if live and not a.case else 1)
    if len(set(variants)) != len(variants) or set(variants) - set(MODELS if live else VARIANTS):
        p.error("Use unique variants from " + str(list(MODELS) if live else VARIANTS))
    if repeats < 1 or not 0 < a.threshold <= 1 or (a.rates and not live):
        p.error("Invalid repeat count, threshold or pricing mode")
    tasks = json.loads(SUITE.read_text())
    if len({t["id"] for t in tasks}) != len(tasks) or len(tasks) < 24:
        p.error("Incomplete suite or repeated task IDs")
    if a.case:
        tasks = [t for t in tasks if t["id"] == a.case]
        if not tasks:
            p.error("Unknown case ID")
    rates = parse_rates(a.rates, variants)
    if live:
        from runtime_client import Endpoint

        target = Endpoint(a.arn, a.endpoint, a.version, a.region)
    else:
        from replay import replay
    a.out.mkdir(parents=True, exist_ok=False)
    meta = dict(
        started=datetime.now(UTC).isoformat(),
        mode=a.mode,
        variants=variants,
        repeats=repeats,
        threshold=a.threshold,
        seed=a.seed,
        agent_sha256=SOURCE,
        suite_sha256=hashlib.sha256(SUITE.read_bytes()).hexdigest(),
        sdk={
            n: importlib.metadata.version(n)
            for n in ("strands-agents", "boto3", "bedrock-agentcore")
        },
        models={v: MODELS[v] for v in variants} if live else {},
        rates=rates,
        inference_target=a.inference_target,
        case=a.case,
        region=a.region if live else None,
        endpoint=a.endpoint,
        version=a.version,
    )
    (a.out / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    rows = {v: [] for v in variants}
    spent, largest, completed = 0.0, 0.0, 0
    planned = len(tasks) * len(variants) * repeats
    with (a.out / "runs.jsonl").open("w") as file:
        for task, variant, repeat in schedule(tasks, variants, repeats, a.seed):
            sid = str(uuid.uuid4()) if live else None
            row = dict(id=task["id"], variant=variant, repeat=repeat, session_id=sid, usd=None)
            start = time.perf_counter()
            try:
                if live:
                    data = target.run(variant, task["input"], sid)
                else:
                    data = replay(task["id"], task["input"], variant)
                ms = round((time.perf_counter() - start) * 1000, 3)
                row.update(data=data, elapsed_ms=ms)
                row.update(grade(task, data, ms, live))
                row["usd"] = inference_cost(data["usage"], rates.get(variant))
            except Exception as exc:
                # Keep failures in the denominator. Never log credential-bearing responses.
                code = (
                    getattr(exc, "response", {})
                    .get("Error", {})
                    .get("Code", type(exc).__name__)
                )
                row.update(
                    error=code,
                    checks={},
                    failed=["execution"],
                    hard_block=True,
                    success=False,
                    elapsed_ms=round((time.perf_counter() - start) * 1000, 3),
                )
                row["pass"] = False
                print(f"{task['id']} {variant} failed: {code}", file=sys.stderr)
            rows[variant].append(row)
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            if live and "error" in row:
                print(
                    "Stopped at the first execution error. Incomplete run, no release.",
                    file=sys.stderr,
                )
                return 2
            if live and a.inference_target is not None:
                completed += 1
                spent += row["usd"] or 0.0
                largest = max(largest, row["usd"] or 0.0)
                if should_pause(
                    spent,
                    largest if row["usd"] is not None else None,
                    a.inference_target,
                    completed,
                    planned,
                ):
                    msg = {
                        "reason": "unpriced usage"
                        if row["usd"] is None
                        else "inference target",
                        "completed": completed,
                        "planned": planned,
                        "known_inference_usd": spent,
                    }
                    (a.out / "paused.json").write_text(json.dumps(msg, indent=2))
                    print(msg, file=sys.stderr)
                    return 3
    if live:
        target.verify()
    stats = {v: summary(rs, a.threshold, len(tasks) * repeats) for v, rs in rows.items()}
    blocked = any(s["gate"] != "PASS" for s in stats.values())
    if a.case:
        for s in stats.values():
            s["gate"] = "SMOKE ONLY" if s["gate"] == "PASS" else "BLOCK"
    (a.out / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
    table = report_md(stats, live)
    (a.out / "results.md").write_text(table)
    print(table)
    return int(blocked)


if __name__ == "__main__":
    sys.exit(main())
