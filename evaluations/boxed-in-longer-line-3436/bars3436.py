# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436: the line from the design rows. There is none, so no judging row exists and nothing here scores one.

    python evaluations/boxed-in-longer-line-3436/bars3436.py
"""
import json

import missions3436 as m

CANDIDATES, SHARE = (240, 300, 360, 480, 600), 0.75


def who(r):
    return [r["house"], r["i"], r["speed"], r["cm"]]


def key(r, *less):
    return tuple(str(r[k]) for k in m.KEY if k not in ("mode", *less))


def twins(a, b, *less):
    """Each row of `b` beside its row of `a`."""
    at = {key(r, *less): r for r in a}
    return [(at[key(r, *less)], r) for r in b]


def differ(a, b):
    return [k for k in m.SAME if a[k] != b[k]]


def choose(rows):
    gained = sorted(((s["s"], s["refused"], s["at_s"], *who(r)) for r in rows for s in r["still"]
                     if s["later"] and s["refused"] >= 10), reverse=True)
    cut = sorted((r["still"][-1]["at_s"], r["still"][-1]["s"], r["still"][-1]["refused"], *who(r)) for r in rows
                 if r["still"] and not r["still"][-1]["later"] and r["still"][-1]["refused"] >= 10)
    longest = gained[0][0] if gained else 0.0
    line = next((c for c in CANDIDATES if c >= longest / SHARE), None)
    return {"missions": len(rows), "M": longest, "line": line, "rests_on_little": longest <= 180,
            "ten_longest": gained[:10], "cut_off_by_the_clock": cut}


def would_have(rows, line):
    """What a candidate would have done to the design rows, read off their still stretches. No bar."""
    end = [(r, next((s for s in r["still"] if s["s"] >= line and s["refused"] >= 10), None)) for r in rows]
    end = [(r, s) for r, s in end if s]
    wrong = [r for r, s in end if s["later"]]
    saved = sum(r["sim_s"] - s["at_s"] - line for r, s in end)
    return {"line": line, "ended": len(end), "wrong_ends": [who(r) for r in wrong],
            "share_of_time_searched": round(1 - saved / sum(r["sim_s"] for r in rows), 3)}


if __name__ == "__main__":
    design, slow = m.load("design"), m.load("design-slow-map")
    got = choose(design)
    got["would_have"] = [would_have(design, c) for c in CANDIDATES]
    got["map_check"] = {"pairs": len(slow), "differ": [who(b) for a, b in twins(design, slow, "slow_map")
                                                       if differ(a, b) or a["still"] != b["still"]]}
    print(json.dumps(got, indent=1))
