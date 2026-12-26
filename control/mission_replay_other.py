# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
mission_replay_other.py -- 3.373.F: a recorded mission's steps put to
ANOTHER policy.

    python -m control.mission_replay_other RECORDS --policy tiered|explore
        [--out counts.json] [--write DIR]

**The question.** At each `step` row the other policy is *put down there*: a
new mission of its own for the same target, with nothing in its memory, which
sees what the record holds of that place and commits its first choice. That is
the one question a record can answer. The other question, what the policy
would choose had it run the mission so far, stops at the first difference:
from there on it remembers a move the body never made, and `first_difference`
names that tick.

So an answer is a FIRST choice. It never stops at a target (an arrival takes
two frames), and it is not what the policy would do in the middle of its own
mission.

**No stand-in in silence.** A step is `answered` only when every input the
choice read is in the record, or follows from it by a rule in `translate`.
Otherwise its `missing` names what is not, and the choice beside it leans on
a stand-in. The rules, the bars and the counts are in
`docs/plans/ros-alignment/3.373-mission-recording.md`, "3.373.F part 2".

It is `control/mission_replay.py` with one step at a time: the same stand-ins
for the body, the world and nav2, the brain's own policy code, no robot opened,
no model called and nothing written in a record. The recorded choice is read
only after the other policy has answered every step.
"""

import argparse
import collections
import dataclasses
import functools
import hashlib
import json
import logging
import math
import sys
from concurrent.futures import Future
from pathlib import Path
from typing import Optional

from brain.perceive import ABSENT, DETECTED
from control import mission_replay as mr
from control.brain_server import _tiered_vision_fn

QUESTION = "put down here"
OTHERS = {"tiered": "explore", "explore": "tiered"}
SAME_PLACE_M = 0.01             # a map file read here holds what a read here gives
SNAPSHOT = "sensors/map-"       # the recorder's own maps, every 30 s
TARGET, SEARCH, OTHER, STOP = "to the target", "search", "other move", "stop"


# ---------- what the record holds for the other policy ----------

@functools.lru_cache(maxsize=64)
def _read(path: Path, name: str) -> dict:
    return mr._read_map(path, name)


def _in_view(policy: str, target: str, seen: list) -> bool:
    """As the policy asked reads a label: explore wants the target's own
    name, tiered any label that holds it."""
    if policy == "explore":
        return any(d.get("label") == target for d in seen)
    return any(target.strip().lower() in str(d.get("label") or "").lower() for d in seen)


def _detections(inputs: mr.Inputs) -> Optional[list]:
    """What was in view, or None when the row does not say. A tiered row keeps
    the nearest match and how many there were; explore takes the frame's first,
    so with two or more the row does not hold which."""
    if inputs.reads and "detections" in inputs.reads:
        return inputs.reads["detections"][0]
    p = inputs.perception or {}
    if p.get("status") == ABSENT and not p.get("candidates"):
        return []
    if p.get("status") == DETECTED and p.get("candidates") == 1 and p.get("bearing_deg") is not None:
        return [{"label": p.get("label"), "bearing_deg": p["bearing_deg"]}]
    return None


def _pose(record: mr.Record, i: int) -> Optional[dict]:
    """The pose as step `i` began. A tiered body moves by verbs alone, so it
    stands where the row before read it, after its move; before the first
    step, where the first map was read."""
    reads = record.steps[i].inputs.reads or {}
    if reads.get("pose"):
        return reads["pose"][0]
    if i:
        return ((record.steps[i - 1].inputs.reads_after or {}).get("pose") or [None])[-1]
    if record.maps and record.maps[0][0] <= record.steps[0].ended:
        pose = _read(record.path, record.maps[0][1]).get("pose") or {}
        if pose.get("usable"):
            return {k: pose.get(k) for k in ("x_m", "y_m", "heading_deg", "map_id", "frame_id")}
    return None


def _map(record: mr.Record, i: int, pose: Optional[dict]) -> Optional[str]:
    """The map a policy standing here would have read: the row's own, else the
    recorder's last snapshot, when it was read from this same place. A map
    grows as it is read, so one read elsewhere is not this step's."""
    reads = record.steps[i].inputs.reads or {}
    if reads.get("map"):
        return reads["map"][0] if isinstance(reads["map"][0], str) else None
    got = mr._latest(record.maps, record.steps[i].began if i else record.steps[0].ended)
    if got is None or pose is None:
        return None
    at = _read(record.path, got[1]).get("pose") or {}
    near = at.get("usable") and math.dist((at["x_m"], at["y_m"]),
                                          (pose["x_m"], pose["y_m"])) <= SAME_PLACE_M
    return got[1] if near else None


def translate(record: mr.Record, i: int, policy: str) -> mr.Record:
    """Step `i` alone, as a one-step record of `policy`, holding what the
    recorded row gives that policy. What it does not give is absent, so the
    read that wants it names it. The recorded choice, its reply and its goals
    are left out: the one-step record cannot show them."""
    step = record.steps[i]
    now, reads = step.inputs, {}
    seen = _detections(now)
    if seen is not None:
        reads["detections"] = [seen]
    scan = (now.reads or {}).get("scan")
    if not scan and policy == "tiered":     # the tier's own is cast short of a farther target
        scan = (now.reads or {}).get("tier_scan")
    if scan:
        reads["scan"] = scan[:1]
    if policy == "explore":
        pose = _pose(record, i)
        if pose is not None:
            reads["pose"] = [pose]
        name = _map(record, i, pose)
        if name is not None:
            reads["map"] = [name]
        # The simulated body's grid says nothing else explore reads: every
        # explore row of 3.373.F's records holds the pan alone.
        reads["grid"] = [{"pan_deg": now.pan_deg}]
        if now.odometry_kept:
            reads["odometry"] = [now.odometry]
    one = mr.Step(
        inputs=dataclasses.replace(
            now, perception=None, landed=None, identity=None, cloud_landed=False, reads=reads,
            reads_after={}, scene={k: None for k in now.scene}, scene_dropped=False),
        began=step.began, ended=step.ended, executed=True, detail=None, reply_kind="accepted")
    return mr.Record(path=record.path, meta={**record.meta, "policy": policy}, events=[[]],
                     steps=[one], scans=record.scans)


# ---------- the other policy, for one step ----------

class Asked:
    """The tier's worker. A question it puts is out when the choice is made,
    as live, so its answer is no input of this step; nothing ever answers."""

    def __init__(self):
        self.questions = 0

    def submit(self, job, *args) -> Future:
        self.questions += 1
        return Future()

    def land(self) -> None:
        pass

    drop = land

    def shutdown(self, *a, **k) -> None:
        pass


class SensorWords(list):
    """The objects the sensors name, which a tiered row does not hold. Explore
    reads them on a first choice only when it stands at the target."""

    def __init__(self, stage: mr.Stage):
        super().__init__()
        self.stage = stage

    def __iter__(self):
        if not self.stage.acted:
            self.stage.need(mr.M_SCENE)
        return super().__iter__()


class OtherReads(mr.ReplayReads):
    """The other policy reads a thing more or less often on a tick than the
    recorded one did. One tick is one moment: every read of a field gets the
    row's first value, and only a field the row lacks is named."""

    def _next(self, field: str, way: Optional[str] = None) -> Optional[tuple]:
        got = self.stage.step.inputs.reads.get("scan" if field == "tier_scan" else field)
        return (got[0],) if got else None

    def _given(self, field: str, v):
        if field == "map" and isinstance(v, str) and v.startswith(SNAPSHOT):
            return dict(_read(self.stage.record.path, v)["map"])
        return super()._given(field, v)


class OtherReplay(mr.Replay):
    """A new mission of the other policy, over `translate`'s one step."""

    def __init__(self, one: mr.Record):
        super().__init__(one)
        if self.runner.explores:
            self.runner.vision_fn = lambda frame: {"important_objects": SensorWords(self.stage)}

    def _reader(self, navigator):
        return OtherReads(self.stage, navigator)

    def _tier(self, meta: dict, config: dict):
        if not config.get("tier_async_cloud"):
            raise mr.Unsupported("tier_async_cloud off: the first choice waits for a model's answer")

        def no_model(frame, *a, **k):
            self.stage.need(mr.M_CLOUD)
            raise mr.CloudUnavailable("a replay asks no model")
        # Its perception is the brain's own for a simulated camera: it reads
        # the frame's detections, which `ReplayBody` gives from the row.
        vision = _tiered_vision_fn(meta["target_object"], no_model, config, simulated=True,
                                   confirm_vision_fn=no_model)
        self.questions = vision._executor = Asked()
        return vision

    def answer(self) -> dict:
        (choice, missing), = self.run()
        if "detections" not in self.record.steps[0].inputs.reads:
            missing = sorted({*missing, mr.M_DETECTIONS})       # the tier's perception was blind
        kind = kind_of(choice)
        if not self.runner.explores and self.agent.history:
            nav = self.agent.history[-1].scene.get("_navigate") or {}
            kind = TARGET if nav.get("target_visible") else kind
        elif self.runner.explores and _glimpsed(self.agent.events):
            kind = TARGET
        return {"other": list(choice), "other_kind": kind, "missing": missing,
                "answered": not missing and choice[0] != "error"}


def check(record: mr.Record, policy: str) -> None:
    """Refuse a record the other policy cannot be put to at all."""
    if policy not in mr.REPLAYS:
        raise mr.Unsupported(f"no replay for policy {policy!r}")
    if policy == record.meta.get("policy"):
        raise mr.Unsupported(f"the record's own policy is {policy!r}: that is control.mission_replay")
    if not record.meta.get("target_object"):
        raise mr.Unsupported("a survey has no target, and only finds are put to another policy")
    if any(s.inputs.reads is None for s in record.steps):
        raise mr.Unsupported("a record from before 3.373.L does not hold what its policy read")
    sources = {((r.get("tier") or {}).get("models") or {}).get("detector") for r in record.rows}
    if record.policy == "tiered" and sources != {"sim ground truth"}:
        raise mr.Unsupported(f"its detector was {sorted(map(str, sources))}, not the simulator's own")
    mr.Replay(record)                   # everything its own replay refuses


# ---------- the recorded choice, and the comparison ----------

def kind_of(choice: tuple, goal: Optional[str] = None) -> str:
    """What a choice is for. `goal`: the kind of the goal it waits on."""
    if choice[0] == "goal":
        goal = choice[1]
    elif choice[0] == "stop" or choice[:2] == ("verb", "STOP"):
        return STOP
    elif choice[0] == "verb":
        return SEARCH if len(choice) == 3 and choice[1] in ("LEFT", "RIGHT", "FORWARD") else OTHER
    return TARGET if goal == "approach" else SEARCH if goal else OTHER


def _glimpsed(events) -> bool:
    """Explore saw the target with the camera panned, and centers it to turn
    the body there: a move at the target, though it reads as a look."""
    return any(e["event"] == "glimpse" for e in events)


def recorded_kinds(record: mr.Record) -> list:
    """[(choice, kind)] of the recorded mission, read after the replay."""
    out, live = [], None
    for i, (row, events) in enumerate(zip(record.rows, record.events)):
        choice = mr.recorded_choice(record, i)
        for e in events:
            if e["event"] == "goal_sent":
                live = e["kind"]
        kind = kind_of(choice, live)
        if record.policy == "tiered" and kind != STOP and row.get("target_visible"):
            kind = TARGET
        elif record.policy == "explore" and choice[0] == "verb":
            kind = TARGET if _glimpsed(events) else OTHER       # its looks, turns and escapes
        out.append((choice, kind))
    return out


def replay_other(record: mr.Record, policy: str) -> dict:
    """Every step of one mission put to `policy`, then the comparison."""
    check(record, policy)
    ones = [translate(record, i, policy) for i in range(len(record.steps))]
    got = [OtherReplay(one).answer() for one in ones]
    target, steps, first = record.meta["target_object"], [], None
    for i, (one, ans, (choice, kind)) in enumerate(zip(ones, got, recorded_kinds(record))):
        reads, tick = one.steps[0].inputs.reads, record.steps[i].inputs.tick
        seen = reads.get("detections")
        if first is None and not mr.same_choice(choice, tuple(ans["other"])):
            first = tick
        steps.append({"tick": tick, "recorded": list(choice), "recorded_kind": kind, **ans,
                      "in_view": None if seen is None else _in_view(policy, target, seen[0] or []),
                      "place": _place(record, i, reads)})
    return {"record": record.path.name, "question": QUESTION, "policy": policy,
            "recorded_policy": record.policy, "body": record.meta.get("body"),
            "revision": record.revision, "first_difference": first, "steps": steps}


def _place(record: mr.Record, i: int, reads: dict) -> str:
    """Steps from one spot, facing one way, on one map, with the same things
    in view are one situation, asked again: a record that spins on the spot
    has many steps and few of these."""
    pose, name = _pose(record, i) or {}, (reads.get("map") or [None])[0]
    kept = _read(record.path, name) if name else {}
    kept = kept.get("map") or kept
    seen = [(d.get("label"), round(d["bearing_deg"])) for d in (reads.get("detections") or [None])[0] or ()
            if d.get("bearing_deg") is not None]
    at = [round(pose[k] / 0.05) for k in ("x_m", "y_m") if pose.get(k) is not None]
    way = [round(pose["heading_deg"] % 360 / 5) % 72] if pose.get("heading_deg") is not None else []
    key = [at, way, kept.get("map_id"), kept.get("map_version"), seen]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]


def summarize(replays: list) -> dict:
    """Counts over some missions' steps. A share is over answered steps."""
    steps = [dict(s, m=k) for k, r in enumerate(replays) for s in r["steps"]]
    ok = [s for s in steps if s["answered"]]

    def table(of: list) -> dict:
        c = collections.Counter(f"{s['recorded_kind']} -> {s['other_kind']}" for s in of)
        return dict(c.most_common())
    lacking = collections.Counter(" + ".join(s["missing"]) for s in steps if s["missing"])
    view = [s for s in ok if s["in_view"]]
    first = collections.Counter(mr.label(tuple(s["other"])) for s in ok)
    return {"missions": len(replays), "steps": len(steps), "answered": len(ok),
            "answered_share": round(len(ok) / len(steps), 4) if steps else None,
            "situations": len({(s["m"], s["place"]) for s in ok}),
            "lacking": dict(lacking.most_common()),
            "in_view": sum(bool(s["in_view"]) for s in steps), "in_view_answered": len(view),
            "in_view_situations": len({(s["m"], s["place"]) for s in view}),
            "same_kind": sum(s["recorded_kind"] == s["other_kind"] for s in ok),
            "kinds": table(ok), "kinds_in_view": table(view), "choices": dict(first.most_common())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A recorded mission's steps put to another policy.")
    ap.add_argument("records", help="a directory of mission records, or one record")
    ap.add_argument("--policy", required=True, choices=mr.REPLAYS, help="the other policy")
    ap.add_argument("--out", help="write the counts here (JSON)")
    ap.add_argument("--write", help="write replay-<policy>.json a record under this directory")
    ap.add_argument("--held", action="store_true",
                    help="only count what is held: no choice is printed or written")
    args = ap.parse_args(argv)
    root = Path(args.records)
    alone = (root / "meta.json").exists()
    dirs = [root] if alone else sorted(d for d in root.iterdir() if (d / "meta.json").exists())
    outs = [Path(args.out)] if args.out else []
    outs += [Path(args.write) / d.name for d in dirs] if args.write else []
    if any(o.resolve().is_relative_to(d.resolve()) for o in outs for d in dirs):
        ap.error("nothing is written inside a record")
    if args.held and args.write:
        ap.error("--held writes no choice")
    quiet = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        return _run(args, dirs, alone)
    finally:
        logging.disable(quiet)


HELD = ("missions", "steps", "answered", "answered_share", "situations", "lacking",
        "in_view", "in_view_answered", "in_view_situations")


def _run(args, dirs: list, alone: bool) -> int:
    replays, refused, rows = [], [], []
    for d in dirs:
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            if not alone and (meta.get("policy") == args.policy or meta.get("kind") != "find"):
                continue                    # its own policy's, or a survey
            got = replay_other(mr.load_record(d), args.policy)
        except Exception as e:  # noqa: BLE001 -- Unsupported, a cut row, a lost file: listed
            refused.append({"record": d.name, "why": f"{type(e).__name__}: {e}"})
            print(f"  - {d.name}: not replayed, {type(e).__name__}: {e}", flush=True)
            continue
        replays.append(got)
        s = summarize([got])
        rows.append({"mission": len(rows), "first_difference": got["first_difference"],
                     **{k: s[k] for k in (HELD[1:] if args.held else s) if k != "missions"}})
        print(f"{len(replays):3d} {s['steps']:5d} steps, {s['answered']} answered in "
              f"{s['situations']} situations, target in view on {s['in_view_answered']} of them",
              flush=True)
        if args.write:
            out = Path(args.write) / d.name
            out.mkdir(parents=True, exist_ok=True)
            (out / f"replay-{args.policy}.json").write_text(json.dumps(got) + "\n")
    total = summarize(replays)
    if args.held:
        total = {k: total[k] for k in HELD}
        rows = [{k: v for k, v in r.items() if k != "first_difference"} for r in rows]
    result = {"question": QUESTION, "policy": args.policy, "refused": refused, "total": total,
              "by_mission": rows}
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"refused": refused, "total": total}, indent=1))
    return 1 if refused or not replays else 0


if __name__ == "__main__":
    sys.exit(main())
