# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/stairs.py -- 3.244: stairs or a drop seen by the local perception
tier; a second layer, never the guard.

The user, 2026-11-29: no cliff sensors, and the OAK-D's drop guard cannot see
glossy hardwood in daylight, so runs are attended with it off. This layer
recognises a flight of stairs in the pan-tilt camera's frames (YOLOE text
prompts, `STAIRS_CLASSES`, in the floor eye's one call), and then:

* **marks** a strip of hazard zones along the flight's edge and a row
  beyond it, through 3.239's hazard list, so explore's goals, reach and
  escape gate treat it as a wall and nav2 gets each point as a keepout disc;
* **slows**: explore asks the navigator for a speed cap and, where none is
  served, stops its own goal and holds still for a second look
  (`brain/explore.py`).

A first sighting is **provisional** (a short life); a second within
`confirm_s` whose edge centre lands within MATCH_M, seen from a spot
CONFIRM_MOVE_M away or a heading CONFIRM_TURN_DEG off the first, confirms
it (the same still view again proves nothing), and a confirmed strip lives
for `confirmed_ttl_s`: stairs do not move. The local
VLM may confirm too (`vlm_confirm`, never the cloud).

**Steers only** (rule 4): nothing here moves the robot or vetoes a move.
Every input it cannot use marks nothing.
"""

import math
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from brain import hazards as hazards_mod

# YOLOE's text prompts for a flight or a drop. Several words for one thing:
# an open-vocabulary detector answers some phrasings better than others, and
# the scorer (control/stairs_eval.py) reports each label's share.
STAIRS_CLASSES = ("stairs", "staircase", "stairway", "steps", "step down")
SOURCE = "stairs"           # the hazard list's source name for a strip's points

EDGE_STEP_M = 0.25          # points along the edge this far apart (zones 0.30 wide)
BEYOND_M = 0.30             # the second row, this far past the edge, away from the robot
MAX_EDGE_M = 1.5            # an edge wider than this is cut about its centre (a wide flight)
NO_EDGE_HALF_M = 0.375      # a detection with no edge (the sim's): this far either side
MATCH_M = 0.5               # a sighting whose edge centre is this near a strip's is that strip
CONFIRM_MOVE_M = 0.15       # a confirming look comes from this far from the first one's spot,
CONFIRM_TURN_DEG = 10.0     # or turned this far: not the same still view again (bug pass)
MAX_POINTS = 28             # a strip keeps at most this many points, two sightings' worth, well
                            # under the hazard list's CAP (review: one strip could fill it)
VLM_TARGET = "a staircase or a drop-off"


def _sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def _spot(pose: dict) -> tuple:
    return float(pose["x_m"]), float(pose["y_m"]), float(pose.get("heading_deg") or 0.0)


def _moved(a: tuple, b: tuple) -> bool:
    turn = abs((b[2] - a[2] + 180.0) % 360.0 - 180.0)
    return math.hypot(b[0] - a[0], b[1] - a[1]) >= CONFIRM_MOVE_M or turn >= CONFIRM_TURN_DEG


def strip_points(det: dict, pose: dict, pan_deg: float) -> Optional[tuple]:
    """(edge centre (x, y), [(x, y), ...]) in the house frame for one stairs
    detection (the simulator's shape, plus the eye's `edge`), or None when it
    has no usable bearing and range."""
    try:
        b, r = float(det["bearing_deg"]), float(det["distance_m"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(b) and math.isfinite(r)) or r <= 0:
        return None
    centre = hazards_mod._point(pose, float(pan_deg) + b, r)
    robot = (float(pose["x_m"]), float(pose["y_m"]))
    away = _sub(centre, robot)
    n = math.hypot(*away)
    if n < 1e-6:
        return None
    ux, uy = away[0] / n, away[1] / n             # from the robot to the edge
    left = right = None
    edge = det.get("edge")
    if isinstance(edge, (list, tuple)) and len(edge) == 2:
        try:
            vals = [float(edge[0][0]), float(edge[0][1]), float(edge[1][0]), float(edge[1][1])]
            if all(math.isfinite(v) for v in vals) and vals[1] > 0 and vals[3] > 0:
                left = hazards_mod._point(pose, float(pan_deg) + vals[0], vals[1])
                right = hazards_mod._point(pose, float(pan_deg) + vals[2], vals[3])
        except (TypeError, ValueError, IndexError):
            left = right = None
    if left is None:
        # Across the line of sight, NO_EDGE_HALF_M either side of the centre.
        px, py = -uy, ux
        left = (centre[0] - px * NO_EDGE_HALF_M, centre[1] - py * NO_EDGE_HALF_M)
        right = (centre[0] + px * NO_EDGE_HALF_M, centre[1] + py * NO_EDGE_HALF_M)
    else:
        centre = ((left[0] + right[0]) / 2.0, (left[1] + right[1]) / 2.0)
    span = _sub(right, left)
    width = math.hypot(*span)
    if width > MAX_EDGE_M:
        k = MAX_EDGE_M / width
        left = (centre[0] - span[0] * k / 2.0, centre[1] - span[1] * k / 2.0)
        right = (centre[0] + span[0] * k / 2.0, centre[1] + span[1] * k / 2.0)
        span, width = _sub(right, left), MAX_EDGE_M
    steps = max(1, int(math.ceil(width / EDGE_STEP_M)))
    edge_pts = [(left[0] + span[0] * i / steps, left[1] + span[1] * i / steps)
                for i in range(steps + 1)]
    pts = edge_pts + [(x + ux * BEYOND_M, y + uy * BEYOND_M) for x, y in edge_pts]
    return centre, pts


class StairsWatch:
    """The stairs strips seen this mission and the slow window they open.

    `observe()` takes one tick's stairs detections and writes the strips'
    points into `hazards` (a `brain.hazards.HazardList`); it returns what
    happened, as ("new" | "confirmed", strip) pairs. Explore reads
    `slow_until` / `hold_until`. `vlm_fn` (frame -> True | False | None) is
    asked at most once per strip, on its own worker thread (`ask_vlm`), and
    its answer read on a later tick (`poll_vlm`): a slow VLM never holds a
    tick."""

    def __init__(self, *, provisional_ttl_s: float = 60.0, confirmed_ttl_s: float = 3600.0,
                 confirm_s: float = 15.0, slow_s: float = 10.0, hold_s: float = 2.0,
                 cap_m_s: float = 0.10, verb_speed: int = 20,
                 vlm_fn: Optional[Callable[[dict], Optional[bool]]] = None):
        self.provisional_ttl_s, self.confirmed_ttl_s = float(provisional_ttl_s), float(confirmed_ttl_s)
        self.confirm_s, self.slow_s, self.hold_s = float(confirm_s), float(slow_s), float(hold_s)
        self.cap_m_s, self.verb_speed = float(cap_m_s), int(verb_speed)
        self.vlm_fn = vlm_fn
        self._vlm_pool = None
        self._vlm_asks: list = []     # (strip, future)
        self.strips: list = []        # dicts: id, cx, cy, points, first, last, confirmed, asked
        self._next = 0
        self.slow_until = 0.0         # explore's own verbs are capped until then
        self.cap_asked_at = -math.inf
        self.cap_ok = False           # the navigator's last answer to the cap
        self.cap_reason = None
        self.held_at = -math.inf
        self.hold_until = 0.0         # explore holds still until then (no cap served)
        self.counts = {"sightings": 0, "strips": 0, "confirmed": 0, "vlm_yes": 0,
                       "vlm_no": 0, "vlm_none": 0, "cap_accepted": 0, "cap_refused": 0,
                       "cap_renewed": 0, "cap_renew_refused": 0, "holds": 0}

    def _alive(self, s: dict, now: float) -> bool:
        ttl = self.confirmed_ttl_s if s["confirmed"] else self.provisional_ttl_s
        return now - s["last"] <= ttl

    def _mark(self, s: dict, pts, now: float, hazards, label: str) -> None:
        ttl = self.confirmed_ttl_s if s["confirmed"] else self.provisional_ttl_s
        for x, y in pts:
            hazards.add(x, y, now, SOURCE, label, ttl_s=ttl)

    def confirm(self, s: dict, now: float, hazards, label: str = "stairs") -> None:
        """Make `s` confirmed: its points re-marked with the long life."""
        if s["confirmed"]:
            return
        s["confirmed"] = True
        s["last"] = now
        self.counts["confirmed"] += 1
        self._mark(s, s["points"], now, hazards, label)

    def observe(self, detections, pose: dict, pan_deg: float, now: float, hazards) -> list:
        self.strips = [s for s in self.strips if self._alive(s, now)]
        out = []
        for det in detections or ():
            try:
                label = str(det.get("label") or "stairs")
                got = strip_points(det, pose, pan_deg) if label in STAIRS_CLASSES else None
            except (AttributeError, KeyError, TypeError, ValueError):
                got = None          # review: one bad detection never loses the others' events
            if got is None:
                continue
            self.counts["sightings"] += 1
            (cx, cy), pts = got
            near = [s for s in self.strips if math.hypot(s["cx"] - cx, s["cy"] - cy) <= MATCH_M]
            s = min(near, key=lambda s: math.hypot(s["cx"] - cx, s["cy"] - cy)) if near else None
            if s is None:
                s = {"id": self._next, "cx": cx, "cy": cy, "points": list(pts), "first": now,
                     "last": now, "confirmed": False, "asked": False, "seen_from": _spot(pose)}
                self._next += 1
                self.strips.append(s)
                self.counts["strips"] += 1
                self._mark(s, pts, now, hazards, label)
                out.append(("new", s))
                continue
            s["points"] = (s["points"] + list(pts))[-MAX_POINTS:]
            if s["last"] < now and not s["confirmed"]:
                if now - s["first"] > self.confirm_s:
                    # Too late to confirm the first: a fresh first look.
                    s["first"], s["seen_from"] = now, _spot(pose)
                elif _moved(s["seen_from"], _spot(pose)):
                    # A second look, from another spot or heading: confirmed.
                    # (The same still view seen again proves nothing: bug pass.)
                    self.confirm(s, now, hazards, label)
                    out.append(("confirmed", s))
                    continue
            new_tick = s["last"] < now
            s["last"] = now
            self._mark(s, pts, now, hazards, label)
            if new_tick:
                out.append(("seen", s))
        return out

    def ask_vlm(self, s: dict, frame: dict) -> bool:
        """Put `frame` to the local VLM for strip `s`, once per strip; False
        when there is no VLM, it was asked already, or one ask is still out."""
        if self.vlm_fn is None or s["asked"] or s["confirmed"] or self._vlm_asks:
            return False
        if self._vlm_pool is None:
            self._vlm_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stairs-vlm")
        try:
            fut = self._vlm_pool.submit(self.vlm_fn, frame)
        except RuntimeError:          # closed
            return False
        s["asked"] = True
        self._vlm_asks.append((s, fut))
        return True

    def poll_vlm(self, now: float, hazards) -> list:
        """The VLM's finished answers: ("vlm_yes" | "vlm_no" | "vlm_none",
        strip). A yes confirms a strip still live; a no or no answer leaves
        it provisional, to lapse unless seen again."""
        out, keep = [], []
        for s, fut in self._vlm_asks:
            if not fut.done():
                keep.append((s, fut))
                continue
            try:
                ans = fut.result()
            except Exception:  # noqa: BLE001 -- the confirmer never raises; belt and braces
                ans = None
            kind = {True: "vlm_yes", False: "vlm_no"}.get(ans, "vlm_none")
            self.counts[kind] += 1
            if ans is True and s in self.strips and self._alive(s, now):
                self.confirm(s, now, hazards)
            out.append((kind, s))
        self._vlm_asks = keep
        return out

    def close(self) -> None:
        """The VLM's worker goes, and its client with it."""
        if self._vlm_pool is not None:
            self._vlm_pool.shutdown(wait=False, cancel_futures=True)
        self._vlm_asks = []
        close = getattr(self.vlm_fn, "close", None)
        self.vlm_fn = None
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 -- a close never raises
                pass

    def reset(self) -> None:
        """A new map (a new SLAM session): the strips' points lie in another
        frame, so they go. An ask still out stays counted and its worker
        busy, but its answer confirms nothing (its strip is gone; review).
        The slow and hold windows stand: they are about now, not a place."""
        self.strips = []

    def unasked(self, now: float) -> list:
        """Provisional strips seen this tick and never put to the VLM (one
        refused while another ask was out; review)."""
        if self.vlm_fn is None or self._vlm_asks:
            return []
        return [s for s in self.strips if not s["asked"] and not s["confirmed"] and s["last"] == now]

    def slowed(self, now: float) -> bool:
        return now < self.slow_until

    def status(self) -> dict:
        return {**self.counts, "live": len(self.strips),
                "confirmed_live": sum(1 for s in self.strips if s["confirmed"])}


def vlm_confirmer(client, yes_at: float = 0.5,
                  no_below: float = 0.1) -> Callable[[dict], Optional[bool]]:
    """frame -> True (a clear yes), False (a clear no) or None (anything
    else: absent, busy, timeout, unparsed, the band between) from a
    `LocalVLMClient` asked the identity question with `VLM_TARGET` as its
    target; the bands are the tiered policy's (`tier_local_no_below`, 0.5).
    Never raises."""
    def ask(frame: dict) -> Optional[bool]:
        try:
            got = client.ask(frame) or {}
        except Exception:  # noqa: BLE001 -- absent or broken: no answer
            return None
        if got.get("status") != "answered":
            return None
        score = got.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            return None
        if score >= yes_at:
            return True
        if score <= no_below:
            return False
        return None
    ask.close = getattr(client, "close", None) or (lambda: None)
    return ask


def settings_from_config(config: dict) -> dict:
    """`StairsWatch`'s settings from the brain's config (`stairs_*`)."""
    return {"provisional_ttl_s": config["stairs_provisional_ttl_s"],
            "confirmed_ttl_s": config["stairs_confirmed_ttl_s"],
            "confirm_s": config["stairs_confirm_s"], "slow_s": config["stairs_slow_s"],
            "hold_s": config["stairs_hold_s"], "cap_m_s": config["stairs_slow_cap_m_s"],
            "verb_speed": config["stairs_verb_speed"]}
