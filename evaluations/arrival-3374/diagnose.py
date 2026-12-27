# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/diagnose.py

3.374.C, the diagnosis of F2 and F3 (uncounted): `pair.py`'s own job, wrapped
from outside. It reads the world's pose and the agent's own fields, never a
sensor, so it moves no seeded draw.

    python evaluations/arrival-3374/diagnose.py one SET KEY --root TREE --out FILE
        [--end still|as-is] [--no-trace] [--ticks N]
    python evaluations/arrival-3374/diagnose.py many eight|lost|431 --out DIR
        --base TREE --fix TREE [--workers N]
    python evaluations/arrival-3374/diagnose.py diff DIR_A DIR_B SET
    python evaluations/arrival-3374/diagnose.py part FILE_A FILE_B
    python evaluations/arrival-3374/diagnose.py cited DIR FILE:LO-HI... --out FILE

`one` runs one mission in this process. FILE gets a line per tick (none once
the body has stood STAND_TICKS ticks), the state as `_finish` was entered, and
the row. `--end still`: a `get_goal()` on the runner's end thread drives
nothing (3.327's rule, which `VettedNav` does not take). `--ticks` caps a
survey. `many` runs a named case on both sides, `one` a process, and prints
what it found. `diff` names the fields that differ between two folders' rows
(all but `wall_s`). `part` names the first tick where two traces differ.
Records only.
"""

import json
import math
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
END_THREAD = "mission-goal-end"         # tests/test_explore.py's name for it
STAND_TICKS = 200
COMMITTED = HERE / "results/pair"       # block 5's rows: base/ and fix/
_A2 = "A2 graze procthor:val:"
# case: (traced runs a side, extra flags for the base alone, [(set, key)])
CASES = {
    "eight": (1, [], [("A2-graze", _A2 + k + " False") for k in (
        "0 10.5 25.5 180", "11 40.5 23.5 135", "12 16.5 19.5 345", "4 19.5 13.5 60",
        "4 23.5 16.5 225", "4 4.5 13.5 240", "5 12.5 21.5 120")]
        + [("A2-low", "A2 low procthor:val:12 16.5 19.5 345 False")]),
    "lost": (3, [], [("A2-graze", _A2 + "4 21.5 15.5 210 False"),
                     ("A2-graze", _A2 + "5 3.5 15.5 240 False"),
                     ("A2-low", "A2 low procthor:val:12 16.5 19.5 345 False")]),
    "431": (1, ["--ticks", "2000"], [("surveys", "survey procthor:val:431  spacing")]),
}


class Trace:
    """The hooks. One mission a process."""

    def __init__(self, out, traced):
        self.out, self.traced = out, traced
        self.tick_n, self.stood, self.pose, self.verbs = 0, 0, None, []
        self.world = self.runner = self.cells = self.contacts = self.judge = None
        self.end, self.end_steps = None, 0
        self.event = None               # the last of explore's events written

    def write(self, line):
        self.out.write(json.dumps(line, default=str) + "\n")

    def state(self):
        w = self.world
        s = {"pose": [round(w.x, 6), round(w.y, 6), round(math.degrees(w.theta) % 360.0, 4)],
             "sim_s": round(w.sim_time, 2)}
        if self.cells:
            s["target_m"] = round(self.truth(w, self.cells), 3)
        return s

    def install(self, pair, kind, args, still):
        from brain.explore import ExploreAgent
        from control import mission_runner as mr
        from robot.safety import SafetyController, SafetyViolation
        from sim.mock_robot import MockRobot
        trace = self

        gate_init = mr._GatedNavigator.__init__

        def gated(gate, navigator, *a, **kw):
            if still:
                drive = navigator.get_goal

                def get_goal():
                    if threading.current_thread().name == END_THREAD:
                        return {"goal": navigator.goal, "plan": []}
                    return drive()
                navigator.get_goal = get_goal
            gate_init(gate, navigator, *a, **kw)
        mr._GatedNavigator.__init__ = gated

        step = MockRobot.step

        def stepped(robot, dt):
            if threading.current_thread().name == END_THREAD:
                trace.end_steps += 1
            return step(robot, dt)
        MockRobot.step = stepped

        if kind in pair.ARMS:
            sweep = pair._sweep()
            s37 = sweep._load_3237()
            self.truth = sweep._truth_m
            self.target = sweep.target_of(args[2], args[1])
            for cls, name in ((sweep._Contacts, "contacts"), (s37.Judge, "judge")):
                def keep(obj, *a, _init=cls.__init__, _name=name, **kw):
                    setattr(trace, _name, obj)
                    _init(obj, *a, **kw)
                cls.__init__ = keep

        init, finish = mr.MissionRunner.__init__, mr.MissionRunner._finish

        def started(runner, *a, **kw):
            trace.runner = runner
            init(runner, *a, **kw)

        def finishing(runner, outcome, note, **kw):
            if trace.end is None and trace.world is not None:
                trace.end = {"outcome": outcome, **trace.state()}
                if trace.contacts is not None:
                    trace.end.update(target_contacts=trace.contacts.events,
                                     low_contacts=trace.judge.low_events,
                                     other_contacts=trace.judge.other_events)
            return finish(runner, outcome, note, **kw)
        mr.MissionRunner.__init__, mr.MissionRunner._finish = started, finishing

        execute = SafetyController.check_and_execute

        def checked(safety, action, **kw):
            world = pair.world_of(safety.robot)
            h0, verb = world.heading_deg, {"action": action, **kw}
            try:
                out = execute(safety, action, **kw)
            except SafetyViolation as e:
                verb["refused"] = str(e)[:160]
                raise
            else:
                if isinstance(out, dict):
                    verb.update(ended=out.get("stopped_short"), why=str(out.get("reason"))[:160])
                return out
            finally:
                verb["turned"] = round((world.heading_deg - h0 + 180.0) % 360.0 - 180.0, 3)
                trace.verbs.append(verb)
        SafetyController.check_and_execute = checked

        choose = ExploreAgent._choose_tick

        def chosen(agent, frame, scene):
            if trace.world is None:
                trace.world = pair.world_of(agent.robot)
                if kind in pair.ARMS:
                    trace.cells = [c for c, n in trace.world.objects.items() if n == trace.target]
            before = trace.state()
            trace.verbs = []
            out = choose(agent, frame, scene)
            trace.tick(agent, scene, before, out)
            return out
        ExploreAgent._choose_tick = chosen

    def tick(self, agent, scene, before, out):
        self.tick_n += 1
        if before["pose"] == self.pose:
            self.stood += 1
        else:
            if self.stood > STAND_TICKS and self.traced:
                self.write({"stand_over": self.tick_n, "stood": self.stood})
            self.stood, self.pose = 0, before["pose"]
        events = getattr(agent, "events", ())
        new = []
        for e in reversed(events):
            if e is self.event:
                break
            new.insert(0, e)
        if not self.traced or self.stood > STAND_TICKS:
            return                      # its events go out with the next line written
        if events:
            self.event = events[-1]
        arrival = scene.get("_arrival") or {}
        labeller = getattr(self.runner, "room_labeller", None)
        line = {"tick": self.tick_n, **before, "action": out[0], "done": bool(out[1]),
                "detail": str(out[2])[:160], "verbs": self.verbs,
                "held": getattr(agent, "_turn_held", False),     # the base has none
                "close_in_refused": getattr(agent, "_close_in_refused", None),
                "pending": repr(getattr(agent, "_pending", None)),
                "arrival": {k: arrival.get(k) for k in ("state", "streak", "reason", "range_m",
                                                        "bearing_deg")} if arrival else None,
                # explore's own record: what it sent and gave up, and the
                # places it has charged (x, y in metres, failures, when).
                "events": new, "last_seen": getattr(agent, "_last_seen", None),
                "backed_off": list(getattr(agent, "_backed_off", ())),
                "retry": [[round(e.x_m, 2), round(e.y_m, 2), e.failures, round(e.last_t, 2)]
                          for e in getattr(getattr(agent, "retry", None), "entries", ())]}
        if labeller is not None:
            line["label_calls"] = labeller.calls
        self.write(line)


def one(name, key, root, out, still=True, traced=True, ticks=None):
    root = Path(root).resolve()
    for k in [k for k in os.environ if k.startswith("SIM_")]:
        del os.environ[k]               # as `pair.py run` does
    os.environ["PAIR_ROOT"] = str(root)
    sys.path.insert(0, str(HERE))
    import pair
    task = next((t for t in pair.tasks(name) if pair.key_of(t) == key), None)
    if task is None:
        raise SystemExit(f"no mission {key!r} in {name}")
    import brain.explore
    if not Path(brain.explore.__file__).resolve().is_relative_to(root):
        raise SystemExit(f"brain was imported from {brain.explore.__file__}, not {root}")
    if ticks is not None:
        from tests import survey_sweep
        survey_sweep.TICK_CAP = ticks
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        trace = Trace(f, traced)
        trace.install(pair, task[0], task[1], still)
        row = pair.job(task)
        labeller = getattr(trace.runner, "room_labeller", None)
        for t in threading.enumerate():
            if t.name == END_THREAD:
                t.join(30)
        trace.write({"end": trace.end, "end_thread_steps": trace.end_steps,
                     "ticks_seen": trace.tick_n, "stood": trace.stood,
                     "seeds": [list(s) for s in labeller.seeds] if labeller else None})
        trace.write({"row": row, "code": pair.code()["commit"]})


def lines(path):
    return [json.loads(line) for line in Path(path).open()]


def row_of(path):
    return lines(path)[-1]["row"]


def differing(a, b):
    return sorted(f for f in (a.keys() | b.keys()) - {"wall_s"} if a.get(f) != b.get(f))


def part(a, b):
    """The first tick where the tick's number, the pose or what explore did
    differs, and the first where anything a tick records does. A trace that
    only goes on further parts where the other ends."""
    ticks_a, ticks_b = ([x for x in lines(p) if "tick" in x] for p in (a, b))
    out = {"ticks": [len(ticks_a), len(ticks_b)], "moved": None, "any": None}
    for x, y in zip(ticks_a, ticks_b):
        if out["any"] is None and x != y:
            out["any"] = {"tick": x["tick"], "fields": differing(x, y)}
        if any(x[k] != y[k] for k in ("tick", "pose", "action", "done")):
            out["moved"] = {"tick": x["tick"], "a": x, "b": y}
            break
    n = min(len(ticks_a), len(ticks_b))
    if out["moved"] is None and len(ticks_a) != len(ticks_b):
        x, y = (t[n] if len(t) > n else None for t in (ticks_a, ticks_b))
        out["moved"] = {"tick": (x or y)["tick"], "a": x, "b": y}
    return out


def cited(folder, spans, out):
    """The ticks a finding cites, from traces too large to keep: `spans` is
    FILE:LO-HI, the file under `folder`."""
    with Path(out).open("w") as f:
        for span in spans:
            name, _, ticks = span.partition(":")
            lo, hi = map(int, ticks.split("-"))
            for x in lines(Path(folder) / name):
                if lo <= x.get("tick", -1) <= hi:
                    f.write(json.dumps({"file": name, **x}) + "\n")


def committed(side, name, key):
    path = COMMITTED / side / f"{name}.jsonl"
    return next(r for r in lines(path) if r["key"] == key)


def many(case, out, base, fix, workers=4):
    repeats, extra, missions = CASES[case]
    out = Path(out).resolve()
    jobs = []
    for i, (name, key) in enumerate(missions):
        for side, tree in (("base", base), ("fix", fix)):
            for run in [*map(str, range(1, repeats + 1)), "untraced"]:
                path = out / f"{i}-{side}-{run}.jsonl"
                if path.exists():
                    raise SystemExit(f"{path} exists; give a new folder")
                flags = ((extra if side == "base" else [])
                         + (["--no-trace"] if run == "untraced" else []))
                jobs.append([sys.executable, __file__, "one", name, key, "--root", str(tree),
                             "--out", str(path), *flags])
    with ThreadPoolExecutor(workers) as pool:
        codes = list(pool.map(lambda j: subprocess.run(j, stdout=subprocess.DEVNULL,
                                                       stderr=subprocess.DEVNULL).returncode, jobs))
    if any(codes):
        raise SystemExit("failed:\n" + "\n".join(" ".join(j) for j, c in zip(jobs, codes) if c))
    found = []
    for i, (name, key) in enumerate(missions):
        said = {"key": key}
        for side in ("base", "fix"):
            plain = row_of(out / f"{i}-{side}-untraced.jsonl")
            traced = [out / f"{i}-{side}-{r}.jsonl" for r in range(1, repeats + 1)]
            was = committed(side, name, key)
            said[side] = {
                "traced_differs_from_untraced": sorted({f for p in traced
                                                        for f in differing(row_of(p), plain)}),
                "repeats_alike": all(lines(p)[:-1] == lines(traced[0])[:-1] for p in traced),
                "differs_from_committed": differing(plain, was),
                "error": plain.get("error")}
        a, b = (out / f"{i}-{side}-1.jsonl" for side in ("base", "fix"))
        said["base_to_fix"] = {f: [row_of(a).get(f), row_of(b).get(f)]
                               for f in differing(row_of(a), row_of(b))}
        parted = part(a, b)
        said["parted"] = {**parted, "moved": parted["moved"] and parted["moved"]["tick"]}
        found.append(said)
    (out / "summary.json").write_text(json.dumps(found, indent=1) + "\n")
    print(json.dumps(found, indent=1))


def diff(a, b, name):
    one_, two = ({r["key"]: r for r in lines(Path(d) / f"{name}.jsonl")} for d in (a, b))
    return {"n": [len(one_), len(two)],
            "only_one_side": sorted(one_.keys() ^ two.keys()),
            "errors": sorted(k for d in (one_, two) for k, r in d.items() if r.get("error")),
            "differ": {k: {f: [one_[k].get(f), two[k].get(f)] for f in fields}
                       for k in sorted(one_.keys() & two.keys())
                       if (fields := differing(one_[k], two[k]))}}


def main(argv):
    words, flags, rest = [], {}, iter(argv)
    for a in rest:
        if a == "--no-trace":
            flags[a] = True
        elif a.startswith("--"):
            flags[a] = next(rest)
        else:
            words.append(a)
    if words[:1] == ["one"] and len(words) == 3:
        ticks = flags.get("--ticks")
        return one(words[1], words[2], flags["--root"], flags["--out"],
                   still=flags.get("--end", "still") == "still", traced="--no-trace" not in flags,
                   ticks=None if ticks is None else int(ticks))
    if words[:1] == ["many"] and len(words) == 2:
        return many(words[1], flags["--out"], flags["--base"], flags["--fix"],
                    int(flags.get("--workers", 4)))
    if words[:1] == ["diff"] and len(words) == 4:
        return print(json.dumps(diff(*words[1:]), indent=1))
    if words[:1] == ["cited"] and len(words) > 2:
        return cited(words[1], words[2:], flags["--out"])
    if words[:1] == ["part"] and len(words) == 3:
        return print(json.dumps(part(words[1], words[2]), indent=1))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
