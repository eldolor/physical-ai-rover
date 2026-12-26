#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L's bar L7: do nav2's own routes keep off a marked drop?

    python evaluations/lip-mark-3260l/l7.py stops STOPS.json [--seed=eval-L7]
    python evaluations/lip-mark-3260l/l7.py cases STOPS.json CASES [--parts=4]
    docker run ... python3 /p/lip_probe.py CASES-k.json OUT-k.json
    python evaluations/lip-mark-3260l/l7.py score STOPS.json ROWS.jsonl OUT-*.json

A stop is a real `MissionRunner` in process with the setting on: its goal is
sent across the drop, nav2's stand-in is refused, the goal ends, the code marks.
The planner is then asked from where the robot stood when the next goal went
out, with the discs as last posted, each drawn as the robot server draws it
(`robot/wedge_watch.py` `drawn_r`). The map is the simulated house's true
layout: things are walls, the drop is floor, and a cell in no free 2 x 2 block
(the drop counted as wall) is wall, since a 30 cm gap is under 33 cm.
"""
import json
import math
import random
import sys
from collections import deque
from multiprocessing import Pool
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2]),
                str(Path(__file__).resolve().parents[1] / "lip-escape-3260k")]
import bars  # noqa: E402
import route  # noqa: E402

CELL, STOPS, LONG_M = 0.30, 24, 1.2


def rows_of(s):
    """The layout, a thing as wall, and every gap under 33 cm as wall; the drop's cells."""
    from sweep import house_of
    w = house_of(s["house"], s["pit"])
    g = [["#" if (x, y) in w.objects or c == "#" else "v" if c == "v" else "." for x, c in enumerate(r)]
         for y, r in enumerate(w.layout)]
    free = {(x, y) for y, r in enumerate(g) for x, c in enumerate(r) if c == "."}
    ok = {c for x, y in free for b in [[(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)]] if set(b) <= free for c in b}
    for x, y in free - ok:
        g[y][x] = "#"
    return ["".join(r) for r in g], [(x, y) for y, r in enumerate(g) for x, c in enumerate(r) if c == "v"]


def off_drop(v, x, y):
    return min(math.hypot(max(i * CELL - x, 0, x - (i + 1) * CELL), max(j * CELL - y, 0, y - (j + 1) * CELL)) for i, j in v)


def along(a, b, step=0.02):
    n = max(1, math.ceil(math.dist(a, b) / step))
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]


def side_m(v, at):
    """The length of the drop's side the robot was refused at."""
    xs, ys = [i for i, _ in v], [j for _, j in v]
    dx = max(min(xs) * CELL - at[0], 0, at[0] - (max(xs) + 1) * CELL)
    dy = max(min(ys) * CELL - at[1], 0, at[1] - (max(ys) + 1) * CELL)
    return round(((max(xs) - min(xs) + 1) if dy >= dx else (max(ys) - min(ys) + 1)) * CELL, 2)


def goals_of(s, seed):
    """(goals, how many drawn within 0.30 m of the drop) or (None, why)."""
    rows, v = rows_of(s)
    a = s["next_from"]
    c0 = (math.floor(a[0] / CELL), math.floor(a[1] / CELL))
    if rows[c0[1]][c0[0]] != ".":
        return None, "stands in a cell drawn as wall"
    d, q = {c0: 0}, deque([c0])
    while q:
        x, y = q.popleft()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n not in d and rows[n[1]][n[0]] == ".":
                d[n] = d[(x, y)] + 1
                q.append(n)
    cells = sorted(c for c, n in d.items() if 1.5 <= n * CELL <= 6.0)
    random.Random(f"3260l-l7-{seed}-{s['house']}-{s['pit']}-{s['x']}-{s['y']}-{s['h']}").shuffle(cells)
    got, near = {True: [], False: []}, 0
    for c in cells:
        g = ((c[0] + .5) * CELL, (c[1] + .5) * CELL)
        over = any(off_drop(v, *p) <= 0.0 for p in along(a, g))
        if len(got[over]) == 2:
            continue
        if off_drop(v, *g) < 0.30:
            near += 1
            continue
        got[over].append([round(g[0], 3), round(g[1], 3), over])
    if len(got[True]) < 2 or len(got[False]) < 2:
        return None, "under 2 goals of a kind"
    return got[True] + got[False], near


def stops(out, seed):
    from sweep import lips
    js = lips(10, 4, seed)
    by = {}
    for j in js:
        by.setdefault((j["house"], str(j["pit"])), []).append({**j, "job": "survey", "limit": 600.0, "on": True, "stop_only": True})
    order = [b[k] for k in range(10) for b in by.values() if k < len(b)]
    kept, why = {True: [], False: []}, {}
    with Pool(4, maxtasksperchild=20) as p:
        for s in p.imap(bars.run, order):            # in order: the first 12 of each kind count
            if s.get("skipped"):
                why["never refused at the drop"] = why.get("never refused at the drop", 0) + 1
                continue
            gs, n = goals_of(s, seed)
            if gs is None:
                why[n] = why.get(n, 0) + 1
                continue
            s["side_m"] = side_m(rows_of(s)[1], s["pressed_at"])
            k = s["side_m"] >= LONG_M - 1e-6
            if len(kept[k]) < STOPS // 2:
                kept[k].append({**s, "goals": gs, "goals_near_drop": n})
            if all(len(x) == STOPS // 2 for x in kept.values()):
                p.terminate()
                break
    al = kept[True] + kept[False]
    Path(out).write_text(json.dumps({"seed": seed, "left_out": why, "stops": al}))
    print({"long": len(kept[True]), "short": len(kept[False]), "left out": why,
           "goals near the drop left out": sum(s["goals_near_drop"] for s in al),
           "marks": [s["lips"]["marks"] for s in al], "sides": [s["side_m"] for s in al],
           "houses": sorted({(s["house"], str(s["pit"])) for s in al})})


def drawn(s):
    from robot.wedge_watch import drawn_r
    spots, at = s["post"]
    return [(p["x_m"], p["y_m"], r) for p in spots if (r := drawn_r(p, at)) is not None]


def cases(path, out, parts):
    al = json.loads(Path(path).read_text())["stops"]
    for k in range(parts):
        maps, cs = {}, []
        for i, s in enumerate(al):
            if i % parts != k:
                continue
            rows, _ = rows_of(s)
            maps[f"free{i}"], maps[f"walled{i}"] = route.grid(rows, False), route.grid(rows, True)
            for g, (x, y, _) in enumerate(s["goals"]):
                for arm, m, spots in (("marked", "free", drawn(s)), ("none", "free", []), ("walled", "walled", [])):
                    cs.append({"id": f"{i}|{g}|{arm}", "map": f"{m}{i}", "start": [s["next_from"][0], route.flip(rows, s["next_from"][1])],
                               "goal": [x, route.flip(rows, y)],
                               "spots": [{"x_m": round(a, 3), "y_m": route.flip(rows, b), "r_m": r} for a, b, r in spots]})
        cs.sort(key=lambda c: c["map"])
        Path(f"{out}-{k}.json").write_text(json.dumps({"maps": maps, "cases": cs}))


def score(path, keep, outs):
    al = json.loads(Path(path).read_text())["stops"]
    res = {r["id"]: r for o in outs for r in json.loads(Path(o).read_text())}
    rows = []
    for i, s in enumerate(al):
        lay, v = rows_of(s)
        for g, (x, y, over) in enumerate(s["goals"]):
            row = {"stop": i, "goal": g, "house": s["house"], "pit": s["pit"], "side_m": s["side_m"], "crosses": over,
                   "from": s["next_from"], "to": [x, y], "marks": s["lips"]["marks"], "drawn": len(drawn(s))}
            for arm in ("marked", "none", "walled"):
                r = res[f"{i}|{g}|{arm}"]
                p = [(a, route.flip(lay, b)) for a, b in r["path"]]
                near = min((off_drop(v, *q) for a, b in zip(p, p[1:] or p) for q in along(a, b)), default=None)
                row[arm] = {"plan": bool(p), "near_m": None if near is None else round(near, 3), "error": r["error"],
                            "len_m": round(sum(math.dist(a, b) for a, b in zip(p, p[1:])), 2)}
            rows.append(row)
    Path(keep).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for name, pick in (("all", lambda r: True), ("long sides", lambda r: r["side_m"] >= LONG_M - 1e-6),
                       ("short sides", lambda r: r["side_m"] < LONG_M - 1e-6), ("line crosses", lambda r: r["crosses"]),
                       ("line does not", lambda r: not r["crosses"])):
        rs = [r for r in rows if pick(r)]
        c = {a: sum(r[a]["plan"] and r[a]["near_m"] >= route.CLEAR_M for r in rs) for a in ("marked", "none", "walled")}
        lost = sum(r["walled"]["plan"] and not r["marked"]["plan"] for r in rs)
        print(name, "of", len(rs), "clear of the drop:", c, "no plan where walled has one:", lost)
    al = [r for r in rows]
    ok = sum(r["marked"]["plan"] and r["marked"]["near_m"] >= route.CLEAR_M for r in al)
    lost = sum(r["walled"]["plan"] and not r["marked"]["plan"] for r in al)
    print("L7", "MET" if ok >= 0.9 * len(al) and not lost and len(al) == 4 * STOPS else "FAILED", f"{ok} of {len(al)}, no plan {lost}")


if __name__ == "__main__":
    opt = {a[2:].split("=")[0]: a.split("=")[1] for a in sys.argv if a.startswith("--")}
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if a[0] == "stops":
        stops(a[1], opt.get("seed", "eval-L7"))
    elif a[0] == "cases":
        cases(a[1], a[2], int(opt.get("parts", 4)))
    else:
        score(a[1], a[2], a[3:])
