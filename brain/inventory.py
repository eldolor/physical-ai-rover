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

**A carried landmark looked at and not seen is stale at once** (3.175.B): on
its first miss of this mission (a new view, not yet seen this mission) its
belief is held to at most `STALE_BELIEF`, under `REPORT_BELIEF` but still
carried, before the forgiveness above applies. A stale recall then never
leads the next mission back to a place the target has left (3.175.A's A3:
one look at 0.98 left it recalled again), and one later sighting from a new
view reports it again. Each landmark also keeps `seen_seq`, the `carry_seq` of
the mission that last saw it under its own label, so the runner can recall the newest first.

**A carried belief fades with time** (3.175.J). A report saved with a time
(`report(now=...)`, its top-level `t`) is faded when the next mission seeds
from it: `belief_from()` multiplies the saved belief by `2^(-dt / h)`, `dt`
the seconds since `t` and `h` the half-life of the label's class
(`fade_class()`): the median time a thing of that class stays where it was
seen. Exponential survival forgets its past, so fading each report from its
own time composes along a chain to the fade since the newest sighting. A row
that fades under `CARRY_MIN_BELIEF` is not carried. `FADE_HALF_LIFE_S` is
empty until the Rover's real moves set it (3.175.D): no fade. A report with
no `t` is never faded.

## A history per place (3.175.I)

Each landmark keeps one entry per mission that carried or made it, newest
`HISTORY_N`: the mission's `carry_seq` and id, the report's wall-clock time,
the room, the outcome there and the belief at that mission's end. The
outcome is the first of `seen` (under its own label), `missed` (looked at
from a new view and not seen), `not_reached` (a recall goal for its place
ended without arriving: `not_reached()`, which the runner calls) and
`unvisited`. A row saved before the history reads as one entry, `unknown`,
at the row's belief.

A carried landmark starts from its history (`belief_from()`: the newest
entry's belief; 3.175.J adds a fade with time there). Within a mission the
score runs as above. A recall that does not arrive changes no score: "could
not get there" is not "looked and it was not there" (3.175.F's F4 forgot 11
of 23 unmoved targets that way). It is a cost on the recall order instead,
`not_reached_cost()`: the `not_reached` entries since the newest sighting.
The runner recalls a place of cost 0 first, one of `RECALL_LATER` after
frontiers, and none of `RECALL_SKIP` or more until it is seen there again.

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

`frame_detections()` reads what a frame carries: in the simulator, the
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

from brain.goal_pose import _wrap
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
# 3.175.J: the fade's classes, by how often a thing is moved. A label not
# listed reads by its last word ("red mug" is a mug), else `unknown`.
FADE_CLASSES = {
    "furniture": ("armchair", "bathtub", "bed", "bookcase", "chair", "coffee table",
                  "desk", "dining table", "dresser", "kitchen counter", "kitchen island",
                  "refrigerator", "shoe bench", "sideboard", "sofa", "toilet",
                  "tv console", "vanity"),
    "sometimes": ("desk chair", "guitar", "laundry basket", "pet bowl", "trash can"),
    "carried": ("book", "headphones", "keys", "laptop bag", "mug", "red backpack",
                "shoes", "slippers", "toy car", "towel", "tv remote", "umbrella",
                "water bottle"),
}
DAY_S = 86400.0
# 3.175.J: each class's half-life in seconds, set from the Rover's real moves
# (3.175.D). Empty: no fade, as before 3.175.J. A class it does not name
# does not fade.
FADE_HALF_LIFE_S: dict = {}
# 3.175.J: the simulator's [PLACEHOLDER]s, for the sweep only; written in the
# plan before any run and never fitted to the sweep's gaps.
SIM_PLACEHOLDER_HALF_LIFE_S = {"furniture": 365 * DAY_S, "sometimes": 14 * DAY_S,
                               "carried": 1 * DAY_S, "unknown": 3 * DAY_S}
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
# 3.175.I: a landmark's history, its newest entries (holds the not-reached
# count back to the newest sighting, and that sighting's time for 3.175.J).
HISTORY_N = 8
# First match wins; `unknown` is a row saved before the history.
OUTCOMES = ("seen", "missed", "not_reached", "unvisited", "unknown")
# Which entry a merge keeps for one mission: `unknown` may have been a
# sighting, so it outranks all but `seen` (it stops `not_reached_cost`).
MERGE_ORDER = ("seen", "unknown", "missed", "not_reached", "unvisited")
# A recall's place this close to a carried landmark's saved point (an anchor,
# never moved by a merge) is that landmark's place.
NOT_REACHED_M = 0.05
RECALL_LATER = 1        # not reached once since the newest sighting: after frontiers
RECALL_SKIP = 2         # twice: not recalled until seen there again
# The ends of a recall goal that did not arrive (explore's goal states): the
# navigator's failure, a refusal of the goal, explore's own stall, its
# timeout. `canceled` (another hand) and `lost` (an outage) are not the place's.
NOT_REACHED_STATES = ("aborted", "rejected", "stalled", "timeout")
MISS_RANGE_M = 3.0
MISS_FOV_MARGIN_DEG = 5.0
OCCLUSION_M = 0.3
DEFAULT_FOV_DEG = 60.0  # the sim camera's; a backend states its own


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


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


STALE_SCORE = _logit(STALE_BELIEF)


def _history_belief(history: list, now: Optional[float] = None) -> float:
    """3.175.I: a carried landmark's belief, read from its history (oldest
    first, never empty): the newest entry's. 3.175.J adds the fade with the
    time since the newest sighting (`now`, epoch seconds)."""
    return float(history[-1]["belief"])


def not_reached_cost(history) -> int:
    """3.175.I: the `not_reached` entries since the newest `seen` (an
    `unknown` row, saved before the history, may have been a sighting and
    stops the count too); `missed` and `unvisited` are passed over. Not a
    list: 0."""
    n = 0
    for e in reversed(history if isinstance(history, list) else []):
        o = e.get("outcome") if isinstance(e, dict) else None
        if o in ("seen", "unknown"):
            break
        if o == "not_reached":
            n += 1
    return n


def _history_rows(raw, head: int) -> list:
    """3.175.I: a carried row's `history`, read back: entries with a known
    outcome and a finite belief in (0, 1); `seq` as `_seen_seq` reads it,
    `t` a finite number or None, the room and mission id strings or
    unknown. Ordered by `seq` (None first), newest `HISTORY_N` kept."""
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict) or e.get("outcome") not in OUTCOMES:
            continue
        b = e.get("belief")
        if isinstance(b, bool) or not isinstance(b, (int, float)) or not (0.0 < b < 1.0):
            continue
        t = e.get("t")
        t = float(t) if (isinstance(t, (int, float)) and not isinstance(t, bool)
                         and math.isfinite(t)) else None
        mid = e.get("mission_id")
        out.append({"seq": _seen_seq(e.get("seq"), head),
                    "mission_id": mid if isinstance(mid, str) else None,
                    "t": t, "room": str(e.get("room") or "unknown"),
                    "outcome": e["outcome"], "belief": float(b)})
    out.sort(key=lambda e: -1 if e["seq"] is None else e["seq"])
    return _folded(out)[-HISTORY_N:]


def _folded(history: list) -> list:
    """3.175.I: every run of `unvisited` entries as its newest, so missions
    that never went there do not push a sighting or a not-reached entry out
    of the window (bug pass). `unvisited` counts toward neither the cost nor
    the belief (only an older one of a run goes, never the newest entry)."""
    out = []
    for e in history:
        if out and e["outcome"] == "unvisited" and out[-1]["outcome"] == "unvisited":
            out[-1] = e
        else:
            out.append(e)
    return out


def _merged_history(a: list, b: list) -> list:
    """3.175.I: two carried parts' histories as one: an entry per mission
    (by `seq`: one chain gives each mission its own; entries with none only
    when identical), the one first in `MERGE_ORDER`, then the higher belief,
    where both hold one; runs of `unvisited` folded."""
    by = {}
    for e in list(a) + list(b):
        # With no seq, only an identical entry is the same one (a legacy
        # row's, carried by two parts; bug pass).
        k = e["seq"] if e["seq"] is not None else (
            "x", e["outcome"], e["belief"], e["t"], e["room"], e["mission_id"])
        have = by.get(k)
        if have is None or (MERGE_ORDER.index(e["outcome"]), -e["belief"]) < \
                (MERGE_ORDER.index(have["outcome"]), -have["belief"]):
            by[k] = e
    out = sorted(by.values(), key=lambda e: -1 if e["seq"] is None else e["seq"])
    return _folded(out)[-HISTORY_N:]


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


def fade_class(label) -> str:
    """3.175.J: the fade class of a label: listed as it is, else by its last
    word, else `unknown`."""
    name = str(label or "").strip().lower()
    for word in (name, name.split()[-1] if name.split() else ""):
        for cls, names in FADE_CLASSES.items():
            if word in names:
                return cls
    return "unknown"


def _finite_time(value) -> Optional[float]:
    """3.175.J: a time in epoch seconds, a finite number, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def belief_from(belief: float, label, t, now, half_lives: Optional[dict] = None) -> float:
    """3.175.J: a saved belief faded by the time since its report (`t`) to
    `now`, both epoch seconds: `belief * 2^(-(now - t) / h)`, `h` the
    half-life of the label's class in `half_lives` (default
    `FADE_HALF_LIFE_S`). No time on either side, no half-life for the class,
    or one that is not a positive finite number: unchanged. A `now` before
    `t` (a clock set back) fades nothing."""
    rates = FADE_HALF_LIFE_S if half_lives is None else half_lives
    t, now = _finite_time(t), _finite_time(now)
    if t is None or now is None or not rates:
        return belief
    h = _finite_time(rates.get(fade_class(label)))
    if h is None or h <= 0:
        return belief
    return belief * 2.0 ** (-max(0.0, now - t) / h)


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
    # 3.175.I: the carried entries, oldest first (this mission's is added
    # by `Inventory.report()`); a recall goal for its place that ended
    # without arriving this mission; the room it was last seen in here.
    history: list = field(default_factory=list)
    _not_reached: bool = False
    _seen_room: Optional[str] = None
    # 3.50.D5: carried from an earlier mission on the same saved map, with
    # the votes it had there -- weights beside this mission's looks, scaled to
    # total at most CARRY_WEIGHT, never rounded in memory (review 4; a report
    # writes them to 3 decimals).
    carried: bool = False
    _carried_votes: Counter = field(default_factory=Counter)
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

    @property
    def recall_cost(self) -> int:
        """3.175.I: `not_reached_cost` of the carried history (this mission's
        own entry is not in it until the report)."""
        return not_reached_cost(self.history)

    def outcome(self, seq: int) -> str:
        """3.175.I: what happened at this landmark in the mission `seq`."""
        if self.seen_seq is not None and self.seen_seq == seq:
            return "seen"
        if self._miss_pose is not None:
            return "missed"
        if self._not_reached:
            return "not_reached"
        return "unvisited"

    def as_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "x_m": round(self.x, 3),
                "y_m": round(self.y, 3), "belief": round(self.belief, 3),
                "reported": self.belief >= REPORT_BELIEF, "disputed": self.disputed,
                "hits": self.hits, "misses": self.misses,
                "votes": {k: round(v, 3) if isinstance(v, float) else v
                          for k, v in self.votes.items()},
                "room": self.room, "first_step": self.first_step,
                "last_step": self.last_step, "seen_seq": self.seen_seq, "points": self._n,
                "carried": self.carried}


class Inventory:
    """One mission's landmarks. Feed it frames with `observe()`; read it with
    `report()`. Holds no reference to a robot or a world -- the caller hands
    in the pose and scan it took with the frame."""

    def __init__(self, map_id: Optional[str] = None,
                 edge_gap_m: Optional[float] = None):
        self.map_id = map_id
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
                lidar_x_m: Optional[float] = None) -> None:
        """One frame. `lidar_x_m`: the body's lidar offset (`scan_returns`). `detections` is `[{label, bearing_deg}]` with bearings
        off the CAMERA axis, clockwise; None means the detector did not run
        on this frame (no misses can be inferred from it), [] means it ran
        and saw nothing."""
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
            rng = range_at(returns, bearing)
            if (rng is not None and rng <= MAX_RANGE_M and self.edge_gap_m is not None
                    and straddles_edge(returns, bearing, self.edge_gap_m)):
                # 3.204.B: the nearest return may be an edge in front of it;
                # held as a bearing with no return, so it still spares a miss.
                # Only a range that would be placed: a far one spares nothing.
                rng = None
            if rng is None or rng > MAX_RANGE_M:
                self.unplaced += 1
                if rng is None:
                    # Seen, with nothing to range it by: spares a miss. A far
                    # return is not that -- the lidar saw past (3.60).
                    unplaced.append((label, bearing))
                continue
            x, y = _place(pose, bearing, rng)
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
            lm.last_step = step
            if lm.first_step is None:
                lm.first_step = step      # 3.50.D5: a carried landmark's first sighting here
            self._count_look(lm, label, x, y, pose, joined)
            if label == lm.label:
                # 3.175.B: seen as itself. A vote under another name (another
                # object where it was, within RELABEL_M) is not a sighting.
                lm.seen_seq = self.carry_seq
                lm._seen_room = room          # 3.175.I: where this mission saw it
            # 3.60: seen again, from anywhere, so the last miss was the
            # detector dropping it -- not only when this look counted.
            lm._pending_miss = None
            joined.add(lm.id)
        if returns:
            # 3.60: no scan, no miss. Without one nothing seen could be
            # placed (so nothing joined) and nothing can be found occluded.
            self._misses(pose, returns, pan_deg, fov_deg, joined, unplaced)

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

    def seed(self, frame_id: Optional[str], report: Optional[dict],
             now: Optional[float] = None) -> int:
        """3.50.D5: start this inventory from an earlier mission's `report()`
        saved on the same saved map, before it has recorded anything. Each
        landmark with belief at least `CARRY_MIN_BELIEF` comes back as one
        point at its saved position, with its belief and its votes (weights
        beside this mission's looks, bounded by `CARRY_WEIGHT`, the saved
        label first); a new
        sighting within `MERGE_M` joins it. Nothing is carried for no frame,
        another frame, or once recording has begun. Returns how many
        landmarks were carried. 3.175.J: `now` (epoch seconds) fades each
        saved belief from the report's `t` (`belief_from`) before the carry
        bar; either one missing, nothing fades."""
        if (not frame_id or not isinstance(report, dict) or report.get("frame_id") != frame_id
                or self.landmarks or self.frames
                or self.frame_id not in (None, frame_id)):
            return 0
        lo, hi = -SCORE_CLAMP, SCORE_CLAMP
        carried = 0
        saved_t = _finite_time(report.get("t"))
        for d in list(report.get("reported") or []) + list(report.get("candidates") or []):
            try:
                label = str(d["label"]).strip().lower()
                x, y, belief = float(d["x_m"]), float(d["y_m"]), float(d["belief"])
            except (KeyError, TypeError, ValueError):
                continue
            if not label or not all(map(math.isfinite, (x, y, belief))):
                continue
            head = carry_seq_of(report)
            seen = _seen_seq(d.get("seen_seq"), head)                         # 3.175.B
            # 3.175.I: the belief is the history's; a row saved before it
            # is one entry at the row's belief.
            history = _history_rows(d.get("history"), head) or [
                {"seq": seen, "mission_id": None, "t": None,
                 "room": str(d.get("room") or "unknown"), "outcome": "unknown",
                 "belief": belief}]
            belief = _history_belief(history)
            belief = belief_from(belief, label, saved_t, now)              # 3.175.J
            if belief < CARRY_MIN_BELIEF:
                continue                  # more evidence it is gone: not carried
            b = min(max(belief, 1e-6), 1 - 1e-6)
            lm = Landmark(id=self._next_id, room=str(d.get("room") or "unknown"),
                          first_step=None, points=[(x, y, label)],
                          score=min(hi, max(lo, math.log(b / (1 - b)))), carried=True,
                          history=history)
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
            lm.seen_seq = seen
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

    def _match(self, label: str, x: float, y: float) -> Optional[Landmark]:
        same = [lm for lm in self.landmarks if lm.label == label and lm.near(x, y, MERGE_M)]
        if same:
            return same[0]
        other = [lm for lm in self.landmarks if lm.near(x, y, RELABEL_M)]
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
            # 3.175.I: one place's history, and what this mission did there.
            keep.history = _merged_history(keep.history, other.history)
            keep._not_reached = keep._not_reached or other._not_reached
            keep._seen_room = keep._seen_room or other._seen_room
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

    def _misses(self, pose, returns, pan_deg, fov_deg, joined, unplaced=()) -> None:
        half = fov_deg / 2 - MISS_FOV_MARGIN_DEG
        for lm in self.landmarks:
            if lm.id in joined:
                continue
            bearing, dist = _bearing_to(pose, lm.x, lm.y)
            if abs(_wrap(bearing - pan_deg)) > half or not 0.3 <= dist <= MISS_RANGE_M:
                continue
            if any(label == lm.label and abs(_wrap(b - bearing)) <= GROUP_DEG
                   for label, b in unplaced):
                continue                      # seen there, just not ranged (3.60)
            rng = range_at(returns, bearing)
            if rng is not None and rng < dist - OCCLUSION_M:
                continue                      # something in front of it
            if _new_view(lm._miss_pose, pose):
                lm._miss_pose, lm._miss_frame = dict(pose), self.frames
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

    def not_reached(self, x: float, y: float) -> int:
        """3.175.I: a recall goal sent for the carried place (x, y) ended
        without arriving. Every carried landmark there (a saved point, an
        anchor, within `NOT_REACHED_M`; never a point this mission added)
        takes `not_reached` for this mission; no score changes. Returns how
        many."""
        n = 0
        for lm in self.landmarks:
            if lm.carried and any(id(m) in lm._anchors
                                  and math.hypot(m[0] - x, m[1] - y) <= NOT_REACHED_M
                                  for m in lm.points):
                lm._not_reached = True
                n += 1
        return n

    def history_of(self, lm: Landmark, now: Optional[float] = None,
                   mission_id: Optional[str] = None) -> list:
        """3.175.I: `lm`'s carried history with this mission's entry added,
        newest `HISTORY_N`, runs of `unvisited` folded (`_folded`: six finds
        elsewhere would otherwise have ended a skip)."""
        entry = {"seq": self.carry_seq, "mission_id": mission_id,
                 "t": None if now is None else round(float(now), 3),
                 "room": lm._seen_room or lm.room, "outcome": lm.outcome(self.carry_seq),
                 "belief": round(lm.belief, 3)}
        return _folded(list(lm.history) + [entry])[-HISTORY_N:]

    # ---------- reading ----------

    def report(self, now: Optional[float] = None, mission_id: Optional[str] = None) -> dict:
        """`now` (epoch seconds) and `mission_id` stamp this mission's
        history entry (3.175.I); a caller without them leaves them None."""
        items = []
        for lm in self.landmarks:
            d = lm.as_dict()
            d["history"] = self.history_of(lm, now, mission_id)
            items.append(d)
        items.sort(key=lambda d: (-d["belief"], d["label"]))
        out = {
            "map_id": self.map_id,
            "frame_id": self.frame_id,               # 3.50.D5
            "carried_from": self.carried_from,
            "carry_seq": self.carry_seq,
            "reported": [d for d in items if d["reported"]],
            "candidates": [d for d in items if not d["reported"]],
            "counts": self.counts(),
            "params": {"l_hit": L_HIT, "l_miss": L_MISS, "report_belief": REPORT_BELIEF,
                       "merge_m": MERGE_M, "new_view_m": NEW_VIEW_M,
                       "new_view_deg": NEW_VIEW_DEG},
        }
        t = _finite_time(now)
        if t is not None:
            out["t"] = round(t, 3)
        return out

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
