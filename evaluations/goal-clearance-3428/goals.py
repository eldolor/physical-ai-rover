# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.428 bars 2, 3 and 8: every goal stood at in 3.427's missions and in three
surveys, judged on ground truth.

    python evaluations/goal-clearance-3428/goals.py OUT.jsonl CASE[,CASE...] STOP [--only=KEY,...] [--jobs=3] [--line=20]
    python evaluations/goal-clearance-3428/goals.py --verdict OUT.jsonl
    python evaluations/goal-clearance-3428/goals.py --pairs OUT.jsonl     # 5 against 20 cm, mission by mission

The cases are 3.427's `measure.py`'s plus `survey`: `home_first_floor`, starts 0
to 2, as `evaluations/remeasure-5cm-3423/survey_rooms.py` runs them. The contacts
are 3.427's `contacts.py`'s own, unedited. A goal stood at is a pose the nav
stand-in wrote (a "hop").

Bar 8's two shares, over those poses: with NO turn, a default-speed FORWARD or
REVERSE is allowed at the arrival heading; with a turn, one is allowed there or
at a heading the robot can turn to in 2.5 degree steps, either way, the pivot guard
allowing each (it looks 2.86 degrees ahead, so no part of a turn goes unvetted). The judge is the real `SafetyController` at the shipped 5 cm stop on a
robot stood at the true pose, as `slam-345/goal_sweep.py` does it, the same for
both arms. A heading at which the chassis overlaps something on truth is neither
stood at nor turned through.

--line=20 (a diagnosis, never a bar's arm): the veto's 19.5 cm line for a
default-speed move is put back to 20, and nothing else. Its rows have "line_cm"
and go in a file of their own.
"""
import copy
import json
import logging
import math
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evaluations" / "remeasure-5cm-3427"))
import contacts                                           # noqa: E402  (sets the path)
import measure                                            # noqa: E402

JUDGE_CM, SPEED, STEP_DEG = 5.0, 50, 2.5        # the guard looks 2.86 degrees ahead at 1 rad/s


def keys(case):
    return [0, 1, 2] if case == "survey" else measure.keys(case)


def leave(world):
    """(no_turn, with_turn) at the world's pose."""
    from robot.motion import verb_speed_m_s
    from robot.safety import SafetyController
    from sim.mock_robot import MockRobot
    from tests.footprint_sweep import truth
    here = world.theta

    def at(deg):
        w = copy.copy(world)
        w.theta = here + math.radians(deg)
        if truth(w)[2] > 0:
            return None
        bot = MockRobot.__new__(MockRobot)
        contacts_init(bot, w, render=False)
        return SafetyController(bot, JUDGE_CM)

    def free(s):
        need = s.required_clearance_cm(verb_speed_m_s(SPEED, s.body.verbs.step_m))
        ends = [s.forward_clearance()[0], s.reverse_clearance()[0]]
        return any(c is None or c >= need for c in ends)
    s0 = at(0)
    if s0 is None:
        return False, False
    if free(s0):
        return True, True
    for way in (+1, -1):
        s, k = s0, 0
        while k < 360 / STEP_DEG and s is not None and s.pivot_blocked(-way * 1.0) is None:   # theta grows to the right, omega to the left
            k += 1
            s = at(way * k * STEP_DEG)
            if s is not None and free(s):
                return False, True
    return False, False


contacts_init = None        # MockRobot's own __init__, kept from contacts.install's patch


def unit(args):
    global contacts_init
    case, key, stop, line = args
    logging.disable(logging.WARNING)
    from sim.mock_robot import MockRobot
    from tests.stop_distance import set_stop
    set_stop(setattr, stop)
    if line:
        from robot.safety import SafetyController
        real = SafetyController.required_clearance_cm
        SafetyController.required_clearance_cm = lambda self, v, creep=False: (
            line if (cm := real(self, v, creep)) == 19.5 else cm)
    contacts_init = MockRobot.__init__
    watches, boards, left = [], set(), []
    contacts.install(watches, boards)
    judge = contacts.Watch.judge

    def judged(self, kind):
        before = self.last
        judge(self, kind)
        if kind == "hop" and self.last != before:
            left.append((contacts.GOAL["kind"], *leave(self.world)))
    contacts.Watch.judge = judged
    t = time.time()
    if case == "survey":
        row = measure._module("remeasure-5cm-3423/survey_rooms.py").survey("home_first_floor", key, 3, stop)
    else:
        row = measure.run_case(case, key)
    for w in watches:
        w.judge("hop")
    assert len(watches) == 1, f"{case} {key}: {len(watches)} robots"
    w = watches[0]
    assert len(left) == w.poses["hop"], (case, key, len(left), w.poses)
    return {"case": case, "key": key, "stop_cm": stop, "wall_s": round(time.time() - t, 1),
            "outcome": row["outcome"], "goals": row.get("goals"), "entered": row.get("entered"),
            "not_entered_seen": row.get("not_entered_seen"), "poses": w.poses, "contacts": w.contacts,
            "least_gap_cm": min(v["gap_cm"] for v in w.least.values() if v), "leave": left} | ({"line_cm": line} if line else {})


def verdict(path):
    rows = [json.loads(x) for x in Path(path).read_text().splitlines()]
    for survey in (False, True):
        for stop in sorted({r["stop_cm"] for r in rows}):
            rs = [r for r in rows if r["stop_cm"] == stop and (r["case"] == "survey") == survey]
            if not rs:
                continue
            hops = [c for r in rs for c in r["contacts"] if c["kind"] == "hop"]
            by = Counter((c["goal"], "occupied" if "occupied" in c["touched"] else
                          "+".join(sorted(c["touched"]))) for c in hops)
            left = [x for r in rs for x in r["leave"]]
            n = len(left)
            print("SURVEYS" if survey else "MISSIONS", f"stop {stop:g}: {len(rs)} missions,",
                  f"{n} goals stood at; hops in contact {len(hops)}", dict(by),
                  "from a turn or a drive", sum(c["kind"] in ("turn", "drive") for r in rs for c in r["contacts"]))
            print(f"    can leave with no turn {sum(a for _, a, _ in left)} = {sum(a for _, a, _ in left) / n:.4f};"
                  f" with a turn {sum(b for *_, b in left)} = {sum(b for *_, b in left) / n:.4f}")
            for case in sorted({r["case"] for r in rs}):
                c = [x for r in rs if r["case"] == case for x in r["leave"]]
                print(f"      {case}: goals {len(c)}, contacts",
                      sum(k["kind"] == "hop" for r in rs if r["case"] == case for k in r["contacts"]),
                      "no turn", sum(a for _, a, _ in c), "with", sum(b for *_, b in c))
            for r in rs if survey else ():
                print(f"      start {r['key']}: {r['outcome']}, entered {r['entered']}, not {r['not_entered_seen']},"
                      f" least gap {r['least_gap_cm']} cm, goals", {k: v["n"] for k, v in r["goals"].items()},
                      "contacts", dict(Counter((c["goal"], *c.get("touched", {})) for c in r["contacts"])))


def pairs(rows):
    """Amendment M45's condition 2: the missions that have, at 5 cm, a contact or
    a goal that cannot be left which their own 20 cm row lacks. Per mission:
    (contacts more, goals more that cannot be left with no turn, with a turn)."""
    def bad(r):
        c = Counter((c["kind"], c["goal"], "occupied" if "occupied" in (t := c.get("touched") or {})
                     else "unknown" if t else None) for c in r["contacts"])       # only a hop has "touched"
        return c, Counter(k for k, a, _ in r["leave"] if not a), Counter(k for k, _, b in r["leave"] if not b)
    arms = {s: {(r["case"], json.dumps(r["key"])): r for r in rows if r["stop_cm"] == s} for s in (5.0, 20.0)}
    if arms[5.0].keys() != arms[20.0].keys() or len(rows) != 2 * len(arms[5.0]):
        raise ValueError("the two arms are not the same missions, once each")
    out = {}
    for k, now in arms[5.0].items():
        more = tuple(dict(a - b) for a, b in zip(bad(now), bad(arms[20.0][k])))
        if any(more):
            out[k] = more
    return out


def main(argv):
    if argv[0] == "--pairs":
        rows = [json.loads(x) for x in Path(argv[1]).read_text().splitlines()]
        print(len(rows) // 2, "missions in each arm; worse at 5 cm:", pairs(rows))
        return None
    if argv[0] == "--verdict":
        return verdict(argv[1])
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    out, cases, stop = [a for a in argv if not a.startswith("--")]
    only, done = opts.get("only"), set()
    if Path(out).exists():
        done = {json.dumps([r["case"], r["key"], r["stop_cm"]])
                for r in map(json.loads, Path(out).read_text().splitlines())}
    todo = [u for c in cases.split(",") for k in keys(c)
            if (only is None or str(k[1] if isinstance(k, list) else k) in only.split(","))
            and json.dumps(list((u := (c, k, float(stop), float(opts.get("line", 0))))[:3])) not in done]
    with Pool(int(opts.get("jobs", 3)), maxtasksperchild=1) as pool, open(out, "a") as f:
        for r in pool.imap_unordered(unit, todo, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
