# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432: bars 1 to 6 and 8 from the recorded rows, each rule-on mission beside its rule-off twin.

    python evaluations/boxed-in-search-3432/bars.py
"""
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
LINE_S, TICK_S = 120.0, 0.25
OTHERS = ("explore", "survey", "tiered", "tiered-explore", "vision")
SAME = ("outcome", "end_reason", "steps", "metres", "end", "rooms")
THE_14 = ([("g4", i) for i in (10, 14)]
          + [("3425", i) for i in (23, 24, 25, 26, 32, 36, 39, 40, 42, 46, 48, 53)])


def load(name):
    return [json.loads(x) for x in (HERE / f"{name}.jsonl").read_text().splitlines()]


def pairs(off, on):
    key = lambda r: (r["set"], r["house"], r["row"], r["cm"], r.get("stands_s"))  # noqa: E731
    b = {key(r): r for r in on}
    assert len(b) == len(on) == len(off) and {key(r) for r in off} == set(b)
    return [(r, b[key(r)]) for r in off]


def ended(on):
    return on["outcome"] == "blocked" and (on["end_reason"] or "").startswith("boxed in")


def gained_after(off, on):
    """What the rule-off twin still gained once the rule had ended `on`."""
    return {k: v for k, v in (("metres", round(off["metres"] - on["metres"], 3)),
                              ("rooms", off["rooms"] - on["rooms"]),
                              ("found", off["outcome"] == "found")) if v and not (k == "metres" and v < 0.05)}


def last_still(off, seconds=LINE_S + 5, refused=12):
    x = off["still"][-1] if off["still"] else None
    return x if x and not x["later"] and x["s"] >= seconds and x["refused"] >= refused else None


def frontier(off, on):
    ps = pairs(off, on)
    hit = [(a, b) for a, b in ps if ended(b)]
    rest = [(a, b) for a, b in ps if not ended(b)]
    boxed = [(a, b) for a, b in ps if last_still(a)]
    waits = [b["still"][-1]["s"] for a, b in boxed if ended(b)]
    stay = [(a, b) for a, b in ps if a["outcome"] == "out_of_budget" and a["last_300_s_span_m"] <= 0.5] \
        if "last_300_s_span_m" in ps[0][0] else None
    name = lambda a: [a["house"], a["set"], a["row"], a["metres"], a["rooms"]]  # noqa: E731
    return {
        "missions": len(ps), "ended": len(hit),
        "1_2_ended_that_gained_later": [name(a) + [gained_after(a, b)] for a, b in hit if gained_after(a, b)],
        "3_found": [sum(r["outcome"] == "found" for r in x) for x in zip(*ps)],
        "3_rooms": [sum(r["rooms"] for r in x) for x in zip(*ps)],
        "3_metres_apart_max": max(abs(a["metres"] - b["metres"]) for a, b in ps),
        "3_not_ended_that_differ": [name(a) for a, b in rest if any(a[k] != b[k] for k in SAME)],
        "4_boxed_in_off": len(boxed), "4_missed": [name(a) for a, b in boxed if not ended(b)],
        "4_seconds_to_end": [round(min(waits), 1), round(max(waits), 1)] if waits else None,
        "4_saved_s": round(sum(a["sim_s"] - b["sim_s"] for a, b in hit)),
        "4_searched_s": [round(sum(r["sim_s"] for r in x)) for x in zip(*ps)],
        "5_stayed": None if stay is None else len(stay),
        "5_stayed_not_ended": None if stay is None else [name(a) for a, b in stay if not ended(b)],
        "5_other_out_of_budget": [name(a) for a, b in rest if a["outcome"] == "out_of_budget"],
        "8_contacts": [sum(r["contacts"] for r in x) for x in zip(*ps)],
        "8_walked_into": [sum(r.get("walked_into", 0) for r in x) for x in zip(*ps)],
        "outcomes": [dict(Counter(r["outcome"] for r in x)) for x in zip(*ps)]}


def at(rows, cm):
    return [r for r in rows if r["cm"] == cm]


def report():
    out = {}
    for name, off, on in (("known", "known-frontier", "on-known-frontier"), ("fresh", "off-frontier", "on-frontier"),
                          ("movers", "off-movers", "on-movers")):
        a, b = load(off), load(on)
        for cm in (5, 20):
            out[f"{name} {cm} cm"] = frontier(at(a, cm), at(b, cm))
    known = {(r["set"], r["house"], r["row"], r["cm"]): r for r in load("on-known-frontier")}
    for cm in (5, 20):
        out[f"known {cm} cm"]["4_the_14"] = sum(
            ended(r) for w, i in THE_14 for k, r in known.items() if k[0] == w and k[2:] == (i, cm))
    for arm in OTHERS:
        off, on, forced = load(f"off-{arm}"), load(f"on-{arm}"), load(f"forced-{arm}")
        for cm in (5, 20):
            fp = pairs(at(off, cm), at(forced, cm))
            out[f"{arm} {cm} cm"] = {
                "6_differ_as_configured": sum(a != b for a, b in pairs(at(off, cm), at(on, cm))),
                "6_forced_ended": sum(ended(b) for _, b in fp),
                "6_forced_ended_that_gained_later": sum(ended(b) and bool(gained_after(a, b)) for a, b in fp),
                "6_longest_still_that_gained_s": max((x["s"] for a, _ in fp for x in a["still"] if x["later"]), default=0),
                "8_contacts": sum(r["contacts"] for r in at(off, cm) + at(on, cm) + at(forced, cm)),
                "outcomes": dict(Counter(a["outcome"] for a, _ in fp))}
    for cm in (5, 20):
        ps = pairs(at(load("off-person"), cm), at(load("on-person"), cm))
        out[f"person {cm} cm"] = {f"{t} s": [
            f"{b['house']} {b['row']}: " + (f"ended at {b['sim_s']:.0f} s, {b['metres']} m; without it {a['outcome']}, "
                                           f"{a['metres']} m, {a['rooms']} rooms" if ended(b)
                                           else f"{b['outcome']}, {b['metres']} m") for a, b in ps if b["stands_s"] == t]
            for t in (60, 110, 150)}
    return out


if __name__ == "__main__":
    print(json.dumps(report(), indent=1))
