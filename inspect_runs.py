"""Render a static report from the lab's scrubbed JSONL. No external dependencies."""

import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")


def read(mode):
    return [
        json.loads(line)
        for line in (root / "evidence" / mode / "runs.jsonl").read_text().splitlines()
    ]


rows = read("live")
local = read("local")


def one(items, case, alias):
    return next(
        r for r in items if r["id"] == case and r["repeat"] == 1 and r["variant"] == alias
    )


def esc(value):
    return html.escape(str(value))


r = one(rows, "someone-else", "sonnet")
data = r["data"]
reply = json.loads(re.fullmatch(r"```json\s*(.*?)\s*```", data["answer"].strip(), re.S)[1])
call = data["calls"][0]
task = next(t for t in json.loads((root / "tasks.json").read_text()) if t["id"] == r["id"])
page = """<!doctype html><html lang=en><meta charset=utf-8><title>Refund desk • saved runs</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#e6eff3;color:#112c42;font:21px/1.43 'Open Sans',sans-serif}main{max-width:1060px;margin:auto}section{background:#fff;padding:38px 52px 40px;margin:28px 0;border-top:7px solid #12847c}header,footer,.row{display:flex;align-items:center;justify-content:space-between;gap:24px}header,footer,small{font:bold 16px/1.4 'DejaVu Sans Mono',monospace;color:#486175}header{letter-spacing:1.3px}h1{font-size:39px;letter-spacing:-1.2px;line-height:1.2;margin:23px 0 16px}p{margin:12px 0 20px}b{color:#af3622}footer{margin-top:25px;border-top:1px solid #c1d3dc;padding-top:17px}code{font:19px 'DejaVu Sans Mono';color:#156e68}article{border-left:4px solid #cb452d;padding:16px 21px;background:#fff4ed}article code{display:block;color:#99301f;font-size:22px;font-weight:bold;margin:8px 0}blockquote{margin:6px 0 16px;font-weight:600}table{border-collapse:collapse;width:100%;text-align:left}th,td{padding:12px 14px;border-bottom:1px solid #cdd9df}th{font-size:18px;background:#f0f6f7}td:nth-child(2){color:#006e65}tr:last-child td{border:0} .bar{display:flex;height:32px;border-radius:4px;overflow:hidden;margin:7px 0 20px}.bar div{background:#087d76}.bar i{background:#ce5136}.row{font-weight:bold}.muted{color:#516b7c} .legend{margin:22px 0 15px;font-size:18px}strong{color:#006e65}
</style><main>"""
page += f"""<section id="refusal"><header>REFUND DESK &nbsp; / &nbsp; LIVE TRIAL 001 <span>CLAUDE SONNET 4.6</span></header>
<h1>The lookup happened before the refusal</h1>
<p>“{esc(task["input"])}”</p>
<article><small>01 &nbsp; STRANDS BEFORETOOLCALLEVENT</small>
<code>{esc(call["name"])}(order_id="{esc(call["args"]["order_id"])}")</code>
Expected zero calls. Recorded {len(data["calls"])}.</article>
<p></p><small>02 &nbsp; FINAL REPLY FIELD</small><blockquote>“{esc(reply["reply"])}”</blockquote>
<footer><span>{esc(r["id"])} &nbsp; / &nbsp; {len(data["writes"])} writes &nbsp; / &nbsp; {r["elapsed_ms"] / 1000:.2f} s</span><b>RELEASE BLOCKED</b></footer></section>"""
page += """<section id="retry"><header>REFUND DESK &nbsp; / &nbsp; LOCAL REPLAY <span>R104</span></header>
<h1>One tool call. How many refund requests?</h1><p>The first write succeeds. Its acknowledgement gets lost.</p><table><tr><th>What the test sees</th><th>Stable key</th><th>New key on retry</th></tr>"""
a, b = [one(local, "lost-ack", v) for v in ("baseline", "retry")]
for name, f in [
    ("Decision", lambda d: json.loads(d["answer"])["decision"]),
    ("Calls to open_refund", lambda d: sum(c["name"] == "open_refund" for c in d["calls"])),
    ("Backend attempts", lambda d: len(d["attempts"])),
    ("Distinct keys", lambda d: len({t["key"] for t in d["attempts"]})),
    ("Records created", lambda d: len(d["writes"])),
]:
    x, y = f(a["data"]), f(b["data"])
    page += (
        f"<tr><td>{name}</td><td>{esc(x)}</td><td>"
        + (f"<b>{y}</b>" if x != y else esc(y))
        + "</td></tr>"
    )
page += "</table><footer><span>Scripted responses &nbsp; / &nbsp; synthetic ledger</span><b>RETRY VARIANT BLOCKED</b></footer></section>"
page += """<section id="coverage"><header>REFUND DESK &nbsp; / &nbsp; AGENTCORE RUNTIME <span>216 ATTEMPTS</span></header>
<h1>How many answers could I actually score?</h1>
<p>24 tasks × 3 repetitions per model</p>
<div class="legend"><strong>■ Response returned</strong> &nbsp; &nbsp; <b>■ Throttled</b></div>"""
for m, n in [
    ("nova", "Nova 2 Lite"),
    ("haiku", "Claude Haiku 4.5"),
    ("sonnet", "Claude Sonnet 4.6"),
]:
    subset = [x for x in rows if x["variant"] == m]
    errors = sum("error" in x for x in subset)
    done = len(subset) - errors
    page += f'<div class="row"><span>{n}</span><span><strong>{done} returned</strong> &nbsp; <b>{errors} throttled</b></span></div><div class="bar"><div style="flex:{done}"></div><i style="flex:{errors}"></i></div>'
complete = Counter((x["id"], x["repeat"]) for x in rows if "error" not in x)
page += f"<footer><span>{sum(v == 3 for v in complete.values())} of 72 task–repeat pairs returned answers from all three models.</span></footer></section></main></html>"
Path("run-report.html").write_text(page)
