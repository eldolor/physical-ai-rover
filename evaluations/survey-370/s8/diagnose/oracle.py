import pickle, sys
import numpy as np
from collections import Counter, defaultdict
from brain import room_labels as rl
from world.interface import CELL_FREE
from sim.maps import build_world
from tests.demo_explore import reachable_cells
from tests import survey_sweep as ss

def layer_from(seg, seeds, res, w, reach=rl.REACH_M, door=rl.DOOR_M):
    cell = lambda x, y: (int(y // res), int(x // res))
    d, owner = rl._walk(seg, [cell(x, y) for x, y, _ in seeds], res, door)
    names = sorted({n for *_, n in seeds if n != rl.UNCLEAR})
    idx = {n: k for k, n in enumerate(names)}
    lut = np.array([idx.get(n, -1) for *_, n in seeds] + [-1])
    cells = np.where((owner >= 0) & (d < reach), lut[owner], -1)
    return {"names": names, "cells": cells.ravel().tolist()}

def count(truth, lay, w):
    s = ss.score_labels(truth, lay, w)
    return len(s["per_room"]) - len(s["rooms_below_95"]), len(s["per_room"]), s["wrong_deep"]

def run(r, variants):
    m = r["m"]; w, h, res = m["width"], m["height"], m["resolution_m"]
    truth = build_world(r["house"])
    free = np.asarray(m["cells"]).reshape(h, w) == CELL_FREE
    seg, _ = rl.segment(m)
    room_of = {c: k for k, cs in truth.rooms.items() for c in cs}
    rid = {k: i for i, k in enumerate(sorted(truth.rooms))}
    tseg = np.full((h, w), -1)
    for (x, y), k in room_of.items():
        if free[y, x]: tseg[y, x] = rid[k]
    # free cells in no truth room: assign to -1 -> treat as own piece id
    extra = free & (tseg < 0)
    tseg[extra] = len(rid)
    seeds = r["seeds"]
    # oracle asks: one seed per truth room at its most interior reachable visited... use room centroid-ish free cell
    reach = reachable_cells(truth)
    oseeds = list(seeds)
    have = {room_of.get((int(x/res), int(y/res))) for x, y, _ in seeds}
    for k, cs in truth.rooms.items():
        if k in have: continue
        rc = [c for c in cs if c in reach and free[c[1], c[0]]]
        if rc:
            cx = np.mean([c[0] for c in rc]); cy = np.mean([c[1] for c in rc])
            c = min(rc, key=lambda c: (c[0]-cx)**2+(c[1]-cy)**2)
            oseeds.append([(c[0]+.5)*res, (c[1]+.5)*res, k])
    out = {}
    out["now"] = count(truth, r["layer"], w)
    out["recompute"] = count(truth, layer_from(seg, seeds, res, w), w)
    out["truthcut"] = count(truth, layer_from(tseg, seeds, res, w), w)
    out["truthcut_noreach"] = count(truth, layer_from(tseg, seeds, res, w, reach=1e9), w)
    out["oracleasks"] = count(truth, layer_from(seg, oseeds, res, w), w)
    out["both"] = count(truth, layer_from(tseg, oseeds, res, w, reach=1e9), w)
    # every pose an ask (dense), current cut
    dense = [[x, y, room_of.get((int(x), int(y)), "unknown")] for x, y in r["poses"][::1]]
    dense = [s for s in dense if s[2] != "unknown"]
    dense = [[x*1.0*res/res*0.3/0.3*1, y, n] for x, y, n in dense]  # poses are grid units
    dense = [[x*res, y*res, n] for x, y, n in dense]
    out["denseasks"] = count(truth, layer_from(seg, dense, res, w), w)
    out["dense_truthcut"] = count(truth, layer_from(tseg, dense, res, w, reach=1e9), w)
    return out

if __name__ == "__main__":
    res = pickle.load(open(sys.argv[1], "rb"))
    tot = defaultdict(lambda: [0, 0, 0])
    for r in res:
        o = run(r, None)
        for k, v in o.items():
            for i in range(3): tot[k][i] += v[i]
    for k, v in tot.items():
        print(f"{k:18s} rooms>=95 {v[0]} of {v[1]}  wrong_deep {v[2]}")

def door_cut(r, open_cells=4):
    """Truth rooms, with rooms joined by an opening wider than open_cells merged: a perfect door finder."""
    m = r["m"]; w, h, res = m["width"], m["height"], m["resolution_m"]
    truth = build_world(r["house"]); reach = reachable_cells(truth)
    free = np.asarray(m["cells"]).reshape(h, w) == CELL_FREE
    room_of = {c: k for k, cs in truth.rooms.items() for c in cs}
    op = Counter()
    for (x, y) in reach:
        a = room_of.get((x, y))
        for dx, dy in ((1, 0), (0, 1)):
            b = room_of.get((x+dx, y+dy))
            if a and b and a != b: op[frozenset((a, b))] += 1
    par = {k: k for k in truth.rooms}
    def f(a):
        while par[a] != a: a = par[a]
        return a
    for p, n in op.items():
        if n > open_cells:
            a, b = list(p); par[f(a)] = f(b)
    ids = {k: i for i, k in enumerate(sorted({f(k) for k in truth.rooms}))}
    tseg = np.full((h, w), -1)
    for (x, y), k in room_of.items():
        if free[y, x]: tseg[y, x] = ids[f(k)]
    # free cells in no room (door cells): nearest room cell's id
    ys, xs = np.nonzero(free & (tseg < 0))
    for y, x in zip(ys, xs):
        best = None
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                if 0 <= y+dy < h and 0 <= x+dx < w and tseg[y+dy, x+dx] >= 0:
                    dd = dx*dx + dy*dy
                    if best is None or dd < best[0]: best = (dd, tseg[y+dy, x+dx])
        if best: tseg[y, x] = best[1]
    return tseg, truth

def run2(r):
    m = r["m"]; w, res = m["width"], m["resolution_m"]
    tseg, truth = door_cut(r)
    return {"doorcut": count(truth, layer_from(tseg, r["seeds"], res, w), w)}

if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[2] == "door":
    pass
