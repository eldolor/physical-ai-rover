# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/nogo_store.py -- 3.161 (D2): the brain keeps a person's no-go zones,
one local file per saved map.

`<NOGO_DIR>/<frame_id>.json` (default `recordings/nogo` under the repo,
which git ignores), written whole, atomically and fsynced, as 3.160's room
names are. Never in git -- a home's floor plan. The brain uploads none of
them; the board's backup of recordings/ copies them to the user's own private
bucket (3.380).
No expiry: a zone stays until a person deletes it (D1).

    {"version": 1, "frame_id": "map-...", "rev": n, "zones": [zone, ...]}

`rev` counts edits; an edit may name the `rev` it saw and is refused if the
file moved since (another tab's edit). With no `frame_id` (no saved map, the
simulator's own world) nothing can be keyed, and every edit is refused.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Optional

from world import nogo
from robot.identity import mission_headers  # Y18 (3.309): x-mission-id

logger = logging.getLogger(__name__)

FRAME_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
MAX_FILE_BYTES = 256_000
DEFAULT_DIR = Path(__file__).resolve().parents[1] / "recordings" / "nogo"
CLOSED_NO_FRAME = "Survey first: zones are kept with the saved map."
# 3.161.B part 2 (E3, E4): a zone over the dock, in the operator's words.
DOCK_REFUSED = ("That zone covers the robot's dock, so it couldn't get home. "
                "Draw it clear of the dock.")
DOCK_CONFLICT = ("This zone covers the robot's dock, so the robot ignores it. "
                 "Delete it, or draw it clear of the dock.")


# 3.230.D: a held mark saved with the map, as a zone the robot made. The
# bridge keeps the robot's CENTRE out of a zone grown by its GROW_M (0.05 m,
# restated here; tests/test_keepout_3230d.py pins it to the bridge's), so the
# square's half-side is the held disc's reach less that: the chassis turning
# beside it stays off the thing (brain/hazards.py `held_keepout_r_m`, the
# body's; HELD_REACH_M is the Rover's, for a caller that names none).
BRIDGE_GROW_M = 0.05
HELD_REACH_M = 0.321
HELD_HALF_M = round(HELD_REACH_M - BRIDGE_GROW_M, 3)                  # 0.271 m
# A held mark this near a saved one's centre is the same thing (brain/felt.py
# FELT_MERGE_M): nothing is added.
HELD_SAME_M = 0.20


def held_zone(x_m: float, y_m: float, now: Optional[float] = None,
              reach_m: float = HELD_REACH_M) -> dict:
    """The zone a held mark at (x, y) is saved as (house frame): the held
    disc's `reach_m` less the bridge's growth, each way."""
    h = round(reach_m - BRIDGE_GROW_M, 3)
    return nogo.clean_zone({"x0": x_m - h, "y0": y_m - h, "x1": x_m + h, "y1": y_m + h,
                            "kind": "area", "by": "robot"}, now=now)


def _centre(z: dict) -> tuple:
    return ((z["x0"] + z["x1"]) / 2.0, (z["y0"] + z["y1"]) / 2.0)


class NoGoRefused(ValueError):
    """An edit that cannot be made as asked."""


def dock_leg(dock: dict) -> tuple:
    """E1: the trip home's last leg, (staging point, dock), in the house frame.
    `dock` is `brain/dock.py`'s {x_m, y_m, theta}."""
    from brain.dock import staging_point
    return staging_point(dock), (float(dock["x_m"]), float(dock["y_m"]))


def covers_dock(z: dict, dock: Optional[dict], clear_m: Optional[float]) -> bool:
    """E1: the zone comes within `clear_m` of the trip home's last leg --
    `nogo.dock_clear_m()` of the body's footprint (3.312; it was the Rover's
    DOCK_CLEAR_M, 0.18 m). With a dock known, `clear_m` is required."""
    if not dock:
        return False
    if clear_m is None:
        raise ValueError("a dock's clearance is the body's (nogo.dock_clear_m); none was given")
    a, b = dock_leg(dock)
    return nogo.segment_distance(z, a, b) <= clear_m + 1e-9


def dock_conflicts(zones, dock: Optional[dict], clear_m: Optional[float]) -> list:
    """E1: the ids of the zones that cover the dock (within `clear_m` of
    its last leg) and are left out for it (E4). No dock known: none. A
    stairs zone is never one (3.243 D1): it is a hard stop in the robot
    server, and a robot that cannot get home is safe where one let into the
    stairs is not -- so it stays in force, and is refused only at the draw."""
    return [z["id"] for z in zones or ()
            if z.get("kind") != "stairs" and covers_dock(z, dock, clear_m)]


def split_for_dock(zones, dock: Optional[dict], clear_m: Optional[float]) -> tuple:
    """E4: (the zones in force, the ids left out for covering the dock)."""
    zones = list(zones or ())
    out = set(dock_conflicts(zones, dock, clear_m))
    return [z for z in zones if z["id"] not in out], [z["id"] for z in zones if z["id"] in out]


def dock_report(zones, dock: Optional[dict], clear_m: Optional[float]) -> list:
    """E4/E6: GET /mission/nogo's `dock_conflicts`."""
    return [{"id": i, "reason": DOCK_CONFLICT} for i in dock_conflicts(zones, dock, clear_m)]


def default_dir() -> Path:
    return Path(os.environ.get("NOGO_DIR") or DEFAULT_DIR)


class NoGoStore:
    def __init__(self, directory=None):
        self.dir = Path(directory) if directory else default_dir()
        self._lock = threading.Lock()

    def _path(self, frame_id) -> Path:
        if not isinstance(frame_id, str) or not FRAME_ID_RE.fullmatch(frame_id):
            raise NoGoRefused(CLOSED_NO_FRAME)
        return self.dir / f"{frame_id}.json"

    def load(self, frame_id: Optional[str]) -> dict:
        """The doc for a saved map; an empty one when nothing is stored. A
        file that exists but cannot be read is `unreadable` (no zones), and
        every edit is refused so it is never overwritten with less."""
        empty = {"version": 1, "frame_id": frame_id, "rev": 0, "zones": []}
        if not frame_id:
            return empty
        try:
            p = self._path(frame_id)
        except NoGoRefused:
            return empty
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("larger than any set of zones")
            doc = json.loads(p.read_text())
        except FileNotFoundError:
            return empty
        except Exception as e:  # noqa: BLE001 -- any damage: no zones, and no edits
            logger.warning("no-go file %s unreadable: %s", p, e)
            return dict(empty, unreadable=str(e)[:200])
        try:
            if not isinstance(doc, dict):
                raise ValueError("not a no-go file")
            zones = nogo.clean_zones(doc.get("zones", []))
            rev = doc.get("rev", 0)
            if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
                raise ValueError("a bad rev")
        except (ValueError, nogo.ZoneRefused) as e:
            logger.warning("no-go file %s unreadable: %s", p, e)
            return dict(empty, unreadable=str(e)[:200])
        return {"version": 1, "frame_id": frame_id, "rev": rev, "zones": zones}

    def any_zones(self) -> bool:
        """3.161.B K2: does any saved map have a zone stored? (The keeper's
        "is anything owed" before the pose has named a map.)"""
        for path in self.dir.glob("*.json"):
            if self.zones(path.stem):
                return True
        return False

    def zones(self, frame_id: Optional[str]) -> list:
        return self.load(frame_id)["zones"]

    def _save(self, frame_id: str, doc: dict) -> None:
        p = self._path(frame_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{frame_id}.", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(doc, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:
            dfd = os.open(str(p.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass

    def edit(self, frame_id: Optional[str], op: str, rev=None, zone=None, zone_id=None,
             dock: Optional[dict] = None, clear_m: Optional[float] = None) -> dict:
        """One person's edit, saved; returns the new doc.
        * add    {zone}     -- a rectangle (or a wall from `wall_from_line`)
        * delete {zone_id}  -- remove one
        * clear             -- remove all
        Raises NoGoRefused (no saved map, an unreadable file, a stale rev,
        a bad zone, too many, an unknown id, or -- with `dock` known -- an add
        that covers the dock, E3: within `clear_m`, the body's `nogo.dock_clear_m`)."""
        self._path(frame_id)
        with self._lock:
            doc = self.load(frame_id)
            if doc.get("unreadable"):
                raise NoGoRefused("the zones file is damaged: nothing is changed "
                                  f"({doc['unreadable']})")
            if rev is not None and rev != doc["rev"]:
                raise NoGoRefused("the zones changed since they were drawn: reload")
            zones = list(doc["zones"])
            if op == "add":
                if len(zones) >= nogo.MAX_ZONES:
                    # 3.230.D (review): a person's zone is never refused for
                    # the robot's own; the oldest robot zone makes room.
                    robots = [o for o in zones if o.get("by") == "robot"]
                    if not robots:
                        raise NoGoRefused(f"at most {nogo.MAX_ZONES} zones a map")
                    old = min(robots, key=lambda o: o.get("set_at", 0.0))
                    zones = [o for o in zones if o["id"] != old["id"]]
                    logger.warning("no-go zones for %s: at %d, the oldest the robot saved (%s) "
                                   "dropped for a person's", frame_id, nogo.MAX_ZONES, old["id"])
                try:
                    z = nogo.clean_zone({k: v for k, v in (zone or {}).items()
                                         if k in ("x0", "y0", "x1", "y1", "kind")})
                except nogo.ZoneRefused as e:
                    raise NoGoRefused(str(e)) from None
                if covers_dock(z, dock, clear_m):
                    raise NoGoRefused(DOCK_REFUSED)
                zones.append(z)
            elif op == "delete":
                kept = [z for z in zones if z["id"] != zone_id]
                if len(kept) == len(zones):
                    raise NoGoRefused("no such zone: reload")
                zones = kept
            elif op == "clear":
                zones = []
            else:
                raise NoGoRefused(f"unknown edit {op!r}")
            new = {"version": 1, "frame_id": frame_id, "rev": doc["rev"] + 1, "zones": zones}
            self._save(frame_id, new)
            return new

    def keep_held(self, frame_id: Optional[str], add=(), drop=(), now: Optional[float] = None,
                  dock: Optional[dict] = None, reach_m: float = HELD_REACH_M,
                  clear_m: Optional[float] = None) -> dict:
        """3.230.D: the robot's own edit -- held marks (house-frame points)
        saved as zones (`held_zone`), and robot-made zones dropped by id
        (`drop`; a person's zone is never dropped here). A point within
        HELD_SAME_M of a robot zone's centre adds nothing; one that would
        cover the dock (E1: within `clear_m`, the body's `nogo.dock_clear_m`,
        required with a dock, 3.312) is skipped. At MAX_ZONES the oldest ROBOT zone is
        dropped first (D5), never a person's: with none to drop the point is
        skipped. Every drop and skip is logged. Returns {"doc", "added",
        "dropped", "capped", "skipped"} (ids; skipped as reasons). Raises
        NoGoRefused for no saved map or a damaged file (never overwritten)."""
        self._path(frame_id)
        with self._lock:
            doc = self.load(frame_id)
            if doc.get("unreadable"):
                raise NoGoRefused("the zones file is damaged: nothing is changed "
                                  f"({doc['unreadable']})")
            zones = list(doc["zones"])
            gone = set(drop or ())
            dropped = [z["id"] for z in zones if z["id"] in gone and z.get("by") == "robot"]
            zones = [z for z in zones if z["id"] not in dropped]
            added, capped, skipped = [], [], []
            for x, y in add or ():
                x, y = float(x), float(y)
                if any(z.get("by") == "robot" and math.hypot(_centre(z)[0] - x, _centre(z)[1] - y)
                       <= HELD_SAME_M for z in zones):
                    continue                    # the same thing, already saved
                try:
                    z = held_zone(x, y, now, reach_m)
                except nogo.ZoneRefused as e:
                    skipped.append(f"({x:.2f}, {y:.2f}): {e}")
                    continue
                if covers_dock(z, dock, clear_m):
                    skipped.append(f"({x:.2f}, {y:.2f}): covers the dock")
                    continue
                if len(zones) >= nogo.MAX_ZONES:
                    robots = [o for o in zones if o.get("by") == "robot"]
                    if not robots:
                        skipped.append(f"({x:.2f}, {y:.2f}): {nogo.MAX_ZONES} zones a person drew")
                        continue
                    old = min(robots, key=lambda o: o.get("set_at", 0.0))
                    zones = [o for o in zones if o["id"] != old["id"]]
                    capped.append(old["id"])
                zones.append(z)
                added.append(z["id"])
            for zid in capped:
                logger.warning("held marks for %s: at %d zones, the oldest the robot saved "
                               "(%s) dropped", frame_id, nogo.MAX_ZONES, zid)
            for why in skipped:
                logger.warning("held mark for %s not saved: %s", frame_id, why)
            if not (added or dropped or capped):
                return {"doc": doc, "added": [], "dropped": [], "capped": [], "skipped": skipped}
            new = {"version": 1, "frame_id": frame_id, "rev": doc["rev"] + 1, "zones": zones}
            self._save(frame_id, new)
            return {"doc": new, "added": added, "dropped": dropped, "capped": capped,
                    "skipped": skipped}


_DEFAULT: Optional[NoGoStore] = None


def default_store() -> NoGoStore:
    """The process's store, at `NOGO_DIR` as read the first time."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = NoGoStore()
    return _DEFAULT


def push(base_url: str, secret: Optional[str], frame_id: Optional[str], zones: list,
         timeout: float = 5.0, client=None) -> dict:
    """D2: the whole set for the saved map the robot is on, to the robot
    server (`PUT /world/nogo`), which passes it on to the bridge. Its answer,
    or {"accepted": False, "detail": why} -- never raises once the request is
    built: the store keeps the zones, and the next start or edit sends them
    again. A secret with a lone surrogate raises at its `.encode()`, before the
    `try`; the brain refuses such a secret at start first (3.267 open work 7)."""
    import httpx
    body = {"frame_id": frame_id, "zones": [dict(z) for z in zones]}
    headers = {**({"x-app-secret": secret.encode("utf-8")} if secret else {}),
               **mission_headers()}              # Y18 (3.309): x-mission-id
    try:
        if client is not None:
            r = client.put("/world/nogo", json=body, headers=headers)
        else:
            r = httpx.put(base_url.rstrip("/") + "/world/nogo", json=body, headers=headers,
                          timeout=timeout)
        if r.status_code in (404, 405, 501):
            return {"accepted": False, "detail": "the robot server predates no-go zones"}
        r.raise_for_status()
        return r.json()
    except Exception as e:  # noqa: BLE001 -- see the docstring
        logger.warning("no-go zones not sent to the robot server: %s", e)
        return {"accepted": False, "detail": str(e)[:200]}


def held(base_url: str, secret: Optional[str], timeout: float = 5.0) -> Optional[dict]:
    """3.161.B K2: what the robot server holds (`GET /world/nogo`): its copy
    (`frame_id`, `zones`, `sent`) and the bridge's `nogo` block behind it
    (`bridge`: None without ROS, `{"error": ...}` when the bridge did not
    answer). None when it cannot be read -- no reason to send (the brain's
    keeper). Never raises."""
    import httpx
    headers = {**({"x-app-secret": secret.encode("utf-8")} if secret else {}),
               **mission_headers()}              # Y18 (3.309): x-mission-id
    try:
        r = httpx.get(base_url.rstrip("/") + "/world/nogo", headers=headers, timeout=timeout)
        if r.status_code != 200:
            return None
        body = r.json()
        return body if isinstance(body, dict) else None
    except Exception:  # noqa: BLE001 -- see the docstring
        return None


def lacking(copy: Optional[dict], frame_id: str, zones: list) -> bool:
    """3.161.B K2: does the robot server's answer (`held`) show it, or the
    bridge behind it, without the set `zones` for `frame_id`? Zones are
    compared by id and corners (review: an edit whose send failed keeps the
    id). An unreadable answer (None) is not a lack: no information is no
    reason to send; nor is an empty set where the copy holds none."""
    if not isinstance(copy, dict):
        return False
    have = copy.get("zones") or []
    if not zones and not have:
        return False

    def shape(zs):
        return sorted((str(z.get("id")),) + tuple(round(float(z.get(k) or 0.0), 3)
                                                  for k in ("x0", "y0", "x1", "y1"))
                      for z in zs if isinstance(z, dict))
    if copy.get("frame_id") != frame_id or shape(have) != shape(zones):
        return True
    if copy.get("sent") is False:
        return True
    bridge = copy.get("bridge")
    n = bridge.get("zones") if isinstance(bridge, dict) else None
    return isinstance(n, int) and n < len(zones)
