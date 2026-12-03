# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/nogo_store.py -- 3.161 (D2): the brain keeps a person's no-go zones,
one local file per saved map.

`<NOGO_DIR>/<frame_id>.json` (default `recordings/nogo` under the repo,
which git ignores), written whole, atomically and fsynced, as 3.160's room
names are. Local only: never in git, never uploaded -- a home's floor plan.
No expiry: a zone stays until a person deletes it (D1).

    {"version": 1, "frame_id": "map-...", "rev": n, "zones": [zone, ...]}

`rev` counts edits; an edit may name the `rev` it saw and is refused if the
file moved since (another tab's edit). With no `frame_id` (no saved map, the
simulator's own world) nothing can be keyed, and every edit is refused.
"""

from __future__ import annotations

import json
import logging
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
                    raise NoGoRefused(f"at most {nogo.MAX_ZONES} zones a map")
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
    or {"accepted": False, "detail": why} -- never raises: the store keeps
    the zones, and the next start or edit sends them again."""
    import httpx
    body = {"frame_id": frame_id, "zones": [dict(z) for z in zones]}
    headers = {**({"x-app-secret": secret} if secret else {}),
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
    headers = {**({"x-app-secret": secret} if secret else {}),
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
