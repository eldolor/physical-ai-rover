# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436: the line from the design rows, and bars 1 to 9 from the judging rows.

    python evaluations/boxed-in-longer-line-3436/bars3436.py choose
    python evaluations/boxed-in-longer-line-3436/bars3436.py bars LINE
"""
import json
import sys
from collections import Counter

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


def later(r):
    e = r["ended"]
    got = {"metres": round(r["metres"] - e["metres"], 3), "rooms": r["rooms"] - e["rooms"], "found": r["outcome"] == "found"}
    return got if got["metres"] >= 0.05 or got["rooms"] > 0 or got["found"] else None


def on(r):
    """What the rule-on arm has for this mission."""
    return r["ended"] or r


def one(rows, line):
    end = [r for r in rows if r["ended"]]
    boxed = [r for r in rows if r["still"] and not r["still"][-1]["later"] and r["still"][-1]["s"] >= line + 5
             and r["still"][-1]["refused"] >= 12]
    late = [who(r) for r in boxed if not r["ended"] or r["ended"]["counted_s"] > line + 10]
    s = [sum(f(r)["sim_s"] for r in rows) for f in (lambda r: r, on)]
    return {"missions": len(rows), "ended": len(end), "ended_by_900_s": sum(r["ended"]["sim_s"] <= 900 for r in end),
            "wrong_ends": [who(r) + [r["ended"]["sim_s"], later(r)] for r in end if later(r)],
            "starts_with_an_end_by_900_s": len({r["i"] for r in end if r["ended"]["sim_s"] <= 900}),
            "finds": [sum(f(r)["outcome"] == "found" for r in rows) for f in (lambda r: r, on)],
            "rooms": [sum(f(r)["rooms"] for r in rows) for f in (lambda r: r, on)],
            "boxed_in": len(boxed), "boxed_in_missed_or_late": late,
            "counted_s_max": max((r["ended"]["counted_s"] for r in end), default=None),
            "searched_s": [round(x) for x in s], "share": round(s[1] / s[0], 3),
            "contacts": sum(r["contacts"] for r in rows), "walked_into": sum(r["walked_into"] for r in rows)}


def by(rows, *names):
    out = {}
    for r in rows:
        out.setdefault(" ".join(f"{n}={r[n]}" for n in names), []).append(r)
    return dict(sorted(out.items()))


def bars(line):
    person, still, pocket, on_rows = (m.load(s) for s in ("judge-person", "judge-still", "pocket", "on"))
    assert all(r["line"] == line for r in person + still + pocket + on_rows)
    shadow = [(a, b, differ(on(a), b)) for a, b in twins(person + still + pocket, on_rows)]
    out = {"shadow_against_the_rule_on": {"pairs": len(shadow), "ended": sum(bool(a["ended"]) for a, _, _ in shadow),
                                          "differ": [who(a) + d for a, _, d in shadow if d]},
           "1_person": one(person, line), "1_by_speed_and_stop": {k: one(v, line) for k, v in by(person, "speed", "cm").items()},
           "2_still": {k: one(v, line) for k, v in by(still, "cm").items()}}
    out["3_standing"] = {}
    for k, v in by(pocket, "stands_s").items():
        got = one(v, line)
        out["3_standing"][k] = {x: got[x] for x in ("missions", "ended", "wrong_ends", "finds", "rooms", "contacts", "walked_into")}
        out["3_standing"][k]["wrong_ends"] = len(got["wrong_ends"])
        out["3_standing"][k]["finds_by_stop"] = {c: one(w, line)["finds"] for c, w in by(v, "cm").items()}
        out["3_standing"][k]["ended_before_they_left"] = sum(bool(r["ended"]) and r["ended"]["sim_s"] < r["stands_s"] for r in v)
    sims = [r for r in still if not r["house"].startswith("procthor")]
    out["6_still_sim_houses"] = {k: {x: one(v, line)[x] for x in ("missions", "searched_s", "share")} for k, v in by(sims, "cm").items()}
    out["6_still_procthor"] = {k: {x: one(v, line)[x] for x in ("missions", "searched_s", "share")}
                               for k, v in by([r for r in still if r not in sims], "cm").items()}
    others = m.load("others")
    off, real = ([r for r in others if r["mode"] == x] for x in ("off", "on"))
    pairs = twins(off, real, "line")
    out["7_others"] = {"pairs": len(pairs), "differ": [who(a) + [a["arm"]] for a, b in pairs if differ(a, b)],
                       "outcomes": dict(Counter(f"{r['arm']} {r['outcome']}" for r in off)),
                       "contacts": sum(r["contacts"] for r in off + real)}
    for k, v in by([r for r in others if r["force"]], "arm").items():
        out["7_others"][f"forced {k}"] = {**{x: one(v, line)[x] for x in ("missions", "ended", "wrong_ends", "contacts")},
                                          "outcomes": dict(Counter(r["outcome"] for r in v))}
    frontier = person + still + pocket + on_rows
    out["8_contacts"] = {"missions": len(frontier), "contacts": sum(r["contacts"] for r in frontier),
                         "walked_into": sum(r["walked_into"] for r in frontier)}
    here, base = m.load("off-here"), m.load("off-base")
    shadow_of = {key(r, "line"): r for r in person + still}
    out["9_off_is_dev"] = {"pairs": len(here), "differ": [who(a) for a, b in twins(base, here) if differ(a, b) or a["still"] != b["still"]],
                           "against_the_shadow_runs": [who(r) for r in here if differ(shadow_of[key(r, "line")], r)]}
    return out


if __name__ == "__main__":
    if sys.argv[1] == "choose":
        design, slow = m.load("design"), m.load("design-slow-map")
        got = choose(design)
        got["map_check"] = {"pairs": len(slow), "differ": [who(b) for a, b in twins(design, slow, "slow_map")
                                                           if differ(a, b) or a["still"] != b["still"]]}
    else:
        got = bars(float(sys.argv[2]))
    print(json.dumps(got, indent=1))
