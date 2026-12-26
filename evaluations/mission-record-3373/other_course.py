# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.F part 2: the closed-loop course, and what the per-step replay says of it.

    python evaluations/mission-record-3373/other_course.py run --work DIR [--jobs 4] [--minutes 40]
    python evaluations/mission-record-3373/other_course.py branches --work DIR [--jobs 4] [--minutes 40]
    python evaluations/mission-record-3373/other_course.py score --work DIR --out COUNTS.json

The rules and the bars are `3.373-mission-recording.md`, "3.373.F part 2".

`run`: every (house, target, start) once under tiered and once under explore,
in process, through `MissionRunner` -> the agent -> `robot/safety.py` ->
`MockRobot`, on simulator time. It is 3.432's harness (`missions.py`'s
`mission()`: the odometry, the contacts, the still stretches), with the
builder here. nav2 is `tests/test_explore.py`'s `WalkingNav`: one cell a poll
along the true floor. The cloud is unreachable and the local model is the
stand-in of 3.373.F's records: no to a frame, yes at an arrival.

Each mission is recorded as the brain records it. A tiered tick also reads the
map and the pose before it decides (`with_map`), which is what the section
asks the recorder for; tiered itself reads neither, so its choices are the same.

`branches`: the other policy started, with a new mission, where a record says
its first choice was asked: `first` (one tick, the choice alone) and `short`
(60 s from the first step with the target in view, and from the middle step
without it, to compare).

Both take up where they stopped: a job already in the file is not run again,
and none starts after `--minutes`. The records stay under DIR, outside the
repo; what is committed is `score`'s counts.
"""

import argparse
import collections
import json
import logging
import math
import os
import statistics
import sys
import time
from concurrent.futures import Future
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE), str(HERE.parent / "boxed-in-search-3432")]

import missions as m3432                                            # noqa: E402

from control import mission_replay as mr                            # noqa: E402
from control import mission_replay_other as other                   # noqa: E402

LIMIT_S, SHORT_S, SEED, SPREAD, AGAIN = 600.0, 60.0, 3373, 9, 8
TARGETS = {"scaled_house": ("red backpack", "bed", "refrigerator", "sofa"),
           "home_first_floor": ("red backpack", "toilet", "desk", "washer", "armchair")}
POLICIES = ("tiered", "explore")
CELL = m3432.CELL
T0 = 1_000_000.0                    # the records' wall clock starts here, on simulator time


# ---------- the course ----------

def starts(house: str) -> list:
    """The house's own start (the live records'), then nine spread ones."""
    from sim.maps import build_world
    from tests.dock_sweep import spread_starts
    g = build_world(house)
    return [[g.x, g.y, g.heading_deg]] + [list(s) for s in spread_starts(house, SPREAD, seed=SEED)]


def course() -> list:
    """The jobs in the order they run, so a part of it is spread too. The
    first few run twice: a course that is not the same twice is not scored."""
    where = {h: starts(h) for h in TARGETS}
    jobs = [{"id": f"{house}-{target.replace(' ', '_')}-{k}-{policy}", "house": house, "target": target,
             "k": k, "start": where[house][k], "policy": policy}
            for k in range(SPREAD + 1) for house in TARGETS for target in TARGETS[house]
            for policy in POLICIES]
    return jobs + [{**j, "id": f"again-{j['id']}", "again": True} for j in jobs[:AGAIN]]


class Inline:
    """The tier's worker, on the tick: an answer lands on the next frame, always."""

    def submit(self, job, *args) -> Future:
        fut = Future()
        try:
            fut.set_result(job(*args))
        except Exception as e:  # noqa: BLE001 -- the tier reads it as its worker's
            fut.set_exception(e)
        return fut

    def shutdown(self, *a, **k) -> None:
        pass


def brain_config() -> dict:
    from control.brain_config import load_brain_config
    return {**load_brain_config(), "tier_local_vlm_url": "http://127.0.0.1:9"}     # never asked


def tier(target: str, config: dict):
    """The brain's own tiers, with the stand-ins in the two models' places."""
    from brain.navigate import CloudUnavailable
    from control.brain_server import _tiered_vision_fn

    def dead(frame, *a, **k):
        raise CloudUnavailable("no cloud on this course")
    vision = _tiered_vision_fn(target, dead, config, simulated=True, confirm_vision_fn=dead)
    vision.local_identity_fn.close()
    vision.local_identity_fn = lambda frame, *a, **k: {"status": "answered", "score": 0.9}
    vision.local_sighting_fn = lambda frame, *a, **k: {"status": "answered", "score": 0.05}
    vision._local_health_fn = None
    vision._executor = Inline()
    return vision


def with_map(runner) -> None:
    """A tick reads the pose and the map before the policy decides, inside
    `TickReads`, so the row holds both."""
    agent, step = runner.agent, runner.agent.step

    def read_first():
        agent.world.get_pose()
        agent.world.get_map()
        return step()
    agent.step = read_first


REACHED_M = 1.0                 # the target in view and this near: reached, for either policy


def target_m(grid, target: str) -> float:
    """From the robot to the nearest cell of the thing with that very name."""
    return CELL * min(math.dist((grid.x, grid.y), (x + .5, y + .5))
                      for (x, y), n in grid.objects.items() if n == target)


def drawn(robot, grid, target: str) -> list:
    """The frame says it is the simulator's, as a drawn one does: the course
    draws none, and the tiers and the replay both ask. Returns the simulator
    times of the frames that show the target within REACHED_M: the one rule
    for both policies, whose own rules for `found` differ."""
    get, near = robot.get_camera_frame, []

    def frame():
        got = {**get(), "metadata": {"source": "sim"}}
        if (any(d.get("label") == target for d in got.get("detections") or ())
                and target_m(grid, target) <= REACHED_M):
            near.append(grid.sim_time)
        return got
    robot.get_camera_frame = frame
    return near


def runner_for(policy: str, target: str, house: str, robot, grid, record: Path, cells=None,
               limit_s: float = LIMIT_S):
    """(the mission, its recorder, when it was at the target). `cells`: the
    map it starts with."""
    from control.mission_runner import MissionRunner
    from control.stream_recorder import MissionRecorder
    from control.walk_store import LocalWalkStore
    from robot.identity import identity
    from sim.mock_world import MockWorld
    from tests.test_explore import WalkingNav
    config = brain_config()
    near = drawn(robot, grid, target)
    world = m3432.quick(MockWorld(grid))
    if cells is not None:
        world._cells, world._version = list(cells), 1
    kw = {k: config[k] for k in mr.RUNNER_KEYS if k in config}
    if policy == "tiered":
        kw.update(vision_fn=tier(target, config), tier_search=config["tier_search"])
    else:
        kw.update(navigator=WalkingNav(robot))
    runner = MissionRunner(robot, target_object=target, policy=policy, world=world, max_steps=10 ** 6,
                           mission_time_limit_s=limit_s, clock=lambda: grid.sim_time,
                           idle=robot.pass_time, return_to_dock=False, inventory=False, **kw)
    if policy == "tiered":
        with_map(runner)
    meta = {"kind": "find", "job": "find", "target_object": target, "target_room": None,
            "room_hint": None, "explore_ask": False, "policy": policy, "frame_vote": None,
            "fault": "none", "body": f"sim:{house}", "identity": identity("course"),
            "brain_config": config}
    rec = MissionRecorder(LocalWalkStore(str(record.parent)), record.name, runner, meta=meta,
                          max_queue=10 ** 6, poll_s=0.01, grace_s=60.0,
                          wall=lambda: T0 + grid.sim_time).open()
    runner.record_sink = rec
    return runner, rec, near


def run_job(job: dict, root: Path) -> dict:
    """One whole mission by 3.432's harness, recorded under `root`."""
    held = {}
    record = root / job["id"]

    def build(arm, robot, grid, cm, rule, seed):
        runner, held["rec"], held["near"] = runner_for(
            job["policy"], job["target"], job["house"], robot, grid, record=record,
            cells=job.get("cells"), limit_s=job.get("limit_s", LIMIT_S))
        held["rec"].start()
        held["grid"] = grid
        return runner
    was, m3432.build = m3432.build, build
    began = time.time()
    try:
        row = m3432.mission(job["policy"], job.get("set", "course"), job["k"], job["house"],
                            list(job["start"]), None, None)
    finally:
        m3432.build = was
        if "rec" in held:
            held["rec"].stop()
            held["rec"].finished.wait(120)
    grid = held["grid"]
    still = row.pop("still")
    row.pop("arm")
    return {**{k: v for k, v in job.items() if k != "cells"}, **row,
            "start_to_target_m": round(start_m(job), 2),
            "reached_s": round(held["near"][0], 1) if held["near"] else None,
            "end_to_target_m": round(target_m(grid, job["target"]), 2),
            "still_s": round(sum(s["s"] for s in still), 1), "refused": sum(s["refused"] for s in still),
            "rows_dropped": held["rec"].rows_dropped, "wall_s": round(time.time() - began, 1)}


def start_m(job: dict) -> float:
    from sim.maps import build_world
    grid = build_world(job["house"])
    grid.x, grid.y = job["start"][:2]
    return target_m(grid, job["target"])


def first_choice(job: dict) -> dict:
    """The policy's first choice, started at `job`'s pose with `job`'s map."""
    import tempfile
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    grid = build_world(job["house"])
    grid.x, grid.y, grid.theta = job["start"][0], job["start"][1], math.radians(job["start"][2] - 90)
    robot = MockRobot(grid, render=False)
    with tempfile.TemporaryDirectory() as tmp:
        runner, rec, _ = runner_for(job["policy"], job["target"], job["house"], robot, grid,
                                 record=Path(tmp) / "first", cells=job.get("cells"))
        rec.start()
        runner.start()
        runner.tick()
        runner.stop()
        rec.stop()
        rec.finished.wait(60)
        got = mr.load_record(Path(tmp) / "first")
        choice = mr.recorded_choice(got, 0)
    return {**{k: v for k, v in job.items() if k != "cells"}, "first": list(choice)}


# ---------- running, in parts ----------

def rows_of(path: Path) -> list:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def _job(a):
    logging.disable(logging.CRITICAL)
    job, root = a
    return first_choice(job) if job.get("one_tick") else run_job(job, Path(root))


def go(jobs: list, out: Path, root: Path, workers: int, minutes: float) -> int:
    done = {r["id"] for r in rows_of(out)}
    todo = [j for j in jobs if j["id"] not in done]
    until, left = time.time() + minutes * 60, len(todo)
    for j in todo:                          # a job cut half way left a record
        half = root / j["id"]
        if half.exists():
            half.rename(root / f"cut-{int(time.time())}-{j['id']}")

    def feed():
        for j in todo:
            if time.time() > until:
                return
            yield j, str(root)
    with Pool(workers, maxtasksperchild=8) as pool, open(out, "a") as f:
        # One at a time a worker: `imap` would take the whole feed at once.
        live = []
        source = feed()
        while True:
            while len(live) < workers:
                nxt = next(source, None)
                if nxt is None:
                    break
                live.append(pool.apply_async(_job, (nxt,)))
            if not live:
                break
            for r in [r for r in live if r.ready()]:
                live.remove(r)
                f.write(json.dumps(r.get()) + "\n")
                f.flush()
                left -= 1
            time.sleep(0.05)
    print(f"{out.name}: {len(jobs) - left} of {len(jobs)} done", flush=True)
    return left


# ---------- the branches ----------

def counted(rows: list) -> list:
    return [r for r in rows if not r.get("again")]


def branch_jobs(work: Path) -> list:
    """From each course record, where the other policy's first choice is asked:
    its first step, the middle one of its answered steps with nothing in view,
    and its first with the target in view. Only where the camera was centered:
    a body starts that way. `short` missions run from the last two."""
    jobs = []
    for row in counted(rows_of(work / "course.jsonl")):
        d = work / "records" / row["id"]
        policy = other.OTHERS[row["policy"]]
        rec = mr.load_record(d)
        side = json.loads((work / "replay" / row["id"] / f"replay-{policy}.json").read_text())
        ok = [i for i, s in enumerate(side["steps"])
              if s["answered"] and abs(rec.steps[i].inputs.pan_deg) <= 1.0]
        view = [i for i in ok if side["steps"][i]["in_view"]]
        blind = [i for i in ok if not side["steps"][i]["in_view"]]
        asked = {"start": [i for i in ok if i == 0], "middle": blind[len(blind) // 2:][:1], "sight": view[:1]}
        for name, at in asked.items():
            for i in at:
                pose = other._pose(rec, i)
                cells = None
                if policy == "explore":
                    cells = mr.unpack_map(mr._read_map(d, other._map(rec, i, pose)))["cells"]
                base = {"house": row["house"], "target": row["target"], "k": row["k"], "policy": policy,
                        "start": [pose["x_m"] / CELL, pose["y_m"] / CELL, pose["heading_deg"]],
                        "from": row["id"], "step": i, "at": name, "cells": cells, "set": "branch"}
                jobs.append({**base, "id": f"first-{name}-{row['id']}", "one_tick": True})
                if name != "start":
                    jobs.append({**base, "id": f"short-{name}-{row['id']}", "limit_s": SHORT_S})
    return jobs


def replay_all(work: Path) -> dict:
    """The per-step replay of every course record: under its own policy (it
    must reproduce itself), and under the other one."""
    logging.disable(logging.CRITICAL)
    own, both = [], {p: [] for p in POLICIES}
    for row in counted(rows_of(work / "course.jsonl")):
        rec = mr.load_record(work / "records" / row["id"])
        own.append(mr.replay_record(rec))
        policy = other.OTHERS[row["policy"]]
        side = work / "replay" / row["id"] / f"replay-{policy}.json"
        if side.exists():
            got = json.loads(side.read_text())
        else:
            got = other.replay_other(rec, policy)
            side.parent.mkdir(parents=True, exist_ok=True)
            side.write_text(json.dumps(got) + "\n")
        both[policy].append(got)
    return {"own": own, "other": both}


# ---------- the score ----------

SAYS = ("goes", "refuses", "no_sight", "no_answer")


def share(n: int, of: int):
    return None if not of else round(n / of, 4)


def reached(row: dict) -> bool:
    return row["reached_s"] is not None


def sign_test(a: int, b: int) -> float:
    """Two-sided exact p of `a` against `b` discordant pairs at even odds."""
    n = a + b
    return 1.0 if not n else round(min(1.0, 2 * sum(math.comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n), 6)


def says(steps: list) -> str:
    """What the per-step replay says of the other policy on one record: it
    goes to the target at some step where the record shows it."""
    ok = [s for s in steps if s["answered"]]
    view = [s for s in ok if s["in_view"]]
    if not ok:
        return "no_answer"
    if not view:
        return "no_sight"
    return "goes" if any(s["other_kind"] == other.TARGET for s in view) else "refuses"


def judge(rows: list, sides: dict, branches: list) -> dict:
    """The bars' numbers. `sides[id]`: the other policy's answers on that
    record. A start within REACHED_M of the target is left out, on both sides."""
    by = {(r["house"], r["target"], r["k"], r["policy"]): r for r in rows}
    keys = sorted(k[:3] for k, r in by.items() if k[3] == POLICIES[0] and r["start_to_target_m"] > REACHED_M)
    won = {k: tuple(reached(by[(*k, p)]) for p in POLICIES) for k in keys}
    counts = collections.Counter(won.values())
    # The nine targets share ten starts a house, so a start is one draw: the
    # policy that reached more of its targets wins it.
    each = collections.defaultdict(lambda: [0, 0])
    for (house, _, k), (t, e) in won.items():
        each[house, k][0] += t
        each[house, k][1] += e
    starts_won = [sum(t > e for t, e in each.values()), sum(e > t for t, e in each.values())]
    p = sign_test(*starts_won)
    out = {"near_starts_left_out": len(by) // 2 - len(keys),
           "closed_loop": {q: _arm([by[(*k, q)] for k in keys]) for q in POLICIES},
           "pairs": {"n": len(keys), "both": counts[True, True], "tiered_only": counts[True, False],
                     "explore_only": counts[False, True], "neither": counts[False, False],
                     "starts": len(each), "starts_tiered_won": starts_won[0],
                     "starts_explore_won": starts_won[1], "p": p,
                     "reaches_more": None if p >= 0.05 else POLICIES[starts_won[1] > starts_won[0]]}}
    for asked in POLICIES:                  # this policy, put to the other's records
        cells = {f"{w}_{r}": 0 for w in SAYS for r in ("reached", "not_reached")}
        for k in keys:
            steps = sides[by[(*k, other.OTHERS[asked])]["id"]]["steps"]
            cells[f"{says(steps)}_{'reached' if won[k][POLICIES.index(asked)] else 'not_reached'}"] += 1
        n, did = len(keys), sum(cells[f"{w}_reached"] for w in SAYS)
        right = cells["goes_reached"] + sum(cells[f"{w}_not_reached"] for w in SAYS[1:])
        mine = [b for b in branches if b["policy"] == asked
                and (b["house"], b["target"], b["k"]) in won]
        firsts, short = [b for b in mine if b.get("one_tick")], [b for b in mine if not b.get("one_tick")]
        short = [b for b in short if b["start_to_target_m"] > REACHED_M]     # there already
        answer = lambda b: sides[b["from"]]["steps"][b["step"]]             # noqa: E731
        out[f"{asked}_asked"] = {
            **cells, "n": n, "says_reached": cells["goes_reached"] + cells["goes_not_reached"],
            "reached": did, "right": right, "right_share": share(right, n),
            "constant_share": share(max(did, n - did), n),
            "first_choice": {**{name: _same([b for b in firsts if b["at"] == name], answer)
                                for name in ("start", "middle", "sight")}, "all": _same(firsts, answer)},
            "from_the_sight": _went([b for b in short if b["at"] == "sight"
                                     and answer(b)["other_kind"] == other.TARGET]),
            "from_no_sight": _went([b for b in short if b["at"] == "middle"])}
    return out


def _went(rows: list) -> dict:
    return {"n": len(rows), "reached": sum(map(reached, rows)), "share": share(sum(map(reached, rows)), len(rows))}


def _same(branches: list, answer) -> dict:
    """The replay's answer against the real first choice. `constant`: how many
    one answer, given always, would have matched."""
    ok = sum(mr.same_choice(tuple(b["first"]), tuple(answer(b)["other"])) for b in branches)
    most = collections.Counter(tuple(b["first"]) for b in branches).most_common(1)
    return {"n": len(branches), "same": ok, "share": share(ok, len(branches)),
            "constant": most[0][1] if most else 0,
            "situations": len({(b["house"], b["target"], answer(b)["place"]) for b in branches})}


def verdict(got: dict) -> dict:
    """The bars, as "3.373.F part 2" writes them. None: too few, or no test."""
    b1 = (got["missions"] == got["of"] and got["rows_dropped"] == 0 and got["not_the_same_twice"] == 0
          and all(s["share"] is not None and s["share"] >= 0.95 for s in got["own_policy"].values()))
    out = {"B1": b1}
    if not b1:
        return out
    for p in POLICIES:
        a = got[f"{p}_asked"]
        first, sight, blind = a["first_choice"], a["from_the_sight"], a["from_no_sight"]
        out[f"B2 {p}"] = (None if first["all"]["n"] < 100 or first["sight"]["n"] < 20 else
                          first["all"]["share"] >= 0.95 and first["sight"]["share"] >= 0.95)
        out[f"B3 {p}"] = (None if sight["n"] < 20 or blind["n"] < 20 else
                          sight["share"] >= 0.90 and sight["share"] >= blind["share"] + 0.25)
        out[f"B4 {p}"] = None if a["constant_share"] >= 0.95 else (
            a["right_share"] >= 0.90 and a["right_share"] > a["constant_share"]
            and abs(a["says_reached"] - a["reached"]) <= 0.10 * a["n"])
    return out


def _arm(rows: list) -> dict:
    took = [r["reached_s"] for r in rows if reached(r)]
    mid = lambda xs: round(statistics.median(xs), 2) if xs else None      # noqa: E731
    return {"missions": len(rows), "reached": len(took), "reached_share": share(len(took), len(rows)),
            "found": sum(r["outcome"] == "found" for r in rows),
            "found_not_reached": sum(r["outcome"] == "found" and not reached(r) for r in rows),
            "median_s_to_reach": mid(took), "median_metres": mid([r["metres"] for r in rows]),
            "median_rooms": mid([r["rooms"] for r in rows]),
            "median_end_to_target_m": mid([r["end_to_target_m"] for r in rows]),
            "contacts": sum(r["contacts"] for r in rows), "refused": sum(r["refused"] for r in rows),
            "still_s": round(sum(r["still_s"] for r in rows), 1),
            "outcomes": {o: sum(r["outcome"] == o for r in rows) for o in sorted({r["outcome"] for r in rows})}}


def score(work: Path, out: Path) -> dict:
    rows, branches = rows_of(work / "course.jsonl"), rows_of(work / "branches.jsonl")
    got = replay_all(work)
    sides = {r["record"]: r for rs in got["other"].values() for r in rs}
    own = {p: mr.summarize([r for r in got["own"] if r["policy"] == p]) for p in POLICIES}
    twice = [mr.load_record(work / "records" / r["id"]) for r in rows if r.get("again")]
    differ = sum([mr.recorded_choice(a, i) for i in range(len(a.rows))]
                 != [mr.recorded_choice(b, i) for i in range(len(b.rows))]
                 for a in twice for b in [mr.load_record(a.path.with_name(a.path.name.removeprefix("again-")))])
    result = {"source": "the simulator, in process", "missions": len(rows), "of": len(course()),
              "not_the_same_twice": differ, "branches": len(branches),
              "rows_dropped": sum(r.get("rows_dropped", 0) for r in rows + branches),
              "own_policy": {p: {k: s[k] for k in ("steps", "reproduced", "share", "not_held")}
                             for p, s in own.items()},
              "asked": {p: other.summarize(rs) for p, rs in got["other"].items()},
              **judge(counted(rows), sides, branches)}
    result = {"verdict": verdict(result), **result}
    out.write_text(json.dumps(result, indent=1) + "\n")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("verb", choices=("run", "branches", "score"))
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--minutes", type=float, default=40)
    args = ap.parse_args(argv)
    work = args.work.resolve()
    if work.is_relative_to(ROOT):
        ap.error("--work goes outside the tree: it holds records")
    set_here = sorted(k for k in os.environ if k.startswith(("SIM_", "EXPLORE_", "TIER_", "ROBOT_")))
    if set_here:
        ap.error(f"unset {', '.join(set_here)}: the course uses the defaults")
    (work / "records").mkdir(parents=True, exist_ok=True)
    if args.verb == "run":
        return 2 if go(course(), work / "course.jsonl", work / "records", args.jobs, args.minutes) else 0
    if len(rows_of(work / "course.jsonl")) < len(course()):
        ap.error("the course is not finished")
    if args.verb == "branches":
        replay_all(work)
        (work / "branch-records").mkdir(exist_ok=True)
        return 2 if go(branch_jobs(work), work / "branches.jsonl", work / "branch-records",
                       args.jobs, args.minutes) else 0
    if args.out is None:
        ap.error("score needs --out")
    print(json.dumps(score(work, args.out), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
