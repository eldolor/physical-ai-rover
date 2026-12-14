# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: the bake-off's results as one page, and on the user's S3.

    python3 results_page.py [--upload]

Builds ../results.html from ../results/ (round 1) and ../results/round2/
(amendment 6): every criterion, every engine, pass or fail with its
numbers. With --upload, puts the page at evaluations/mujoco-3329/results.html
and every result JSON under evaluations/mujoco-3329/results/, private, where
the Lab console's Evaluations tab lists them (the user, 2026-12-04). The
page is static: no script, nothing fetched.
"""

from __future__ import annotations

import os
import argparse
import html
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUCKET = os.environ.get("PICAR_RECORDINGS_BUCKET", "<set PICAR_RECORDINGS_BUCKET>")
PREFIX = "evaluations/mujoco-3329"
REGION = "us-east-2"
ENGINES = ["mujoco", "drake", "genesis", "chrono"]
ROUNDS = [("Round 1: each engine as its documentation sets it up", ROOT / "results", ENGINES),
          ("Round 2 (amendment 6): MuJoCo elliptic cone, impratio 10, 1 ms; Genesis 1 ms",
           ROOT / "results" / "round2", ["mujoco", "genesis"])]


def load(d: Path, engine: str, test: str):
    f = d / engine / f"{test}.json"
    return json.loads(f.read_text()) if f.exists() else None


NEEDED = ("K1", "K2", "K3", "K4a", "K4b", "K4c", "K4d", "K5", "K6")


def cells(d: Path, e: str) -> dict:
    """criterion -> (pass or None, text). A test that errored is a red cell."""
    out = {}
    for t in ("k1", "k2", "k3", "k4a", "k4b", "k4c", "k4d", "k5", "k6"):
        f = d / e / f"{t}.error.json"
        if f.exists() and not (d / e / f"{t}.json").exists():
            out["K" + t[1:]] = (
                False, "error: " + json.loads(f.read_text()).get("error", "")[-120:])
    r = load(d, e, "k1")
    if r:
        out["K1 speed: >= 5x real time"] = (
            r["pass"], f"{r['min_rtf']:.2f} (step {r['dt'] * 1000:g} ms)")
    r = load(d, e, "k2")
    if r:
        n = sum(x["pass"] for x in r["runs"])
        worst = max(r["runs"], key=lambda x: x["max_pen_mm"])
        out["K2 stable: 40/40 runs, contact <= 2 mm"] = (
            r["pass"], f"drift {r['drift_mm']:.3f} mm; {n}/{len(r['runs'])} runs; "
                       f"deepest {worst['max_pen_mm']:.2f} mm ({worst['scene']})")
    r = load(d, e, "k3")
    if r:
        out["K3 repeatable: 10/10"] = (r["pass"], f"{r['identical']}/{r['runs']}")
    r = load(d, e, "k4a")
    if r:
        b = r["brake_mm"]
        out["K4a braking orders right"] = (
            r["pass"], f"at 0.5 m/s: {b.get('0.3|0.5', float('nan')):.1f} mm at friction 0.3, "
                       f"{b.get('1.0|0.5', float('nan')):.1f} mm at 1.0")
    r = load(d, e, "k4b")
    if r:
        th = r["thresholds"]
        txt = "; ".join(f"friction {k}: held at {v['held_below']}, crosses at {v['crosses_at']} m/s"
                        for k, v in list(th.items())[:2]) or "no threshold"
        out["K4b 12 mm lip: held slow, crosses fast"] = (r["pass"], txt)
    r = load(d, e, "k4c")
    if r:
        t = r["turned_deg"]
        out["K4c pivot falls short, more at high friction"] = (
            r["pass"], ", ".join(f"{float(k):g}: {v:.1f}" for k, v in t.items()) + " degrees")
    r = load(d, e, "k4d")
    if r:
        out["K4d shag: slip grows with softness"] = (
            r["pass"], ", ".join(f"{float(k):g} mm: {v:.3f}" for k, v in r["slip"].items()))
    r = load(d, e, "k5")
    if r:
        n = sum(x["pass"] for x in r["runs"])
        lo = min(x["rise_mm"] for x in r["runs"])
        hi = max(x["rise_mm"] for x in r["runs"])
        out["K5 board rocks: 10/10"] = (
            r["pass"], f"{n}/{len(r['runs'])}; deck rises {lo:.1f}-{hi:.1f} mm")
    r = load(d, e, "k6")
    if r:
        out["K6 scan: <= 2 ms"] = (
            r["pass"], f"{r['median_ms']:.2f} ms; {r['agree_mean'] * 100:.1f} % of rays within 1 cm")
    return out


def verdict(c: dict) -> str:
    """The decision rule: out on K2, K3, K4 or K5; K1/K6 out unless all fail."""
    have = {k.split()[0].rstrip(":") for k in c}
    missing = [n for n in NEEDED if n not in have]
    if missing:
        return "incomplete (" + ", ".join(missing) + " missing)"
    bad = [k.split()[0].rstrip(":") for k, (ok, _) in c.items() if ok is False]
    hard = [b for b in bad if b[:2] in ("K2", "K3", "K4", "K5")]
    if hard:
        return "out (" + ", ".join(bad) + ")"
    if bad:
        return "out unless every engine fails " + ", ".join(bad)
    return "passes every bar"


def page() -> str:
    css = ("body{font:14px/1.4 system-ui,sans-serif;margin:16px;color:#222;max-width:1100px}"
           "table{border-collapse:collapse;width:100%;margin:8px 0 24px}"
           "th,td{border:1px solid #ccc;padding:5px;font-size:13px;vertical-align:top;text-align:left}"
           "th{background:#f3f3f3}td.ok{background:#e6f4e6}td.no{background:#fbe4e4}"
           ".wrap{overflow-x:auto}small{color:#666}")
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>3.329.A1 simulator bake-off</title><style>{css}</style></head><body>",
             "<h1>Simulator bake-off (3.329.A1)</h1>",
             "<p>Which physics engine the Rover's simulator should use: the same Rover, "
             "lip, shag patch and balance board in each, the same procedures, bars written "
             "before measuring. Green passes its bar, red fails. An engine failing K2, K3, K4 "
             "or K5 is out. Videos: this folder's <code>videos/&lt;engine&gt;/</code> "
             "(round 2's end in <code>-r2</code>); raw numbers: <code>results/</code>.</p>"]
    for title, d, engines in ROUNDS:
        cs = {e: cells(d, e) for e in engines if (d / e).exists()}
        if not cs:
            continue
        rows = sorted({k for c in cs.values() for k in c}, key=lambda k: k.split()[0])
        parts.append(f"<h2>{html.escape(title)}</h2><div class='wrap'><table><tr><th>criterion</th>"
                     + "".join(f"<th>{e}</th>" for e in cs) + "</tr>")
        parts.append("<tr><th>verdict</th>" + "".join(
            f"<th>{html.escape(verdict(cs[e]))}</th>" for e in cs) + "</tr>")
        for k in rows:
            parts.append(f"<tr><td>{html.escape(k)}</td>")
            for e in cs:
                ok, txt = cs[e].get(k, (None, "--"))
                cls = "ok" if ok else ("no" if ok is False else "")
                parts.append(f"<td class='{cls}'>{html.escape(txt)}</td>")
            parts.append("</tr>")
        parts.append("</table></div>")
    commit = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=HERE,
                            capture_output=True, text=True).stdout.strip()
    parts.append(f"<p><small>Built from the repo's results at commit {commit} "
                 "(evaluations/mujoco-3329/engines/results/); the plan's 3.329 file has "
                 "the causes and the decision.</small></p></body></html>")
    return "\n".join(parts)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", action="store_true")
    a = ap.parse_args(argv)
    out = ROOT / "results.html"
    out.write_text(page())
    print(out)
    if not a.upload:
        return 0
    jobs = [(out, f"{PREFIX}/results.html", "text/html")]
    for f in sorted((ROOT / "results").rglob("*.json")):
        rel = f.relative_to(ROOT / "results")
        if f.name.endswith(".error.json"):
            continue   # stderr with local paths: kept in the repo, never uploaded
        jobs.append((f, f"{PREFIX}/results/{rel.as_posix()}", "application/json"))
    for f, key, ctype in jobs:
        p = subprocess.run(["aws", "s3", "cp", str(f), f"s3://{BUCKET}/{key}", "--region", REGION,
                            "--content-type", ctype, "--only-show-errors"],
                           capture_output=True, text=True)
        if p.returncode != 0:
            print(f"STOP: the upload of {key} was refused:\n{p.stderr}", file=sys.stderr)
            return 2
    print(f"uploaded {len(jobs)} objects under s3://{BUCKET}/{PREFIX}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
