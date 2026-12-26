# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
mission_replay.py -- 3.373.F: a recorded mission's steps, played again
through the policy's own code.

    python -m control.mission_replay RECORDS_DIR [--out counts.json] [--write DIR]

Each `step` row's inputs go to the real policy (the brain's own
`_tiered_vision_fn`, and `MissionRunner`'s agent), which commits a choice.
Only then does it get the recorded reply. The body, the world, nav2 and the
models here answer from the record: no robot is opened, no model is called,
and the record is never written (`--write` puts `replay-<policy>.json` where
the caller says, never inside a record).

**What the policy may see is a fixed list** (`Inputs.of`). The recorded
action, turn size, reasoning, `safest_direction` and `_navigate` are not on
it; `recorded_choice` reads them, and only `replay_record` calls it, after
the last step has been replayed.

**An input the record does not hold is named, never hidden.** The stand-in
that answers for it notes the input's name on the step (`missing`), and a
step with any name there does not count as reproduced, equal or not. The
counting rules and the table of inputs are in
`docs/plans/ros-alignment/3.373-mission-recording.md`, "3.373.F", written
before any score.

To replay under a record's own revision, run this file with PYTHONPATH at a
copy of that tree (`git archive`) and `python -P`: `brain/`, `world/`,
`robot/` and the rest of `control/` then come from the copy.
"""

import argparse
import bisect
import collections
import json
import logging
import math
import re
import statistics
import sys
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from brain.local_vlm import LocalVLMAbsent
from brain.navigate import CloudUnavailable
from brain.perceive import (ABSENT, DETECTED, Box, Candidate, Detection, Perception)
from control import mission_policies
from control.brain_server import _tiered_vision_fn
from control.mission_runner import MissionRunner
try:                                # 3.373.L; a revision before it has none
    from control.stream_recorder import TickReads, unpack_map
except ImportError:                 # and no record of its own needs one
    TickReads, unpack_map = object, None
from robot.interface import Preempted, RobotInterface
from robot.motion import SafetyViolation
from world.interface import WorldInterface, unusable_map, unusable_pose

logger = logging.getLogger(__name__)

REPLAYS = ("tiered", "explore")     # the policies C1 recorded
C4_BAR = 0.95
GOAL_MATCH_M = 0.05                 # one map cell (the rule, written first)
OWN_PLACE_M = 0.1                   # nav2 gives a goal back a little moved, and events round it
POSE_FRESH_S = 1.0                  # a pose this near in time is the tick's own
SCAN_FRESH_S = 1.0                  # 2 Hz: a scan further off is not this tick's
NAV2_ENDS = ("succeeded", "aborted", "canceled", "rejected")
# Settings whose inputs a C1 record does not carry at all: refused, not guessed.
UNSUPPORTED = {"explore_ask": (False,), "planner": ("off",), "find_room_labels": ("off",),
               "find_prior_source": ("off",), "stairs_watch": ("off",),
               "explore_hazards": ("off", "depth"), "explore_floor_range": ("off",),
               "arrival_low_target": ("off",), "tier_local_direction": (False,)}

# The brain's config, as `MissionRunner` takes it.
RUNNER_KEYS = ("min_distance_cm", "vision_timeout_s", "arrival_confirm_timeout_s",
               "max_vision_failures", "stuck_after", "boxed_in_s", "explore_goal_policy",
               "explore_hazards", "explore_drops", "explore_felt", "explore_held", "explore_climb",
               "explore_held_keep", "room_label_mode", "room_label_doors")

# The names a step's `missing` may hold.
M_DETECTIONS = "detections"         # is the target in view, and where
M_GOAL = "nav2 goal state"
M_POSE = "pose"
M_CLEARANCE = "clearance"
M_SCAN = "scan"
M_CLOUD = "cloud answer"
M_IDENTITY = "identity answer"
M_LOCAL = "local answer"
M_MAP = "map"
M_PERCEPTION = "perception"
M_REPLY = "nav2 reply"
M_ODOMETRY = "odometry"             # 3.373.L's records only: an older one never had it named
M_GRID = "depth grid"
M_WHEELS = "wheel state"
M_SCENE = "scene"                   # dropped from a row that was too large
# 3.373.L: the row's fields, and the name each is missing under. The tier's own
# scan and the clock choose nothing a stand-in cannot: not named.
READ_NAMES = {"pose": M_POSE, "map": M_MAP, "goal": M_GOAL, "scan": M_SCAN,
              "clearance": M_CLEARANCE, "grid": M_GRID, "odometry": M_ODOMETRY,
              "wheels": M_WHEELS,
              "detections": M_DETECTIONS}

_STOPPED_DEG = re.compile(r"Blocked (LEFT|RIGHT): stopped after ([0-9.]+) ?deg")


# ---------- the record ----------

@dataclass
class Inputs:
    """What the policy may see of one step row."""

    tick: int
    pan_deg: float
    tilt_deg: float
    captured_at: Optional[float]
    metadata: Optional[dict]
    perception: Optional[dict]
    landed: Optional[dict]
    identity: Optional[dict]
    odometry: Optional[dict]        # 3.373.I; None: read and unusable
    odometry_kept: bool             # False in an older record, which has no such field
    cloud_landed: bool              # a cloud answer landed on this row
    scene: dict
    scene_dropped: bool
    reads: Optional[dict]           # 3.373.L: what the policy read; None in an older record
    reads_after: dict               # and what it read once its choice was made

    @classmethod
    def of(cls, row: dict) -> "Inputs":
        scene = row.get("scene") or {}
        return cls(tick=row["tick"], pan_deg=row.get("pan_deg") or 0.0,
                   tilt_deg=row.get("tilt_deg") or 0.0, captured_at=row.get("captured_at"),
                   metadata=row.get("frame_meta"), perception=row.get("perception"),
                   landed=(row.get("tier") or {}).get("local_landed"),
                   identity=(row.get("arrival") or {}).get("identity"),
                   odometry=row.get("odometry"), odometry_kept="odometry" in row,
                   cloud_landed=bool((row.get("tier") or {}).get("cloud_landed")),
                   scene_dropped=bool(row.get("scene_dropped")), reads=row.get("inputs"), reads_after=row.get("inputs_after") or {},
                   scene={k: scene.get(k) for k in ("obstacles_ahead", "free_space",
                                                    "doorway_visible", "important_objects")})


@dataclass
class Step:
    """One step row: its inputs, the reply that followed, and the times."""

    inputs: Inputs
    began: float                    # the row before it: when this tick began
    ended: float                    # its own row, after the move
    executed: bool
    detail: object
    reply_kind: Optional[str] = None        # explore: how nav2 answered a goal
    reply_reason: Optional[str] = None
    nav_live: bool = False          # a goal the record had live as the tick began
    nav_end: Optional[str] = None   # nav2's own terminal state, read on this tick
    pose: Optional[dict] = None     # a pose stamped on this tick, before any move
    nav_goal: Optional[tuple] = None        # the mission's last goal as the tick began


@dataclass
class Record:
    path: Path
    meta: dict
    rows: list = field(default_factory=list)        # step rows, for the comparison only
    events: list = field(default_factory=list)      # each step's explore events
    steps: list = field(default_factory=list)
    poses: list = field(default_factory=list)       # (wall, pose), in time order
    maps: list = field(default_factory=list)        # (wall, file)
    scans: list = field(default_factory=list)       # (wall, row)

    @property
    def policy(self) -> str:
        return self.meta["policy"]

    @property
    def revision(self) -> Optional[str]:
        return (self.meta.get("identity") or {}).get("git_revision")


def _lines(path: Path) -> list:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def load_record(path) -> Record:
    """A record's rows as steps. Opens every file for reading only."""
    path = Path(path)
    rec = Record(path=path, meta=json.loads((path / "meta.json").read_text(encoding="utf-8")))
    last_t = None
    for row in _lines(path / "trace.jsonl"):
        kind = row.get("kind")
        if last_t is None:
            last_t = row["t"]
        if kind == "step":
            rec.rows.append(row)
            rec.events.append([])
            rec.steps.append(Step(inputs=Inputs.of(row), began=last_t, ended=row["t"],
                                  executed=bool(row.get("executed")), detail=row.get("detail")))
            last_t = row["t"]
        elif kind == "explore" and rec.events:
            rec.events[-1].append(row["event"])
        elif kind == "map":
            rec.maps.append((row["t"], row["file"]))
    # An event's `t` is the runner's clock; the trace's is the wall's.
    offsets = [rec.rows[i]["t"] - e["t"] for i, evs in enumerate(rec.events) for e in evs if "t" in e]
    offset = statistics.median(offsets) if offsets else 0.0
    live, sent = False, None
    for step, evs in zip(rec.steps, rec.events):
        step.nav_live, step.nav_goal = live, sent
        for e in evs:
            if e.get("pose"):
                x, y, h = e["pose"]
                pose = {"x_m": x, "y_m": y, "heading_deg": h}
                rec.poses.append((e["t"] + offset, pose))
                if step.pose is None and e["event"] not in ("verb", "creep"):
                    step.pose = pose
            if e["event"] == "goal_ended":
                live = False
                if e.get("state") in NAV2_ENDS:
                    step.nav_end = e["state"]
            elif e["event"] == "goal_sent":
                live, step.reply_kind = True, "accepted"
                sent = tuple(e["goal"])
            elif e["event"] == "goal_refused":
                step.reply_kind, step.reply_reason = "refused", e.get("reason")
    for wall, name in rec.maps:
        pose = (_read_map(path, name).get("pose") or {})
        if pose.get("usable"):
            rec.poses.append((wall, {k: pose[k] for k in ("x_m", "y_m", "heading_deg")}))
    rec.poses.sort(key=lambda p: p[0])
    rec.scans = [(r["wall"], r) for r in _lines(path / "sensors" / "scan.jsonl")]
    return rec


def _read_map(path: Path, name: str) -> dict:
    return json.loads((path / name).read_text(encoding="utf-8"))


def _nearest(items: list, wall: float):
    """The (wall, thing) nearest in time, or None."""
    if not items:
        return None
    i = bisect.bisect_left(items, wall, key=lambda p: p[0])
    return min(items[max(0, i - 1):i + 1], key=lambda p: abs(p[0] - wall))


def _latest(items: list, wall: float):
    """The last (wall, thing) at or before `wall`, or None."""
    i = bisect.bisect_right(items, wall, key=lambda p: p[0])
    return items[i - 1] if i else None


def pose_at(poses: list, wall: float) -> tuple:
    """(the pose at `wall`, seconds to the nearest recorded one). Between two
    recorded poses, a straight line in time: a stand-in."""
    if not poses:
        return None, math.inf
    gap = abs(_nearest(poses, wall)[0] - wall)
    i = bisect.bisect_right(poses, wall, key=lambda p: p[0])
    if i == 0:
        return poses[0][1], gap
    if i == len(poses):
        return poses[-1][1], gap
    (t0, a), (t1, b) = poses[i - 1], poses[i]
    k = (wall - t0) / (t1 - t0) if t1 > t0 else 0.0
    turn = (b["heading_deg"] - a["heading_deg"] + 180.0) % 360.0 - 180.0
    return {"x_m": a["x_m"] + k * (b["x_m"] - a["x_m"]),
            "y_m": a["y_m"] + k * (b["y_m"] - a["y_m"]),
            "heading_deg": (a["heading_deg"] + k * turn) % 360.0}, gap


# ---------- the stand-ins ----------

class Stage:
    """Where the replay is: the step being played, the clock, and the inputs
    it asked for that the record does not hold."""

    def __init__(self, record: Record, strict: bool = False):
        self.record, self.strict = record, strict
        self.step_m = 0.0           # the body's FORWARD step, once there is a body
        self.lookup = _latest if strict else _nearest
        self.i = -1
        self.acted = False
        self.missing: set = set()
        self.unanswered: set = set()    # an answer never given: every later step lacks it
        self.answer_from: Optional[int] = None  # the row a local answer is read from, if not this one
        self.unmatched = 0              # recorded answers with no open question
        self.heading: Optional[float] = None
        self.distance_m = 0.0

    @property
    def step(self) -> Step:
        return self.record.steps[self.i]

    def enter(self, i: int) -> None:
        self.i, self.acted, self.missing = i, False, set(self.unanswered)
        odo = self.step.inputs.odometry
        if odo and odo.get("heading_deg") is not None:
            self.heading = float(odo["heading_deg"])
            self.distance_m = float(odo.get("distance_m") or 0.0)

    def clock(self) -> float:
        """The runner's clock; it reads one before the first step too."""
        if self.i < 0:
            return 0.0
        return self.step.ended if self.acted else self.step.began

    def need(self, name: str) -> None:
        self.missing.add(name)

    def lack(self, name: str) -> None:
        """This step and every later one."""
        self.missing.add(name)
        self.unanswered.add(name)

    def leave(self) -> None:
        """The body's odometry after this step, from its own reply."""
        d = self.step.detail
        if isinstance(d, dict):
            if d.get("heading_deg") is not None:
                self.heading = float(d["heading_deg"])
            elif d.get("turned_deg") is not None and self.heading is not None:
                self.heading += float(d["turned_deg"])
            if d.get("moved_m") is not None:
                self.distance_m += abs(float(d["moved_m"]))
            elif d.get("moved") is not None:
                self.distance_m += abs(float(d["moved"])) * self.step_m
        elif isinstance(d, str) and self.heading is not None:
            m = _STOPPED_DEG.match(d)
            if m:
                self.heading += float(m.group(2)) * (1 if m.group(1) == "RIGHT" else -1)


class ReplayBody(RobotInterface):
    """The body: every reading from the record, no motion of its own."""

    def __init__(self, stage: Stage):
        self.stage = stage

    def _moved(self, *a, **k):
        raise RuntimeError("a replay moves nothing: verbs end at ReplaySafety")

    drive_forward = reverse = turn_left = turn_right = _moved
    look_left = look_right = look_center = _moved

    def stop(self) -> dict:
        return {"action": "stop"}

    def get_distance(self) -> float:
        self.stage.need(M_CLEARANCE)
        return math.inf

    def get_camera_frame(self) -> dict:
        s = self.stage.step.inputs
        seen = ((s.reads or {}).get("detections") or [None])[0]
        return {"pan_deg": s.pan_deg, "tilt_deg": s.tilt_deg, "captured_at": s.captured_at,
                "metadata": dict(s.metadata or {}),
                **({} if seen is None else {"detections": [dict(d) for d in seen]})}

    def get_depth_grid(self) -> dict:
        # The pan is recorded; the zones and the drop reading are not.
        return {**super().get_depth_grid(), "pan_deg": self.stage.step.inputs.pan_deg}

    def get_odometry(self) -> dict:
        if self.stage.record.policy != "tiered":
            return super().get_odometry()
        now = self.stage.step.inputs
        if now.odometry_kept and not now.odometry:
            return super().get_odometry()       # what the tick was told: unusable
        # Before the first turn's reply the heading is not known: 0 would be a
        # made-up number, and None is what a body with no heading says.
        return {"usable": True, "distance_m": self.stage.distance_m,
                "heading_deg": self.stage.heading}

    def get_scan(self, max_range_m: Optional[float] = None) -> dict:
        got = self.stage.lookup(self.stage.record.scans, self.stage.step.began)
        if got is None or abs(got[0] - self.stage.step.began) > SCAN_FRESH_S:
            self.stage.need(M_SCAN)
            return super().get_scan(max_range_m)
        row = got[1]
        if not row.get("usable"):
            return super().get_scan(max_range_m)
        return {"usable": True, "angle_min_deg": row["a0"], "angle_increment_deg": row["da"],
                "ranges_m": row["r"]}


class ReplaySafety:
    """Where a verb ends: the policy has committed, so the recorded reply is
    given. Clearances are not in the record: noted, and read as "nothing in
    range" (3.373.L's records hold them: `ReplayReads` answers first). Put on the agent's own controller (`fit`), whose other methods and
    settings stay: `robot.safety` is brain/agent.py's to import, not control/'s."""

    def __init__(self, stage: Stage):
        self.stage = stage
        self.verb: Optional[tuple] = None

    def fit(self, controller) -> None:
        for name in ("check_and_execute", "forward_clearance", "reverse_clearance"):
            if not callable(getattr(type(controller), name, None)):
                raise AttributeError(f"the agent's controller has no {name}")
            setattr(controller, name, getattr(self, name))

    def check_and_execute(self, action: str, **kwargs) -> dict:
        self.verb = (action, kwargs)
        self.stage.acted = True
        step = self.stage.step
        if isinstance(step.detail, str) and not step.executed:
            if " waits: the mission's own goal" in step.detail:
                raise Preempted("a nav2 goal is active")
            raise SafetyViolation(step.detail)
        return dict(step.detail) if isinstance(step.detail, dict) else {"action": action.lower()}

    def forward_clearance(self, grid: Optional[dict] = None) -> tuple:
        self.stage.need(M_CLEARANCE)
        return None, "not recorded"

    def reverse_clearance(self) -> tuple:
        self.stage.need(M_CLEARANCE)
        return None, "not recorded"


class ReplayWorld(WorldInterface):
    def __init__(self, stage: Stage):
        self.stage = stage
        self._maps: dict = {}

    def _file(self) -> Optional[dict]:
        got = self.stage.lookup(self.stage.record.maps, self.stage.step.began)
        if got is None:
            return None
        name = got[1]
        if name not in self._maps:
            self._maps[name] = _read_map(self.stage.record.path, name)
        return self._maps[name]

    def get_map(self) -> dict:
        got = self._file()
        if got is None and not self.stage.acted:
            self.stage.need(M_MAP)
        return dict(got["map"]) if got and got.get("map") else unusable_map()

    def get_pose(self) -> dict:
        step = self.stage.step
        poses, now = self.stage.record.poses, self.stage.clock()
        if self.stage.strict:
            got = _latest(poses, now)
            pose, gap = (got[1], abs(now - got[0])) if got else (None, math.inf)
        elif step.pose is not None and not self.stage.acted:
            pose, gap = step.pose, 0.0
        else:
            pose, gap = pose_at(poses, now)
        got = self._file()
        unknown = pose is None or got is None
        # Read after the move, for the agent's memory: no input of this choice.
        if not self.stage.acted and (unknown or (step.nav_live and gap > POSE_FRESH_S)):
            self.stage.need(M_POSE)
        if unknown:
            return unusable_pose()
        ids = got.get("pose") or {}
        return {"usable": True, **pose, "map_id": ids.get("map_id"), "frame_id": ids.get("frame_id")}


class ReplayNavigator:
    """nav2 from what explore wrote about it. A goal is taken when the
    record's was taken on this tick or was live; its end is nav2's own state
    from explore's `goal_ended`. All of it a stand-in (M_GOAL)."""

    def __init__(self, stage: Stage):
        self.stage = stage
        self.own: Optional[tuple] = None
        self.agent = None               # explore, once it is built
        self._marks_before = 0

    def set_goal(self, x_m: float, y_m: float) -> dict:
        step = self.stage.step
        self.stage.acted = True
        if step.reply_kind == "refused":
            return {"accepted": False, "reason": step.reply_reason}
        if step.reply_kind != "accepted" and not step.nav_live:
            self.stage.need(M_REPLY)
            return {"accepted": False, "reason": "not_recorded"}
        self.own = (x_m, y_m)
        return {"accepted": True, "goal_id": f"replay-{step.inputs.tick}"}

    def get_goal(self) -> dict:
        if self.own is None:
            return {"goal": None}
        self.stage.need(M_GOAL)
        step = self.stage.step
        state = step.nav_end or ("active" if step.nav_live else "aborted")
        x, y = self.own
        if state in NAV2_ENDS:
            self.own = None
        return {"goal": {"x_m": x, "y_m": y, "state": state}}

    def cancel_goal(self) -> dict:
        self.own = None
        return {"cancelled": True}

    def set_hazards(self, spots: list, map_id=None) -> dict:
        """3.373.L: the mission's answer to this post. Explore writes a
        refusal, once; without one on this row the post was taken, or had
        been refused before. A tick can post twice: a felt mark writes `felt`
        and then posts, so the marks before the refusal say which post it was.
        A record with no reads keeps 3.373.F's answer."""
        if self.stage.step.inputs.reads is None:
            return {"accepted": False, "reason": "unsupported"}
        marks = 0
        for e in self.stage.record.events[self.stage.i]:
            marks += e["event"] == "felt"
            if e["event"] == "hazard_nav_refused" and marks == self._marks() - self._marks_before:
                return {"accepted": False, "reason": e.get("reason")}
        return {"accepted": True}

    def _marks(self) -> int:
        return getattr(self.agent, "felt_events", 0)

    def begin(self) -> None:
        """A tick starts: its felt marks are counted from here."""
        self._marks_before = self._marks()


class ReplayReads(TickReads):
    """3.373.L's record: every read the policy makes takes the next value the
    mission's policy got from the same call, before the choice or after it.
    A read past the end of the list gets its last value again, and is named:
    the record does not hold that one. A field the row lacks is named, and the
    stand-in below it answers."""

    def __init__(self, stage: Stage, navigator: ReplayNavigator):
        super().__init__()
        self.stage, self.navigator = stage, navigator
        self._at: dict = {}
        self._maps: dict = {}
        self._clock: Optional[float] = None

    def begin(self) -> None:
        super().begin()
        self._at = {}

    def chosen(self) -> None:
        if self.listening():
            self._acted = self.stage.acted = True

    def detections(self, frame: dict) -> None:
        if self.listening() and "detections" not in self.stage.step.inputs.reads:
            self.stage.need(M_DETECTIONS)

    def tier_reader(self, fn):
        def read():
            got = self._next("tier_scan")
            return fn() if got is None else self._given("tier_scan", got[0])
        return read

    def _next(self, field: str, way: Optional[str] = None) -> Optional[tuple]:
        """(the value,), or None when this row holds none."""
        now = self.stage.step.inputs
        phases = [now.reads, now.reads_after]
        phase = int(self._acted)

        def values(p):
            return [v for v in phases[p].get(field) or ()
                    if way is None or v.get("way") == way]
        mine = values(phase)
        if mine:
            i = self._at[phase, field, way] = self._at.get((phase, field, way), -1) + 1
            if i >= len(mine):
                self._name(field)
            return (mine[min(i, len(mine) - 1)],)
        return None

    def _name(self, field: str) -> None:
        # After the choice only a clearance steers what is queued next, as
        # before 3.373.L (`ReplaySafety`); the rest are the memory's.
        if field in READ_NAMES and (not self._acted or field == "clearance"):
            self.stage.need(READ_NAMES[field])

    def _read(self, field: str, call, way: Optional[str]):
        got = self._next(field, way)
        if field == "clock":
            self._clock = got[0] if got else self._clock
            return call() if self._clock is None else self._clock
        if got is None or (field == "map" and isinstance(got[0], dict)):    # {"not_filed": why}
            self._name(field)
            self._inside += 1
            try:
                return call()
            finally:
                self._inside -= 1
        return self._given(field, got[0])

    def _given(self, field: str, v):
        """The recorded value in the shape its call returns. None: asked for
        and not received, given back as the call failing or saying unusable."""
        if field == "pose":
            return unusable_pose() if v is None else {"usable": True, **v}
        if field == "map":
            if v is None:
                return unusable_map()
            if v not in self._maps:
                self._maps[v] = unpack_map(_read_map(self.stage.record.path, v))
            return dict(self._maps[v])
        if field in ("scan", "tier_scan"):
            return ({"usable": False, "ranges_m": []} if v is None else
                    {"usable": True, "angle_min_deg": v["a0"], "angle_increment_deg": v["da"],
                     "ranges_m": v["r"]})
        if field == "wheels":
            return {"usable": False} if v is None else {
                "usable": True, **{k: {"velocity_rad_s": v[k]} for k in ("left", "right")}}
        if field == "odometry":
            return {"usable": False} if v is None else {"usable": True, **v}
        if v is None or (field == "clearance" and v["source"] is None):
            raise ConnectionError(f"the record says the {field} was not answered")
        if field == "clearance":
            return v["cm"], v["source"]
        if field == "grid":
            return dict(v)
        return self._goal(v)

    def _goal(self, v: dict) -> dict:
        """nav2's reply. The mission's own goal is given at the replay's own
        goal's place: a cell off, it would read as someone else's."""
        g = {k: v[k] for k in ("state", "x_m", "y_m") if v.get(k) is not None}
        theirs, own = self.stage.step.nav_goal, self.navigator.own
        if theirs and "x_m" in g and math.dist(theirs, (g["x_m"], g["y_m"])) <= OWN_PLACE_M:
            if own is not None:
                g["x_m"], g["y_m"] = own
            elif g.get("state") not in NAV2_ENDS:
                g = {}                      # the replay sent none
        return {"goal": g or None, **{k: v[k] for k in ("vetoed", "held") if k in v}}


@dataclass
class RecordedCandidate(Candidate):
    """A crop with the probability the record kept, not one worked out."""

    p: float = 0.0
    kept_margin: float = 0.0

    @property
    def probability(self) -> float:
        return self.p

    @property
    def margin(self) -> float:
        return self.kept_margin


class RecordedPipeline:
    """Perception: the row's own readout, in the shape the tier reads."""

    def __init__(self, stage: Stage, like):
        self.stage = stage
        for name in ("target", "detector", "scorer", "proposer", "crop_source", "vocabulary",
                     "hfov_deg", "match_probability"):
            if hasattr(like, name):
                setattr(self, name, getattr(like, name))

    def perceive(self, frame: dict) -> Perception:
        p = self.stage.step.inputs.perception
        if not p:
            self.stage.need(M_PERCEPTION)
            return Perception(status="unavailable", reason="not recorded")
        best = None
        size = tuple(p["image_size"]) if p.get("image_size") else None
        if p["status"] == DETECTED:
            box = Box(*p["box"]) if p.get("box") else Box(0.0, 0.0, 1.0, 1.0)
            best = RecordedCandidate(
                Detection(box, p.get("label") or "", 1.0), similarity=p.get("similarity") or 0.0,
                bearing_deg=p.get("bearing_deg"), p=p.get("match_probability") or 0.0,
                kept_margin=p.get("match_margin") or 0.0)
        elif p["status"] == ABSENT and p.get("candidates"):
            # The strongest crop's P is kept and its bearing is not.
            self.stage.need(M_PERCEPTION)
            best = RecordedCandidate(Detection(Box(0.0, 0.0, 1.0, 1.0), p.get("best_label") or "", 1.0),
                                     p=p.get("best_probability") or 0.0)
        return Perception(status=p["status"], candidates=[best] if best else [],
                          best=best if p["status"] == DETECTED else None,
                          crop_source=p.get("crop_source") or "", reason=p.get("reason") or "",
                          pan_deg=p.get("pan_deg") or 0.0, tilt_deg=p.get("tilt_deg") or 0.0,
                          tilt_known=bool(p.get("tilt_known")),
                          synthesised=bool(p.get("synthesised")), image_size=size)


class HeldQuestions:
    """The tier's worker: a question waits here until the row its answer
    landed on, then its job runs and is answered from that row."""

    def __init__(self, stage: Stage):
        self.stage, self.open = stage, None
        self.taken: Optional[int] = None        # the row whose answer `drop` already gave

    def submit(self, job, *args) -> Future:
        fut = Future()
        if args:                # `_call_cloud(frame, epoch)`; a local job takes none
            try:
                fut.set_result(job(*args))      # refused, and named, at once
            except Exception as e:  # noqa: BLE001 -- the tier reads it as its worker's
                fut.set_exception(e)
        else:
            self.open = (job, args, fut)
        return fut

    def land(self) -> None:
        now = self.stage.step.inputs
        if now.cloud_landed and now.landed is None:
            # The local model did not take it and the cloud answered it.
            self.stage.lack(M_CLOUD)
            if self.open is not None:
                (_, _, fut), self.open = self.open, None
                fut.set_exception(CloudUnavailable("a replay asks no model"))
            return
        if now.landed is None or self.taken == self.stage.i:
            return
        if self.open is None:
            self.stage.unmatched += 1
            return
        self._answer()

    def _answer(self) -> None:
        (job, args, fut), self.open = self.open, None
        try:
            fut.set_result(job(*args))
        except Exception as e:  # noqa: BLE001 -- the tier reads it as its worker's
            fut.set_exception(e)

    def drop(self) -> None:
        """The live check waited for this answer and took it. The next row
        reports it (`local_landed`); with no such row, the later steps lack it."""
        if self.open is None:
            return
        steps, after = self.stage.record.steps, self.stage.i + 1
        if after < len(steps) and steps[after].inputs.landed is not None:
            self.taken = after
            self.stage.answer_from = after
            try:
                self._answer()
            finally:
                self.stage.answer_from = None
            return
        (_, _, fut), self.open = self.open, None
        self.stage.unanswered.add(M_LOCAL)
        fut.set_exception(RuntimeError("landed inside the arrival check, not recorded"))

    def shutdown(self, *a, **k) -> None:
        self.open = None


class RecordedModels:
    """The local model's answers, from the row. The cloud is never asked."""

    def __init__(self, stage: Stage, vision):
        self.stage, self.vision = stage, vision

    def sighting(self, frame: dict, box: bool = True) -> dict:
        at = self.stage.answer_from
        step = self.stage.step if at is None else self.stage.record.steps[at]
        got = step.inputs.landed or {}
        kind, score = got.get("answer"), got.get("score")
        if kind == "absent":
            # Live, the tier then probes until the service is back, and no row
            # says when: the steps after this one lack that.
            self.stage.lack(M_LOCAL)
            raise LocalVLMAbsent("the record says the local model was absent")
        if kind in ("yes", "no", "unable_band"):
            out = {"status": "answered", "score": score}
            if kind == "yes" and got.get("bearing_deg") is not None:
                out["box_frac"] = self._box_for(got["bearing_deg"])
            return out
        if not str(kind or "").startswith("unable_"):
            self.stage.lack(M_LOCAL)            # an answer this reader does not know
        return {"status": "answered" if kind == "unable_noscore"
                else str(kind or "").removeprefix("unable_") or "not_recorded", "score": None}

    def _box_for(self, bearing_now: float) -> list:
        """The box whose bearing the tier works out as the recorded one: its
        own sum (`_bearing_of`), solved for the box's center."""
        q = self.vision._inflight_question
        turned = 0.0
        if q.pose is not None and self.stage.heading is not None:
            turned = self.stage.heading - q.pose.heading_deg
        off = (bearing_now + turned - q.pan_deg + 180.0) % 360.0 - 180.0
        x = off / q.hfov_deg + 0.5
        return [x, 0.0, x, 1.0]

    def identity(self, frame: dict) -> dict:
        got = self.stage.step.inputs.identity or {}
        if got and got.get("local_status") is None:
            raise RuntimeError("the record's verdict is not the local model's")
        if not got:
            self.stage.need(M_IDENTITY)
            return {"status": "not_recorded", "score": None}
        return {"status": got["local_status"], "score": got.get("local_score")}

    def geometry(self, frame: dict, target: Optional[str] = None) -> bool:
        """The simulator's own verdict on an arrival, as it was recorded."""
        got = self.stage.step.inputs.identity
        if not got or got.get("tier") not in ("sim", "local"):
            # A cloud verdict, or one put off: this can give neither.
            self.stage.lack(M_IDENTITY)
            return False
        return got.get("tier") == "sim" and bool(got.get("confirmed"))

    def cloud(self, frame: dict) -> dict:
        self.stage.lack(M_CLOUD)
        raise CloudUnavailable("a replay asks no model")


# ---------- one mission ----------

class Unsupported(ValueError):
    """A record this replay cannot play faithfully."""


class Replay:
    """The mission's policy, built as the brain builds it, over the record."""

    def __init__(self, record: Record, strict: bool = False):
        meta, config = record.meta, dict(record.meta.get("brain_config") or {})
        if record.policy not in REPLAYS:
            raise Unsupported(f"no replay for policy {record.policy!r}")
        if not record.steps:
            raise Unsupported("the record has no step")
        if meta.get("fault") not in (None, "", "none"):
            raise Unsupported(f"a drill ({meta['fault']}) is not the policy alone")
        if meta.get("explore_ask"):
            raise Unsupported("explore_ask: a person picked its goals")
        reads = [step.inputs.reads is not None for step in record.steps]
        if any(reads) and not all(reads):
            raise Unsupported("some steps hold the policy's reads and some do not")
        if any((step.inputs.metadata or {}).get("source") != "sim" for step in record.steps):
            # The tier is wired for the simulator's perception below; a real
            # camera's has other settings, and nothing here has checked them.
            raise Unsupported("only a simulated camera's record is replayed")
        for key, allowed in UNSUPPORTED.items():
            if key in meta:
                continue                    # the mission's own word, judged above
            if config.get(key, allowed[0]) not in allowed:
                raise Unsupported(f"{key} = {config[key]!r}: its inputs are not in a record")
        spec = mission_policies.policy_for(record.policy)
        if spec.takes_tier_search and config.get("tier_search") != "cloud":
            raise Unsupported(f"tier_search = {config.get('tier_search')!r} is not replayed")
        self.record = record
        self.stage = Stage(record, strict)
        self.questions = self.vision = None
        if spec.needs_vision_fn:
            vision_fn = self.vision = self._tier(meta, config)
        else:
            vision_fn = lambda frame: {**self.stage.step.inputs.scene}  # noqa: E731
        robot = ReplayBody(self.stage)
        self.stage.step_m = robot.describe().verbs.step_m
        navigator = self.navigator = ReplayNavigator(self.stage)
        hint = {"room_hint": meta["room_hint"]} if meta.get("room_hint") else {}
        self.runner = MissionRunner(
            robot, target_object=meta.get("target_object"), target_room=meta.get("target_room"),
            job=meta.get("job") or "find", policy=record.policy, vision_fn=vision_fn,
            world=ReplayWorld(self.stage), max_steps=10 ** 9, clock=self.stage.clock,
            idle=lambda s: None, inventory=False,
            navigator=navigator if spec.explores(None) else None, **hint,
            tier_search=config.get("tier_search", "cloud"),
            **{k: config[k] for k in RUNNER_KEYS if k in config})
        self.agent = navigator.agent = self.runner.agent
        self.safety = ReplaySafety(self.stage)
        self.safety.fit(self.agent.safety)
        self.reads = None
        if all(reads):
            self.reads = self._reader(navigator)
            self.runner.use_reads(self.reads)
        self.blind_find = (not self.reads and self.runner.explores and bool(meta.get("target_object"))
                           and getattr(self.agent, "sight_from", None) == "frame")
        if self.vision is not None:
            confirm = self.agent.arrival_confirm_fn

            def judged(frame, *a, **k):
                # The live check waits for a question still out, whose answer
                # the ended mission never recorded: it holds nothing up here.
                q = self.vision._inflight_question
                if q is not None:
                    q.local_done.set()
                if (self.stage.step.inputs.identity or {}).get("tier") != "local":
                    self.questions.drop()   # a check past the local tier takes it first
                return confirm(frame, *a, **k)
            self.agent.arrival_confirm_fn = judged

    def _reader(self, navigator: ReplayNavigator) -> ReplayReads:
        return ReplayReads(self.stage, navigator)

    def _tier(self, meta: dict, config: dict):
        models = RecordedModels(self.stage, None)
        vision = _tiered_vision_fn(
            meta["target_object"], models.cloud,
            {**config, "tier_frame_vote": meta.get("frame_vote") or config["tier_frame_vote"]},
            simulated=True, confirm_vision_fn=models.cloud)
        models.vision = vision
        local = vision.local_identity_fn
        if local is not None:
            vision.local_identity_fn = models.identity
            vision.local_sighting_fn = models.sighting
            vision._local_health_fn = None          # nothing to probe
            if hasattr(local, "close"):
                local.close()                       # built, never asked
        if vision.sim_identity_fn is not None:
            vision.sim_identity_fn = models.geometry
        vision.pipeline = RecordedPipeline(self.stage, vision.pipeline)
        vision.models["detector"] = "recorded"
        self.questions = vision._executor = HeldQuestions(self.stage)
        return vision

    def run(self) -> list:
        """[(choice, missing)] a step, in order. Reads no recorded choice."""
        self.stage.i = 0
        self.runner.start()
        out = []
        try:
            for i in range(len(self.record.steps)):
                out.append(self._one(i))
        finally:
            if self.vision is not None:
                self.vision.close()
        return out

    def _one(self, i: int) -> tuple:
        self.stage.enter(i)
        self.safety.verb = None
        self.navigator.begin()
        if self.reads is not None:
            self.reads.begin()
        if self.stage.step.inputs.scene_dropped:
            self.stage.need(M_SCENE)
        if self.blind_find:
            self.stage.need(M_DETECTIONS)
        if self.questions is not None:
            self.questions.land()
        before = {id(e) for e in getattr(self.agent, "events", ())}
        try:
            result = self.agent.step()
        except Exception as e:  # noqa: BLE001 -- a step the policy could not take
            logger.debug("step %d raised", self.stage.step.inputs.tick, exc_info=True)
            choice = ("error", type(e).__name__)
        else:
            if self.runner.explores:
                new = [e for e in self.agent.events if id(e) not in before]
                choice = explore_choice(result.action, result.detail, new)
            else:
                action, kwargs = self.safety.verb or (result.action, {})
                choice = ("verb", action, kwargs.get("angle"))
        missing = sorted(self.stage.missing)
        self.stage.acted = True
        self.stage.leave()
        return choice, missing


# ---------- the choices, and the comparison ----------

def explore_choice(action: str, detail, events: list) -> tuple:
    """What an explore tick decided, from what it wrote. The same reading of
    the recorded tick and the replayed one."""
    for e in reversed(events):
        if e["event"] in ("goal_sent", "goal_refused"):
            return ("goal", e["kind"], *(float(v) for v in e["goal"]))
        if e["event"] == "verb":
            return ("verb", e["action"], *(e.get(k) for k in ("angle", "speed", "duration")))
    if action == "WAIT":
        return ("wait", "goal" if str(detail).startswith("nav2 ") else "other")
    return ("stop",) if action == "STOP" else ("verb", action)


def recorded_choice(record: Record, i: int) -> tuple:
    row = record.rows[i]
    if record.policy == "explore":
        return explore_choice(row["action"], row.get("detail"), record.events[i])
    turn = (row.get("scene") or {}).get("turn_deg") if row["action"] in ("LEFT", "RIGHT") else None
    return ("verb", row["action"], None if turn is None else int(turn))


def same_choice(a: tuple, b: tuple) -> bool:
    if a[0] == b[0] == "goal":
        return a[1] == b[1] and math.hypot(a[2] - b[2], a[3] - b[3]) <= GOAL_MATCH_M
    return a == b


def label(choice: tuple) -> str:
    """A choice without its place or size, for the counts."""
    return " ".join(str(v) for v in choice[:2])


def replay_record(record: Record, strict: bool = False) -> dict:
    """One mission's steps: replayed first, then compared. `strict`: only
    readings from at or before the step's start; the rule takes the nearest."""
    replay = Replay(record, strict)
    got = replay.run()
    steps = []
    for i, (choice, missing) in enumerate(got):
        want = recorded_choice(record, i)
        equal = same_choice(want, choice)
        steps.append({"tick": record.steps[i].inputs.tick, "recorded": list(want),
                      "replayed": list(choice), "equal": equal, "missing": missing,
                      "reproduced": equal and not missing})
    return {"record": record.path.name, "policy": record.policy, "kind": record.meta.get("kind"),
            "body": record.meta.get("body"), "revision": record.revision, "strict": strict,
            "answers_unmatched": replay.stage.unmatched, "steps": steps}


def summarize(replays: list) -> dict:
    """The counts over some missions' steps, by the rules in 3.373.F."""
    steps = [s for r in replays for s in r["steps"]]
    # The constant is the whole choice, size and place included.
    by_choice = collections.Counter(tuple(s["recorded"]) for s in steps)
    best = by_choice.most_common(1)[0] if by_choice else (None, 0)
    rest = [s for s in steps if tuple(s["recorded"]) != best[0]]
    not_held = collections.Counter(" + ".join(s["missing"]) for s in steps if s["missing"])
    differ = collections.Counter(
        f"{label(tuple(s['recorded']))} -> {label(tuple(s['replayed']))}"
        + (" (another place or size)" if label(tuple(s["recorded"])) == label(tuple(s["replayed"]))
           else "") for s in steps if not s["equal"])
    kinds = collections.defaultdict(lambda: [0, 0, 0])
    for s in steps:
        k = kinds[label(tuple(s["recorded"]))]
        k[0] += 1
        k[1] += s["reproduced"]
        k[2] += s["equal"]
    n, ok = len(steps), sum(s["reproduced"] for s in steps)
    equal = sum(s["equal"] for s in steps)
    return {"missions": len(replays), "steps": n, "reproduced": ok,
            "share": round(ok / n, 4) if n else None,
            "not_held": sum(not_held.values()), "not_held_by_input": dict(not_held.most_common()),
            "held_but_different": sum(1 for s in steps if not s["equal"] and not s["missing"]),
            "equal_with_stand_ins": equal,
            "equal_with_stand_ins_share": round(equal / n, 4) if n else None,
            "different_by_choice": dict(differ.most_common()),
            "best_constant": None if best[0] is None else {
                "choice": " ".join(str(v) for v in best[0] if v is not None),
                "steps": best[1], "share": round(best[1] / n, 4)},
            "other_steps": {"steps": len(rest), "reproduced": sum(s["reproduced"] for s in rest),
                            "equal_with_stand_ins": sum(s["equal"] for s in rest)},
            "by_recorded_choice": {k: {"steps": v[0], "reproduced": v[1],
                                       "equal_with_stand_ins": v[2]}
                                   for k, v in sorted(kinds.items(), key=lambda kv: -kv[1][0])}}


def c4(replays: list, refused: Optional[list] = None, strict: bool = False) -> dict:
    """C4 over the finds, each policy alone, and the surveys beside it. A
    record that could not be replayed is listed, and C4 is not met over it."""
    refused = refused or []
    finds = [r for r in replays if r["kind"] == "find"]
    total = summarize(finds)
    return {"bar": C4_BAR, "strict": strict, "met": (not refused and total["steps"] > 0
                                   and total["reproduced"] >= C4_BAR * total["steps"]),
            "refused": refused,
            "total": total,
            "by_policy": {p: summarize([r for r in finds if r["policy"] == p])
                          for p in sorted({r["policy"] for r in finds})},
            "surveys": summarize([r for r in replays if r["kind"] == "survey"]),
            "by_mission": [
                {"mission": i, "policy": r["policy"], "kind": r["kind"], "body": r["body"],
                 "revision": r["revision"], "answers_unmatched": r["answers_unmatched"],
                 **{k: v for k, v in summarize([r]).items()
                    if k in ("steps", "reproduced", "share", "not_held", "held_but_different",
                             "equal_with_stand_ins", "equal_with_stand_ins_share")}}
                for i, r in enumerate(replays)]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("records", help="a directory of mission records, or one record")
    ap.add_argument("--revision", help="only the records made at this revision")
    ap.add_argument("--strict", action="store_true",
                    help="use no reading from after a step's start (the rule takes the nearest)")
    ap.add_argument("--out", help="write the counts here (JSON)")
    ap.add_argument("--write", help="write replay-<policy>.json a record under this directory")
    args = ap.parse_args(argv)
    root = Path(args.records)
    dirs = [root] if (root / "meta.json").exists() else sorted(
        d for d in root.iterdir() if (d / "meta.json").exists())
    outs = [Path(args.out)] if args.out else []
    outs += [Path(args.write) / d.name for d in dirs] if args.write else []
    if any(o.resolve().is_relative_to(d.resolve()) for o in outs for d in dirs):
        ap.error("nothing is written inside a record")
    quiet = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        return _run(args, dirs)
    finally:
        logging.disable(quiet)


def _run(args, dirs: list) -> int:
    print(f"policy code: {Path(mission_policies.__file__).resolve().parents[1]}", file=sys.stderr)
    replays, refused = [], []
    for d in dirs:
        try:
            if args.revision:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
                if (meta.get("identity") or {}).get("git_revision") != args.revision:
                    continue
            record = load_record(d)
            got = replay_record(record, args.strict)
        except Exception as e:  # noqa: BLE001 -- Unsupported, a cut row, a lost file: listed
            refused.append({"record": d.name, "why": f"{type(e).__name__}: {e}"})
            print(f"  - {d.name}: not replayed, {type(e).__name__}: {e}", flush=True)
            continue
        replays.append(got)
        s = summarize([got])
        print(f"{len(replays):3d} {got['policy']:8s} {got['kind']:7s} {s['steps']:5d} steps, "
              f"{s['reproduced']} reproduced, {s['equal_with_stand_ins']} equal with stand-ins",
              flush=True)
        if args.write:
            out = Path(args.write) / d.name
            out.mkdir(parents=True, exist_ok=True)
            (out / f"replay-{got['policy']}.json").write_text(json.dumps(got))
    result = c4(replays, refused, args.strict)
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: result[k] for k in ("met", "refused", "total")}, indent=1))
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
