# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.K, M57's first check: does a mark at the lip change nav2's route?

    python evaluations/lip-escape-3260k/route.py cases STALLS.jsonl CASES.json
    docker run --rm --network host -v ...:/k IMAGE python3 /k/lip_probe.py /k/CASES.json /k/OUT.json
    python evaluations/lip-escape-3260k/route.py score CASES.json OUT.json [ROWS.jsonl]

STALLS is 3.424's `lip-stalls-3428.jsonl` (survey 1 of 3.428's bar 4, live).
Each of its "nav2 back" pairs, from the pose the goal was sent at to the goal,
is asked of nav2's planner_server on the simulated house's TRUE layout. That
leaves out SLAM's noise, the lidar's live obstacle layer, the controller, the
behavior tree's replanning and recoveries, and what the robot had not mapped.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HOUSE, CELL, RES, SUB = "home_first_floor_stairs", 0.30, 0.05, 6
HALF_LEN, HALF_WID = 0.1265, 0.1155
DOCK = [5.25, 11.55]             # the trip home's goal in that run
SERVER_SPOT = (2.45, 11.94, 0.15)      # the server's own keepout there, from 1,594.6 s
CLEAR_M = 0.145                  # the drop guard's half corridor: half width plus its 3 cm side margin
HAZARD_R = 0.27                  # brain/hazards.py keepout_r_m() on the Rover


def layout():
    from sim.maps import build_world
    w = build_world(HOUSE)
    rows = ["".join("#" if (x, y) in w.objects else c for x, c in enumerate(r)) for y, r in enumerate(w.layout)]
    return rows


def flip(rows, y):
    return round(len(rows) * CELL - y, 4)


def grid(rows, drop_is_wall):
    h, w = len(rows) * SUB, len(rows[0]) * SUB
    data = []
    for j in range(h):
        r = rows[len(rows) - 1 - j // SUB]
        data += [100 if r[i // SUB] == "#" or (drop_is_wall and r[i // SUB] == "v") else 0 for i in range(w)]
    return {"w": w, "h": h, "res": RES, "data": data}


def lip_point(pose, ahead_cm=10.0):
    """Where the refusal says the edge is: on the body's axis, the reading
    plus the drop guard's 10 cm margin ahead of the bumper."""
    d, a = HALF_LEN + (ahead_cm + 10.0) / 100.0, math.radians(pose[2])
    return pose[0] + d * math.sin(a), pose[1] - d * math.cos(a)


def cases(stalls, out):
    rows = layout()
    S = [json.loads(x) for x in Path(stalls).read_text().splitlines()]
    S = [r for r in S if r["kind"] == "stall"]
    maps = {"shipped": grid(rows, False), "drop_known": grid(rows, True)}
    trips = [(f"stall{r['n']}", r["nav2_back"]["from"][:2], r["nav2_back"]["goal"], r["n"]) for r in S if r.get("nav2_back")]
    trips += [(f"home{r['n']}", r["truth_pose"][:2], DOCK, r["n"]) for r in (S[0], S[5], S[-1])]
    # into the pocket from the room, before any mark could exist there: the same marks, met from outside
    trips += [("in-west", [3.0, 9.0], [1.21, 11.66], 13), ("in-south", [3.0, 9.0], [3.6, 12.0], 13)]
    points = [lip_point(r["truth_pose"]) for r in S]
    cs = []
    for name, a, b, n in trips:
        one, upto = [points[n - 1]], points[:n]
        arms = {"none": [], "server": [SERVER_SPOT], "mark": [(*p, HAZARD_R) for p in one],
                "marks": [(*p, HAZARD_R) for p in upto], "mark15": [(*p, 0.15) for p in one],
                "marks+server": [(*p, HAZARD_R) for p in upto] + [SERVER_SPOT], "drop_known": []}
        for arm, spots in arms.items():
            # the robot server leaves out a disc over the robot's centre
            live = [s for s in spots if math.dist(s[:2], a) > s[2]]
            cs.append({"id": f"{name}|{arm}", "map": "drop_known" if arm == "drop_known" else "shipped",
                       "start": [a[0], flip(rows, a[1])], "goal": [b[0], flip(rows, b[1])], "held_back": len(spots) - len(live),
                       "spots": [{"x_m": round(x, 3), "y_m": flip(rows, y), "r_m": r} for x, y, r in live]})
    Path(out).write_text(json.dumps({"maps": maps, "cases": cs}))
    print(len(cs), "cases")


def score(cases_, out, keep=None):
    rows = layout()
    cs = {c["id"]: c for c in json.loads(Path(cases_).read_text())["cases"]}
    res = []
    for r in json.loads(Path(out).read_text()):
        if r["id"] not in cs:
            continue
        p = [(x, flip(rows, y)) for x, y in r["path"]]
        cell = [rows[int(y / CELL)][int(x / CELL)] for x, y in p]
        # nearest the path's line comes to the drop: 0 is over it
        near = min((math.hypot(max(1.2 - x, x - 2.4, 0.0), max(11.7 - y, y - 12.3, 0.0)) for x, y in p), default=None)
        length = sum(math.dist(a, b) for a, b in zip(p, p[1:]))
        res.append({"id": r["id"], "ok": bool(p), "over_drop": "v" in cell, "clear": bool(near is not None and near >= CLEAR_M), "near_m": None if near is None else round(near, 3),
                    "len_m": round(length, 2), "held_back": cs[r["id"]]["held_back"], "error": r["error"]})
    if keep:
        Path(keep).write_text("".join(json.dumps(r) + "\n" for r in res))
    arms = []
    for r in res:
        a = r["id"].split("|")[1]
        arms += [a] if a not in arms else []
    print("trip".ljust(10), *(a.ljust(16) for a in arms))
    by = {r["id"]: r for r in res}
    for t in dict.fromkeys(r["id"].split("|")[0] for r in res):
        cell = []
        for a in arms:
            r = by[f"{t}|{a}"]
            cell.append((("OVER " if r["over_drop"] else f"{r['near_m']:.2f} ") + f"{r['len_m']}m" if r["ok"] else "NO PLAN")
                        + (f" h{r['held_back']}" if r["held_back"] else ""))
        print(t.ljust(10), *(c.ljust(16) for c in cell))
    for kind in ("stall", "home"):
        n = [r for r in res if r["id"].startswith(kind)]
        print(kind, "routes clear of the drop:", {a: f"{sum(r['clear'] for r in n if r['id'].endswith('|' + a))} of "
              f"{sum(r['id'].endswith('|' + a) for r in n)}" for a in arms})


if __name__ == "__main__":
    {"cases": cases, "score": score}[sys.argv[1]](*sys.argv[2:])
