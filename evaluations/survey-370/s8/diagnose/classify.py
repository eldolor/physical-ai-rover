import pickle, sys, json
import numpy as np
from collections import Counter, defaultdict
from brain import room_labels as rl
from world.interface import CELL_FREE
from sim.maps import build_world
from tests.demo_explore import reachable_cells

CATS = ["U_map", "U_none", "U_far", "W_same", "W_cross_noask", "W_cross_ask"]

def classify(r):
    m = r["m"]; w, h, res = m["width"], m["height"], m["resolution_m"]
    seg, _ = rl.segment(m)
    cell = lambda x, y: (int(y // res), int(x // res))
    seeds = r["seeds"]
    d, owner = rl._walk(seg, [cell(sx, sy) for sx, sy, _ in seeds], res, rl.DOOR_M)
    truth = build_world(r["house"]); reach = reachable_cells(truth)
    room_of = {c: k for k, cs in truth.rooms.items() for c in cs}
    names = r["layer"]["names"]; cells = r["layer"]["cells"]
    lab = lambda x, y: (names[cells[y*w+x]] if cells[y*w+x] >= 0 else None)
    seed_cut = [seg[cell(sx, sy)] if 0 <= cell(sx,sy)[0] < h and 0 <= cell(sx,sy)[1] < w else -1 for sx, sy, _ in seeds]
    cutrooms_with_seed = defaultdict(set)
    for k, (sx, sy, n) in enumerate(seeds):
        if seed_cut[k] >= 0: cutrooms_with_seed[seed_cut[k]].add(n)
    visited = defaultdict(int)
    for px, py in r["poses"]:
        visited[room_of.get((int(px), int(py)))] += 1
    rows = []
    for room, cs in truth.rooms.items():
        rc = [c for c in cs if c in reach]
        if not rc: continue
        miss = Counter(); bmiss = 0
        cutids = Counter()
        for x, y in rc:
            cutids[int(seg[y, x])] += 1
            if lab(x, y) == room: continue
            border = not all(room_of.get((x+dx, y+dy)) == room for dx in (-1,0,1) for dy in (-1,0,1))
            bmiss += border
            if seg[y, x] < 0: cat = "U_map"
            elif owner[y, x] < 0: cat = "U_none"
            elif d[y, x] >= rl.REACH_M: cat = "U_far"
            else:
                k = owner[y, x]
                if seed_cut[k] == seg[y, x]: cat = "W_same"
                elif not cutrooms_with_seed.get(int(seg[y, x])): cat = "W_cross_noask"
                else: cat = "W_cross_ask"
            miss[cat] += 1
        n = len(rc); got = n - sum(miss.values())
        nb = sum(1 for x, y in rc if all(room_of.get((x+dx, y+dy)) == room for dx in (-1,0,1) for dy in (-1,0,1)))
        rows.append(dict(house=r["house"], start=r["start"], room=room, n=n, frac=got/n,
                         miss=dict(miss), border_miss=bmiss, interior=nb,
                         seeds_in=sum(1 for sx, sy, s in seeds if room_of.get((int(sx/res), int(sy/res))) == room),
                         visited=visited.get(room, 0),
                         cut_pieces=len([k for k in cutids if k >= 0]),
                         cut_ids=dict(cutids)))
    return rows

if __name__ == "__main__":
    res = pickle.load(open(sys.argv[1], "rb"))
    allrows = []
    for r in res:
        allrows += classify(r)
    json.dump(allrows, open(sys.argv[2], "w"))
    below = [x for x in allrows if x["frac"] < 0.95]
    print("rooms", len(allrows), "below", len(below))
    tot = Counter()
    prim = Counter()
    for x in below:
        tot.update(x["miss"])
        prim[max(x["miss"], key=x["miss"].get)] += 1
    print("missed cells by cause", dict(tot), "sum", sum(tot.values()))
    print("rooms by main cause", dict(prim))
    print("border-only misses", sum(1 for x in below if x["border_miss"] == sum(x["miss"].values())))
    print("pass if border excluded", sum(1 for x in below if (x["n"]-sum(x["miss"].values())+x["border_miss"]) >= 0 and 1 - (sum(x["miss"].values())-x["border_miss"])/max(1,x["interior"]) >= 0.95))
    print("no pose inside", sum(1 for x in below if x["visited"] == 0), "no seed inside", sum(1 for x in below if x["seeds_in"] == 0))
    for x in below:
        print(f'{x["house"][:14]:14s} {str(x["start"])[:10]:10s} {x["room"][:12]:12s} n={x["n"]:4d} {x["frac"]:.2f} seeds={x["seeds_in"]} vis={x["visited"]:3d} pieces={x["cut_pieces"]} border={x["border_miss"]} {x["miss"]}')
