# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
inventory.py -- every object a mission saw, and where (PLAN-ros-alignment.md
3.46).

A search drives through most of a house and looks at most of what is in
it, then keeps only the target. This keeps the rest: each detection in
each frame becomes an *observation*, placed on the map when the lidar can
say how far it is, and observations of one thing are fused into one
*landmark* with a belief that rises when it is seen again and falls when
the robot looks at its place and does not see it.

**Recorded and reported only.** No policy reads this; a test pins that the
search is identical with it on and off (3.46 criterion 1).

## Placement: the detector points, the lidar measures

A detection gives a class and a bearing. The range is the nearest scan
return within `RANGE_GATE_DEG` of that bearing (1.8's rule, used for the
target since R1) -- never a monocular guess and never the simulator's own
answer. The scan sees the nearest surface at the D500's height, which for
an object partly behind another is the one in front: that is an error the
car will make too, so it is measured rather than hidden. No return there,
or one beyond `MAX_RANGE_M`, leaves the observation bearing-only; it is
counted and never placed alone. **The edge gate** (3.204.B, `edge_gap_m`,
OFF unless `inventory_edge_gate` is set): with it on, a gate whose adjacent
returns differ by more than the gap straddles a depth edge, and the
detection is left unplaced as if it had no return (it still spares a miss).

**A thing under the lidar's plane** (3.460.B): the beam passes over it and
ranges the wall behind. A detection that carries its `box` (and the frame's
`image_size` and known `tilt_deg`), in an `observe()` given the
`floor_camera`, is also ranged by the floor under its box
(`floor_eye.target_floor_range`), and that range places it when it is shorter
than the lidar's by more than `arrival.FLOOR_PAST_M`, or when the lidar has
none (`_range_of`). Past the cast's reach the floor is too coarse to place by,
but it still says whether the lidar hit this thing: where the two differ by
more than `FLOOR_PAST_M`, or where the box's top at the lidar's range is under
the lidar's plane, so that no beam met it, the detection stays a bearing. With no
camera nothing changes; `MissionRunner` passes one with `inventory_sight` on.

The pose is the WORLD's (`get_pose()`) at the moment the frame was taken,
not after the step's move -- `MissionMemory`'s sighting pose is read after
the action, which is fine for "which room" and wrong by a step for "where".

## Belief: why repetition only counts from a new viewpoint

Log-odds, the occupancy grid's rule applied to objects, reported as
`belief = sigmoid(score)`. A HIT adds `L_HIT` and a MISS adds `L_MISS`, but
only from a viewpoint `NEW_VIEW_M` / `NEW_VIEW_DEG` away from the last one
that counted for that landmark. Ten frames from one pose are one look: a
detector that errs on an image errs the same way on the next, so counting
frames would make a stationary robot certain of its own mistake. Time alone
never makes a new look. Looks are kept by the frame that made them (3.60), so
a landmark never holds more of this mission's hits than frames that saw it,
however its parts were merged. (A landmark carried from an earlier mission
on the same saved map, 3.50.D5, also holds that mission's votes, as weights
whose total is at most `CARRY_WEIGHT`; `hits` adds them.)

A MISS is the landmark inside the camera's field, within `MISS_RANGE_M`,
not occluded (the scan at its bearing reaches at least its range minus
`OCCLUSION_M`), on a frame the detector ran on and the lidar returned
anything on (3.60), with no observation joining it and no detection of its
label within `GROUP_DEG` of its bearing left unplaced for want of any
return there (3.60; a return beyond `MAX_RANGE_M` spares nothing). **An isolated miss is
forgiven** (3.46 amendment 2): it is held as pending and counts only when
the next independent look also misses, and then both count; any sighting
in between clears it, from a new viewpoint or not (3.60). One miss between hits is most
often the detector dropping a box; an object that is really gone fails
every look. Detector confidence is NOT the increment: it is uncalibrated across
classes, the same reason the target gate thresholds `probability`.

**Only what was asked for can be missed** (3.460.B). A detector prompted with
a few names says nothing about the rest, so `observe(asked=...)` takes those
names and a miss counts only for a landmark with one of them (`Landmark.names`).
Not given, every name counts: the simulator reports everything it sees. Empty,
none does.

**A place a find cannot age is passed over, not forgotten** (3.460.C). A find
recalls any landmark whose label CONTAINS its target ("red backpack" for
"backpack"), and one that holds its name beside another as strong; the rule
above gives neither a miss. So such a landmark keeps `not_found`, `{target:
carry_seq}`, set when two looks that asked for the target, from two places and
by the miss rule's own geometry, did not see it there. Belief does not change.
A recall for that target passes the landmark over until it is seen again
(`not_found_here`). At most `NOT_FOUND_MAX` targets, the oldest dropped first.

**A carried landmark looked at and not seen is stale at once** (3.175.B): on
its first miss of this mission (a new view, not yet seen this mission) its
belief is held to at most `STALE_BELIEF`, under `REPORT_BELIEF` but still
carried, before the forgiveness above applies. A stale recall then never
leads the next mission back to a place the target has left (3.175.A's A3:
one look at 0.98 left it recalled again), and one later sighting from a new
view reports it again. Each landmark also keeps `seen_seq`, the `carry_seq` of
the mission that last saw it under its own label, so the runner can recall the newest first.

## The class is a vote

Repetition shows the detector is consistent, not that it is right; a mug
called a vase every time would earn a confident vase. Each landmark counts
labels over its counted hits, reports the most voted (a plurality with
three or more labels), and is `disputed` when the runner-up holds
`DISPUTE_SHARE` or more of the votes the top two labels share (3.76 G3).

## Fusion

Single linkage: an observation joins the landmark of its own label that
has a member point within `MERGE_M` (so a sofa seen along its whole front
stays one landmark), and bridges any other same-label landmark it is also
that close to (3.46 sweep 1: without the bridge a bed seen from two ends
stayed two beds), else any landmark with a member within
`RELABEL_M` (a wrong label at the same place is a vote, not a new object),
else it starts a new one. The position is the mean of every observation
it took.

Members are bounded (3.165; 3.76 G2: one point per observation for the
whole mission, every detection scanning them all). A member is a weighted
point; an observation within `FOLD_M` of a member of its own label folds
into it (the weighted centroid), and past `MAX_POINTS` the two closest
members of one label fold (or, with no two of one label, the two closest,
under the heavier's label). A fold conserves the weighted sum, so the
position, kept as running sums, is still the mean of every observation;
only `near()` reads a folded observation where its member now is.

## Where detections come from

On a find with `inventory_sight` on (3.460.C) they are perception's own answer
for the target (`read_perception()`), joined by `MissionRunner` to the pose and
scan of the frame it was given. Otherwise `frame_detections()` reads what a
frame carries: in the simulator, the
synthesised per-cell detections (1.12), grouped into one per visible
object as a detector's box would be. A real camera frame carries none until
3.46 C's on-board detector exists, so it returns None and the inventory
does nothing -- never "saw nothing". The cloud's `/navigate` answer names
no objects (only the target, at arrival), so it feeds nothing here.

## Not here

Re-projection after a loop closure (3.46 decides it on criterion 4's data).

The store, and the search that uses what is kept. Carrying landmarks across
missions on the same saved map IS here since 3.50.D5 (`seed()`, `detach()`,
`carry_seq`), but the file they are saved in is `control/inventory_store.py`'s
and the lookup the brain server's. Going first to where a target was last
seen is `MissionRunner._recall_carried` and `brain/explore.py` (3.175.B,
3.205), which read this module's report; nothing here chooses a move.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Optional

from brain.arrival import ARRIVAL_BOTTOM_PX as FRAME_EDGE_PX   # a box this near an edge is cut by it
from brain.arrival import FLOOR_PAST_M, RANGE_FLOOR, RANGE_LIDAR
from brain.floor_eye import target_floor_range
from brain.goal_pose import _wrap
from brain.perceive import ABSENT, DETECTED
from robot.motion import scan_points_cm

# Every number below is a `[PLACEHOLDER]` set on the first half of 3.46's
# simulator sweep and judged on the second half.
L_HIT = 0.85            # one hit reads 0.70
L_MISS = -0.4
SCORE_CLAMP = 4.0
# 3.50.D5: what a mission carries from the last one on the same saved map.
CARRY_MIN_BELIEF = 0.5    # no more evidence it is gone than that it is there
# The most a carried landmark's saved votes weigh together: scaled down, never
# rounded, so shares (and `disputed`) hold exactly, and about this many new
# looks can outvote a name carried for any number of missions (review 4).
CARRY_WEIGHT = 20.0
REPORT_BELIEF = 0.8     # two independent hits, no misses
# 3.175.B: a carried landmark's first miss holds it here: not reported (so
# not recalled), still carried (>= CARRY_MIN_BELIEF), one hit from reported.
STALE_BELIEF = 0.7
NEW_VIEW_M = 0.5
NEW_VIEW_DEG = 30.0
MERGE_M = 0.5
RELABEL_M = 0.3
FOLD_M = 0.05           # 3.165: an observation this close to a member of its label folds in
MAX_POINTS = 32         # 3.165: members a landmark at most
DISPUTE_SHARE = 1 / 3
RANGE_GATE_DEG = 2.0
MAX_RANGE_M = 4.0
# 3.204.B: with the edge gate on (`inventory_edge_gate`, OFF by default), a
# gate holding two adjacent returns farther apart than this is a depth edge.
EDGE_GAP_M = 1.0       # chosen on seed 3462 (3.204.B amendment 1)
# 3.460.B (M216): the lidar's scan plane above the floor: the Rover's CAD, the
# xacro's `laser_z` over `base_link` (`sim/grid_world.py` LIDAR_Z_M, a test
# holds them equal). The body file gives the lidar no height.
LIDAR_PLANE_M = 0.120
NOT_FOUND_MAX = 8       # 3.460.C: targets a landmark keeps as not found there
SIGHT_PERCEPTION = "perception"     # 3.460.C: a landmark a real detector fed
MISS_RANGE_M = 3.0
MISS_FOV_MARGIN_DEG = 5.0
OCCLUSION_M = 0.3
DEFAULT_FOV_DEG = 60.0  # the sim camera's; a backend states its own


# 3.460.C (C10 point 1): an `absent` whose best crop scored this or more is no
# look: the thing may be there. Chosen offline on recorded phone walks
# (evaluations/real-sightings-3460/absent_floor.py); 3.460.E checks it on the Rover.
ABSENT_FLOOR_P = 0.05


GROUP_DEG = 8.0         # same-label sim cells this close in bearing are one box


def frame_detections(frame: dict) -> Optional[list]:
    """`[{label, bearing_deg, confidence}]` off a frame, or None when the
    frame reports no detections at all (the detector did not run).

    The simulator reports one detection per visible CELL, so a sofa is a
    dozen. A detector reports one box per object, so same-label cells are
    chained by bearing (`GROUP_DEG`) and each chain becomes one detection
    at its mean bearing. Two chairs side by side at the same bearing merge,
    as overlapping boxes would after NMS.
    """
    raw = frame.get("detections") if isinstance(frame, dict) else None
    if raw is None:
        return None
    by_label: dict = {}
    for d in raw:
        if d.get("bearing_deg") is None or not d.get("label"):
            continue
        by_label.setdefault(str(d["label"]).strip().lower(), []).append(float(d["bearing_deg"]))
    out = []
    for label, bearings in sorted(by_label.items()):
        bearings.sort()
        group = [bearings[0]]
        for b in bearings[1:] + [None]:
            if b is not None and b - group[-1] <= GROUP_DEG:
                group.append(b)
                continue
            out.append({"label": label, "bearing_deg": sum(group) / len(group),
                        "confidence": 1.0})
            if b is not None:
                group = [b]
    return out


def _finite(v) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def read_perception(perception, target: str, refused: bool = False) -> tuple:
    """3.460.C: what one frame's on-board answer (`Perception.as_dict()`) says
    of `target`, as `(why, detections, asked)` for `observe()`. `detections`
    None is no evidence, and `why` names the reason; the plan's C2 is the table.

    A sighting is named by the target's own text, as `asked` is, so the two
    cannot differ, and asks for nothing: perception reports one best box, so a
    second thing of that name in view did not earn a miss. Its bearing is
    returned off the CAMERA axis (perception's holds the pan)."""
    if not isinstance(perception, dict):
        return "no_perception", None, []
    status = perception.get("status")
    if status == DETECTED:
        if refused:
            return "refused", None, []          # a VLM said no to this candidate
        bearing, pan = perception.get("bearing_deg"), perception.get("pan_deg") or 0.0
        if not (_finite(bearing) and _finite(pan)):
            return "no_bearing", None, []       # in view, but nobody can say where
        seen = {k: perception.get(k) for k in ("box", "image_size", "tilt_deg", "tilt_known")}
        return "seen", [{"label": target, "bearing_deg": bearing - pan, **seen}], []
    if status == ABSENT:
        best = perception.get("best_probability")
        if best is None and not perception.get("candidates"):
            return "absent", [], [target]
        if _finite(best) and best < ABSENT_FLOOR_P:
            return "absent", [], [target]
        return "borderline", None, []
    return "unavailable", None, []


def _ends_in(name: str, words: str) -> bool:
    """3.460.C: whether `name` ends in `words`, as whole words: "red backpack"
    in "backpack", "phone charger" not in "phone"."""
    tail = words.split()
    return bool(tail) and name.split()[-len(tail):] == tail


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


STALE_SCORE = _logit(STALE_BELIEF)


def _seen_seq(value, head: int) -> Optional[int]:
    """3.175.B: a carried row's `seen_seq` -- an integral number from 0 to the
    saved report's own `carry_seq` (no mission after it saw anything), else
    None: one that does not say is recalled last, never first."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not (math.isfinite(value) and value.is_integer()):
        return None
    return int(value) if 0 <= value <= head else None


def scan_returns(scan: dict, lidar_x_m: Optional[float] = None) -> list:
    """The scan as (bearing_deg, range_m) from the BODY CENTRE, the frame a
    camera bearing is in. The lidar's offset (`lidar_x_m`, the body's; Y8:
    the mission runner passes its robot's `describe()`) is applied by
    `robot.motion.scan_points_cm`, the one place a scan is moved off the
    lidar (3.60: this held its own copy)."""
    if not scan or not scan.get("usable"):
        return []
    # The contract's fields, defaulted as this function always did, so a
    # short scan reads as no returns rather than raising.
    scan = {"angle_min_deg": float(scan.get("angle_min_deg", -180.0)),
            "angle_increment_deg": float(scan.get("angle_increment_deg", 1.0)),
            "ranges_m": scan.get("ranges_m") or []}
    # scan_points_cm is x ahead, y LEFT; a bearing is clockwise.
    return [(math.degrees(math.atan2(-y, x)), math.hypot(x, y) / 100.0)
            for x, y in scan_points_cm(scan, lidar_x_m)]


def range_at(returns: list, bearing_deg: float,
             gate_deg: float = RANGE_GATE_DEG) -> Optional[float]:
    """Nearest return within `gate_deg` of a body bearing, or None."""
    near = [r for b, r in returns if abs(_wrap(b - bearing_deg)) <= gate_deg]
    return min(near) if near else None


def straddles_edge(returns: list, bearing_deg: float, gap_m: float,
                   gate_deg: float = RANGE_GATE_DEG) -> bool:
    """3.204.B: whether the returns within `gate_deg` of a body bearing, in
    bearing order, hold two adjacent ones more than `gap_m` apart -- a nearer
    edge (a jamb, furniture) in front of what the detector saw, where the
    nearest return ranges the edge and not the object."""
    near = sorted((_wrap(b - bearing_deg), r) for b, r in returns
                  if abs(_wrap(b - bearing_deg)) <= gate_deg)
    return any(abs(r1 - r0) > gap_m for (_, r0), (_, r1) in zip(near, near[1:]))


def _name(text) -> str:
    """A label or a prompt as names are compared: lower case, single spaces."""
    return " ".join(str(text).lower().split())


def _asked_names(asked) -> Optional[frozenset]:
    """3.460.B: the names the detector was asked for, or None when the caller
    did not say. Empty is not None: nothing was asked. One string is one name."""
    if asked is None:
        return None
    return frozenset(_name(a) for a in ([asked] if isinstance(asked, str) else asked))


def not_found_here(entries: dict, seen_seq: Optional[int], target) -> bool:
    """3.460.C: whether a recall for `target` passes this landmark over: a find
    looked there twice without it (`not_found`), and the landmark has not been
    seen in a later mission. One rule for the runner's recall and last_seen."""
    seq = entries.get(_name(target)) if entries else None
    return seq is not None and not (seen_seq is not None and seen_seq > seq)


def _newest(entries: dict) -> dict:
    """`not_found` bounded: the `NOT_FOUND_MAX` newest, oldest first. Of equals
    the one noted later stays (a saved row has no order: then by name)."""
    return dict(sorted(entries.items(), key=lambda kv: kv[1])[-NOT_FOUND_MAX:])


def saved_not_found(d: dict, head: int, seen_seq: Optional[int]) -> dict:
    """3.460.C: a saved row's `not_found`, each entry read as `seen_seq` is, and
    only those no older than the row's own last sighting."""
    raw = d.get("not_found")
    out = {}
    for target, seq in sorted(raw.items(), key=str) if isinstance(raw, dict) else ():
        target, seq = _name(target), _seen_seq(seq, head)
        if target and seq is not None and (seen_seq is None or seq >= seen_seq):
            out[target] = max(seq, out.get(target, 0))
    return _newest(out)


def _floor_casts(det: dict, camera: Optional[dict]) -> tuple:
    """3.460.B: the detection's floor-contact range from the body centre as
    (within the cast's reach, at any distance, cut), each range None when it
    has none -- both for no camera, no box, an unknown tilt or a ray at the
    horizon. `cut`: the box runs off the bottom of the frame, so its foot is
    not in the picture and the cast is only the most the range can be (review);
    it then never places anything, so the first is None."""
    if camera is None or not det.get("box"):
        return None, None, False
    near = target_floor_range(det, camera)
    floor = near if near is not None else target_floor_range(det, {**camera, "max_range_m": math.inf})
    if floor is not None and not math.isfinite(floor):
        return None, None, False            # a NaN in the box: no cue (review)
    if floor is not None and float(det["box"][3]) >= float(det["image_size"][1]) - FRAME_EDGE_PX:
        return None, floor, True
    return near, floor, False


def _top_height_m(det: dict, camera: dict, range_m: float) -> Optional[float]:
    """3.460.B: how far above the floor the top of the detection's box is, for
    a thing `range_m` from the body centre: an estimate. What is stored of it
    is reported only; past the cast's reach `_range_of` also asks it whether
    the lidar could have hit the thing (M216).
    None for a box cut by the top of the frame (its top is not in the picture),
    for anything the floor cast would refuse, and where the range is well short
    of the floor contact: it may be another thing's (review)."""
    _, floor, cut = _floor_casts(det, camera)
    if floor is not None and not cut and floor - range_m > FLOOR_PAST_M:
        return None
    try:
        (_, top, _, _), (w, h) = det["box"], det["image_size"]
        top, w, h = float(top), float(w), float(h)
        if det.get("tilt_deg") is None or det.get("tilt_known") is False or w <= 0 or not FRAME_EDGE_PX < top < h:
            return None
        pitch = math.radians(camera["mount_pitch_deg"] - float(det["tilt_deg"]))
        f = (w / 2.0) / math.tan(math.radians(camera["hfov_deg"]) / 2.0)
        ahead = range_m * math.cos(math.radians(float(det["bearing_deg"]))) - camera["ahead_m"]
        # `floor_contact`'s axes: how far the top row's ray drops per metre ahead.
        yc = (top - h / 2.0) / f
        fwd = math.cos(pitch) - yc * math.sin(pitch)
        if ahead <= 0 or fwd <= 0:
            return None
        z = camera["height_m"] - ahead * (yc * math.cos(pitch) + math.sin(pitch)) / fwd
    except (KeyError, TypeError, ValueError):
        return None
    return round(max(0.0, z), 3) if math.isfinite(z) else None


def _saved_height(d: dict) -> tuple:
    """(height_m, range_from) off a saved row, or (None, None): a report from
    before 3.460.B has neither."""
    z, source = d.get("height_m"), d.get("range_from")
    if (isinstance(z, bool) or not isinstance(z, (int, float)) or not math.isfinite(z)
            or z < 0 or source not in (RANGE_FLOOR, RANGE_LIDAR)):
        return None, None
    return z, source


def _place(pose: dict, bearing_deg: float, range_m: float) -> tuple:
    """A body bearing and range from a map pose to a map point. Compass
    heading, clockwise; x east, y SOUTH (`WorldInterface.get_pose()`)."""
    h = math.radians(float(pose["heading_deg"]) + bearing_deg)
    return (float(pose["x_m"]) + range_m * math.sin(h),
            float(pose["y_m"]) - range_m * math.cos(h))


def _bearing_to(pose: dict, x: float, y: float) -> tuple:
    dx, dy = x - float(pose["x_m"]), y - float(pose["y_m"])
    compass = math.degrees(math.atan2(dx, -dy))
    return _wrap(compass - float(pose["heading_deg"])), math.hypot(dx, dy)


def _new_view(a: Optional[dict], b: dict) -> bool:
    if a is None:
        return True
    moved = math.hypot(float(b["x_m"]) - float(a["x_m"]), float(b["y_m"]) - float(a["y_m"]))
    turned = abs(_wrap(float(b["heading_deg"]) - float(a["heading_deg"])))
    return moved >= NEW_VIEW_M or turned >= NEW_VIEW_DEG


def _bounded(votes: Counter, total: float = None) -> Counter:
    """`votes` scaled so they sum to at most `total` (`CARRY_WEIGHT`)."""
    total = CARRY_WEIGHT if total is None else total
    have = sum(votes.values())
    if have <= total:
        return Counter(votes)
    return Counter({k: v * total / have for k, v in votes.items()})


def _fold(keep: list, m: list) -> None:
    """Member `m` folded into member `keep`: the weighted centroid, the
    weights summed, `keep`'s label (3.165)."""
    w = keep[3] + m[3]
    keep[0] = (keep[0] * keep[3] + m[0] * m[3]) / w
    keep[1] = (keep[1] * keep[3] + m[1] * m[3]) / w
    keep[3] = w


def carry_seq_of(report) -> int:
    """3.50.D5: a saved report's place in the chain -- an integral number at
    least 0, else 0. One rule for the store's head choice and the next seq."""
    seq = report.get("carry_seq") if isinstance(report, dict) else None
    if isinstance(seq, bool) or not isinstance(seq, (int, float)):
        return 0
    if isinstance(seq, float) and not (math.isfinite(seq) and seq.is_integer()):
        return 0
    return max(0, int(seq))


@dataclass
class Landmark:
    id: int
    room: str
    first_step: Optional[int]
    # 3.165: members, [x, y, label, weight]; built from (x, y, label)
    # tuples, each weight 1. `_sx`, `_sy`, `_n`: the weighted sums of every
    # observation folded in, so the position never re-reads the members.
    points: list = field(default_factory=list)
    score: float = 0.0
    last_step: Optional[int] = None
    # 3.60: looks are kept by the frame that made them, so a merge can union
    # them -- a frame two parts both counted is still one look.
    _looks: dict = field(default_factory=dict)        # frame -> the label it voted
    _missed: set = field(default_factory=set)         # frames that counted a miss
    _hit_pose: Optional[dict] = None
    _miss_pose: Optional[dict] = None
    _miss_frame: Optional[int] = None                 # when _miss_pose was taken
    _pending_miss: Optional[int] = None               # the frame of a forgiven miss
    # 3.175.B: the `carry_seq` of the mission that last saw it (None: a
    # carried report that did not say).
    seen_seq: Optional[int] = None
    # 3.50.D5: carried from an earlier mission on the same saved map, with
    # the votes it had there -- weights beside this mission's looks, scaled to
    # total at most CARRY_WEIGHT, never rounded in memory (review 4; a report
    # writes them to 3 decimals).
    carried: bool = False
    _carried_votes: Counter = field(default_factory=Counter)
    # 3.460.B: its top above the floor as its newest sighting with a box gave
    # it, the range that was read at (RANGE_FLOOR or RANGE_LIDAR), and that
    # sighting's frame (0: carried). Reported only.
    height_m: Optional[float] = None
    range_from: Optional[str] = None
    _height_frame: int = -1
    # 3.460.C: {target: the `carry_seq` of the find that looked here twice for
    # it and did not see it}, and where this mission's first such look was from.
    not_found: dict = field(default_factory=dict)
    _absent: dict = field(default_factory=dict)
    # 3.460.C: SIGHT_PERCEPTION once a real detector has fed it, for good: a
    # `control/inventory_store.py` uploads nothing of a report holding one. The
    # board's own backup is a separate path (that module's docstring).
    sight: Optional[str] = None
    _sx: float = 0.0
    _sy: float = 0.0
    _n: int = 0
    # 3.165: a carried landmark's saved point never folds or moves (it is
    # where the earlier mission put it); ids of the member lists, so a copy
    # of a Landmark (deepcopy, pickle) loses them -- nothing copies one.
    _anchors: set = field(default_factory=set)
    _votes: Optional[Counter] = None                  # `votes`, until a look changes

    def __post_init__(self):
        given, self.points = self.points, []
        for p in given:
            self.add(float(p[0]), float(p[1]), p[2])
        if self.carried:
            self._anchors = {id(m) for m in self.points}

    def add(self, x: float, y: float, label: str) -> None:
        """One observation's point (3.165): folded into a member of its
        label within `FOLD_M`, else a member of its own, then the cap."""
        self._sx += x
        self._sy += y
        self._n += 1
        self._place([x, y, label, 1])

    def take(self, other: "Landmark") -> None:
        """Every observation of `other` (a merge): its sums, then its members
        placed as `add` places a point -- the same lists, so a member keeps
        its identity until it folds."""
        self._sx += other._sx
        self._sy += other._sy
        self._n += other._n
        self._anchors |= other._anchors
        for m in other.points:
            self._place(m)

    def _place(self, m: list) -> None:
        if id(m) not in self._anchors:
            for have in self.points:
                if id(have) in self._anchors or have[2] != m[2]:
                    continue
                if math.hypot(have[0] - m[0], have[1] - m[1]) <= FOLD_M:
                    _fold(have, m)
                    return
        self.points.append(m)
        # Anchors never fold, so the cap can only be kept down to them.
        while len(self.points) > MAX_POINTS:
            if not (self._fold_closest_same() or self._fold_closest_any()):
                break

    def _closest(self, same_label: bool):
        best = None
        pts = self.points
        for i in range(len(pts)):
            a = pts[i]
            if id(a) in self._anchors:
                continue
            for j in range(i + 1, len(pts)):
                b = pts[j]
                if id(b) in self._anchors or (same_label and a[2] != b[2]):
                    continue
                d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                if best is None or d < best[0]:
                    best = (d, i, j)
        return best

    def _fold_pair(self, i: int, j: int) -> None:
        """Fold members i and j into the heavier (the earlier on a tie),
        under its label; the lighter leaves the list."""
        if self.points[i][3] < self.points[j][3]:
            i, j = j, i
        _fold(self.points[i], self.points[j])
        del self.points[j]          # by place: an equal list may be another member

    def _fold_closest_same(self) -> bool:
        best = self._closest(same_label=True)
        if best is None:
            return False
        self._fold_pair(best[1], best[2])
        return True

    def _fold_closest_any(self) -> bool:
        best = self._closest(same_label=False)
        if best is None:
            return False
        self._fold_pair(best[1], best[2])
        return True

    @property
    def hits(self) -> int:
        # Half up, not Python's round-half-even (review 5).
        return len(self._looks) + math.floor(sum(self._carried_votes.values()) + 0.5)

    @property
    def misses(self) -> int:
        return len(self._missed)

    @property
    def votes(self) -> Counter:
        # Carried first: on a tie `most_common` keeps the order counted, so
        # the saved label keeps its name. 3.165: kept until `_looks` or
        # `_carried_votes` changes (each write clears `_votes`), as `label`
        # reads it for every landmark on every detection; read-only.
        if self._votes is None:
            self._votes = self._carried_votes + Counter(self._looks.values())
        return self._votes

    @property
    def x(self) -> float:
        return self._sx / self._n

    @property
    def y(self) -> float:
        return self._sy / self._n

    @property
    def label(self) -> str:
        if self.votes:
            return self.votes.most_common(1)[0][0]
        by_weight = Counter()
        for p in self.points:
            by_weight[p[2]] += p[3]
        return by_weight.most_common(1)[0][0]

    def names(self) -> set:
        """3.460.B: the names it may go by: the reported one, and any other
        holding `DISPUTE_SHARE` of the votes the two share (`disputed`'s rule,
        for every name)."""
        label, votes = self.label, self.votes
        first = votes[label]
        return {label} | {n for n, v in votes.items() if v / (first + v) >= DISPUTE_SHARE}

    def seen_as(self, label: str) -> None:
        """3.460.C: a sighting under `label` joined it. Seen as itself, it is
        there for every target; under another name, for that name's alone."""
        itself = label == self.label
        for kept in (self.not_found, self._absent):
            for target in [t for t in kept if itself or t in _name(label)]:
                del kept[target]

    def look_without(self, target: str, pose: dict, seq: int) -> None:
        """3.460.C: a look that asked for `target` and did not see it here. The
        second from another place marks it."""
        before = self._absent.get(target)
        if _new_view(before, pose):
            self._absent[target] = dict(pose)
            if before is not None:
                self.not_found.pop(target, None)        # newest last
                self.not_found = _newest({**self.not_found, target: seq})

    @property
    def belief(self) -> float:
        return _sigmoid(self.score)

    @property
    def disputed(self) -> bool:
        if len(self.votes) < 2:
            return False
        (_, first), (_, second) = self.votes.most_common(2)
        return second / (first + second) >= DISPUTE_SHARE

    def near(self, x: float, y: float, within: float) -> bool:
        return any(math.hypot(p[0] - x, p[1] - y) <= within for p in self.points)

    def as_dict(self) -> dict:
        # 3.460.B: these two only when a sighting gave them, so a report from
        # a caller with no floor camera is as it was.
        height = ({} if self.height_m is None
                  else {"height_m": self.height_m, "range_from": self.range_from})
        # 3.460.C: the same -- only on a landmark that has them.
        more = {**({"not_found": dict(self.not_found)} if self.not_found else {}),
                **({"sight": self.sight} if self.sight else {})}
        return {"id": self.id, "label": self.label, "x_m": round(self.x, 3),
                "y_m": round(self.y, 3), "belief": round(self.belief, 3),
                "reported": self.belief >= REPORT_BELIEF, "disputed": self.disputed,
                "hits": self.hits, "misses": self.misses,
                "votes": {k: round(v, 3) if isinstance(v, float) else v
                          for k, v in self.votes.items()},
                "room": self.room, "first_step": self.first_step,
                "last_step": self.last_step, "seen_seq": self.seen_seq, "points": self._n,
                "carried": self.carried, **height, **more}


class Inventory:
    """One mission's landmarks. Feed it frames with `observe()`; read it with
    `report()`. Holds no reference to a robot or a world -- the caller hands
    in the pose and scan it took with the frame."""

    def __init__(self, map_id: Optional[str] = None,
                 edge_gap_m: Optional[float] = None, sight: Optional[str] = None):
        self.map_id = map_id
        # 3.460.C: who feeds it: None, the frame's own detections (the
        # simulator's); SIGHT_PERCEPTION, a real detector. It marks every
        # landmark it feeds, and its report.
        self.sight = sight
        # 3.204.B: None (the default, dev's rule) ranges every detection by
        # the nearest return in its gate; a number leaves a detection whose
        # gate straddles a depth edge that wide unplaced (`straddles_edge`).
        if edge_gap_m is not None and not (math.isfinite(edge_gap_m) and edge_gap_m > 0):
            # NaN would switch the gate off silently, 0 would drop everything.
            raise ValueError(f"edge_gap_m must be None or a finite number > 0; got {edge_gap_m!r}")
        self.edge_gap_m = edge_gap_m
        # 3.50.D5: the saved map whose frame the positions are in (the pose's
        # `frame_id`), the same across sessions; None when the frame lives
        # only with this map. With one, frames are accepted by it, so a
        # container restart onto the same saved map keeps recording.
        self.frame_id: Optional[str] = None
        self.carried_from: Optional[str] = None
        self.carried = 0
        # The chain's position: the carried report's `carry_seq` plus one, so
        # the store finds the newest by lineage, not by a clock (review 1).
        self.carry_seq = 0
        # A failed lookup detaches: no frame_id is taken, so this mission's
        # report can never stand in for the chain it could not read.
        self._detached = False
        self.landmarks: list = []
        self.frames = 0
        self.observations = 0
        self.unplaced = 0
        self.no_pose = 0
        self._next_id = 1

    # ---------- feeding ----------

    def observe(self, detections: Optional[Iterable[dict]], pose: dict, scan: dict,
                pan_deg: float = 0.0, fov_deg: float = DEFAULT_FOV_DEG,
                room: str = "unknown", step: Optional[int] = None,
                lidar_x_m: Optional[float] = None,
                asked: Optional[Iterable[str]] = None,
                floor_camera: Optional[dict] = None) -> None:
        """One frame. `lidar_x_m`: the body's lidar offset (`scan_returns`). `detections` is `[{label, bearing_deg}]` with bearings
        off the CAMERA axis, clockwise; None means the detector did not run
        on this frame (no misses can be inferred from it), [] means it ran
        and saw nothing.

        3.460.B. `asked`: the names the detector was asked for, as its
        detections are labelled; only a landmark with one of them can be missed
        (None: any can; empty: none can). `floor_camera`:
        `floor_eye.floor_camera_of(config)`; with it, a detection carrying
        `box`, `image_size`, `tilt_deg` and `tilt_known` as `Perception`
        reports them is also ranged by the floor under it (`_range_of`)."""
        if detections is None:
            return
        if not pose or not pose.get("usable"):
            self.no_pose += 1
            return
        if not self._same_frame(pose):
            # Coordinates from another map are meaningless here
            # (`get_pose()`'s map_id rule); never mix them.
            self.no_pose += 1
            return
        self.frames += 1
        returns = scan_returns(scan, lidar_x_m)
        joined = set()      # seen in this frame (no miss for these)
        unplaced = []       # (label, body bearing) seen but with no range
        for d in detections:
            label = str(d.get("label", "")).strip().lower()
            if not label or d.get("bearing_deg") is None:
                continue
            self.observations += 1
            bearing = _wrap(pan_deg + float(d["bearing_deg"]))
            rng, source = self._range_of(d, returns, bearing, floor_camera)
            if rng is None or rng > MAX_RANGE_M:
                self.unplaced += 1
                if rng is None:
                    # Seen, with nothing to range it by: spares a miss. A far
                    # return is not that -- the lidar saw past (3.60).
                    unplaced.append((label, bearing))
                continue
            x, y = _place(pose, bearing, rng)
            if self.sight:
                label = self._kept_name(label, x, y)
            lm = self._match(label, x, y)
            if lm is None:
                # 3.55: never in the list without a point -- a reader
                # (summary()) once met one between these two lines.
                lm = Landmark(id=self._next_id, room=room, first_step=step,
                              points=[(x, y, label)])
                self._next_id += 1
                self.landmarks.append(lm)
            else:
                lm.add(x, y, label)
            lm.sight = lm.sight or self.sight           # 3.460.C: once, for good
            lm.last_step = step
            if lm.first_step is None:
                lm.first_step = step      # 3.50.D5: a carried landmark's first sighting here
            self._count_look(lm, label, x, y, pose, joined)
            if label == lm.label:
                # 3.175.B: seen as itself. A vote under another name (another
                # object where it was, within RELABEL_M) is not a sighting.
                lm.seen_seq = self.carry_seq
                top = None if floor_camera is None else _top_height_m(d, floor_camera, rng)
                if top is not None:
                    lm.height_m, lm.range_from, lm._height_frame = top, source, self.frames
            lm.seen_as(label)                           # 3.460.C
            # 3.60: seen again, from anywhere, so the last miss was the
            # detector dropping it -- not only when this look counted.
            lm._pending_miss = None
            joined.add(lm.id)
        if returns:
            # 3.60: no scan, no miss. Without one nothing seen could be
            # placed (so nothing joined) and nothing can be found occluded.
            names = _asked_names(asked)
            if names is not None:
                # 3.460.B: nobody looked for these, so they are passed over as
                # a thing just seen is: the stale hold, the pending miss and
                # the saved viewpoint are all left alone.
                passed = {lm.id for lm in self.landmarks
                          if not all(_name(n) in names for n in lm.names())}
                self._look_for(names, passed - joined, pose, returns, pan_deg, fov_deg, unplaced)
                joined |= passed
            self._misses(pose, returns, pan_deg, fov_deg, joined, unplaced)

    def _range_of(self, det: dict, returns: list, bearing: float,
                  camera: Optional[dict]) -> tuple:
        """(range_m, RANGE_LIDAR or RANGE_FLOOR) to place a detection by, or
        (None, None) for one that is only a bearing (and spares a miss)."""
        rng = range_at(returns, bearing)
        edge = (rng is not None and rng <= MAX_RANGE_M and self.edge_gap_m is not None
                and straddles_edge(returns, bearing, self.edge_gap_m))
        near, floor, cut = _floor_casts(det, camera)
        if rng is not None and not edge:
            if near is not None:
                # 3.460.B: well past the floor contact, the lidar is on
                # something behind it.
                return ((near, RANGE_FLOOR) if rng > near + FLOOR_PAST_M
                        else (rng, RANGE_LIDAR))
            if (floor is None or abs(rng - floor) <= FLOOR_PAST_M
                    or (cut and rng < floor)):
                # Past the reach two coarse ranges can agree by chance, so the
                # top is asked too (M216); one it cannot read says nothing.
                top = None if floor is None or cut else _top_height_m(det, camera, rng)
                if top is not None and top < LIDAR_PLANE_M:
                    return None, None
                return rng, RANGE_LIDAR
            return None, None       # past the cast's reach (or cut), and they disagree
        # No lidar range: no return, or 3.204.B's edge -- the nearest return
        # may be a jamb in front of it. Only a range that would be placed is
        # dropped for an edge: a far one spares nothing. The floor contact
        # does not read that return, so it may stand in, unless it lands past
        # everything in the gate: a thing off the floor, cast through the wall.
        if near is None or (edge and near > FLOOR_PAST_M + max(
                r for b, r in returns if abs(_wrap(b - bearing)) <= RANGE_GATE_DEG)):
            return None, None
        return near, RANGE_FLOOR

    def _same_frame(self, pose: dict) -> bool:
        """Whether this pose's coordinates mean what the landmarks' do,
        adopting the first pose's map (and saved frame) when none is held."""
        if self.frame_id is not None:
            if pose.get("frame_id") != self.frame_id:
                return False
            if self.map_id is None:
                self.map_id = pose.get("map_id")
            return True
        if self.map_id is None:
            self.map_id = pose.get("map_id")
            self.frame_id = None if self._detached else pose.get("frame_id")
            return True
        return pose.get("map_id") == self.map_id

    def adopt(self, pose: dict) -> None:
        """3.70 S4: take this pose's map and saved frame now, as the first
        recorded frame would (`_same_frame`) -- so a mission whose frames
        carry no detections (the car's, until 3.76 E) still saves on its
        saved map. A no-op once a map is held or after `detach()`."""
        if self.map_id is None and self.frame_id is None and not self._detached:
            self._same_frame(pose)

    def detach(self) -> None:
        """3.50.D5: the earlier landmarks could not be read -- record on this
        map only, never as the saved map's head (review 1). Clears a
        `frame_id` already taken (review 2), so it always holds."""
        self._detached = True
        self.frame_id = None

    def seed(self, frame_id: Optional[str], report: Optional[dict]) -> int:
        """3.50.D5: start this inventory from an earlier mission's `report()`
        saved on the same saved map, before it has recorded anything. Each
        landmark with belief at least `CARRY_MIN_BELIEF` comes back as one
        point at its saved position, with its belief and its votes (weights
        beside this mission's looks, bounded by `CARRY_WEIGHT`, the saved
        label first); a new
        sighting within `MERGE_M` joins it. Nothing is carried for no frame,
        another frame, or once recording has begun. Returns how many
        landmarks were carried."""
        if (not frame_id or not isinstance(report, dict) or report.get("frame_id") != frame_id
                or self.landmarks or self.frames
                or self.frame_id not in (None, frame_id)):
            return 0
        lo, hi = -SCORE_CLAMP, SCORE_CLAMP
        carried = 0
        for d in list(report.get("reported") or []) + list(report.get("candidates") or []):
            try:
                label = str(d["label"]).strip().lower()
                x, y, belief = float(d["x_m"]), float(d["y_m"]), float(d["belief"])
            except (KeyError, TypeError, ValueError):
                continue
            if not label or not all(map(math.isfinite, (x, y, belief))):
                continue
            if belief < CARRY_MIN_BELIEF:
                continue                  # more evidence it is gone: not carried
            b = min(max(belief, 1e-6), 1 - 1e-6)
            lm = Landmark(id=self._next_id, room=str(d.get("room") or "unknown"),
                          first_step=None, points=[(x, y, label)],
                          score=min(hi, max(lo, math.log(b / (1 - b)))), carried=True)
            raw = d.get("votes") if isinstance(d.get("votes"), dict) else {}
            # Names as labels are (lower case, stripped); the saved label's
            # weight first, so a tie keeps the name it had (the store writes
            # votes in key order); bounded by CARRY_WEIGHT (review 4).
            votes = Counter()
            for voted in sorted(raw, key=lambda v: str(v).strip().lower() != label):
                n, name = raw[voted], str(voted).strip().lower()
                if isinstance(n, bool) or not isinstance(n, (int, float)):
                    continue
                if name and math.isfinite(n) and n > 0:
                    votes[name] += n
            lm._carried_votes, lm._votes = _bounded(votes), None
            lm.seen_seq = _seen_seq(d.get("seen_seq"), carry_seq_of(report))   # 3.175.B
            lm.height_m, lm.range_from = _saved_height(d)                      # 3.460.B
            lm.not_found = saved_not_found(d, carry_seq_of(report), lm.seen_seq)   # 3.460.C
            lm.sight = SIGHT_PERCEPTION if d.get("sight") else None
            lm._height_frame = 0 if lm.height_m is not None else -1
            self._next_id += 1
            self.landmarks.append(lm)
            carried += 1
        self.frame_id = frame_id
        self.carried = carried
        self.carry_seq = carry_seq_of(report) + 1
        # The mission's id where the report has one (the brain's), else its text.
        mission = report.get("mission_id") or report.get("mission")
        self.carried_from = mission if isinstance(mission, str) else None
        return carried

    def _count_look(self, lm: Landmark, label: str, x: float, y: float, pose: dict,
                    joined: set) -> None:
        """This frame's look at `lm`, after the point (x, y) was added to it;
        folds in any landmarks the point now bridges (`_absorb`).

        The merged object gets ONE look from this frame, in whichever order
        the merge happens (3.55). Each landmark taking part is due its
        score, plus one look if this pose is a new view for it and it was
        not already seen this frame; the merged score is the largest due.
        Hits and votes are a look per frame by construction (3.60): looks
        are keyed by frame, and a merge unions them. With nothing to merge
        this is the plain rule: a new viewpoint is one hit."""
        frame = self.frames
        others = [o for o in self.landmarks
                  if o is not lm and o.label == label and o.near(x, y, MERGE_M)]
        parts = [lm] + others
        fresh = [o for o in parts if o.id not in joined and _new_view(o._hit_pose, pose)]
        deserved = max(min(SCORE_CLAMP, o.score + L_HIT) if o in fresh else o.score
                       for o in parts)
        self._absorb(lm, others)
        lm.score = deserved
        if fresh and frame not in lm._looks:
            lm._looks[frame], lm._votes = label, None
        if frame in lm._looks:
            lm._hit_pose = dict(pose)

    def _kept_name(self, label: str, x: float, y: float) -> str:
        """3.460.C (M226): the name a real detector's sighting counts for. It was
        asked for the target's words, and a landmark here whose own label ends in
        them, as whole words ("red backpack" for "backpack"), is one of those: it
        keeps its name. An exact name here comes first."""
        here = [lm for lm in self.landmarks if lm.near(x, y, MERGE_M)]
        if any(lm.label == label for lm in here):
            return label
        ends = [lm for lm in here if _ends_in(lm.label, label)]
        return min(ends, key=lambda lm: math.hypot(lm.x - x, lm.y - y)).label if ends else label

    def _match(self, label: str, x: float, y: float) -> Optional[Landmark]:
        same = [lm for lm in self.landmarks if lm.label == label and lm.near(x, y, MERGE_M)]
        if same:
            return same[0]
        # 3.460.C (M227): on a find a real detector's every sighting is named by
        # the target, so beside a thing of another name it is another thing,
        # unless it is that name in full.
        other = [lm for lm in self.landmarks if lm.near(x, y, RELABEL_M)
                 and (not self.sight or _ends_in(label, lm.label))]
        return other[0] if other else None

    def _absorb(self, keep: Landmark, others: list) -> None:
        """Complete the single linkage: `others` -- same-label landmarks a
        point within `MERGE_M` of them bridges to `keep` (found once, by
        `_count_look`) -- are folded into `keep`. The score is the larger
        one, never the sum -- two landmarks of one object may hold the same
        look, so a merge must not raise belief by itself. Looks and misses
        are unions by frame, and the viewpoints are whichever part's are
        newest (3.60: the absorbed part's were dropped)."""
        for other in others:
            keep.take(other)
            if other._looks and max(other._looks) > max(keep._looks, default=0):
                keep._hit_pose = other._hit_pose
            for frame, voted in other._looks.items():
                keep._looks.setdefault(frame, voted)
            if other._carried_votes:
                # Two carried parts may hold the same saved frames' votes: the
                # merge weighs no more than the heavier part (review 4).
                cap = max(sum(keep._carried_votes.values()), sum(other._carried_votes.values()))
                keep._carried_votes = _bounded(keep._carried_votes + other._carried_votes, cap)
            keep._votes = None
            keep.carried = keep.carried or other.carried
            seqs = [q for q in (keep.seen_seq, other.seen_seq) if q is not None]
            keep.seen_seq = max(seqs) if seqs else None     # 3.175.B: the newer sighting
            if other._height_frame > keep._height_frame:             # 3.460.B: the newer
                keep.height_m, keep.range_from = other.height_m, other.range_from
                keep._height_frame = other._height_frame
            # 3.460.C: fed by a real detector, in part, is fed by one. Of two
            # `not_found` for a target the newer; one older than the merged
            # sighting is over.
            keep.sight = keep.sight or other.sight
            merged = dict(keep.not_found)
            for target, seq in other.not_found.items():
                merged[target] = max(seq, merged.get(target, seq))
            keep.not_found = _newest({t: q for t, q in merged.items()
                                      if keep.seen_seq is None or q >= keep.seen_seq})
            keep._missed |= other._missed
            keep._missed -= keep._looks.keys()   # a frame that saw a part did not miss it
            keep.score = max(keep.score, other.score)
            if other._miss_frame is not None and (keep._miss_frame is None
                                                  or other._miss_frame > keep._miss_frame):
                keep._miss_pose, keep._miss_frame = other._miss_pose, other._miss_frame
            if keep.first_step is None or (other.first_step is not None
                                           and other.first_step < keep.first_step):
                keep.first_step, keep.room = other.first_step, other.room
            self.landmarks.remove(other)

    @staticmethod
    def _looked_at(lm, pose, returns, pan_deg, fov_deg) -> Optional[float]:
        """The miss rule's geometry: the landmark's body bearing when this frame
        looked at its place -- in the field, near enough, nothing in front --
        else None."""
        bearing, dist = _bearing_to(pose, lm.x, lm.y)
        if (abs(_wrap(bearing - pan_deg)) > fov_deg / 2 - MISS_FOV_MARGIN_DEG
                or not 0.3 <= dist <= MISS_RANGE_M):
            return None
        rng = range_at(returns, bearing)
        if rng is not None and rng < dist - OCCLUSION_M:
            return None                       # something in front of it
        return bearing

    def _look_for(self, names, ids, pose, returns, pan_deg, fov_deg, unplaced) -> None:
        """3.460.C: of the landmarks `ids`, which the miss rule passes over,
        those a find for an asked name would recall, looked at without it."""
        for lm in self.landmarks:
            wanted = [t for t in names if t and t in _name(lm.label)] if lm.id in ids else []
            bearing = self._looked_at(lm, pose, returns, pan_deg, fov_deg) if wanted else None
            if bearing is None:
                continue
            for target in wanted:
                if not any((label == lm.label or _name(label) == target)
                           and abs(_wrap(b - bearing)) <= GROUP_DEG for label, b in unplaced):
                    lm.look_without(target, pose, self.carry_seq)
                    lm.sight = lm.sight or self.sight

    def _misses(self, pose, returns, pan_deg, fov_deg, joined, unplaced=()) -> None:
        for lm in self.landmarks:
            if lm.id in joined:
                continue
            bearing = self._looked_at(lm, pose, returns, pan_deg, fov_deg)
            if bearing is None:
                continue
            if any(label == lm.label and abs(_wrap(b - bearing)) <= GROUP_DEG
                   for label, b in unplaced):
                continue                      # seen there, just not ranged (3.60)
            if _new_view(lm._miss_pose, pose):
                lm._miss_pose, lm._miss_frame = dict(pose), self.frames
                lm.sight = lm.sight or self.sight     # 3.460.C: a look lowers it, so it fed it
                if lm.carried and lm.seen_seq != self.carry_seq:
                    # 3.175.B: carried, unseen this mission, and looked at:
                    # stale for the chain, before the forgiveness.
                    lm.score = min(lm.score, STALE_SCORE)
                if lm._pending_miss is None:
                    lm._pending_miss = self.frames   # forgiven unless the next look agrees
                    continue
                # Two looks in a row without it: both count.
                lm.score = max(-SCORE_CLAMP, lm.score + 2 * L_MISS)
                lm._missed |= {lm._pending_miss, self.frames}
                lm._pending_miss = None

    # ---------- reading ----------

    def report(self) -> dict:
        items = sorted((lm.as_dict() for lm in self.landmarks),
                       key=lambda d: (-d["belief"], d["label"]))
        return {
            "map_id": self.map_id,
            "frame_id": self.frame_id,               # 3.50.D5
            "carried_from": self.carried_from,
            "carry_seq": self.carry_seq,
            "reported": [d for d in items if d["reported"]],
            "candidates": [d for d in items if not d["reported"]],
            "counts": self.counts(),
            **({"sight": self.sight} if self.sight else {}),     # 3.460.C
            "params": {"l_hit": L_HIT, "l_miss": L_MISS, "report_belief": REPORT_BELIEF,
                       "merge_m": MERGE_M, "new_view_m": NEW_VIEW_M,
                       "new_view_deg": NEW_VIEW_DEG},
        }

    def counts(self) -> dict:
        return {"frames": self.frames, "observations": self.observations,
                "unplaced": self.unplaced, "no_pose": self.no_pose,
                "landmarks": len(self.landmarks),
                "reported": sum(lm.belief >= REPORT_BELIEF for lm in self.landmarks),
                "carried": self.carried}

    def summary(self) -> str:
        r = self.report()
        names = Counter(d["label"] for d in r["reported"])
        listed = ", ".join(f"{n} x{c}" if c > 1 else n for n, c in names.most_common())
        return (f"inventory: {len(r['reported'])} reported, {len(r['candidates'])} "
                f"candidates from {r['counts']['frames']} frames"
                + (f" -- {listed}" if listed else ""))
