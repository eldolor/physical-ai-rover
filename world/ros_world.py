# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
world/ros_world.py

Phase R5 (`PLAN-ros-alignment.md` 3.14) -- the world, as `slam_toolbox`
sees it. The file `PLAN-mapping.md` named for N6: an HTTP client of the ROS
container's bridge, and a `WorldInterface` like any other, so the robot
server, the brain and the twin read a SLAM map through the same routes they
read `MockWorld`'s.

**It converts on its side of the wall** and nowhere else. The bridge answers
in ROS's own terms -- x forward, y LEFT, yaw counter-clockwise, an
OccupancyGrid of 0-100 and -1 -- and this module turns that into the
project's x-east / y-SOUTH / clockwise-compass convention and its tri-state
cells (`world/interface.py`). Nothing here imports ROS.

**Aligning SLAM's frame to the house (sim only).** SLAM's map frame begins
wherever the robot stood when the container started. On hardware that frame
IS the map, and `map_id` says which one. In the sim the estimate must be
subtracted from the truth, so this lays SLAM's frame on the house using the
truth AT THE SESSION'S START (the bridge records it at odometry zero): the
"align the first pose" of trajectory evaluation. After that the truth is
never read to produce a pose -- the anchor is a frame choice, not a
correction. A new session (the container restarted: a new map) re-anchors.
"""

import json
import logging
import math
import threading
import time
from typing import NamedTuple, Optional, Tuple

import httpx
import numpy as np

from robot.identity import mission_headers
from world.bridge_faults import classify

from world.interface import (
    CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN, WorldInterface, unusable_map,
    unusable_pose, unusable_truth)

logger = logging.getLogger("ros_world")

# OccupancyGrid probabilities are 0-100. slam_toolbox writes 100 and 0 for
# the confident cases; these cut the middle the way nav2's map server does.
OCCUPIED_AT = 65
FREE_BELOW = 25
# A pose whose transform is older than this is not a pose (3.76 H1-13): the
# bridge answers tf2's LATEST transform, and with slam_toolbox or
# ros2_control dead that is frozen. Normal ages are under 0.1 s (TF at
# 20 Hz and slam_toolbox's 0.05 s publish period).
POSE_STALE_S = 1.0
# 3.161 review 2: a refused zone resend to a new session waits this long.
ZONES_RETRY_S = 5.0
# How often an unanchored session may ask the truth again (3.76 round 7).
TRUTH_RETRY_S = 1.0


class Anchor(NamedTuple):
    """SLAM's frame laid on the house: ours_world = R(alpha) . ours_slam + t,
    heading + alpha. Installed once per session and never changed (3.76
    round 5). `epoch` is added to map_version; it stays 0 while a session's
    anchor cannot change, and is kept so a future re-anchor has to count.
    `frame` (3.50.D5) is the bridge's saved-map id when this anchor IS that
    map's frame -- the same across sessions -- else None."""
    session: Optional[str]
    alpha: float
    t: Tuple[float, float]
    anchored_at: Optional[str]
    epoch: int = 0
    frame: Optional[str] = None


def _saved_frame(reply: dict) -> Optional[str]:
    """3.50.D5: the bridge's saved-map id on a pose reply (absent from a
    bridge that predates it, null until `slam.state` is ready)."""
    m = reply.get("map_id")
    return m if isinstance(m, str) and m else None


def _saved_dock(reply: dict, anchor: "Anchor"):
    """3.156.E (D1): the saved map's dock, in ROS's map frame (x, y,
    theta in radians, as meta.json holds it), when this reply carries one
    AND the anchor lays that same saved map's frame -- else None. A dock on
    any other frame (a first-contact anchor, a session whose map changed
    under it) would be a point on the wrong map."""
    d = reply.get("dock_pose")
    if not isinstance(d, dict) or anchor.frame is None or anchor.frame != _saved_frame(reply):
        return None
    try:
        vals = [d[k] for k in ("x", "y", "theta")]
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                   and math.isfinite(v) for v in vals):
            return None
    except (KeyError, OverflowError, TypeError):
        return None
    return float(vals[0]), float(vals[1]), float(vals[2])


def _stale(pose: dict) -> bool:
    age = pose.get("age_s")             # absent from a bridge that predates it
    return age is not None and age > POSE_STALE_S


def _ros_to_ours(x: float, y: float, yaw: float):
    """ROS (x fwd, y left, yaw CCW) -> ours in the SAME frame (x, y flipped
    to point the other way, compass heading clockwise with 0 along -y)."""
    return x, -y, (90.0 - math.degrees(yaw)) % 360.0


def _ours_to_ros(x: float, y: float):
    """The inverse of `_ros_to_ours()` for a position. Both directions of
    the flip live here, next to each other, so they cannot disagree."""
    return x, -y


def _body(r: httpx.Response):
    """The reply's JSON object, or None."""
    try:
        body = r.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


# 3.141.F1: the bridge's grid parsed, and made an array, a slice at a time.
MAP_PARSE_SLICE_BYTES = 32768
MAP_ARRAY_SLICE = 8192
_DATA_KEY = b'"data":'
_UNPARSED = object()


def _map_body(r: httpx.Response):
    """`_body(r)` for `/slam/map`, exactly, with its `data` list parsed a
    slice at a time (3.141.F1): one `json.loads` of a house's grid held the
    GIL for its whole parse (7-20 ms on the desktop, ~3x on the board) and
    made the wheel loop late. The body is split at its one `"data":[...]`:
    the rest is parsed with an empty list in its place, the list's text in
    pieces cut at commas, each `json.loads` of the same text the whole parse
    would have read, so the values are the same and the same malformed text
    fails (a piece after a comma must hold a value). Anything else -- the key
    absent, twice in the text or not at the top level, or a list holding a
    string, list or object -- is parsed in one call, as before."""
    content = r.content
    k = content.find(_DATA_KEY)
    if k < 0 or content.find(_DATA_KEY, k + 1) >= 0:
        return _body(r)
    s = k + len(_DATA_KEY)
    while s < len(content) and content[s] in b" \t\r\n":
        s += 1
    e = content.find(b"]", s)
    if content[s:s + 1] != b"[" or e < 0:
        return _body(r)
    inner = content[s + 1:e]
    if b"[" in inner or b"{" in inner or b'"' in inner:
        return _body(r)
    try:
        body = json.loads(content[:s] + b"[]" + content[e + 1:])
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("data") != []:
        return _body(r)                    # the one `"data":` was not the top level's key
    try:
        data, pos, n = [], 0, len(inner)
        while pos < n:
            cut = pos + MAP_PARSE_SLICE_BYTES
            if cut < n:
                comma = inner.find(b",", cut)
                cut = n if comma < 0 else comma
            piece = inner[pos:cut]
            if pos and not piece.strip():
                raise ValueError("nothing after a comma")  # `[1,2, ]`: the whole parse refuses it
            data.extend(json.loads(b"[" + piece + b"]"))
            pos = cut + 1
        if n and pos == n:
            raise ValueError("a trailing comma")           # the last cut was a comma at the end
    except ValueError:
        return None
    body["data"] = data
    return body


def _as_array(data):
    """`np.asarray(data)`, the same dtype and values, a slice at a time
    (3.141.F1: one call over a house's grid held the GIL ~5 ms on the
    desktop)."""
    if len(data) <= MAP_ARRAY_SLICE:
        return np.asarray(data)
    parts = [np.asarray(data[i:i + MAP_ARRAY_SLICE]) for i in range(0, len(data), MAP_ARRAY_SLICE)]
    if any(p.dtype != parts[0].dtype for p in parts):
        return np.asarray(data)            # mixed kinds: the one call's own promotion
    return np.concatenate(parts)


def _json_object(r: httpx.Response, body=_UNPARSED) -> dict:
    """A bridge reply as a dict, or an httpx.HTTPError -- the one exception
    every caller already catches. Anything but a 2xx raises, naming the
    route and keeping the bridge's own `error` text (its 503 "nav2 is not
    up"); a body that is not a JSON object (a proxy's HTML page) is a
    fault, never an answer (3.76 H, round 10's review). `body`: the reply
    already parsed (`_map_body`; None, not an object), else `_body(r)`."""
    body = _body(r) if body is _UNPARSED else body
    where = f"{r.request.method} {r.request.url.path}"
    if not r.is_success:
        why = body.get("error") if body else None
        raise httpx.HTTPStatusError(
            f"the ROS bridge answered {r.status_code} to {where}" + (f": {why}" if why else ""),
            request=r.request, response=r)
    if body is None:
        raise httpx.DecodingError(f"the ROS bridge's reply to {where} is not a JSON object",
                                  request=r.request)
    return body


def _stamp_mission(request: httpx.Request) -> None:
    for name, value in mission_headers().items():
        request.headers[name] = value


class RosWorld(WorldInterface):
    def __init__(self, bridge_url: str, secret: str = "", truth: Optional[WorldInterface] = None,
                 timeout_s: float = 2.0, client: Optional[httpx.Client] = None):
        headers = {"x-app-secret": secret.encode("utf-8")} if secret else {}
        self._http = client or httpx.Client(base_url=bridge_url.rstrip("/"), headers=headers,
                                            timeout=timeout_s)
        # 3.375: the current mission's id on each call, read at send time.
        self._http.event_hooks.setdefault("request", []).append(_stamp_mission)
        self._truth = truth
        # The anchor, replaced whole under _lock and never mutated, so a
        # reader on FastAPI's threadpool converts with one consistent anchor
        # (3.76 H1-5). One per session, installed once (round 5).
        self._lock = threading.Lock()
        self._anchor = Anchor(None, 0.0, (0.0, 0.0), None, 0)
        # The bridge's `at` on the reply that installed the anchor (3.76
        # R8): a late reply from an older session must not re-install it.
        self._anchor_at: Optional[float] = None
        self._map_cache = None
        # 3.126: the last full /slam/map reply and its ETag, replaced whole,
        # so an unchanged map is answered 304 and not sent again.
        self._raw_map = None
        self._raw_lock = threading.Lock()
        # The last first-contact truth read, (session, monotonic time), so an
        # unanchored session asks the truth at most every TRUTH_RETRY_S
        # rather than on every pose read on the motion path (round 7), and
        # the session whose truth failure has been logged (round 8).
        self._truth_tried: dict = {}     # session -> monotonic time of its last failed read
        self._truth_reading: set = set()     # sessions with a truth read in flight
        self._truth_warned: set = set()          # {(session, kind)}
        # 3.161 review: the last zone set (zones, frame_id) and the session it
        # reached. The bridge keeps zones in memory only, so a restarted
        # container (a new session on the same saved map) is sent them again.
        self._zones_last: Optional[tuple] = None
        self._zones_session: Optional[str] = None
        self._zones_resending = False
        self._zones_failed_at = -math.inf        # review 2: a refused resend waits ZONES_RETRY_S
        self._zones_warned: Optional[str] = None
        self._zones_send_lock = threading.RLock()     # one zone send at a time, the resend's check inside

    @property
    def _session(self) -> Optional[str]:
        return self._anchor.session

    @property
    def anchored_at(self) -> Optional[str]:
        return self._anchor.anchored_at

    # ---------- the anchor ----------

    def _apply(self, x: float, y: float, heading: float, anchor: Optional[Anchor] = None):
        anchor = anchor or self._anchor
        alpha, t = anchor.alpha, anchor.t
        c, s = math.cos(math.radians(alpha)), math.sin(math.radians(alpha))
        return (c * x - s * y + t[0], s * x + c * y + t[1], (heading + alpha) % 360.0)

    def _fetch_pose(self):
        r = self._http.get("/slam/pose")
        return _json_object(r)

    def _ensure_session(self, reply: dict) -> Optional[Anchor]:
        """The anchor for this reply's session -- installed once, on the
        session's first usable reply, and never changed -- or None if there
        is nothing to anchor on yet.

        The anchor is the truth AT THE SESSION'S START -- odometry zero,
        where SLAM's map frame begins -- as recorded by the bridge. It must
        not be the truth at first contact: a consumer that first asks after
        the robot has driven would fold everything SLAM got wrong so far into
        the frame, and read 0.0 cm. (The twin did exactly that on the first
        phone-size check, 2026-09-26.) At odometry zero SLAM's pose is the
        origin with yaw 0, which is compass 90 in SLAM's own frame.

        So while the bridge says its start-truth thread is still working
        (`start_truth_pending`), nothing is installed and the answer is None
        (3.76 round 5): the pose, the map and goals are unusable for those
        few seconds rather than anchored at first contact and moved later.
        Every way of moving an installed anchor raced something -- a goal
        being converted, a point chosen on the old map, a failed post -- and
        a moved anchor moves every position a consumer holds. A bridge that
        has given up (or predates the field) anchors at first contact, once.
        """
        current = self._anchor
        session, start, at = reply.get("session"), reply.get("start_truth"), reply.get("at")
        if session == current.session:
            return current
        if reply.get("map") is None:
            return None
        if start is None and reply.get("start_truth_pending") and self._truth is not None:
            return None                      # the start truth is coming: wait for it
        # Computed outside the lock: the first-contact truth is an HTTP call
        # in the 3.36 body process. Published only if no one beat us to it.
        new = self._anchor_for(session, reply, start)
        if new is None:
            return None
        with self._lock:
            if (session != self._anchor.session and at is not None
                    and self._anchor_at is not None and at < self._anchor_at):
                return None                  # a late reply from an older session (R8)
            if self._anchor is current:
                self._anchor = new
                if at is not None:
                    self._anchor_at = at
                if any(k[0] == session for k in self._truth_warned):
                    logger.info("SLAM session %s anchored (%s) after its truth "
                                "failures", session, new.anchored_at)
                # Only the current session's warnings matter: no growth
                # across container restarts.
                self._truth_warned = {k for k in self._truth_warned if k[0] == session}
                self._truth_tried = {}
            elif self._anchor.session != session:
                return None                  # a newer session landed meanwhile
            return self._anchor

    def _warn_truth_once(self, session, kind: str, why: str) -> None:
        """Once per (session, kind) -- an exception after an unusable answer
        is still logged (round 10)."""
        with self._lock:
            if (session, kind) in self._truth_warned:
                return
            self._truth_warned.add((session, kind))
        logger.warning("SLAM session %s: %s; unanchored, asking again every %.0f s",
                       session, why, TRUTH_RETRY_S)

    def _anchor_for(self, session, reply: dict, start) -> Optional[Anchor]:
        if start is not None and self._truth is not None:
            alpha = (start["heading_deg"] - 90.0 + 180.0) % 360.0 - 180.0
            # 3.50.D5: the bridge's start truth -- a matched reload replays
            # the saved map's -- lays the saved map's frame, every session.
            return Anchor(session, alpha, (start["x_m"], start["y_m"]), "session_start",
                          frame=_saved_frame(reply))
        if self._truth is not None:
            # No start truth, and none coming (the bridge gave up, or
            # predates it): first contact, and say so, because the error it
            # produces can be too small.
            est = reply.get("map")
            if est is None:
                return None
            x, y, h = _ros_to_ours(est["x_m"], est["y_m"], est["yaw_rad"])
            with self._lock:                 # round 9; single-flight since round 10's review
                if time.monotonic() - self._truth_tried.get(session, -math.inf) < TRUTH_RETRY_S:
                    return None              # failed moments ago: unanchored for now
                if session in self._truth_reading:
                    return None              # another reader is asking right now
                self._truth_reading.add(session)
            failed = "the truth answered nothing"
            truth = None
            try:
                truth = self._truth.get_truth()
            except Exception as e:  # noqa: BLE001 -- the body process down (RemoteGrid raises)
                failed = f"the truth could not be read ({e})"
            finally:
                # One critical section: this session's flag cleared (never
                # another session's) and a FAILED read stamped when it ended,
                # so no reader slips between the two (round 10's review). A
                # healthy read is never followed by a dropout.
                with self._lock:
                    self._truth_reading.discard(session)
                    if truth is None or not truth.get("usable"):
                        self._truth_tried = {session: time.monotonic()}   # only the current session: no growth
            if truth is None:
                self._warn_truth_once(session, "error", failed)
                return None                  # unanchored (round 7)
            if not truth.get("usable"):
                self._warn_truth_once(session, "unusable", "the truth answered usable: false")
            if truth.get("usable"):
                alpha = (truth["heading_deg"] - h + 180.0) % 360.0 - 180.0
                ax, ay, _ = self._apply(x, y, h, Anchor(session, alpha, (0.0, 0.0), None))
                return Anchor(session, alpha, (truth["x_m"] - ax, truth["y_m"] - ay),
                              "first_contact")
            # A truth that answered unusable this once (round 6): install
            # nothing and ask again after TRUTH_RETRY_S. An identity anchor here would
            # hold for the whole session, since an anchor never moves.
            # (A first-contact anchor is not the saved map's frame: no
            # `frame`, so nothing carries across sessions on it, 3.50.D5.)
            return None
        # No truth at all (the car): SLAM's frame is the saved map's own.
        return Anchor(session, 0.0, (0.0, 0.0), None, frame=_saved_frame(reply))

    @property
    def map_id(self) -> Optional[str]:
        return f"slam-{self._session}" if self._session else None

    # ---------- WorldInterface ----------

    def get_pose(self) -> dict:
        return self._pose_and_age()[0]

    def get_pose_aged(self) -> dict:
        """3.243: `get_pose()` plus `age_s`, how old the bridge's estimate was
        when it answered (absent from a bridge that predates it), so the
        robot server's stairs guard carries the pose forward from when it was
        taken. Not part of the interface (its pose's keys are pinned)."""
        pose, age = self._pose_and_age()
        return dict(pose, age_s=age) if pose.get("usable") and age is not None else pose

    def _pose_and_age(self):
        try:
            reply = self._fetch_pose()
        except httpx.HTTPError:
            return unusable_pose(), None
        anchor = self._ensure_session(reply)
        est = reply.get("map")
        if anchor is None or est is None or _stale(est):
            return unusable_pose(), None
        self._zones_again(anchor)
        x, y, h = self._apply(*_ros_to_ours(est["x_m"], est["y_m"], est["yaw_rad"]), anchor)
        pose = {"usable": True, "map_id": f"slam-{anchor.session}", "frame_id": anchor.frame,
                "x_m": x, "y_m": y, "heading_deg": round(h, 4)}
        dock = _saved_dock(reply, anchor)
        if dock is not None:
            # 3.156.E (D1): converted through the same anchor as the pose,
            # so the two are on one frame. Absent on every other answer.
            dx, dy, dh = self._apply(*_ros_to_ours(*dock), anchor)
            pose["dock"] = {"x_m": dx, "y_m": dy, "heading_deg": round(dh, 4)}
        age = est.get("age_s")
        try:
            age = None if age is None else max(0.0, float(age))
        except (TypeError, ValueError):
            age = None
        return pose, age

    def get_odom_pose(self) -> dict:
        """diff_drive_controller's dead reckoning, in the same anchored frame
        -- what the robot would believe with no SLAM. Not part of the
        interface: it exists so R5 can show what SLAM corrects."""
        try:
            reply = self._fetch_pose()
        except httpx.HTTPError:
            return unusable_pose()
        anchor = self._ensure_session(reply)
        o = reply.get("odom")
        if anchor is None or o is None or _stale(o):
            return unusable_pose()
        # odom and map coincide at SLAM's start, so the same anchor applies.
        x, y, h = self._apply(*_ros_to_ours(o["x_m"], o["y_m"], o["yaw_rad"]), anchor)
        return {"usable": True, "map_id": f"slam-{anchor.session}", "frame_id": anchor.frame,
                "x_m": x, "y_m": y, "heading_deg": round(h, 4)}

    def get_truth(self) -> dict:
        return self._truth.get_truth() if self._truth else unusable_truth()

    def get_map(self) -> dict:
        try:
            if self._session is None:
                self._ensure_session(self._fetch_pose())
            m = self._fetch_map()
        except httpx.HTTPError as e:
            # No map, and whether waiting can bring one (3.82): explore ends
            # its mission on `retryable: false` instead of waiting it out.
            return {**unusable_map(), **classify(e)}
        anchor = self._anchor
        if m.get("session") != anchor.session or not m.get("data"):
            return unusable_map()
        key = (m["session"], m["version"], anchor)
        cache = self._map_cache
        if cache and cache[0] == key:
            return cache[1]
        out = self._resample(m, anchor)
        self._map_cache = (key, out)
        return out

    def _fetch_map(self) -> dict:
        """The bridge's `/slam/map`, revalidated (3.126): the kept reply's
        tag goes in `If-None-Match`, and a 304 naming it (or naming none: we
        sent the tag, as `RemoteWorld` reads it) means that reply is still
        the map. A 304 naming another tag drops the kept reply and asks once
        more in full: a 304 is never answered with another map. A 304 to that
        plain request breaks the protocol, raised as a transport fault, which
        explore waits out (3.82) rather than ending its mission."""
        held = self._raw_map
        if held:
            r = self._http.get("/slam/map", headers={"if-none-match": held[0]})
            if r.status_code == 304 and r.headers.get("etag", held[0]) == held[0]:
                return held[1]
            if r.status_code == 304:
                self._keep_map(None, drop=held)
                held = None
        if not held:
            r = self._http.get("/slam/map")
            if r.status_code == 304:
                raise httpx.RemoteProtocolError(
                    "the ROS bridge answered 304 to GET /slam/map without a tag",
                    request=r.request)
        m = _json_object(r, _map_body(r) if r.is_success else _UNPARSED)
        tag = r.headers.get("etag")
        if tag:
            self._keep_map((tag, m))
        return m

    def _keep_map(self, entry, drop=None) -> None:
        """Replace the kept reply under a lock, never with an older one: on
        FastAPI's threadpool a slow full read must not overwrite a newer map
        another reader kept, nor a drop wipe one (review). Older means the
        same session at a lower version."""
        with self._raw_lock:
            cur = self._raw_map
            if entry is None:
                if cur is drop:
                    self._raw_map = None
                return
            m, old = entry[1], cur[1] if cur else None
            if old is not None and old.get("session") == m.get("session") \
                    and isinstance(old.get("version"), int) and isinstance(m.get("version"), int) \
                    and m["version"] < old["version"]:
                return
            self._raw_map = entry

    def _resample(self, m: dict, anchor=None) -> dict:
        """SLAM's grid, re-expressed in the house frame at the same
        resolution. Nearest-neighbour: every output cell asks which SLAM
        cell its centre falls in. Exact for the rotations the anchor makes
        at a cardinal start, and honest (never invents a state) otherwise."""
        res, w, h = m["resolution_m"], m["width"], m["height"]
        ox, oy, oyaw = m["origin_x_m"], m["origin_y_m"], m["origin_yaw_rad"]
        data = m["data"]
        anchor = anchor or self._anchor
        session, alpha, t = anchor.session, anchor.alpha, anchor.t
        cyaw, syaw = math.cos(oyaw), math.sin(oyaw)

        def slam_cell_to_ours_world(i, j):
            # centre of grid cell (i col, j row) in ROS map frame
            gx, gy = (i + 0.5) * res, (j + 0.5) * res
            rx, ry = ox + cyaw * gx - syaw * gy, oy + syaw * gx + cyaw * gy
            x, y, _ = _ros_to_ours(rx, ry, 0.0)
            wx, wy, _ = self._apply(x, y, 0.0, anchor)
            return wx, wy

        corners = [slam_cell_to_ours_world(i, j) for i in (-0.5, w - 0.5) for j in (-0.5, h - 0.5)]
        min_x = min(c[0] for c in corners)
        min_y = min(c[1] for c in corners)
        out_w = int(math.ceil((max(c[0] for c in corners) - min_x) / res))
        out_h = int(math.ceil((max(c[1] for c in corners) - min_y) / res))
        ca, sa = math.cos(math.radians(alpha)), math.sin(math.radians(alpha))
        # 3.87: every output cell at once, in numpy, with the per-cell loop's
        # operations in the loop's order (float64, no fused multiply-add), so
        # the cells are bit-identical (tests/test_ros_world_resample.py). The
        # loop took 141 ms of pure Python a map version on the Jetson, in the
        # robot server's threadpool, and beside one more busy thread starved
        # the event loop the wheel loop runs on.
        wx = min_x + (np.arange(out_w, dtype=np.float64) + 0.5) * res
        wy = min_y + (np.arange(out_h, dtype=np.float64) + 0.5) * res
        # undo the anchor, then ours -> ROS (flip y), then the origin
        dx, dy = (wx - t[0])[None, :], (wy - t[1])[:, None]
        x, y = ca * dx + sa * dy, -sa * dx + ca * dy
        rx, ry = _ours_to_ros(x, y)
        rx, ry = rx - ox, ry - oy
        gx, gy = cyaw * rx + syaw * ry, -syaw * rx + cyaw * ry
        i = np.floor(gx / res).astype(np.int64).ravel()
        j = np.floor(gy / res).astype(np.int64).ravel()
        inside = (i >= 0) & (i < w) & (j >= 0) & (j < h)
        v = _as_array(data)[j[inside] * w + i[inside]]    # as sent: never truncated (sliced: 3.141.F1)
        cells = np.full(out_w * out_h, CELL_UNKNOWN, dtype=np.int64)
        cells[inside] = np.where(v < 0, CELL_UNKNOWN,
                                 np.where(v >= OCCUPIED_AT, CELL_OCCUPIED,
                                          np.where(v < FREE_BELOW, CELL_FREE, CELL_UNKNOWN)))
        cells = cells.tolist()
        return {"usable": True, "map_id": f"slam-{session}",
                "map_version": m["version"] + anchor.epoch,
                "resolution_m": res, "width": out_w, "height": out_h,
                "origin_x_m": min_x, "origin_y_m": min_y, "cells": cells}


    # ---------- R6: goals (not part of WorldInterface) ----------
    #
    # A goal is a request to nav2, so it lives on this backend alone and the
    # robot server reaches it by duck typing. Positions cross the wall in
    # the house frame and are converted here, exactly as poses are.

    def _unapply(self, x: float, y: float, anchor=None):
        """House frame -> ours-in-SLAM's-frame: the anchor, inverted."""
        anchor = anchor or self._anchor
        alpha, t = anchor.alpha, anchor.t
        c, s = math.cos(math.radians(alpha)), math.sin(math.radians(alpha))
        dx, dy = x - t[0], y - t[1]
        return c * dx + s * dy, -s * dx + c * dy

    def set_goal(self, x_m: float, y_m: float) -> dict:
        # The bridge's CURRENT session, every time (3.76 H1-12): after a
        # container restart a goal converted with the old session's anchor
        # was sent into the new map, wherever that began.
        # A bridge that cannot answer the pose cannot be trusted with the goal
        # either: raise (the robot server answers `ros_unavailable`), unless
        # there was never a session, which is said by name.
        try:
            reply = self._fetch_pose()
        except httpx.HTTPError as e:
            # 3.82: a fault no wait mends (a 401: the secrets differ) is
            # raised even before a session -- read as "no session yet", it
            # was waited on for the whole mission.
            if self._session is not None or not classify(e)["retryable"]:
                raise
            reply = None
        # A session's anchor never changes (round 5), so the point the brain
        # chose on this anchor's map is converted on it; a new session
        # anchors first, and one still waiting for its start truth refuses.
        anchor = self._ensure_session(reply) if reply is not None else None
        if anchor is None:
            return {"accepted": False, "reason": "no SLAM session yet"}
        rx, ry = _ours_to_ros(*self._unapply(x_m, y_m, anchor))
        # The session it was converted for (round 8): a bridge that restarted
        # since the pose read answers 409 rather than take it into a new map.
        r = self._http.post("/goal", json={"x_m": rx, "y_m": ry, "yaw_rad": 0.0,
                                           "session": anchor.session})
        if r.status_code == 409:
            body = _body(r)
            now_on = body.get("session") if body else None   # round 10
            return {"accepted": False, "reason": "no SLAM session yet",
                    "detail": (f"the SLAM session changed between the pose read and the goal "
                               f"(converted for {anchor.session}, the bridge is on {now_on})")}
        # Any other error status raises with the bridge's own text (the robot
        # server answers it `ros_unavailable`, naming the cause: a 401, a 503
        # "nav2 is not up"),
        # and a 200 that is not a JSON object is never a goal nav2 took.
        return {"accepted": True, **_json_object(r)}

    def set_keepout(self, spots: list, map_id: Optional[str] = None) -> dict:
        """3.68: the whole set of keepout spots nav2 must plan around
        ({x_m, y_m, r_m, ttl_s}, house frame), replacing the last. The
        robot server decides them (robot/wedge_watch.py); the bridge only
        publishes them as a mask for nav2's KeepoutFilter."""
        # The bridge's CURRENT session and its anchor, as set_goal (3.76
        # H1-12, 3.83 review): discs converted on an old session's anchor
        # would be drawn into a new map wherever that began.
        reply = self._fetch_pose()
        anchor = self._ensure_session(reply)
        if anchor is None:
            return {"accepted": False, "reason": "no SLAM session yet"}
        if map_id is not None and map_id != f"slam-{anchor.session}":
            # The spots were placed on another session's pose (3.83 review
            # round 2): on this anchor they would land in the wrong place.
            return {"accepted": False, "reason": "the SLAM session changed",
                    "detail": f"the spots are for {map_id}, the bridge is on slam-{anchor.session}"}
        out = []
        for s in spots:
            rx, ry = _ours_to_ros(*self._unapply(s["x_m"], s["y_m"], anchor))
            out.append({"x_m": rx, "y_m": ry, "r_m": s["r_m"], "ttl_s": s["ttl_s"]})
        r = self._http.post("/nav/keepout", json={"spots": out, "session": anchor.session})
        if r.status_code == 409:
            body = _body(r)
            return {"accepted": False, "reason": "the SLAM session changed",
                    "detail": (f"the SLAM session changed between the pose read and the mark "
                               f"(converted for {anchor.session}, the bridge is on "
                               f"{body.get('session') if body else None})")}
        r.raise_for_status()
        return {"accepted": True, **r.json()}

    def set_zones(self, zones: list, frame_id: Optional[str]) -> dict:
        """3.161 (D2): a person's no-go zones (house frame, `world/nogo.py`)
        for the saved map `frame_id`, the whole set, replacing the last. Each
        rectangle goes to the bridge as its four corners in ROS's map frame
        (the anchor may rotate it), and the bridge draws them into the same
        keepout mask as the robot's spots. Refused unless this session's
        anchor lays that saved map's frame: on any other they would land in
        the wrong place. An empty set is sent whatever the frame (a clear)."""
        reply = self._fetch_pose()
        anchor = self._ensure_session(reply)
        if anchor is None:
            return {"accepted": False, "reason": "no SLAM session yet"}
        if zones and (frame_id is None or anchor.frame != frame_id):
            return {"accepted": False, "reason": "another saved map",
                    "detail": f"the zones are for {frame_id}, the robot is on {anchor.frame}"}
        out = []
        for z in zones:
            poly = []
            for x, y in ((z["x0"], z["y0"]), (z["x1"], z["y0"]),
                         (z["x1"], z["y1"]), (z["x0"], z["y1"])):
                rx, ry = _ours_to_ros(*self._unapply(x, y, anchor))
                poly.append([round(rx, 4), round(ry, 4)])
            out.append({"id": z["id"], "poly": poly})
        with self._zones_send_lock:
            self._zones_last = (list(zones), frame_id)
            r = self._http.post("/nav/zones", json={"zones": out, "session": anchor.session})
            if r.status_code == 409:
                return {"accepted": False, "reason": "the SLAM session changed"}
            r.raise_for_status()
            self._zones_session = anchor.session
            return {"accepted": True, **_json_object(r)}

    def _zones_again(self, anchor: "Anchor") -> None:
        """3.161 review: a new session on the saved map the last zone set was
        for gets that set again, on a thread of its own (a pose read never
        waits on the post). Once a session; a failed send is tried again on
        a later read."""
        last = self._zones_last
        if (last is None or not last[0] or anchor.frame is None or anchor.frame != last[1]
                or anchor.session == self._zones_session):
            return
        with self._lock:
            if self._zones_resending or time.monotonic() - self._zones_failed_at < ZONES_RETRY_S:
                return
            self._zones_resending = True

        def send():
            ok = False
            try:
                with self._zones_send_lock:
                    # Review 2: a newer set sent meanwhile (a person's edit)
                    # is never overwritten by this older one.
                    if self._zones_last is last and self._zones_session != anchor.session:
                        ok = bool(self.set_zones(*last).get("accepted"))
                    else:
                        ok = True
            except Exception as e:  # noqa: BLE001 -- tried again after ZONES_RETRY_S
                if self._zones_warned != anchor.session:
                    self._zones_warned = anchor.session
                    logger.warning("no-go zones not re-sent to the new SLAM session: %s", e)
            finally:
                with self._lock:
                    self._zones_resending = False
                    if not ok:
                        self._zones_failed_at = time.monotonic()
        threading.Thread(target=send, daemon=True, name="zones-again").start()

    def zone_status(self) -> Optional[dict]:
        """3.161 (D4): the bridge's `nogo` block on its /health -- the zones it
        holds and those it has left out of the mask while the robot is in or
        near one. None from a bridge that predates it."""
        r = self._http.get("/health")
        r.raise_for_status()
        return _json_object(r).get("nogo")

    def remap(self, by: str = "") -> dict:
        """3.50.D4: a person's "re-map now". The bridge maps the reloaded
        map again from where the robot is; it refuses (409) unless it is
        localising on a saved map, and that refusal is an answer, not an
        error. Anything else raises, as cancel_goal."""
        r = self._http.post("/slam/remap", json={"by": by})
        if r.status_code == 409:
            body = _body(r) or {}
            return {"remapping": False, "reason": body.get("error") or "refused by the bridge",
                    "slam": body.get("slam"), "mode": body.get("mode")}
        return _json_object(r)

    def cancel_goal(self) -> dict:
        # Raises on an error status (a 401, a 5xx) rather than returning its
        # body as an answer: the stop's goal-ending loop retries on a raise,
        # and a refused cancel must not read as one that happened.
        r = self._http.delete("/goal")
        return _json_object(r)

    def get_goal(self) -> dict:
        r = self._http.get("/goal")
        reply = _json_object(r)
        anchor = self._anchor
        if reply.get("goal") and reply.get("session") != anchor.session:
            # A goal in a session not yet anchored (3.76 H1-12): adopt it,
            # or goal_in_progress(), the stop's goal-ending loop and the
            # brain's cancel_own() all miss a live goal.
            try:
                adopted = self._ensure_session(self._fetch_pose())
            except httpx.HTTPError:
                adopted = None
            if adopted is None:
                # Cannot be placed in the house yet (R7): its state still
                # counts -- arbitration, the stop's hold -- so it is answered
                # without coordinates rather than as no goal at all.
                g = {k: v for k, v in reply["goal"].items()
                     if k not in ("x_m", "y_m", "yaw_rad")}
                return {"goal": dict(g, unanchored=True), "plan": []}
            anchor = adopted
        if reply.get("session") != anchor.session or not reply.get("goal"):
            return {"goal": None, "plan": []}
        g = dict(reply["goal"])
        gx, gy, _ = self._apply(*_ros_to_ours(g["x_m"], g["y_m"], 0.0), anchor)
        g["x_m"], g["y_m"] = gx, gy
        g.pop("yaw_rad", None)
        plan = []
        for px, py in reply.get("plan") or []:
            hx, hy, _ = self._apply(*_ros_to_ours(px, py, 0.0), anchor)
            plan.append([round(hx, 4), round(hy, 4)])
        return {"goal": g, "plan": plan}
