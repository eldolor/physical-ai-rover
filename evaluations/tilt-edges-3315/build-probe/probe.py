"""Probe: the new guard on C2's T1/T2 rows (vs before) and C1a's step-up rows (1 seed)."""
import json, logging, os, sys
from collections import Counter
from multiprocessing import Pool
W = sys.argv[1]
sys.path.insert(0, W)
from tests import tilt_sweep as ts


def _quiet():
    logging.disable(logging.WARNING)


def t12(a):
    r = ts.one(a)
    return {k: r[k] for k in ("kind", "body", "speed", "angle", "seed", "direction", "fell")}


if __name__ == "__main__":
    what = sys.argv[2]
    with Pool(os.cpu_count(), initializer=_quiet) as p:
        if what == "c2":
            rows = p.map(t12, ts.edge_args(n=8) + ts.reverse_args(n=8), chunksize=4)
            b = json.load(open(os.path.join(W, "evaluations/tilt-edges-3315/before/rows.json")))
            key = lambda r: (r["kind"], r["body"], r["speed"], r["angle"], r["direction"])
            bf, af = Counter(), Counter()
            for r in b["t1"] + b["t2"]:
                bf[key(r)] += r["fell"]
            for r in rows:
                af[key(r)] += r["fell"]
            worse = {k: (bf[k], af[k]) for k in af if af[k] > bf[k]}
            better = {k: (bf[k], af[k]) for k in af if af[k] < bf[k]}
            print("falls before", sum(bf.values()), "after", sum(af.values()))
            print("worse", worse)
            print("better", better)
        else:
            rows = p.map(ts.transition_one, [a for a in ts.transition_args(n=1) if a[1]], chunksize=2)
            c = Counter()
            for r in rows:
                if r["trips"] and r["height_cm"] <= 1.5:
                    c[(r["maneuver"], r["angle"], r["height_cm"], r["trip"]["end"], r["trip"]["phase"])] += 1
            print("trips <=1.5", sum(c.values()), "of", sum(r["height_cm"] <= 1.5 for r in rows))
            for k, v in sorted(c.items()):
                print(k, v)
            print("2.0", sum(1 for r in rows if r["trips"] and r["height_cm"] == 2.0))
