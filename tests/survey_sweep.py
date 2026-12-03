# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/survey_sweep.py -- 3.70 S1/S2: surveys in process, with
`tests/test_explore.py`'s `FakeNav` standing in for nav2 (a goal succeeds
iff the true floor connects it). What it measures is the survey's decisions
-- when it ends, how much floor it saw, where its room labels landed and how
many label calls it made -- not driving (the live run does that).

    python -m tests.survey_sweep houses            # 3 spread starts in each named house
    python -m tests.survey_sweep procthor [A B]    # usable ProcTHOR val houses [A, B), default 200-300
    python -m tests.survey_sweep --tiers houses    # 3.70.S6 R3: stand-ins for tiers 1-2, the sim's room as the cloud
    python -m tests.survey_sweep --tiers --salt=s7 [--rule=s6] [--pessimistic] [--warm] houses
                                                   # 3.70.S7: amendment 3's rule (s7, the default) or S6's;
                                                   # --warm runs each survey twice, the second knowing the first's rooms
    python -m tests.survey_sweep --mode=spacing [--doors] [--seed=3708] [--keep] [--cap=60] houses | procthor [A B]
                                                   # 3.70.S8: the door finder before the cut (`room_label_doors`);
                                                   # --seed picks other house starts (S2's are 370); --keep
                                                   # writes each survey's seeds, for S8's ceiling; --cap is
                                                   # room_label_max_calls (default none, as S2 swept)
    python -m tests.survey_sweep --mode=spacing --doors --wide=1.5,1.2 | --wide=off [...] houses | procthor [A B]
                                                   # 3.70.S9: the door finder's wide tier (DOOR_WIDE_CHORD_M,
                                                   # DOOR_WIDE_JAMB_M in metres), or off (S8's finder alone)

Labels are scored against the simulator's own rooms (`build_world(...).rooms`)
on truth-reachable floor (`tests/demo_explore.reachable_cells`):
* per room, the share of its reachable cells carrying its own label (bar 95%);
* `wrong_deep`: cells carrying another room's label that lie more than one
  0.3 m cell inside their own room (bar 0).
"""

import json
import math
import random
import sys
import time

from control.mission_runner import EXHAUSTED, MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.demo_explore import reachable_cells
from tests.test_explore import FakeNav

HOUSES = ("scaled_house", "home_first_floor", "complex_house")
STARTS_PER_HOUSE = 3
TIME_LIMIT_S = 1800.0          # S1: 30 min (proposed; twice 3.45's 900 s)
TICK_CAP = 40000


def starts(house: str, n: int = STARTS_PER_HOUSE, seed: int = 370) -> list:
    """Spread starts: rooms in turn (largest first), a free cell whose eight
    neighbours are in the same room and free, a random heading."""
    world = build_world(house)
    rng = random.Random(seed)
    rooms = sorted(world.rooms, key=lambda r: -len(world.rooms[r]))
    out = []
    for room in rooms:
        cells = sorted(c for c in world.rooms[room]
                       if all((c[0] + dx, c[1] + dy) in world.rooms[room]
                              and (c[0] + dx, c[1] + dy) not in world.objects
                              for dx in (-1, 0, 1) for dy in (-1, 0, 1)))
        if cells:
            out.append((rng.choice(cells), rng.uniform(-math.pi, math.pi), room))
        if len(out) == n:
            break
    return out


def score_labels(world, layer: dict, width: int) -> dict:
    reach = reachable_cells(world)
    room_of = {c: r for r, cs in world.rooms.items() for c in cs}
    names = (layer or {}).get("names") or []
    cells = (layer or {}).get("cells") or []

    def label(x, y):
        k = cells[y * width + x] if cells else -1
        return names[k] if 0 <= k < len(names) else None

    per = {}
    for room, cs in world.rooms.items():
        rc = [c for c in cs if c in reach]
        if rc:
            per[room] = round(sum(label(x, y) == room for x, y in rc) / len(rc), 3)
    wrong_deep = 0
    for x, y in reach:
        truth, got = room_of.get((x, y)), label(x, y)
        if truth and got and got != truth and all(
                room_of.get((x + dx, y + dy)) == truth for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
            wrong_deep += 1
    return {"per_room": per, "rooms_below_95": sorted(r for r, v in per.items() if v < 0.95),
            "wrong_deep": wrong_deep}


def coverage(world, m: dict) -> float:
    reach = reachable_cells(world)
    w = m["width"]
    return round(sum(m["cells"][y * w + x] != -1 for x, y in reach) / len(reach), 4)


# 3.70.S6 R3: what the tiered chain looks like to a survey, with R1's measured
# numbers (the section file, "S6: R1 and R2 measured; R3's stand-in
# parameters"): tier 1 unable on 6.6% of the asks it is live for, right on
# 91.4% of its answers, live from two known rooms.
STANDIN_UNABLE = 0.066
STANDIN_ACCURACY = 0.914


class StandInTiers:
    """`TieredRoomSource`'s interface (`ask(frame, escalate)`), with tier 1
    played by chance and the simulator's `room` as the cloud. Only a cloud
    answer adds a known room; a frame from a room not known yet is unable.

    3.70.S7: `held` as `TieredRoomSource.ask` takes it (a tier-1 answer
    naming another room goes to the cloud); `pessimistic` -- a live tier 1
    answers a frame of a room it does not know with a known room's name
    (always wrong) instead of being unable; `known` -- the rooms it starts
    knowing (a second survey of the same house)."""

    tiered = True

    def __init__(self, seed, unable=STANDIN_UNABLE, accuracy=STANDIN_ACCURACY, min_rooms=2,
                 pessimistic=False, known=None):
        self.rng = random.Random(repr(seed))
        self.unable, self.accuracy, self.min_rooms = unable, accuracy, min_rooms
        self.pessimistic = pessimistic
        self.known: list = list(known or [])
        self.cloud_sent = self.conflicted = False
        self.wrong = 0

    def _tier1(self, truth):
        # The draw order is S6's, so `rule="s6"` without a salt replays its rows.
        if len(self.known) < self.min_rooms:
            return None
        if truth not in self.known and not self.pessimistic:
            return None
        if self.rng.random() < self.unable:
            return None
        if truth in self.known and self.rng.random() < self.accuracy:
            return truth
        self.wrong += 1
        return self.rng.choice([r for r in self.known if r != truth])

    def ask(self, frame, escalate=False, held=None):
        from brain.room_labels import NOT_HERE, NO_SOURCE, UNABLE
        self.cloud_sent = self.conflicted = False
        truth = (frame or {}).get("room")
        if "room" not in (frame or {}):
            return NO_SOURCE, None
        if truth in (None, "", "unknown"):
            return NOT_HERE, None
        got = self._tier1(truth)
        if got is not None:
            if held is None or got == held:
                return got, "clip"
            self.conflicted = True
        elif not escalate:
            return UNABLE, None
        self.cloud_sent = True
        if truth not in self.known:
            self.known.append(truth)
        return truth, "cloud"


def run(house: str, start=None, label_max_calls=None, mode="rooms", tiers=False,
        unable_scope="space", max_unable=None, rule="s7", salt=None, pessimistic=False,
        known=None, doors=False, keep=False) -> dict:
    grid = build_world(house)
    # S6's seed is (house, start); S7 sweeps on fresh ones (a salt), and a
    # warm second survey on its own.
    key = (house, start[2] if start else 0)
    if salt is not None:
        key = key + (salt,)
    stand_in = StandInTiers(key, pessimistic=pessimistic, known=known) if tiers else None
    if start is not None:
        (cx, cy), theta, _room = start
        grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = MockRobot(grid, render=False)
    world = MockWorld(grid)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=FakeNav(robot),
                           world=world, mission_time_limit_s=TIME_LIMIT_S,
                           room_label_max_calls=label_max_calls, room_label_mode=mode,
                           room_label_doors=doors,
                           room_label_fn=stand_in if tiers else None,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    if runner.room_labeller is not None:
        runner.room_labeller.unable_scope = unable_scope
        runner.room_labeller.tier_rule = rule
        if max_unable is not None:
            runner.room_labeller.local_max_unable = max_unable
    row = {"house": house, "start": start[2] if start else None}
    t0 = grid.sim_time
    try:
        runner.start()
        ticks = 0
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
        s = runner.status()
        m = world.get_map()
        layer = runner.room_labels()
        row.update(outcome=s["outcome"], sim_s=round(grid.sim_time - t0, 1),
                   capped=ticks >= TICK_CAP, goals=(s.get("explore") or {}).get("goals_sent"),
                   coverage=coverage(build_world(house), m),
                   label_calls=s["survey"]["label_calls"],
                   asks=s["survey"].get("asks", 0), unable_asks=s["survey"].get("unable_asks", 0),
                   unclear_seeds=sum(sd[2] == "unclear" for sd in s["survey"].get("seeds", [])),
                   **({"tier1_wrong": stand_in.wrong, "known_after": list(stand_in.known)}
                      if tiers else {}),
                   **score_labels(build_world(house), layer, m["width"]),
                   **({"doors": True} if doors else {}),
                   **({"wide": _wide()} if doors and _wide() else {}),
                   **({"seeds": [list(sd) for sd in s["survey"].get("seeds", [])]} if keep else {}))
    except Exception as e:  # noqa: BLE001 -- the sweep counts these
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    return row


def _wide():
    """3.70.S9: the door finder's wide tier as [chord, jamb] metres, or None."""
    from brain import room_labels as rl
    return [rl.DOOR_WIDE_CHORD_M, rl.DOOR_WIDE_JAMB_M] if rl.DOOR_WIDE_CHORD_M is not None else None


def run_pair(house, start=None, warm=False, salt=None, **kw) -> list:
    """One survey; with `warm`, a second of the same house from the same
    start, its tier 1 knowing the rooms the first one's cloud named."""
    first = run(house, start, salt=salt, **kw)
    if not warm:
        return [first]
    first["survey"] = "cold"
    if "known_after" not in first:     # the cold survey failed: no warm one
        return [first]
    second = run(house, start, salt=(salt or "") + "-warm", known=first.get("known_after"), **kw)
    second["survey"] = "warm"
    return [first, second]


def main(argv):
    label_mode, tiers, scope, max_unable = "rooms", False, "space", None
    rule, salt, pessimistic, warm = "s7", None, False, False
    doors, seed, keep, cap = False, 370, False, None
    wide_given = False
    while argv and argv[0].startswith("--"):
        if argv[0].startswith("--mode="):
            label_mode = argv[0].split("=", 1)[1]
        elif argv[0] == "--tiers":
            tiers = True
        elif argv[0].startswith("--max-unable="):
            max_unable = int(argv[0].split("=", 1)[1])   # a reported variant (the default is 2)
        elif argv[0].startswith("--rule="):
            from brain.room_labels import TIER_RULES
            rule = argv[0].split("=", 1)[1]
            if rule not in TIER_RULES:
                sys.exit(f"--rule: one of {', '.join(TIER_RULES)}")
        elif argv[0].startswith("--salt="):
            salt = argv[0].split("=", 1)[1]
        elif argv[0] == "--pessimistic":
            pessimistic = True
        elif argv[0] == "--warm":
            warm = True
        elif argv[0].startswith("--cap="):
            cap = int(argv[0].split("=", 1)[1]) or None
        elif argv[0] == "--keep":
            keep = True
        elif argv[0] == "--doors":
            doors = True
        elif argv[0].startswith("--wide="):
            from brain import room_labels as rl
            wide_given = True
            val = argv[0].split("=", 1)[1]
            try:
                rl.DOOR_WIDE_CHORD_M, rl.DOOR_WIDE_JAMB_M = (
                    (None, rl.DOOR_WIDE_JAMB_M) if val == "off" else tuple(float(x) for x in val.split(",")))
            except ValueError:
                sys.exit("--wide: CHORD,JAMB in metres, or off")
            if rl.DOOR_WIDE_CHORD_M is not None and not (rl.DOOR_WIDE_CHORD_M > 0 and rl.DOOR_WIDE_JAMB_M > 0):
                sys.exit("--wide: CHORD,JAMB must be > 0")
        elif argv[0].startswith("--seed="):
            seed = int(argv[0].split("=", 1)[1])
        elif argv[0] == "--unable-any":
            scope = "any"          # a reported variant: unable asks counted anywhere, not per space
        else:
            sys.exit(__doc__)
        argv = argv[1:]
    if warm and not tiers:
        sys.exit("--warm needs --tiers")
    if wide_given and not doors:
        sys.exit("--wide needs --doors (the wide tier is part of the door finder)")
    mode = argv[0] if argv else "houses"
    t = time.time()
    kw = dict(mode=label_mode, tiers=tiers, unable_scope=scope, max_unable=max_unable,
              rule=rule, salt=salt, pessimistic=pessimistic, warm=warm, doors=doors,
              keep=keep, label_max_calls=cap)
    if mode == "houses":
        jobs = [(h, st) for h in HOUSES for st in starts(h, seed=seed)]
    else:
        from sim.maps.procthor import usable
        a, b = (int(argv[1]), int(argv[2])) if len(argv) > 2 else (200, 300)
        jobs = [(f"procthor:val:{i}", None) for i in usable()[a:b]]
    rows = [r for h, st in jobs for r in run_pair(h, st, **kw)]
    for r in rows:
        print(json.dumps(r), flush=True)
    for kind in sorted({r.get("survey") for r in rows}, key=str):
        part = [r for r in rows if r.get("survey") == kind]
        ex = sum(r["outcome"] == EXHAUSTED for r in part)
        print(f"exhausted {ex}/{len(part)}{f' ({kind})' if kind else ''}")
    print(f"({time.time() - t:.0f} s)")


if __name__ == "__main__":
    main(sys.argv[1:])
