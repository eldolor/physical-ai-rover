import pickle, sys, json
import numpy as np
from collections import Counter, defaultdict
from brain import room_labels as rl
from sim.maps import build_world
from tests.demo_explore import reachable_cells

def openings(truth):
    room_of = {c: k for k, cs in truth.rooms.items() for c in cs}
    reach = reachable_cells(truth)
    op = Counter()
    for (x, y) in reach:
        a = room_of.get((x, y))
        for dx, dy in ((1, 0), (0, 1)):
            b = room_of.get((x+dx, y+dy))
            if a and b and a != b and (x+dx, y+dy) in reach:
                op[frozenset((a, b))] += 1
    return op, room_of, reach

res = pickle.load(open(sys.argv[1], "rb"))
by_open = Counter(); rooms_kind = Counter()
seen_houses = {}
for r in res:
    m = r["m"]; w = m["width"]
    truth = build_world(r["house"])
    if r["house"] not in seen_houses:
        seen_houses[r["house"]] = openings(truth)
    op, room_of, reach = seen_houses[r["house"]]
    names, cells = r["layer"]["names"], r["layer"]["cells"]
    per_room = defaultdict(Counter)
    for (x, y) in reach:
        t = room_of.get((x, y)); k = cells[y*w+x]
        g = names[k] if k >= 0 else None
        if t and g and g != t:
            width = op.get(frozenset((t, g)), 0)
            kind = "door<=1.2m" if 0 < width <= 4 else ("open>1.2m" if width > 4 else "not adjacent")
            by_open[kind] += 1
            per_room[t][kind] += 1
    for t, c in per_room.items():
        rooms_kind[max(c, key=c.get)] += 0
print("wrong cells by the opening between true room and label's room:", dict(by_open))
for h, (op, *_ ) in seen_houses.items():
    print(h, sorted(((sorted(p), n) for p, n in op.items()), key=lambda t: t[1]))
