# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/stand.py

3.374.C: the trace of A3's two missions that stand still (`procthor:val:0`,
10.5, 25.5, graze and low). The cause was read from the rows and the code;
this shows it or refutes it. Records only: nothing here steers. What it must
show, and what refutes the reading, is in the section file ("The trace");
`verdict` below is that text as code, written before the first run.

    python evaluations/arrival-3374/stand.py OUT.jsonl     # one core, about 2 minutes

One line a mission: the ticks kept, what holds the body, the verdict.
"""

import collections
import json
import math
import os
import sys
import time
from pathlib import Path

START = ("procthor:val:0", 10.5, 25.5, 180)
KINDS = ("graze", "low")
REPEATS = 60            # held turns in a row that count as the loop
TICKS_MAX = 400         # the recorded stands begin soon after tick 209 (5,001 frames less 4,792)
WALL_S = 75.0           # a mission's limit; A2's took 29 s to tick 233 from here
KEEP_BEFORE = 30        # ticks kept from before the run
HELD_DEG = 0.5          # robot/safety.py's VERB_MIN_TURN_DEG
PROBE_DEG = 5.0         # one step of a turn (VERB_TURN_STEP_DEG)


def _module(name, file):
    import importlib.util
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def _turned(before, after):
    return (after - before + 180.0) % 360.0 - 180.0


def is_held(tick):
    """The tick the reading says repeats: one close-in turn that ended
    `stalled` with no SafetyViolation, moved under HELD_DEG, was returned as
    carried out, and left the count that should end it at 0."""
    v = tick["verbs"][0] if len(tick["verbs"]) == 1 else {}
    return (v.get("asked") in ("LEFT", "RIGHT") and v["ended"] == "stalled"
            and v["stopped_short"] == "stalled" and v["violation"] is None and abs(v["moved_deg"]) < HELD_DEG
            and v["returned"] is True and tick["detail"].startswith("closing in")
            and tick["refused_after"] == 0)


class Recorder:
    """Wraps the body's verb loop, explore's `_verb` and its tick."""

    def __init__(self, world_fn, stop=lambda: None):
        self.world_fn, self.stop = world_fn, stop
        self.ticks, self.verbs, self.outcomes = [], [], []
        self.run, self.ended, self.began = 0, None, time.monotonic()
        self.violation = self.short = None
        # Every turn of the mission that moved nothing: how the body's loop
        # ended it, whether a SafetyViolation was raised, what `_verb` said.
        self.zero_turns = collections.Counter()

    def install(self):
        import robot.safety as safety
        from brain.explore import ExploreAgent
        carry, verb, choose = safety.carry_out_verb, ExploreAgent._verb, ExploreAgent._choose_tick
        execute = safety.SafetyController.check_and_execute
        rec = self

        def carried(*a, **k):
            out = carry(*a, **k)
            rec.outcomes.append(out)
            return out

        def vetted(controller, *a, **k):
            try:
                out = execute(controller, *a, **k)
                rec.short = out.get("stopped_short") if isinstance(out, dict) else None
                return out
            except safety.SafetyViolation as exc:
                rec.violation = str(exc)[:160]
                raise

        def asked(agent, action, *a, **k):
            world = rec.world_fn()
            rec.outcomes.clear()
            rec.violation = rec.short = None
            h0 = world.heading_deg
            out = verb(agent, action, *a, **k)
            last = rec.outcomes[-1] if rec.outcomes else {}
            v = {
                "asked": action, "angle": k.get("angle"),
                "ended": last.get("ended", "refused before it began"), "why": last.get("reason"),
                "stopped_short": rec.short,
                "violation": rec.violation,
                "moved_deg": round(_turned(h0, world.heading_deg), 4), "returned": bool(out[1])}
            rec.verbs.append(v)
            if action in ("LEFT", "RIGHT") and abs(v["moved_deg"]) < HELD_DEG:
                rec.zero_turns[f"{v['ended']}, "
                               f"{'SafetyViolation' if v['violation'] else 'no SafetyViolation'}, "
                               f"{'carried out' if v['returned'] else 'not carried out'}"] += 1
            return out

        def chosen(agent, frame, scene):
            world, before = rec.world_fn(), agent._close_in_refused
            rec.verbs = []
            row = {"t": round(world.sim_time, 4), "x": world.x, "y": world.y,
                   "heading": world.heading_deg,
                   "bearing": (scene.get("_perception") or {}).get("bearing_deg"),
                   "arrival": (scene.get("_arrival") or {}).get("state")}
            out = choose(agent, frame, scene)
            rec.ticks.append({**row, "action": out[0], "executed": bool(out[1]),
                              "detail": str(out[2])[:120], "verbs": rec.verbs,
                              "refused_before": before, "refused_after": agent._close_in_refused,
                              "pending": [str(p) for p in agent._pending]})
            rec.after_tick()
            return out
        safety.carry_out_verb = carried
        safety.SafetyController.check_and_execute = vetted
        ExploreAgent._verb, ExploreAgent._choose_tick = asked, chosen
        return self

    def after_tick(self):
        self.run = self.run + 1 if is_held(self.ticks[-1]) else 0
        why = ("repeats" if self.run >= REPEATS else "ticks" if len(self.ticks) >= TICKS_MAX
               else "wall" if time.monotonic() - self.began >= WALL_S else None)
        if why and self.ended is None:
            self.ended = why
            self.stop()


def holders(world, action, target):
    """What one step of the asked turn would press on, each cell (and the
    walls) tried alone. `low`: under every lidar beam."""
    keep, out = world.theta, []
    near = [c for c in world.solid_cells
            if math.hypot(c[0] + 0.5 - world.x, c[1] + 0.5 - world.y) <= 3.0]
    try:
        world.theta = keep + math.radians(PROBE_DEG if action == "RIGHT" else -PROBE_DEG)
        if world.footprint_overlaps(world.x, world.y, solid=frozenset()):
            out.append({"what": "wall", "low": False, "target": False})
        for c in sorted(near):
            if world.footprint_overlaps(world.x, world.y, solid=frozenset([c]), walls=False):
                name = world.objects.get(c)
                out.append({"what": name, "cell": list(c), "low": c in world.low_cells,
                            "target": name == target})
    finally:
        world.theta = keep
    return out


def verdict(ended, ticks, held_by, same_mission):
    """(loop, holder), each `holds`, `refuted` or `not shown`, and why."""
    if not same_mission:
        return "not shown", "not shown", "not the recorded mission: its first near frame or its stand differs from the row"
    if ended in (None, "wall"):
        if ended is None:
            return "refuted", "not shown", "the mission ended by itself"
        return "not shown", "not shown", "the wall limit came first"
    if ended == "ticks":
        last = collections.Counter(
            (v["asked"], v["ended"], bool(v["violation"]), v["returned"]) for t in ticks[-REPEATS:] for v in t["verbs"])
        return "refuted", "not shown", f"no {REPEATS} held turns in a row; the last ticks' verbs: {dict(last)}"
    run = ticks[-REPEATS:]
    drift = abs(_turned(run[0]["heading"], run[-1]["heading"]))
    if drift >= HELD_DEG or math.hypot(run[-1]["x"] - run[0]["x"], run[-1]["y"] - run[0]["y"]) > 1e-3:
        return "refuted", "not shown", f"the body moves over the run ({drift:.2f} deg)"
    if len({t["verbs"][0]["asked"] for t in run}) != 1:
        return "refuted", "not shown", "the turns go both ways"
    if not held_by:
        return "holds", "refuted", "nothing found that one step of the turn would press on"
    if all(h["low"] and not h["target"] for h in held_by):
        return "holds", "holds", f"{REPEATS} held turns in a row"
    return "holds", "refuted", "what holds it is not only a low thing other than the target"


def trace(kind):
    sweep = _module("sweep3374", "sweep.py")
    s37 = sweep._load_3237()
    held = {}
    record = sweep._Frames.record

    def noted(frames, scene, readout):
        held["world"], held["cells"] = frames.world, frames.cells
        return record(frames, scene, readout)
    sweep._Frames.record = noted

    def stop():
        s37.TICK_CAP = 0        # the harness's own cap ends the loop after this tick
    rec = Recorder(lambda: held["world"], stop).install()
    row = sweep.run(("A3", kind, *START, False))
    if row.get("error"):
        return {"kind": kind, "error": row["error"], "loop": "not shown", "holder": "not shown"}
    world, ticks = held["world"], rec.ticks
    # The committed rows, wherever the arms' run after the fix has moved them.
    moved = sweep.rows_of("A3", kind, False, sweep.RESULTS / "A3-before-fix")
    old = next(r for r in moved or sweep.rows_of("A3", kind)
               if (r["house"], r["x"], r["y"], r["heading"]) == START)
    # Where it stands is compared only when it stood: a mission that went on
    # or ended by itself refutes the reading, whatever its last place.
    keys = ("first_gate_near_s",) + (("end_target_m", "low_contacts") if rec.ended == "repeats" else ())
    same = all(row[k] == old[k] for k in keys)
    held_by = holders(world, ticks[-1]["action"], row["target"]) if rec.ended == "repeats" else []
    loop, holder, why = verdict(rec.ended, ticks, held_by, same)
    return {"kind": kind, "loop": loop, "holder": holder, "why": why, "stopped_on": rec.ended,
            "ticks_run": len(ticks), "held_by": held_by, "zero_turns": dict(rec.zero_turns),
            "row": {k: row[k] for k in ("first_gate_near_s", "end_target_m", "low_contacts", "wall_s")},
            "recorded": {k: old[k] for k in ("first_gate_near_s", "end_target_m", "low_contacts")},
            "ticks": ticks[-(REPEATS + KEEP_BEFORE):]}


def main(argv):
    if len(argv) != 1 or argv[0].startswith("-"):
        raise SystemExit(__doc__)
    path = Path(argv[0])
    if path.exists():
        raise SystemExit(f"{path} exists")
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    from multiprocessing import Pool
    path.parent.mkdir(parents=True, exist_ok=True)
    with Pool(1, maxtasksperchild=1) as pool, path.open("w") as f:
        for out in pool.imap(trace, KINDS, chunksize=1):
            f.write(json.dumps(out) + "\n")
            f.flush()
            print(json.dumps({k: v for k, v in out.items() if k != "ticks"}), flush=True)


if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[2]
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    main(sys.argv[1:])
