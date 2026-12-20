# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/arrival.py

P7e's first half (`PLAN-ros-alignment.md` 3.11): **recognising arrival.**

Until this existed no tiered mission could end `found`. The local tier's
scene hard-codes `target_reached: False` -- rightly, since a detector alone
cannot say how far away something is -- and under the shipped asynchronous
tier a landed cloud `target_reached` is never applied either (handoff 1c:
the cloud's distance is not measured, the lidar's is), so in the sim every
mission that reached the backpack was labelled
`max_steps` or `blocked`. On a rig walk it was worse: P7e's basket, reached,
held at P = 0.998, and driven into until the step budget ran out.

The rule splits the question the way the project splits every question:
**the camera says WHICH WAY, the range sensor says HOW FAR** -- and, since
2026-10-02 (handoff 1a), the cloud says WHAT: an arrival judged here ends
`found` only once `brain/agent.py` has had a cloud call on the arrival frame
confirm the target's identity (`brain/tiered.py` `confirm_arrival()`). Arrival
is the target detected, centred, and the lidar reading within
`ARRIVAL_RADIUS_M` at its bearing -- on `ARRIVAL_FRAMES` consecutive frames,
so one bad frame can never end a mission. The detector's own distance
estimate is never read: in the sim that would be the simulator's geometry
leaking into the policy, and on the car a box's size is not a range.

It is the rule the car runs, not a sim stand-in. What the sim cannot test is
whether the real detector still recognises the target at 40 cm (the blue
bottle became a "vase" at close range, 4.10) -- that is a rig walk's
question, and this module needs no change to be asked it.

**It refuses to judge rather than guess** when the inputs cannot support it:
no local perception (the rule-based and cloud-only policies), no usable scan
(teleop, replay), or a panned camera -- where `bearing_deg` is no longer
body-relative (`brain/perceive.py`'s Perception note) and the beam read
would point somewhere else.
"""

import json
import logging
import math
import statistics
from typing import Optional

from brain.floor_eye import target_floor_range
from brain.perceive import DETECTED

# Measured, not chosen (3.11): over the 3.5/3.6b starts the scan at the
# target's bearing reads 0.465 m one move out and 0.165 m where the collar
# stops the robot. 0.40 m fires at the pose missions already stop at, and on
# continuous motion 40 cm out -- arrived, for a floor robot looking for an
# object on the floor.
ARRIVAL_RADIUS_M = 0.40
# 3.365: a lidar range this far past the camera's floor-contact range is the
# wall behind a target under the lidar's plane; the floor contact stands in.
FLOOR_PAST_M = 0.30
# 3.374.B (`arrival_low_target`), B3: a return within this of the camera's
# floor-contact range is the target itself (its top grazing the lidar's
# plane), not an edge; the range is the median of those returns.
ARRIVAL_AGREE_M = 0.10
# 3.374.B, B2: a centred box whose bottom reaches the frame's bottom edge
# (within ARRIVAL_BOTTOM_PX) has its floor contact nearer than the nearest
# floor in view, so it counts as within the radius when that nearest floor
# is (the floor cast of the bottom row, known tilt only). The box must fill
# at least ARRIVAL_BOTTOM_SHARE of the frame: a sliver at the edge is not a
# thing in front of the lens. Chosen before C2-C8 were measured, from the
# Rover's peak run on 2026-12-10 (the shoes centred at box share 0.068,
# the board's log): a third of it.
ARRIVAL_BOTTOM_PX = 2.0
ARRIVAL_BOTTOM_SHARE = 0.02
# Where a judged frame's range came from (B5's line).
RANGE_LIDAR = "lidar"
RANGE_FLOOR = "floor"
RANGE_AGREE = "lidar+floor"
RANGE_BOTTOM = "bottom_edge"

logger = logging.getLogger(__name__)
# The tier's steering band (brain/tiered.py STEER_BAND_DEG). Duplicated
# rather than imported so the agent does not import the tier; a test pins
# the two together.
ARRIVAL_CENTRE_DEG = 3.0
ARRIVAL_FRAMES = 2
# 3.90 A: when frames carry capture stamps, the ARRIVAL_FRAMES run must also
# span this -- today's two frames at the brain's 0.25 s tick -- so a faster
# camera does not shorten the rule (R1c). Unstamped frames count as before.
ARRIVAL_SPAN_S = 0.25
# Stamps fall on the camera's frame grid (33 ms at 30 fps) and the brain's
# tick jitters, so two ticks 0.25 s apart read stamps 0.217-0.283 s apart: a
# run this much short of the span still covers it, or most runs would wait a
# third tick on the car (review).
SPAN_SLACK_S = 0.05


def run_spans(since: Optional[float], stamp: Optional[float],
              span_s: Optional[float]) -> bool:
    """3.90 A: does a run of frames stamped from `since` to `stamp` cover
    `span_s`? Unstamped, no span set, or a negative span (the wall clock
    stepped back): counted only, True. Shared by arrival and the tier's
    `candidate_sighting` so the two rules time alike."""
    if not span_s or since is None or stamp is None or stamp < since:
        return True
    # The slack never more than a fifth of the span (review), so a short
    # span cannot be met by one frame read twice.
    return stamp - since >= span_s - min(SPAN_SLACK_S, 0.2 * span_s)
# Beams either side of the bearing, read as a median (see _range_at). Five
# degrees at 40 cm is 3.5 cm of arc: any object worth finding covers it.
ARRIVAL_BEAM_HALF_DEG = 2
# A target's face is ONE surface: at arrival range its returns across the
# window agree to millimetres. Returns that spread by more than this, or
# that mix returns with beams that hit nothing, are an EDGE -- a door jamb
# beside a target seen through the doorway -- and are not judged (3.32:
# with guarded verbs a mission stopped 37 cm from a jamb and its median was
# the jamb, `found` 1.1 m short).
ARRIVAL_EDGE_M = 0.10
# 3.80.O: under explore's search with a local tier, the local VLM's located
# yes (its box's bearing) is a second source of the arrival bearing. It lands
# about once a second, not every frame, so two of its answers count as two
# frames running only if they landed within this, and the frames between
# them neither count nor break the streak.
LOCAL_FRESH_S = 3.0
SOURCE_PERCEPTION = "perception"
SOURCE_LOCAL = "local"

# Readout states.
ARRIVED = "arrived"
APPROACHING = "approaching"
NOT_JUDGED = "not_judged"
# Arrived by this rule, but the cloud did not confirm the target's identity
# on the arrival frame (handoff 2026-10-02 1a) -- set by `brain/agent.py`,
# which holds the cloud; this module never calls out.
REFUSED = "refused"
# 3.80.C: arrived, and the local VLM could not decide the identity; asked
# again on the next arrival frame (or the cloud, after `tier_local_max_unable`).
# Neither found nor refused.
CHECKING = "checking"


class ArrivalCheck:
    """Counts consecutive frames that satisfy the rule. One per mission."""

    def __init__(self, radius_m: float = ARRIVAL_RADIUS_M,
                 centre_deg: float = ARRIVAL_CENTRE_DEG,
                 frames: int = ARRIVAL_FRAMES,
                 clock=None, local_fresh_s: float = LOCAL_FRESH_S,
                 span_s: Optional[float] = ARRIVAL_SPAN_S):
        self.radius_m = radius_m
        self.centre_deg = centre_deg
        self.frames = frames
        self.span_s = span_s
        self.streak = 0
        # 3.90 A: the capture stamp of the streak's first frame (None:
        # unstamped, so the streak is counted only).
        self._streak_since: Optional[float] = None
        # 3.80.O: a clock turns the local tier's located yes into a source of
        # the bearing; without one (every policy but explore's tiered search)
        # the rule reads perception alone, as before.
        self.clock = clock
        self.local_fresh_s = local_fresh_s
        self.source: Optional[str] = None   # the running streak's: local if any frame was
        self._local_at: Optional[float] = None   # when the streak last counted a frame
        self._last: Optional[dict] = None
        self._lidar_x: Optional[float] = None    # Y8: the robot's, read once (`_lidar_x_m`)
        # 3.365: the camera's floor-contact geometry (`floor_eye.floor_camera_of`)
        # when `explore_floor_range` or `arrival_low_target` is on; None: the
        # lidar alone, as before.
        self.floor_camera: Optional[dict] = None
        # 3.374.B: `arrival_low_target` on -- B2's bottom edge, B3's agreement
        # and B5's per-frame line (needs `floor_camera`). Off: as before.
        self.low_target = False
        # B5: the mission the line is tagged with (MissionRunner sets it).
        self.mission_fn = None

    def _lidar_x_m(self, robot) -> float:
        """Y8 (3.278): the lidar's offset ahead of the centre on this robot's
        body -- its `describe()` (the brain's `RemoteRobot` reads `GET /body`),
        never a constant. Read once per check (one per mission, one robot);
        a failure raises and is asked again next frame."""
        if self._lidar_x is None:
            self._lidar_x = robot.describe().lidar.x_m
        return self._lidar_x

    def _local_answer(self, scene: dict):
        """This frame's landed local answer: a body bearing for a located
        yes, "no" for a no, else None (nothing landed, or no clock). Read by
        brain/tiered.py's readers, imported late: this module does not
        import the tier at load (the agent must not)."""
        if self.clock is None:
            return None
        from brain.tiered import local_said_no, located_local_bearing
        bearing = located_local_bearing(scene)
        if bearing is not None:
            return bearing
        return "no" if local_said_no(scene) else None

    def refresh(self) -> None:
        """3.80.O review: an identity check just took its time (up to the
        step's deadline); the streak is as fresh as the end of it, or a
        slow (or hanging) cloud would restart every local-led arrival and
        never spend B3.2's budget."""
        if self.clock is not None and self.streak > 0:
            self._local_at = self.clock()

    @property
    def last(self) -> Optional[dict]:
        """The last frame that counted toward a streak (its readout), or
        None, also once the streak has ended (it is kept for `_holding`
        only while one runs). 3.288.D places an arrival by it."""
        return dict(self._last) if self._last is not None and self.streak > 0 else None

    def reset(self) -> None:
        """3.288.D: forget the streak and its last frame, so an arrival is
        judged afresh on frames from now (after a person moved the robot)."""
        self.streak = 0
        self.source = None
        self._local_at = None
        self._streak_since = None
        self._last = None

    def _holding(self) -> bool:
        return (self.clock is not None and self._local_at is not None and self.streak > 0
                and self.source == SOURCE_LOCAL and self._last is not None
                and self.clock() - self._local_at <= self.local_fresh_s)

    def observe(self, scene: dict, robot, stamp: Optional[float] = None) -> dict:
        """Judge one frame. Returns the readout; `state` is ARRIVED only on
        the frame that completes the streak and every frame after it.
        `stamp` is the frame's `captured_at`, when it has one (3.90 A).
        With `low_target` on, every frame judged logs one line (B5)."""
        out = self._observe(scene, robot, stamp)
        if self.low_target:
            self._log_frame(out)
        return out

    def _log_frame(self, readout: dict) -> None:
        """3.374.B, B5: one INFO line a judged frame, `arrival_frame {json}`:
        the mission, state, reason, range, where the range came from and the
        streak. Never raises: a line that will not write is not a verdict."""
        try:
            mission = self.mission_fn() if self.mission_fn is not None else None
        except Exception:  # noqa: BLE001 -- the tag is best effort
            mission = None
        try:
            logger.info("arrival_frame %s", json.dumps({
                "mission": mission, "state": readout.get("state"),
                "reason": readout.get("reason"), "range_m": readout.get("range_m"),
                "range_from": readout.get("range_from"),
                "floor_m": readout.get("floor_m"), "bearing_deg": readout.get("bearing_deg"),
                "streak": readout.get("streak")}, default=str))
        except Exception:  # noqa: BLE001
            pass

    def _bottom_edge(self, perception: dict, floor: Optional[float]) -> bool:
        """B2: the box reaches the frame's bottom edge, fills at least
        ARRIVAL_BOTTOM_SHARE, and the nearest floor in view (`floor`, the
        bottom row's cast) is within the radius."""
        box, size = perception.get("box"), perception.get("image_size")
        share = perception.get("box_share")
        if floor is None or floor > self.radius_m or not box or not size:
            return False
        try:
            return (float(box[3]) >= float(size[1]) - ARRIVAL_BOTTOM_PX
                    and share is not None and float(share) >= ARRIVAL_BOTTOM_SHARE)
        except (TypeError, ValueError, IndexError):
            return False

    def _observe(self, scene: dict, robot, stamp: Optional[float] = None) -> dict:
        perception = scene.get("_perception")
        if not perception:
            return self._not_judged("no local perception on this policy")
        local = self._local_answer(scene)
        if perception.get("status") == DETECTED and perception.get("bearing_deg") is not None:
            source = SOURCE_PERCEPTION
        elif isinstance(local, float):
            source = SOURCE_LOCAL
        elif local is None and self._holding():
            # Between the local tier's answers: nothing new to judge.
            if perception.get("pan_deg"):
                return self._not_judged("camera panned: bearing is not body-relative")
            # The geometry is re-read at the held bearing (review): something
            # moving in, or the robot moving, ends the hold.
            scan = robot.get_scan()
            if not scan.get("usable") or not scan.get("ranges_m"):
                return self._not_judged("no range sensor")
            window = self._window(scan, self._last["bearing_deg"], self._lidar_x_m(robot))
            middle = sorted(window)[len(window) // 2]
            if math.isinf(middle) or middle > self.radius_m or self._is_edge(window):
                return self._miss("the held arrival no longer holds at the lidar")
            return {**self._last, "streak": self.streak, "range_m": round(middle, 3),
                    "reason": "holding: waiting for the local tier's next answer"}
        else:
            return self._miss("the local tier does not see the target" if local == "no"
                              else "target not detected")
        if perception.get("pan_deg"):
            return self._not_judged("camera panned: bearing is not body-relative")
        # Perception's bearing is in the camera's frame, which is the body's
        # when unpanned; the local tier's is already a body bearing.
        bearing = float(perception["bearing_deg"]) if source == SOURCE_PERCEPTION else local
        if (source == SOURCE_LOCAL and self._local_at is not None
                and self.clock() - self._local_at > self.local_fresh_s):
            self.streak = 0             # the streak's last frame is too old to run on from
            self.source = None
        scan = robot.get_scan()
        if not scan.get("usable") or not scan.get("ranges_m"):
            return self._not_judged("no range sensor")
        window = self._window(scan, bearing, self._lidar_x_m(robot))
        middle = sorted(window)[len(window) // 2]
        range_m = None if math.isinf(middle) else round(middle, 4)
        edge = self._is_edge(window)
        floor = (target_floor_range(perception, self.floor_camera)
                 if self.floor_camera is not None and source == SOURCE_PERCEPTION else None)
        finite = [r for r in window if not math.isinf(r)]
        low = self.low_target and source == SOURCE_PERCEPTION
        agree = ([r for r in finite if abs(r - floor) <= ARRIVAL_AGREE_M]
                 if low and floor is not None else [])
        range_from = RANGE_LIDAR
        # Every beam of the window past the floor contact (review: a window
        # half on a jamb is still an edge, and stays one), and at least one
        # beam (3.374.B, 3.365's Thermos finding 2: a window with no return
        # at all -- a dropout, glass, past the lidar's reach -- is not "past
        # the floor contact", and never arrives on the camera alone here).
        on_floor = floor is not None and bool(finite) and all(
            r > floor + FLOOR_PAST_M for r in finite)
        if agree and all(abs(r - floor) <= ARRIVAL_AGREE_M or r > floor + FLOOR_PAST_M
                         for r in finite):
            # B3: returns at the camera's floor range are the target's top in
            # the plane; every other return passed over it to what stands
            # behind (review: a return short of the floor range, or between
            # it and FLOOR_PAST_M past, is something else -- a jamb -- and the
            # window stays an edge). One surface, not an edge.
            range_m, edge, range_from = statistics.median(agree), False, RANGE_AGREE
        elif low and self._bottom_edge(perception, floor):
            # B2: nearer than the nearest floor the camera sees.
            range_m, edge, range_from = floor, False, RANGE_BOTTOM
        elif on_floor:
            # 3.365: the target is under the lidar's plane (its beams pass
            # over it to what stands behind): the camera's floor contact is
            # the range, and the beams' spread says nothing about the target.
            range_m, edge, range_from = floor, False, RANGE_FLOOR
        centred = abs(bearing) <= self.centre_deg
        close = range_m is not None and range_m <= self.radius_m
        readout = {"bearing_deg": round(bearing, 1),
                   "range_m": None if range_m is None else round(range_m, 3),
                   "radius_m": self.radius_m, "source": source}
        if low:
            readout["range_from"] = range_from
            readout["floor_m"] = None if floor is None else round(floor, 3)
        elif range_from == RANGE_FLOOR:
            readout["range_from"] = "floor"
        if not (centred and close) or edge:
            self.streak = 0
            self.source = None
            self._local_at = None
            why = ("off centre" if not centred
                   else "no return at the bearing" if range_m is None
                   else "not yet within the radius" if not close
                   else "an edge at the bearing, not one surface")
            return {"state": APPROACHING, "streak": 0, "reason": why, **readout}
        self.streak += 1
        if self.streak == 1 or stamp is None:
            self._streak_since = stamp
        if self.clock is not None:
            self._local_at = self.clock()   # the streak's last counted frame (review)
        self.source = SOURCE_LOCAL if SOURCE_LOCAL in (source, self.source) else source
        readout["source"] = self.source
        spans = run_spans(self._streak_since, stamp, self.span_s)
        state = ARRIVED if self.streak >= self.frames and spans else APPROACHING
        self._last = {"state": state, "streak": self.streak,
                      "reason": (f"target centred at {readout['range_m']} m, "
                                 f"{self.streak} frame(s) running"), **readout}
        return dict(self._last)

    def _miss(self, why: str) -> dict:
        self.streak = 0
        self.source = None
        self._local_at = None
        return {"state": APPROACHING, "streak": 0, "reason": why,
                "bearing_deg": None, "range_m": None, "radius_m": self.radius_m}

    def _not_judged(self, why: str) -> dict:
        # Not a miss either: a policy that cannot be judged has no streak.
        self.streak = 0
        self.source = None
        self._local_at = None
        return {"state": NOT_JUDGED, "streak": 0, "reason": why,
                "bearing_deg": None, "range_m": None, "radius_m": self.radius_m}

    @staticmethod
    def _range_at(scan: dict, bearing_deg: float, lidar_x_m: float) -> Optional[float]:
        window = ArrivalCheck._window(scan, bearing_deg, lidar_x_m)
        middle = sorted(window)[len(window) // 2]
        return None if math.isinf(middle) else round(middle, 4)

    @staticmethod
    def _is_edge(window) -> bool:
        """3.32: returns that do not agree are an edge, not a face -- a
        spread over ARRIVAL_EDGE_M, or returns mixed with beams that hit
        nothing."""
        finite = [r for r in window if not math.isinf(r)]
        if not finite:
            return False
        if len(finite) < len(window):
            return True
        return max(finite) - min(finite) > ARRIVAL_EDGE_M

    @staticmethod
    def _window(scan: dict, bearing_deg: float, lidar_x_m: float) -> list:
        """The returns of the beams within ARRIVAL_BEAM_HALF_DEG of the
        bearing, read as a MEDIAN by `_range_at` -- a missing return counting
        as far. Scan angles are body-frame, clockwise-positive, 0 ahead --
        the same convention as a perception bearing.

        Median, not nearest, and criterion 2 is why: the first version took
        the minimum and declared `found` 95 cm from the backpack, stuck on
        a door jamb whose edge sat 2 degrees left of a dead-centre target
        (0.195 m against 0.81 m at the bearing). The nearest return in a
        window is whatever is nearest NEAR the target; the median is the
        target unless something covers most of the window -- in which case
        the camera could not be seeing past it either."""
        # In the BODY frame (3.27): the lidar sits `lidar_x_m` (the body's,
        # Y8: the robot's `describe()`, `GET /body` in the brain) ahead of the
        # centre, so each beam is re-expressed as a bearing and range from
        # `base_link`, and the window takes the beam nearest each body
        # bearing. A beam with no return keeps its own angle. With the lidar
        # at the centre this is exactly the old beam-index lookup.
        ranges = scan["ranges_m"]
        start, step = scan["angle_min_deg"], scan["angle_increment_deg"]
        off = lidar_x_m
        body = []
        for i, r in enumerate(ranges):
            a = start + i * step
            if r is None:
                body.append((a, math.inf))
                continue
            x = r * math.cos(math.radians(a)) + off
            y = r * math.sin(math.radians(a))          # clockwise-positive, as the scan
            body.append((math.degrees(math.atan2(y, x)), math.hypot(x, y)))
        window = []
        for k in range(-ARRIVAL_BEAM_HALF_DEG, ARRIVAL_BEAM_HALF_DEG + 1):
            want = bearing_deg + k
            window.append(min(body, key=lambda b: abs((b[0] - want + 180.0) % 360.0 - 180.0))[1])
        return window


# 3.98: how far off the frame's centre an object still counts as "the thing
# the robot arrived at" for the simulator's geometry identity check. Wider
# than the arrival rule's own ARRIVAL_CENTRE_DEG, which judged the TARGET's
# bearing: here a nearer object anywhere near the centre must win.
SIM_CONFIRM_CENTRE_DEG = 10.0


def is_sim_frame(frame: dict) -> bool:
    """The frame's provenance (`metadata.source`) says the simulator drew it."""
    return (frame.get("metadata") or {}).get("source") == "sim"


def geometry_identity(frame: dict, target: str) -> Optional[bool]:
    """3.98: the simulator's answer to the arrival's identity question, from
    its own ground truth (`detections`, 1.12) -- True when the NEAREST object
    within SIM_CONFIRM_CENTRE_DEG of the centre is the target. None for a
    frame that is not the simulator's (`metadata.source`), so a real camera's
    arrival is always put to the tiers; False for a sim frame with no
    detections (never a confirmation it cannot back)."""
    if not is_sim_frame(frame):
        return None
    detections = frame.get("detections")
    if not isinstance(detections, list):
        return False
    centred = [d for d in detections
               if isinstance(d, dict) and isinstance(d.get("bearing_deg"), (int, float))
               and abs(d["bearing_deg"]) <= SIM_CONFIRM_CENTRE_DEG]
    if not centred:
        return False
    nearest = min(centred, key=lambda d: d.get("distance_m")
                  if isinstance(d.get("distance_m"), (int, float)) else float("inf"))
    needle = target.strip().lower()
    return bool(needle) and needle in str(nearest.get("label", "")).lower()


def arrived_scene(scene: dict, target: str, readout: dict) -> dict:
    """The scene rewritten as an arrival: STOP, target reached, and the
    target named in `important_objects` -- which is what `MissionMemory`
    reads to mark the mission found."""
    out = dict(scene)
    nav = dict(out.get("_navigate") or {})
    nav["target_reached"] = True
    nav["target_visible"] = True
    nav["reasoning"] = f"arrived -- {readout['reason']}; " + nav.get("reasoning", "")
    out["_navigate"] = nav
    out["important_objects"] = [target]
    out["safest_direction"] = "STOP"
    out.pop("turn_deg", None)
    return out
