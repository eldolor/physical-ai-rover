# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/score_3272.py

3.272.A criteria 1-4: each decided arrival verdict's `verdict_s` split into
its parts from the shim's rows (`shim/sitecustomize.py`), per stack
directory `s###/lat_shim.jsonl[.gz]` of a `lat_p7.py` run:

* `u` -- the arrival's first question (the `verdict` row's t - verdict_s) to
  the entry of the question that decided it (earlier undecided asks, and
  the steps between);
* `w` -- that question's wait before its own `/identity` call was sent (a
  frame question holding VE: `TieredVision.confirm_local`'s wait);
* `c` -- its own `/identity` round trip, split into VE's `ms` (VE's lock
  wait plus the model) and the rest (HTTP, encode);
* `r` -- what is left (criterion 1: |r| <= 100 ms).

    python evaluations/vlm-latency-3272/score_3272.py <run>/board
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
from pathlib import Path

SLOW_S = 1.5
R_MAX_S = 0.100
H1_SHARE = 0.6
C_MAX_S = 1.2
U_H3_S = 0.5


def rows(path: Path) -> list:
    for p in (path, path.with_name(path.name + ".gz")):
        if p.exists():
            op = gzip.open if p.suffix == ".gz" else open
            with op(p, "rt") as f:
                return [json.loads(line) for line in f if line.strip()]
    return []


def pct(vals: list, q: float):
    """3.136's nearest rank (`scorers.percentile`): p90 of 20 is the 18th."""
    v = sorted(vals)
    if not v:
        return None
    return v[max(0, min(len(v) - 1, math.ceil(q / 100 * len(v)) - 1))]


def breakdown(shim: list) -> list:
    """One dict per `verdict` row of one stack's shim log."""
    confirms = sorted((r for r in shim if r.get("k") == "confirm"), key=lambda r: r["t0"])
    calls = [r for r in shim if r.get("k") == "call"]
    qs = [r for r in shim if r.get("k") == "q"]
    out = []
    for v in (r for r in shim if r.get("k") == "verdict"):
        first = v["t"] - v["verdict_s"]
        # Inside this arrival only (review): never an earlier arrival's.
        decided = [c for c in confirms
                   if first - 0.01 <= c["t0"] and c["t1"] <= v["t"] + 0.01
                   and not c["undecided"] and not c["none"]]
        if not decided:
            out.append({"verdict_s": v["verdict_s"], "tier": v.get("tier"), "error": "no decided confirm"})
            continue
        d = decided[-1]
        own = [c for c in calls if c["route"] == "identity" and not c["box"] and c["tid"] == d["tid"]
               and d["t0"] - 0.001 <= c["t0"] <= d["t1"] + 0.001]
        before = [c for c in confirms if first - 0.01 <= c["t0"] < d["t0"]]
        earlier = [c for c in before if c["undecided"]]
        held_q = [q for q in qs if q["t0"] <= d["t0"] < q["t1"]]
        row = {"verdict_s": v["verdict_s"], "tier": v.get("tier"),
               "u": round(d["t0"] - first, 4), "undecided_before": len(earlier),
               "undecided_status": [c.get("local_status") for c in earlier],
               "handed_on_before": sum(1 for c in before if c["none"]),
               "held_at_entry": d["held"], "held_trigger": d.get("held_trigger"),
               "frame_q_out_at_entry": len(held_q)}
        if own:
            c = own[0]
            row.update({"w": round(c["t0"] - d["t0"], 4), "c": round(c["t1"] - c["t0"], 4),
                        "ve_ms": c.get("ve_ms"), "decision_ms": c.get("decision_ms"),
                        "status": c.get("status"), "score": c.get("score")})
            # The VE calls the brain had out just before this one (other threads):
            prev = [x for x in calls if x["t1"] <= c["t0"] + 0.001 and x is not c]
            if prev:
                p = max(prev, key=lambda x: x["t1"])
                row["gap_after_prev_call"] = round(c["t0"] - p["t1"], 4)
                row["prev_call"] = f"{p['route']}{'+box' if p['box'] else ''}"
            row["r"] = round(v["verdict_s"] - row["u"] - row["w"] - row["c"], 4)
        else:
            row["error"] = "no own identity call"
        out.append(row)
    return out


def occupancy(shim: list):
    calls = sorted(((r["t0"], r["t1"]) for r in shim if r.get("k") == "call"))
    if not calls:
        return None
    busy, cur_s, cur_e = 0.0, None, None
    for s, e in calls:
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                busy += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    busy += cur_e - cur_s
    # The span runs from the first row to the last row's end: the stack's
    # brain time with VE rows, setup and teardown between missions included.
    mine = [r for r in shim if r.get("k") in ("call", "confirm", "q", "verdict")]
    span = (max(r.get("t1", r.get("t")) for r in mine)
            - min(r.get("t0", r.get("t")) for r in mine)) if mine else 0
    return round(busy / span, 3) if span > 0 else None


def score(board: Path) -> dict:
    p7 = {r["stack"]: r for r in rows(board / "p7.jsonl")}
    verdicts, occ, frame_calls = [], [], {"identity+box": [], "direction": [], "identity": []}
    for d in sorted(board.glob("s[0-9][0-9][0-9]")):
        shim = rows(d / "lat_shim.jsonl")
        if not shim:
            continue
        k = int(d.name[1:])
        for b in breakdown(shim):
            b["stack"] = k
            b["target"] = p7.get(k, {}).get("target")
            verdicts.append(b)
        o = occupancy(shim)
        if o is not None:
            occ.append(o)
        for c in (r for r in shim if r.get("k") == "call"):
            key = c["route"] + ("+box" if c["box"] else "")
            frame_calls.setdefault(key, []).append(c["t1"] - c["t0"])
    local = [v for v in verdicts if "r" in v]
    unsplit = [v for v in verdicts if "r" not in v]
    slow_all = [v for v in verdicts if v["verdict_s"] > SLOW_S]
    slow = [v for v in slow_all if "r" in v]
    # Criterion 1: every verdict split (review: an unsplit one fails it, never
    # drops out), each |r| within R_MAX_S, at least 12 of them.
    c1 = (bool(local) and not unsplit and len(local) >= 12
          and all(abs(v["r"]) <= R_MAX_S for v in local))
    h1 = bool(slow) and all(v["u"] + v["w"] >= H1_SHARE * v["verdict_s"] and v["c"] <= C_MAX_S
                            for v in slow)
    h2 = any(v["c"] > C_MAX_S for v in slow)
    h3 = any(v["u"] >= U_H3_S for v in slow)
    return {
        "n_verdicts": len(verdicts), "n_split": len(local), "n_unsplit": len(unsplit),
        "n_slow": len(slow_all),
        "criterion_1": {"met": c1, "r_max_abs_s": max((abs(v["r"]) for v in local), default=None)},
        "criterion_2": ({"H1_queue": h1, "H2_own_call": h2, "H3_reasks": h3,
                         "slow_unsplit": len(slow_all) - len(slow)}
                        if len(slow_all) >= 2 else "no tail"),
        "criterion_3": {"met": len(slow_all) >= 2},
        "verdict_s": {"p50": pct([v["verdict_s"] for v in verdicts], 50),
                      "p90": pct([v["verdict_s"] for v in verdicts], 90)},
        "parts_p50": {p: (statistics.median([v[p] for v in local]) if local else None)
                      for p in ("u", "w", "c")},
        "occupancy_p50": statistics.median(occ) if occ else None,
        "calls_s": {k: {"n": len(v), "p50": pct(v, 50), "p90": pct(v, 90)} for k, v in frame_calls.items() if v},
        "verdicts": sorted(verdicts, key=lambda v: -v["verdict_s"]),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    a = ap.parse_args(argv)
    res = score(Path(a.board))
    (Path(a.board) / "score_3272.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1)[:12000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
