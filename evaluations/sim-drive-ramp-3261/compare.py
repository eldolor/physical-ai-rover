# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""evaluations/sim-drive-ramp-3261/compare.py -- 3.247's bar run before and
after 3.261, side by side (B1), and the trip gap (B3's second half).

    python evaluations/sim-drive-ramp-3261/compare.py [after|after2]
"""
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load(which):
    d = os.path.join(HERE, which)
    with open(os.path.join(d, "summary.json")) as f, open(os.path.join(d, "rows.json")) as g:
        return json.load(f), json.load(g)


def falls(tab, body, v):
    c = tab.get(body, {}).get(str(v))
    return f"{c['falls']}/{c['runs']}" if c else "-"


def main(after="after"):
    (sb, rb), (sa, ra) = load("before"), load(after)
    bodies = ("nominal", "com_back", "com_fwd", "stiff")
    speeds = (0.05, 0.1, 0.2, 0.3, 0.4, 0.6)
    print("T1 straight edges, falls before -> after")
    for b in bodies:
        print(" ", b, "  ".join(f"{v}: {falls(sb['T1']['straight_edges'], b, v)} -> "
                               f"{falls(sa['T1']['straight_edges'], b, v)}" for v in speeds))
    for geo in ("corner", "threshold_edge"):
        print(f"T1 {geo}")
        for b in bodies:
            print(" ", b, "  ".join(f"{v}: {falls(sb['T1'][geo], b, v)} -> {falls(sa['T1'][geo], b, v)}"
                                   for v in speeds))
    print("T1 control (guard off, nominal)", "  ".join(
        f"{v}: {falls(sb['T1']['control_guard_off'], 'nominal', v)} -> "
        f"{falls(sa['T1']['control_guard_off'], 'nominal', v)}" for v in speeds))
    for dec in ("1.0", "2.0"):
        print(f"T1 braking {dec}")
        for b in bodies:
            print(" ", b, "  ".join(f"{v}: {falls(sb['T1_braking'][dec]['table'], b, v)} -> "
                                   f"{falls(sa['T1_braking'][dec]['table'], b, v)}" for v in speeds))
    print("T2 astern")
    for b in bodies:
        print(" ", b, "  ".join(f"{v}: {falls(sb['T2']['table'], b, v)} -> {falls(sa['T2']['table'], b, v)}"
                               for v in (0.05, 0.1)))
    for k in ("T3", "T5"):
        print(k, "before", sb[k], "\n   after ", sa[k])
    for k in ("worst_nominal_up_to_0.3_per_10_min", "level_floor_minutes", "level_floor_false_stops"):
        print("T4", k, sb["T4"][k], "->", sa["T4"][k])
    print("T4 per 10 min, before -> after")
    for key in sb["T4"]["per_10_min_at_one_crossing_per_10s"]:
        print("  ", key, sb["T4"]["per_10_min_at_one_crossing_per_10s"][key], "->",
              sa["T4"]["per_10_min_at_one_crossing_per_10s"][key])
    print("T1 tripped_gap_cm median (straight edges, tripped), before -> after")
    for b in bodies:
        for v in (0.05, 0.1, 0.2):
            g = []
            for rows in (rb, ra):
                xs = [r["tripped_gap_cm"] for r in rows["t1"] if r["kind"] == "edge" and r["body"] == b
                      and r["speed"] == v and r["tripped_gap_cm"] is not None]
                g.append(round(statistics.median(xs), 2) if xs else None)
            print(f"   {b} {v}: {g[0]} -> {g[1]}")
    same = sum(x == y for x, y in zip(rb["t1"], ra["t1"]))
    print(f"T1 rows identical: {same}/{len(rb['t1'])}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
