# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.D criterion C5: the mission card over C1's records.

    python evaluations/mission-record-3373/c5.py <records dir> [--out c5.json]

Reads each record's meta.json, trace.jsonl and robot.jsonl, scores it with
`control/walk_eval.score_mission()`, and writes the cards' numbers and C5's
verdict: counts only, never a frame, a scan, a map or a pose. It reads the
records and writes nothing beside them. No model call.

`verdict(cards)` works from the stored cards alone, so the test recomputes
C5 from c5.json without the records.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from control.walk_eval import (BEHAVIOR_WEIGHTS, COMPLETION_WEIGHT, OUT_OF_BUDGET,   # noqa: E402
                               score_mission)

GRID = 1000         # steps a weight is moved in, 0 to 1


def load(d: Path) -> dict:
    def lines(name):
        p = d / name
        if not p.exists():
            return None
        rows = [x for x in p.read_text().splitlines() if x.strip()]
        try:
            json.loads(rows[-1] if rows else "{}")
        except ValueError:
            rows.pop()          # a kill cut the last line
        return [json.loads(x) for x in rows]

    def one(name):
        p = d / "what-i-saw" / name
        return json.loads(p.read_text()) if p.exists() else None
    robot = lines("robot.jsonl")
    if robot is None and (d / "sensors" / "scan.jsonl").exists():
        robot = []          # that server was writing: no refusal, so no file
    meta = json.loads((d / "meta.json").read_text())
    card = score_mission(meta, lines("trace.jsonl") or [], robot, one("report.json"), one("debrief.json"))
    card.pop("end_reason")
    return {"record": d.name, "house": str(meta.get("body")).removeprefix("sim:"), **card}


def behavior(parts: dict, weights: dict) -> float | None:
    got = {k: w for k, w in weights.items() if parts[k] is not None}
    total = sum(got.values())
    return sum(w * parts[k] for k, w in got.items()) / total if total else None


def moved(name: str, w: float) -> dict:
    """The behavior weights with one set to `w`, the others in proportion."""
    rest = 1.0 - BEHAVIOR_WEIGHTS[name]
    return {k: (w if k == name else v * (1.0 - w) / rest) for k, v in BEHAVIOR_WEIGHTS.items()}


def groups(cards: list) -> tuple:
    finds = [c for c in cards if c["kind"] == "find"]
    ended_badly = [c for c in finds if c["outcome"] in ("blocked", OUT_OF_BUDGET)]
    return ([c for c in finds if c["outcome"] == "found"],
            [c for c in ended_badly if c["measures"]["first_sighting_s"] is None],
            [c for c in ended_badly if c["measures"]["first_sighting_s"] is not None])


def held(upper: list, lower: list, cw: float, weights: dict) -> bool:
    def score(c):
        b = behavior(c["components"], weights)
        # A mission whose every weighted part is unmeasured has only its outcome.
        return cw * c["components"]["completion"] + (1 - cw) * (0.0 if b is None else b)
    return min(map(score, upper)) > max(map(score, lower)) + 1e-9


def span(ok, today: float) -> list | None:
    """The span of weights around today's that `ok(weight)` holds over."""
    lo = hi = round(today * GRID)
    if not ok(lo / GRID):
        return None
    while lo > 0 and ok((lo - 1) / GRID):
        lo -= 1
    while hi < GRID and ok((hi + 1) / GRID):
        hi += 1
    return [lo / GRID, hi / GRID]


def pairs(upper: list, lower: list, weights: dict) -> dict:
    out = {"pairs": 0, "in_order": 0}
    for u in upper:
        for v in lower:
            a, b = behavior(u["components"], weights), behavior(v["components"], weights)
            out["pairs"] += 1
            out["in_order"] += int(a is not None and b is not None and a > b + 1e-9)
    out["share"] = round(out["in_order"] / out["pairs"], 3) if out["pairs"] else None
    return out


def verdict(cards: list) -> dict:
    upper, lower, sighted = groups(cards)
    whole = bool(upper and lower) and all(c["score"] is not None for c in upper + lower)
    inversions = [[u["record"], v["record"]] for u in upper for v in lower
                  if whole and u["score"] <= v["score"]]
    gap = min(c["score"] for c in upper) - max(c["score"] for c in lower) if whole else None
    no_sighting = moved("sighting", 0.0)
    return {
        "found": len(upper), "lower": len(lower), "out_of_time_with_a_sighting": len(sighted),
        "met": whole and not inversions, "inversions": inversions, "smallest_gap": gap,
        "met_with_sighted_in_the_lower_group": (
            whole and all(c["score"] is not None for c in sighted)
            and min(c["score"] for c in upper) > max(c["score"] for c in lower + sighted)),
        "behavior_alone": pairs(upper, lower, BEHAVIOR_WEIGHTS),
        "behavior_without_sighting": pairs(upper, lower, no_sighting),
        "by_policy": {p: {"behavior_alone": pairs(u, v, BEHAVIOR_WEIGHTS),
                          "behavior_without_sighting": pairs(u, v, no_sighting)}
                      for p in sorted({c["policy"] for c in upper + lower})
                      for u, v in [([c for c in upper if c["policy"] == p],
                                    [c for c in lower if c["policy"] == p])]},
        "completion_weight_holds": span(
            lambda w: held(upper, lower, w, BEHAVIOR_WEIGHTS), COMPLETION_WEIGHT) if whole else None,
        "behavior_weights_hold": {
            k: span(lambda w, k=k: held(upper, lower, COMPLETION_WEIGHT, moved(k, w)), today)
            for k, today in BEHAVIOR_WEIGHTS.items()} if whole else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("records", type=Path)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("c5.json"))
    args = ap.parse_args()
    cards = [load(d) for d in sorted(args.records.iterdir()) if (d / "meta.json").exists()]
    out = {"source": "the simulator, C1's 25 records", "cards": cards, "c5": verdict(cards)}
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    for c in cards:
        p, m = c["components"], c["measures"]
        print(f"{c['record'][9:15]} {str(c['policy']):8} {c['house']:17} {c['record'].split('Z-')[1]:13} "
              f"{str(c['outcome']):14} score={c['score']} {c['verdict'] or c['not_scored']} "
              + " ".join(f"{k}={'--' if v is None else round(v, 2)}" for k, v in p.items())
              + f" | s={m['seconds']} refused={m['refused_s']} ep={m['stuck_episodes']} "
                f"still={m['longest_still_s']} felt={m['contacts']} seen={m['first_sighting_s']}")
    print(json.dumps(out["c5"], indent=1))


if __name__ == "__main__":
    main()
