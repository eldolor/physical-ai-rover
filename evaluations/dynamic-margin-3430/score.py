# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.430.A's bars over the sweep's files: python score.py <out.json>..."""
import collections
import json
import statistics as st
import sys

W, V, N = [], [], []
for p in sys.argv[1:]:
    d = json.load(open(p))
    W += d.get("wheels", [])
    V += d.get("verb", [])
    N += d.get("mover", [])
at = lambda r: (r["tag"], r["house"], r["x"], r["y"], r["h"], r["dir"], r["speed"], r["lidar"],
                r["omega"], r["revet"])
A = {a: {at(r): r for r in W if r["arm"] == a} for a in ("F20", "F5", "DYN")}
D = list(A["DYN"].values())
touch = lambda r: r["min_G"] < min(r["G0"], 1.0) - 1e-6
least = lambda r: min(r["T_open"], r["T_10"], r["T_5"])


def row(name, R):
    f = lambda k, bar: f"{sum(r[k] < bar for r in R)} ({min([r[k] for r in R] or [99]):.2f})"
    print(f"{name:16s} runs {len(R):4d} tight {sum(r['tight'] > 0 for r in R):4d} under10 "
          f"{sum(r['moved_5'] > 0 for r in R):3d} | contact {sum(map(touch, R))} blocked "
          f"{sum(r['blocked'] > 0 for r in R)} | T open<18 {f('T_open', 18)}  10 band<8 "
          f"{f('T_10', 8)}  5 band<3 {f('T_5', 3)}")


for tag in ("speeds", "lidar"):
    for s in (0.1, 0.2, 0.3, 0.6):
        row(f"{tag} {s}", [r for r in D if r["tag"] == tag and r["speed"] == s])
M = [r for r in D if r["tag"] == "modes"]
row("astern", [r for r in M if r["dir"] < 0])
row("standing", [r for r in M if r["revet"]])
row("arcs", [r for r in M if r["omega"]])
if V:
    v, f = [r for r in V if r["arm"] == "DYN"], [r for r in V if r["arm"] == "F20"]
    b = lambda k, bar: f"{sum(r[k] < bar for r in v)} ({min(r[k] for r in v):.2f})"
    print(f"verbs            runs {len(v)} tight {sum(min(r['T_10'], r['T_5']) < 1e9 for r in v)} under10 "
          f"{sum(r['T_5'] < 10 for r in v)} | contact {sum(map(touch, v))} blocked "
          f"{sum(r['blocked'] > 0 for r in v)} | T open<18 {b('T_open', 18)}  10 band<8 {b('T_10', 8)}  "
          f"5 band<3 {b('T_5', 3)} | slowest {max(r['slowest_s'] for r in v):.2f} s")
P = [(A["F20"][k], A["F5"].get(k), r) for k, r in A["DYN"].items() if k in A["F20"]]
E = [p for p in P if p[1] and p[2]["tight_start"] and p[2]["T0"] >= 30]
for s in (None, 0.1, 0.2, 0.3, 0.6):
    e = [p for p in E if s in (None, p[2]["speed"])]
    if e:
        m = lambda g: f"{st.median(g(*p) for p in e):.1f}"
        print(f"6 speed {s}: starts {len({(p[2]['house'], p[2]['x'], p[2]['y']) for p in e})} runs {len(e)}: DYN-F20 "
              f"{m(lambda a, b, c: c['travel'] - a['travel'])} cm, 3 s {m(lambda a, b, c: c['travel_3s'] - a['travel_3s'])}, "
              f"F5-F20 {m(lambda a, b, c: b['travel'] - a['travel'])}, rest {m(lambda a, b, c: c['rest_s'])} s against "
              f"{m(lambda a, b, c: a['rest_s'])}; {sum(c['travel'] - a['travel'] >= 5 for a, b, c in e)} gained 5 cm")
O = [p for p in P if p[2]["tag"] == "open"]
if O:
    print(f"7 open: starts {len({(p[2]['house'], p[2]['x'], p[2]['y']) for p in O})} runs {len(O)}, travel differs "
          f"{sum(abs(a['travel'] - c['travel']) > 1e-6 for a, _, c in O)}, runs with a tight vet {sum(c['tight'] > 0 for _, _, c in O)}"
          f", at the first vet {sum(c['tight_start'] for _, _, c in O)}, with one while the room was truly open {sum(c['tight_in_open'] > 0 for _, _, c in O)}")
for tag in ("low", "low-approach", "low-pivot", "low-wall"):
    L = [p for p in P if p[2]["tag"] == tag]
    if L:
        print(f"11 {tag:13s} runs {len(L)} tight {sum(c['tight'] > 0 for _, _, c in L)} | under 18 and under F20 "
              f"{sum(least(c) < min(18, least(a)) - 1e-6 for a, _, c in L)} | least T DYN {min(least(c) for _, _, c in L):.2f} "
              f"F20 {min(least(a) for a, _, c in L):.2f} | contact DYN {sum(touch(c) for _, _, c in L)} F20 {sum(touch(a) for a, _, c in L)}"
              f" | blocked DYN {sum(c['blocked'] > 0 for _, _, c in L)} F20 {sum(a['blocked'] > 0 for a, _, c in L)}")
C = [r for r in D if r["speed"] == 0.2 and r["tag"] == "speeds"]
if C:
    print("condition 3 at 0.2: vets", sum(r["vets"] for r in C), "slowed", sum(r["slowed"] for r in C), "refused",
          sum(r["refused"] for r in C), "flips", sum(r["flips"] for r in C))
for walk in (0.2, 0.5, 1.2):
    m = {a: [r for r in N if r["walk"] == walk and r["arm"] == a] for a in ("F20", "DYN")}
    if m["DYN"]:
        t = lambda k, a="DYN": sum(r[k] for r in m[a])
        g = lambda k, a: f"{min(r[k] for r in m[a]):.2f}"
        print(f"13 walk {walk}: runs {len(m['DYN'])} vets the mover blocks {t('mover_blocks')}, within 20 cm {t('mover_blocks_20')} | smaller line "
              f"{t('smaller')}, closing > 3.5 {t('smaller_closing')}, 2-3.5 {t('smaller_2_to_3_5')}, worst {max(r['worst_closed'] for r in m['DYN']):.1f} cm | "
              f"least gap DYN {g('gap', 'DYN')} F20 {g('gap', 'F20')}, while moving DYN {g('gap_moving', 'DYN')} F20 {g('gap_moving', 'F20')}, "
              f"runs under F20's own {sum(a['gap_moving'] < b['gap_moving'] - 1e-6 for a, b in zip(m['DYN'], m['F20']))} | contact {sum(map(touch, m['DYN']))} blocked {t('blocked')}")
