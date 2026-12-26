# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/stream_recorder.py

3.90 E: **a walk recorded by the brain from the phone's stream.** Under
"Drive via brain" with "Record this walk" on, the phone pushes each frame
once (`POST /teleop/frame`); this recorder drains every frame the robot
server kept (`GET /teleop/frames?after=<seq>`) and files it in the brain's
walk store. Before it, the phone uploaded every frame a second time to
`/recording/frame`, and only the frames that happened to be captured on a
tick were saved.

**Every frame received, not only those perception took.** Decisions take
the newest frame, so at 4 fps some frames are never perceived. Each row says
which: `perceived: true` carries the decision taken on that frame (joined by
the robot's own seq, `teleop_seq` / `last_frame_seq`, as
`control/perception_eval.py` already joins); `perceived: false` carries the
pixels alone. Offline replays score every frame; `control/walk_eval.py`
scores only the perceived ones.

**Off the decision path.** The recorder is a thread polling the robot every
`poll_s`; it never touches the mission's loop. A frame is filed once the
mission has decided past it, or after `settle_s`, so a slow tick does not
mark a frame unperceived that is about to be perceived.

**Nothing is lost in silence.** Frames that fell out of the robot's buffer
before the recorder read them, and frames past the walk's cap, are counted
in meta.json (`frames_lost`, `frames_over_cap`). A robot server that
restarted (its `boot_id` changed) starts the cursor over.
"""

import array
import base64
import collections
import contextlib
import functools
import json
import logging
import math
import queue
import re
import shutil
import threading
import time
import zlib
from typing import Callable, Optional

from control.recording_routes import (MAX_STREAM_FRAMES, WalkFull, finish_walk_meta,
                                      store_frame)

logger = logging.getLogger(__name__)

POLL_S = 0.25
# How long a fetched frame may wait for the mission to decide on it, or past
# it, before it is filed as not perceived: the brain's hung-tick deadline
# (B3.3's `tick_timeout_s`, 30 s), so no tick still running can be outwaited
# (review: a vision tick's 2-3 s cloud call outlasted a 2 s wait, and an
# arrival confirmation may take 8). Normally a frame settles one tick later.
SETTLE_S = 31.0
# More frames than this waiting (a mission stalled with the phone pushing)
# are filed oldest first, unperceived, to bound memory.
# Bounded by bytes, not frames (review: the right count depends on the
# phone's rate and the tick deadline): 48 MB of base64 is ~240 frames of
# 1280 px, 60 s at 4 fps or 30 s at 8; past it the oldest are filed,
# unperceived (at 8 fps a tick near the 30 s deadline loses its frames).
MAX_PENDING_BYTES = 48 * 1024 * 1024
# walk.jsonl rows appended together: an append on S3 rewrites the file.
ROW_BATCH = 25


def _jpeg_size(data: bytes):
    """Width and height from a JPEG's start-of-frame marker -- no imaging
    library, as the walks Lambda packages control/ without one. None for
    anything it cannot read: a size is a nicety, never a failure."""
    i = 2
    while i + 9 < len(data) and data[i] == 0xFF:
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return {"height": int.from_bytes(data[i + 5:i + 7], "big"),
                    "width": int.from_bytes(data[i + 7:i + 9], "big")}
        i += 2 + length
    return None


class StreamRecorder:
    def __init__(self, store, walk: str, fetch_frames: Callable[[int], dict], runner,
                 meta: Optional[dict] = None, poll_s: float = POLL_S,
                 settle_s: float = SETTLE_S, max_frames: int = MAX_STREAM_FRAMES,
                 clock: Callable[[], float] = time.monotonic):
        self.store = store
        self.walk = walk
        self._fetch = fetch_frames
        self.runner = runner            # whose mission this walk records
        self._meta = dict(meta or {})
        self.poll_s = poll_s
        self.settle_s = settle_s
        self.max_frames = max_frames
        self._clock = clock
        self._after = 0
        self._boot_id = None
        self._pending = collections.deque()   # (fetched_at, frame), oldest first
        self._pending_bytes = 0
        self._decided_past_warned = False
        self._lookup_warned = False
        self._rows: list = []           # (walk.jsonl line, perceived) not yet appended
        self._capture = None
        self.saved = 0
        self.rows_failed = 0            # images stored whose rows did not append
        self.lookup_failed = 0          # frames whose decision could not be read
        self.usable = 0                 # images with a row stored or still to append
        self.written = 0                # images stored, whatever became of their rows
        self.perceived = 0
        self.lost = 0
        self.over_cap = 0
        self.failed = 0
        self.finished = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="stream-recorder", daemon=True)

    def start(self, after: int = 0) -> "StreamRecorder":
        """`after`: the robot's latest seq at the mission's start, so frames
        pushed before it are not filed under this walk."""
        self._after = after
        self._thread.start()
        return self

    def stop(self) -> None:
        """Drain what the robot still holds, then finish. Idempotent."""
        self._stop.set()

    def status(self) -> dict:
        # `written`: images stored so far; `saved`: rows appended (behind it
        # by up to a batch until the walk ends); `usable`: images with a row
        # stored or still to append. `failed` counts images never stored,
        # `rows_failed` images stored without a row.
        return {"walk": self.walk, "written": self.written, "saved": self.saved,
                "usable": self.usable, "rows_failed": self.rows_failed,
                "lookup_failed": self.lookup_failed,
                "perceived": self.perceived,
                "lost": self.lost, "over_cap": self.over_cap, "failed": self.failed,
                "finished": self.finished.is_set()}

    # ---------- the thread ----------

    def _running(self) -> bool:
        return self.runner.is_running() and not self._stop.is_set()

    def _run(self) -> None:
        try:
            while True:
                running = self._running()
                self._poll()
                self._file(final=not running)
                if not running:
                    break
                self._stop.wait(self.poll_s)
        except Exception:  # noqa: BLE001 -- a recorder must never take the brain down
            logger.exception("stream recorder for %s stopped", self.walk)
        finally:
            self._finish()

    def _poll(self) -> None:
        try:
            got = self._fetch(self._after)
        except Exception as e:  # noqa: BLE001 -- a missed poll is retried next time
            logger.warning("stream recorder: fetch failed: %s", e)
            return
        boot = got.get("boot_id")
        if self._boot_id is not None and boot != self._boot_id:
            # The robot server restarted: its seqs began again (review, A).
            logger.warning("stream recorder: the robot restarted; cursor reset")
            self._after = 0
            try:
                got = self._fetch(0)
            except Exception as e:  # noqa: BLE001 -- retried next poll (review)
                logger.warning("stream recorder: fetch after a restart failed: %s", e)
                return
        self._boot_id = got.get("boot_id")
        self.lost += int(got.get("lost") or 0)
        now = self._clock()
        for frame in got.get("frames") or []:
            seq = frame["metadata"]["seq"]
            if seq > self._after:
                self._pending.append((now, frame))
                self._pending_bytes += len(frame.get("image_base64") or "")
                self._after = seq

    def _file(self, final: bool) -> None:
        now = self._clock()
        while self._pending:
            fetched_at, frame = self._pending[0]
            meta = frame["metadata"]
            settled = (final or now - fetched_at >= self.settle_s
                       or self._pending_bytes > MAX_PENDING_BYTES
                       or self._decided_past(meta))
            if not settled:
                break
            self._pending.popleft()
            self._pending_bytes -= len(frame.get("image_base64") or "")
            self._save(frame)
        if self._rows and (final or len(self._rows) >= ROW_BATCH):
            self._flush_rows()

    def _decided_past(self, meta: dict) -> bool:
        try:
            return self.runner.decided_past(meta["seq"], meta.get("boot_id"))
        except Exception:  # noqa: BLE001 -- settles on time instead (review)
            if not self._decided_past_warned:
                self._decided_past_warned = True
                logger.exception("stream recorder: decided_past failed")
            return False

    def _flush_rows(self) -> None:
        """Append the held rows, once. A failed append is never retried: on
        S3 an append that raised may still have landed, and a retry would
        file the rows twice (review: a wrong walk is worse than a short
        one). Its rows are counted failed at once, so status says so while
        the walk runs. A brain killed between flushes leaves up to
        ROW_BATCH - 1 images without rows."""
        rows, self._rows = self._rows, []
        try:
            self.store.append_text(self.walk, "walk.jsonl", "".join(line for line, _ in rows))
        except Exception as e:  # noqa: BLE001
            self.rows_failed += len(rows)
            self.usable -= len(rows)
            logger.warning("stream recorder: %d walk.jsonl rows not saved: %s", len(rows), e)
            return
        self.saved += len(rows)
        self.perceived += sum(1 for _, perceived in rows if perceived)

    def _save(self, frame: dict) -> None:
        seq = frame["metadata"]["seq"]
        try:
            decision = self.runner.decision_for(seq, frame["metadata"].get("boot_id"))
        except Exception:  # noqa: BLE001 -- one bad lookup costs one frame's decision (review)
            if not self._lookup_warned:
                self._lookup_warned = True
                logger.exception("stream recorder: no decision for frame %s", seq)
            decision, lookup_failed = None, True
        else:
            lookup_failed = False
        try:
            image = base64.b64decode(frame["image_base64"])
            if self._capture is None:
                self._capture = _jpeg_size(image)
            # Numbered by images written, which never goes back (review: a
            # count lowered by a failed batch made later frames overwrite
            # stored ones under the same name).
            held = []
            store_frame(self.store, self.walk, self.written, image,
                        frame.get("media_type", "image/jpeg"),
                        {"navigate": decision, "teleop_seq": seq,
                         "perceived": decision is not None,
                         "captured_at": frame.get("captured_at")},
                        max_frames=self.max_frames, count=self.written, rows=held)
        except WalkFull:
            self.over_cap += 1
            return
        except Exception as e:  # noqa: BLE001 -- counted; the walk goes on
            self.failed += 1
            if self.failed == 1:
                logger.warning("stream recorder: a frame was not saved: %s", e)
            return
        self.written += 1
        self.usable += 1
        self.lookup_failed += lookup_failed      # counted only for a frame filed
        self._rows.extend((line, decision is not None) for line in held)

    def _finish(self) -> None:
        try:
            # Frames fetched but not yet filed (the loop ended on an error)
            # are filed as a normal end files them; `_save` counts any it
            # cannot store (review).
            while self._pending:
                self._save(self._pending.popleft()[1])
            self._pending_bytes = 0
            if self._rows:
                self._flush_rows()
            # Whenever a frame was attempted, so a walk whose every image
            # failed is marked finished with its failures (review).
            if self.written or self.failed or self.over_cap:
                # Whenever an image was stored: a walk whose rows failed is
                # marked finished with its failures, never left looking
                # in progress (review).
                finish_walk_meta(
                    self.store, self.walk, source="stream",
                    frames_perceived=self.perceived, frames_lost=self.lost,
                    frames_over_cap=self.over_cap or None,
                    frames_failed=self.failed or None,
                    frames_without_rows=self.rows_failed or None,
                    frames_lookup_failed=self.lookup_failed or None, capture=self._capture,
                    # 3.91 A: answers that landed after the last decision.
                    cloud_answers_after_last_frame=(
                        list(getattr(self.runner, "unfiled_cloud_answers", None) or [])
                        or None),
                    **{k: v for k, v in self._meta.items() if v is not None})
        except Exception:  # noqa: BLE001
            logger.exception("stream recorder: finishing %s failed", self.walk)
        finally:
            self.finished.set()


# ---------------------------------------------------------------------------
# 3.373.B: a mission or survey recorded like a walk, on every body.
# ---------------------------------------------------------------------------

# Steps waiting for the writer. Full: the step is dropped and counted
# (`rows_dropped`), never waited on: the tick must not block on a disk.
MISSION_QUEUE = 256
# walk.jsonl and trace.jsonl rows appended together, or after this long.
MISSION_FLUSH_ROWS = 25
MISSION_FLUSH_S = 1.0
# How often free disk is read against the floor.
FLOOR_CHECK_S = 2.0
# The Lab's frame names hold four digits (admin_server.FRAME_FILENAME).
MAX_MISSION_FRAMES = 9999
# 3.373.A: the world map at every explore goal sent, this often, and at the end.
MAP_EVERY_S = 30.0
# Snapshots past this many are not written (counted in `maps_skipped`).
MAX_MAPS = 500
# 3.434.B: how often a map read in flight looks for a shutdown's limit.
MAP_WAIT_POLL_S = 0.05
# 3.373.L: maps filed as the policy read them (packed, a few KB each); past
# this many a row says `not_filed` (counted in `maps_read_skipped`).
MAX_READ_MAPS = 2000
# A step row larger than this keeps its fields and drops its scene.
MAX_STEP_ROW_BYTES = 64 * 1024
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def record_name(mission_id: str) -> str:
    """The record's name: the mission id, made a walk name (WALK_NAME), so
    a target typed with a space still files ("Running shoes" ->
    "Running_shoes")."""
    name = _UNSAFE.sub("_", str(mission_id or "")).strip("._-") or "mission"
    return name[:64]


def _finite(obj, depth: int = 0):
    """`obj` with every NaN and infinity as None (JSON has neither), keys as
    strings; deeper than 64 levels, its repr."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if depth > 64:
        return repr(obj)[:200]
    if isinstance(obj, dict):
        return {str(k): _finite(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_finite(v, depth + 1) for v in obj]
    return obj


def _safe_dumps(obj) -> str:
    # default=str: a row never fails on a value json cannot hold (a numpy
    # float, a set); allow_nan=False keeps the file JSON.
    try:
        return json.dumps(obj, default=str, allow_nan=False)
    except ValueError:       # a NaN or an infinity in the row
        return json.dumps(_finite(obj), default=str, allow_nan=False)


class MapRead:
    """3.373.L: one map as the policy read it, on its way to the writer,
    which files it and puts the file's name in its place."""

    def __init__(self, got: dict):
        self.map = dict(got)        # `cells` is shared: no caller edits it (RemoteWorld.get_map)

    def __repr__(self) -> str:      # a sink that is not MissionRecorder prints this
        return f"map {self.map.get('map_id')} v{self.map.get('map_version')}"

    def same(self, other: Optional["MapRead"]) -> bool:
        if other is None or self.map.keys() != other.map.keys():
            return False
        a, b = self.map, other.map
        if any(a[k] != b[k] for k in a if k != "cells"):
            return False
        # The same list when the server answered 304. Never the version alone:
        # ros_world's is a sum, which two maps can share (Thermos).
        return a.get("cells") is b.get("cells") or a.get("cells") == b.get("cells")

    def packed(self) -> dict:
        """The map with `cells` as `cells_z`, or as it is when a cell is no
        signed byte. `unpack_map` undoes it."""
        try:
            raw = array.array("b", self.map["cells"]).tobytes()
        except (KeyError, TypeError, OverflowError):
            return self.map
        return {**{k: v for k, v in self.map.items() if k != "cells"},
                "cells_z": base64.b64encode(zlib.compress(raw, 1)).decode("ascii")}


def unpack_map(m: dict) -> dict:
    """A `sensors/read-NNNN.json` map, as the policy read it."""
    if "cells_z" not in m:
        return dict(m)
    cells = array.array("b", zlib.decompress(base64.b64decode(m["cells_z"])))
    return {**{k: v for k, v in m.items() if k != "cells_z"}, "cells": cells.tolist()}


class _ReadWorld:
    """The agent's world with its reads kept. The world itself is shared (the
    runner, the brain's routes, the recorder's snapshots), so it is not
    changed: only the agent holds this."""

    def __init__(self, world, reads: "TickReads"):
        self._world = world
        self.get_pose = reads.around("pose", lambda: world.get_pose())
        self.get_map = reads.around("map", lambda: world.get_map())

    def __getattr__(self, name):
        return getattr(self._world, name)


class TickReads:
    """3.373.L: what the policy read on this tick, kept as it came back.

    It stands around the calls the agent already makes (`install`) and never
    makes one: no robot, nav2 or world request is its own. It keeps reads made
    on the tick's own thread between `begin` and `take`, and passes every
    other call through. A reading inside another (the scan a clearance is
    worked out from) is the outer one's. Keeping never raises: a record must
    not end a mission.

    `before` holds the reads made before the choice was committed, `after`
    the rest. A field not read is absent; a read that raised or said unusable
    is None. The fields are in 3.373.L's design."""

    def __init__(self, wall: Callable[[], float] = time.time):
        self._wall = wall
        self._lock = threading.Lock()       # the tier's scan may be read on another thread
        self._thread: Optional[int] = None  # the open tick's; None between ticks
        self._inside = 0
        self._before: dict = {}
        self._after: dict = {}
        self._acted = False
        self._floor = False

    # ---------- the runner's side ----------

    def install(self, agent, gate, navigator=None) -> "TickReads":
        gate.get_scan = self.around("scan", gate.get_scan)
        gate.get_depth_grid = self.around("grid", gate.get_depth_grid)
        gate.get_odometry = self.around("odometry", gate.get_odometry)
        gate.get_wheel_state = self.around("wheels", gate.get_wheel_state)
        # Explore marks low things from the floor band only with hazards on;
        # filed then alone, for the row's size.
        self._floor = "floor_band" in getattr(agent, "hazard_sources", ())
        agent.world = _ReadWorld(agent.world, self)
        safety = agent.safety
        safety.forward_clearance = self.around("clearance", safety.forward_clearance, "forward")
        safety.reverse_clearance = self.around("clearance", safety.reverse_clearance, "reverse")
        # A log line's reading, no decision's: kept out, and its own reads too.
        safety.floor_clearance = self._apart(safety.floor_clearance)
        safety.check_and_execute = self._commits(safety.check_and_execute)
        if navigator is not None:
            navigator.get_goal = self.around("goal", navigator.get_goal)
            navigator.set_goal = self._commits(navigator.set_goal)
            agent.clock = self.around("clock", agent.clock)
            agent.reads = self              # explore says when it reads the detections
        return self

    def begin(self) -> None:
        with self._lock:
            self._before, self._after = {}, {}
            self._acted, self._inside = False, 0
            self._thread = threading.get_ident()

    def take(self) -> tuple:
        """(before, after), and the tick is closed."""
        with self._lock:
            out = ({k: list(v) for k, v in self._before.items()},
                   {k: list(v) for k, v in self._after.items()})
            self._before, self._after, self._thread = {}, {}, None
            return out

    @contextlib.contextmanager
    def quiet(self):
        """Reads in here are not the policy's own (the vision call's scene)."""
        mine = self.listening()
        self._inside += mine
        try:
            yield
        finally:
            self._inside -= mine

    def tier_reader(self, fn: Callable) -> Callable:
        """3.272.B's scan reader for this tick's vision call, which may run on
        a thread of its own: kept only while this tick is open."""
        with self._lock:
            tick = self._before

        def read():
            try:
                got = fn()
            except Exception:
                self._note("tier_scan", None, tick)
                raise
            self._note("tier_scan", got, tick)
            return got
        return read

    # ---------- explore's side ----------

    def chosen(self) -> None:
        """The choice is committed: what is read from here is `after`."""
        if self.listening():
            self._acted = True

    def detections(self, frame: dict) -> None:
        """Explore reads this frame's detections: one list a tick."""
        if self.listening() and "detections" not in self._before:
            self._note("detections", (frame or {}).get("detections"))

    # ---------- the calls ----------

    def listening(self) -> bool:
        return self._thread == threading.get_ident() and not self._inside

    def around(self, field: str, fn: Callable, way: Optional[str] = None) -> Callable:
        @functools.wraps(fn)
        def read(*args, **kwargs):
            if not self.listening():
                return fn(*args, **kwargs)
            return self._read(field, functools.partial(fn, *args, **kwargs), way)
        return read

    def _read(self, field: str, call: Callable, way: Optional[str]):
        self._inside += 1
        try:
            got = call()
        except Exception:
            # A failed clearance keeps its way: no source is no answer.
            self._note(field, None if way is None else (way, (None, None)))
            raise
        finally:
            self._inside -= 1
        self._note(field, got if way is None else (way, got))
        return got

    def _commits(self, fn: Callable) -> Callable:
        apart = self._apart(fn)

        @functools.wraps(fn)
        def act(*args, **kwargs):
            self.chosen()
            return apart(*args, **kwargs)
        return act

    def _apart(self, fn: Callable) -> Callable:
        @functools.wraps(fn)
        def call(*args, **kwargs):
            with self.quiet():
                return fn(*args, **kwargs)
        return call

    def _note(self, field: str, got, tick: Optional[dict] = None) -> None:
        try:
            kept = None if got is None else self._kept(field, got)
        except Exception:  # noqa: BLE001 -- a reply of a shape nobody expected
            logger.debug("a %s read was not kept", field, exc_info=True)
            kept = None
        with self._lock:
            if tick is not None and tick is not self._before:
                return                      # a late read, for a tick that is over
            into = self._after if self._acted and tick is None else self._before
            into.setdefault(field, []).append(kept)

    def _kept(self, field: str, got):
        if field == "clock":
            return round(float(got), 4)
        if field == "clearance":
            way, reply = got
            # Not a pair (3.373.M): this way's failed read, never a raise.
            pair = isinstance(reply, (tuple, list)) and len(reply) == 2
            cm, source = reply if pair else (None, None)
            return {"way": way, "cm": cm, "source": source}
        if field == "goal":
            g = got.get("goal") or {}
            return {"state": g.get("state"),
                    **{k: g[k] for k in ("x_m", "y_m") if g.get(k) is not None},
                    **{k: got[k] for k in ("vetoed", "held") if got.get(k) is not None}}
        if field == "detections":
            return [{k: d[k] for k in ("label", "bearing_deg", "distance_m", "floor_range_m")
                     if k in d} for d in got]
        if field == "grid":
            return {"pan_deg": got.get("pan_deg"),
                    **{k: got[k] for k in ("drop", "floor") if k in got and (k == "drop" or self._floor)}}
        if not got.get("usable"):
            return None
        if field == "wheels":
            return {k: got[k]["velocity_rad_s"] for k in ("left", "right")}
        if field == "pose":
            return {k: got.get(k) for k in ("x_m", "y_m", "heading_deg", "map_id", "frame_id")}
        if field == "map":
            return MapRead(got)
        if field in ("scan", "tier_scan"):
            return {"t": round(self._wall(), 3), "a0": got["angle_min_deg"],
                    "da": got["angle_increment_deg"], "r": got["ranges_m"]}
        return {"distance_m": got.get("distance_m"), "heading_deg": got.get("heading_deg")}


class MissionRecorder:
    """3.373.B: one mission's record (3.373.A's design), written off the tick.

    The tick hands each decided step to `note_step` (the frame it decided on
    and its row); a single thread writes `frame-NNNN.jpg` (the camera's own
    bytes, never re-encoded), its `walk.jsonl` row and its `trace.jsonl` step
    row. Other trace rows (`start`, `end`, ...) go through `note`. When the
    mission's runner stops, the writer drains, appends the `end` row and
    finishes `meta.json`. A record with no `end` row (a kill) keeps
    `unfinished: true`.

    Never on the decision path: the queue is bounded and a full one drops
    the step and counts it. A disk below the floor stops the recording
    (`stopped`), never the mission. Every failure is counted in meta.json.
    """

    def __init__(self, store, name: str, runner, meta: Optional[dict] = None,
                 floor_mb: float = 0.0, root: Optional[str] = None,
                 disk_free: Optional[Callable[[str], int]] = None,
                 max_queue: int = MISSION_QUEUE, max_frames: int = MAX_MISSION_FRAMES,
                 map_fn: Optional[Callable[[], dict]] = None, map_every_s: float = MAP_EVERY_S,
                 grace_s: float = 0.0,
                 poll_s: float = POLL_S, wall: Callable[[], float] = time.time,
                 clock: Callable[[], float] = time.monotonic):
        self.store = store
        self.walk = name
        self.runner = runner
        self._meta = dict(meta or {})
        self.floor_bytes = int(max(0.0, float(floor_mb)) * 1024 * 1024)
        self._root = root
        self._disk_free = disk_free or (lambda path: shutil.disk_usage(path).free)
        self.max_frames = max_frames
        self.poll_s = poll_s
        self._wall = wall
        self._clock = clock
        self._q: "queue.Queue" = queue.Queue(maxsize=max_queue)
        self._trace_seq = 0
        self._walk_rows: list = []
        self._trace_rows: list = []
        self._last_flush = clock()
        self._floor_checked = None
        self._capture = None
        # Read on the writer thread, never the tick's: {"map": ..., "pose": ...}.
        self._map_fn = map_fn
        self.map_every_s = map_every_s
        self._map_due = map_fn is not None       # the first, at the start
        self._map_at: Optional[float] = None
        self.maps = 0
        self.maps_failed = 0
        self.maps_skipped = 0
        self.maps_read = 0             # 3.373.L: maps filed as the policy read them
        self.maps_read_failed = 0
        self.maps_read_skipped = 0
        self._read_map: Optional[MapRead] = None        # the last one filed, and its name
        self._read_map_name: Optional[str] = None
        self.write_errors = 0          # rows the writer could not serialise or file
        self.steps = 0                 # steps handed over by the tick
        self.written = 0               # frames stored
        self.frames_failed = 0         # frames whose image never stored
        self.rows_failed = 0           # frames stored whose walk row did not append
        self.trace_failed = 0          # trace rows that did not append
        self.rows_dropped = 0          # steps dropped on a full queue
        self.over_cap = 0
        self.unrecorded = 0            # steps after the recording stopped
        self.stopped: Optional[str] = None     # why the recording stopped early
        self.free_mb_at_stop: Optional[float] = None
        # How long the runner may read stopped before the writer finishes on
        # its own; the brain stops it when the loop's last tick returned.
        self.grace_s = grace_s
        self._idle_since: Optional[float] = None
        self._map_by: Optional[float] = None    # 3.434.B: no map is waited for past this
        self.finished = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="mission-recorder", daemon=True)

    # ---------- the tick's side ----------

    def open(self) -> "MissionRecorder":
        """Write meta.json (`unfinished`) and the `start` row's place, before
        the mission can move. The writer starts with `start`, once the
        runner runs: it finishes when the runner stops."""
        self.store.create_walk(self.walk)
        meta = {**self._meta,
                "kind": self._meta.get("kind"), "source": "mission",
                "started_at": self._wall(), "unfinished": True}
        self.store.write_json(self.walk, "meta.json", meta)
        self._check_floor(force=True)
        self.note("start", **{k: self._meta.get(k) for k in
                              ("mission_id", "job", "policy", "target_object",
                               "target_room", "body")})
        return self

    def start(self) -> "MissionRecorder":
        self._thread.start()
        return self

    def note_step(self, frame: Optional[dict], row: dict) -> None:
        """One decided step: the frame it used and its trace row. Never
        blocks and never raises."""
        self.steps += 1
        if self.stopped is not None:
            self.unrecorded += 1
            return
        try:
            self._q.put_nowait(("step", frame, {"t": round(self._wall(), 3), **row}))
        except queue.Full:
            self.rows_dropped += 1
        except Exception:  # noqa: BLE001 -- a recorder never ends a mission
            self.rows_dropped += 1

    def note(self, kind: str, /, **fields) -> None:
        """A trace row that is not a step (`start`, `cloud`, `end`, ...)."""
        try:
            self._q.put_nowait(("row", None, {"t": round(self._wall(), 3), **fields, "kind": kind}))
        except Exception:  # noqa: BLE001
            self.rows_dropped += 1

    def stop(self) -> None:
        """Drain, then finish. Idempotent."""
        self._stop.set()

    def finish_by(self, within_s: float) -> None:
        """3.434.B: `stop()`, for a brain that is shutting down. A map not
        read `within_s` from now is given up and counted in `maps_failed`,
        so the `end` row and meta.json are still written."""
        self._map_by = self._clock() + within_s
        self._stop.set()

    def abandon(self, why: str) -> None:
        """A start that failed after `open()`: the writer never ran. Its
        meta.json says so (`start_failed`), never a kill's `unfinished`. A
        writer already started finishes first, so its meta.json write never
        lands over this one (review)."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10.0)
            if self._thread.is_alive():
                logger.warning("mission recorder: %s still writing after 10 s; its meta.json "
                               "may land over start_failed", self.walk)
        try:
            finish_walk_meta(self.store, self.walk, source="mission", unfinished=False,
                             start_failed=why, steps=self.steps)
        except Exception:  # noqa: BLE001
            logger.exception("mission recorder: abandoning %s failed", self.walk)
        finally:
            self.finished.set()

    def status(self) -> dict:
        return {"walk": self.walk, "kind": "mission", "steps": self.steps,
                "written": self.written, "frames_failed": self.frames_failed,
                "rows_failed": self.rows_failed, "trace_failed": self.trace_failed,
                "rows_dropped": self.rows_dropped, "over_cap": self.over_cap,
                "unrecorded": self.unrecorded, "stopped": self.stopped,
                "write_errors": self.write_errors,
                "finished": self.finished.is_set()}

    # ---------- the writer ----------

    def _running(self) -> bool:
        if self._stop.is_set():
            return False
        try:
            running = self.runner.is_running()
        except Exception:  # noqa: BLE001
            return False
        if running:
            self._idle_since = None
            return True
        now = self._clock()
        if self._idle_since is None:
            self._idle_since = now
        return now - self._idle_since < self.grace_s

    def _run(self) -> None:
        try:
            while True:
                running = self._running()
                self._drain(block=running)
                self._snapshot_map()
                self._flush(final=not running)
                if not running:
                    break
        except Exception:  # noqa: BLE001 -- a recorder must never take the brain down
            logger.exception("mission recorder for %s stopped", self.walk)
        finally:
            self._finish()

    def _drain(self, block: bool) -> None:
        try:
            item = self._q.get(timeout=self.poll_s) if block else self._q.get_nowait()
        except queue.Empty:
            return
        while True:
            self._write_one(item)
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                return

    def _write_one(self, item) -> None:
        """One row, guarded: a row that cannot be written (a dict the tick
        changed under the writer, review) is counted, never the record's end."""
        try:
            self._write(*item)
        except Exception as e:  # noqa: BLE001
            self.write_errors += 1
            if self.write_errors == 1:
                logger.warning("mission recorder: a row was not written: %s", e)

    def _write(self, what: str, frame: Optional[dict], row: dict) -> None:
        self._trace_seq += 1
        row = {"seq": self._trace_seq, "t": round(self._wall(), 3), **row}
        if what == "step":
            row["frame"] = self._write_frame(frame, row)
            for key in ("inputs", "inputs_after"):
                if (row.get(key) or {}).get("map"):
                    row[key] = {**row[key], "map": [self._file_read(m) for m in row[key]["map"]]}
        elif row.get("kind") == "explore" and (row.get("event") or {}).get("event") == "goal_sent":
            self._map_due = True
        line = _safe_dumps(row)
        if what == "step" and len(line) > MAX_STEP_ROW_BYTES and len(_safe_dumps(
                {k: v for k, v in row.items() if k not in ("inputs", "inputs_after")}
        )) > MAX_STEP_ROW_BYTES:            # the scene's own size, never the reads' (Thermos)
            row.pop("scene", None)
            row["scene_dropped"] = True
            line = _safe_dumps(row)
        self._trace_rows.append(line + "\n")

    def _write_frame(self, frame: Optional[dict], row: dict) -> Optional[str]:
        if self.stopped is not None or not self._check_floor():
            self.unrecorded += 1
            return None
        image64 = (frame or {}).get("image_base64") if isinstance(frame, dict) else None
        if not image64:
            self.frames_failed += 1
            return None
        if self.written >= self.max_frames:
            self.over_cap += 1
            return None
        try:
            image = base64.b64decode(image64)
            if self._capture is None:
                self._capture = _jpeg_size(image)
            held = []
            decision = {"action": row.get("action"), "reasoning": row.get("reasoning"),
                        "target_visible": row.get("target_visible"),
                        "_missionStatus": {"last_action": row.get("action"),
                                           "perception": row.get("perception"),
                                           "tier_trigger": (row.get("tier") or {}).get("trigger")
                                           if isinstance(row.get("tier"), dict) else None}}
            store_frame(self.store, self.walk, self.written, image,
                        frame.get("media_type", "image/jpeg"),
                        {"navigate": decision, "perceived": True,
                         "captured_at": frame.get("captured_at"),
                         "trace_seq": row["seq"]},
                        max_frames=self.max_frames + 1, count=self.written, rows=held)
        except Exception as e:  # noqa: BLE001 -- counted; the mission goes on
            self.frames_failed += 1
            if self.frames_failed == 1:
                logger.warning("mission recorder: a frame was not saved: %s", e)
            return None
        name = json.loads(held[0])["file"]
        self.written += 1
        self._walk_rows.extend(held)
        return name

    def _file_read(self, read: Optional[MapRead]):
        """3.373.L: the name of the file holding this map as it was read; a
        new file only when it differs from the last one. None: the policy got
        no map. A map that is not filed says why, never None."""
        if read is None:
            return None
        if read.same(self._read_map):
            return self._read_map_name
        if not self._check_floor():
            return {"not_filed": self.stopped}
        if self.maps_read >= MAX_READ_MAPS:
            self.maps_read_skipped += 1
            return {"not_filed": "cap"}
        try:
            name = f"read-{self.maps_read:04d}.json"
            (self._sensors_dir() / name).write_text(_safe_dumps(read.packed()))
        except Exception as e:  # noqa: BLE001 -- counted; the mission goes on
            self.maps_read_failed += 1
            if self.maps_read_failed == 1:
                logger.warning("mission recorder: a map the policy read was not saved: %s", e)
            return {"not_filed": "error"}
        self.maps_read += 1
        self._read_map, self._read_map_name = read, "sensors/" + name
        return self._read_map_name

    def _snapshot_map(self, final: bool = False) -> None:
        """`sensors/map-NNNN.json`: the map and pose at an explore goal sent,
        every map_every_s, and at the end. A failed read is counted."""
        if self._map_fn is None or not self._check_floor():
            return
        now = self._clock()
        due = (final or self._map_due
               or (self._map_at is not None and now - self._map_at >= self.map_every_s))
        if not due:
            return
        self._map_due = False
        self._map_at = now
        if self.maps >= MAX_MAPS:
            self.maps_skipped += 1
            return
        try:
            snap = self._ask_map()
            self._trace_seq += 1
            name = f"map-{self.maps:04d}.json"
            path = self._sensors_dir() / name
            path.write_text(_safe_dumps({"seq": self._trace_seq, "t": round(self._wall(), 3),
                                         **(snap or {})}))
            self.maps += 1
            self._trace_rows.append(_safe_dumps({"seq": self._trace_seq,
                                                 "t": round(self._wall(), 3), "kind": "map",
                                                 "file": "sensors/" + name,
                                                 "map_version": ((snap or {}).get("map") or {})
                                                 .get("map_version")}) + "\n")
        except Exception as e:  # noqa: BLE001 -- counted; the mission goes on
            self.maps_failed += 1
            if self.maps_failed == 1:
                logger.warning("mission recorder: a map was not saved: %s", e)

    def _ask_map(self) -> Optional[dict]:
        """`map_fn()` on a thread of its own, so that a robot server that does
        not answer cannot hold the record past `finish_by`'s limit (3.434.B)."""
        box: dict = {}
        done = threading.Event()

        def read():
            try:
                box["snap"] = self._map_fn()
            except Exception as e:  # noqa: BLE001 -- raised on the writer's thread
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=read, name="mission-map", daemon=True).start()
        while not done.wait(MAP_WAIT_POLL_S):
            if self._map_by is not None and self._clock() >= self._map_by:
                raise TimeoutError("not read before the brain's shutdown")
        if "error" in box:
            raise box["error"]
        return box["snap"]

    def _record_dir(self):
        from pathlib import Path
        return Path(getattr(self.store, "root", self._root or ".")) / self.walk

    def _tilt_clears(self) -> Optional[list]:
        """3.373.I: a person's tilt clears, from the robot server's own rows
        in this record (that server makes robot.jsonl at its first row, and
        scans at 2 Hz). None when it wrote nothing here, or once the disk
        floor stopped both servers' rows: unknown, not zero."""
        if self.stopped is not None:
            return None
        path = self._record_dir() / "robot.jsonl"
        if not path.is_file():
            return [] if (self._record_dir() / "sensors" / "scan.jsonl").is_file() else None
        out = []
        with path.open(errors="replace") as f:
            for line in f:
                if '"tilt_clear"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue            # a kill cut it
                if row.get("kind") == "tilt_clear":
                    out.append({"kind": "tilt_clear", "at": row.get("wall"),
                                "by": row.get("driver"), "held_s": row.get("held_s")})
        return out

    def _count_interventions(self) -> Optional[dict]:
        """3.373.I: how often a person stepped in, by kind. The runner wrote
        its own rows as they happened; the tilt clears' are written here.
        None for a runner that keeps no list."""
        try:
            kinds = [e.get("kind") for e in list(self.runner.interventions)]
        except AttributeError:
            return None
        clears = None
        try:
            clears = self._tilt_clears()
            for event in clears or ():
                self._write("row", None, {"kind": "intervention", "event": event})
        except Exception as e:  # noqa: BLE001 -- a count unknown, never the record's end
            logger.warning("mission recorder: the tilt clears were not read: %s", e)
        return {"tilt_clear": None if clears is None else len(clears),
                **{k: kinds.count(k) for k in ("dpad", "stop", "cancel")}}

    def _sensors_dir(self):
        d = self._record_dir() / "sensors"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _check_floor(self, force: bool = False) -> bool:
        """False once free disk is below the floor: the recording stops."""
        if self.stopped is not None:
            return False
        if self.floor_bytes <= 0:
            return True
        now = self._clock()
        if not force and self._floor_checked is not None and now - self._floor_checked < FLOOR_CHECK_S:
            return True
        self._floor_checked = now
        try:
            free = self._disk_free(self._root or ".")
        except Exception:  # noqa: BLE001 -- unreadable: keep recording, the write itself fails loudly
            return True
        if free < self.floor_bytes:
            self.stopped = "disk_floor"
            self.free_mb_at_stop = round(free / 1024 / 1024, 1)
            logger.warning("mission recorder: %s stopped at the disk floor (%.0f MB free)",
                           self.walk, self.free_mb_at_stop)
            return False
        return True

    def _flush(self, final: bool = False) -> None:
        due = (final or len(self._trace_rows) >= MISSION_FLUSH_ROWS
               or self._clock() - self._last_flush >= MISSION_FLUSH_S)
        if not due:
            return
        self._last_flush = self._clock()
        # walk.jsonl first: a frame's row lands before the trace says it does.
        if self._walk_rows:
            rows, self._walk_rows = self._walk_rows, []
            try:
                self.store.append_text(self.walk, "walk.jsonl", "".join(rows))
            except Exception as e:  # noqa: BLE001 -- never retried (an S3 append may have landed)
                self.rows_failed += len(rows)
                logger.warning("mission recorder: %d walk.jsonl rows not saved: %s", len(rows), e)
        if self._trace_rows:
            rows, self._trace_rows = self._trace_rows, []
            try:
                self.store.append_text(self.walk, "trace.jsonl", "".join(rows))
            except Exception as e:  # noqa: BLE001
                self.trace_failed += len(rows)
                logger.warning("mission recorder: %d trace.jsonl rows not saved: %s", len(rows), e)

    def _end_fields(self) -> dict:
        try:
            st = self.runner.status()
        except Exception:  # noqa: BLE001
            return {}
        budget = st.get("budget") or {}
        return {"outcome": st.get("outcome"), "end_state": st.get("end_state"),
                "end_reason": st.get("end_reason"), "end_code": st.get("end_code"),
                "cancelled_by": st.get("cancelled_by"), "via": st.get("end_via"),
                "cancel_reason": st.get("cancel_reason"), "found": st.get("found"),
                "ticks": st.get("ticks"), "step": st.get("step"),
                "elapsed_s": budget.get("elapsed_s"), "paused_s": budget.get("paused_s"),
                "time_limit_s": budget.get("time_limit_s"),
                "cloud_calls": budget.get("cloud_calls"),
                "holds": st.get("holds"), "tick_time_s": st.get("tick_time_s"),
                # 3.91 A: cloud answers that landed after the last decision.
                "cloud_answers_after_last_step": (
                    list(getattr(self.runner, "unfiled_cloud_answers", None) or []) or None)}

    def _finish(self) -> None:
        try:
            while True:            # anything handed over after the loop's last drain
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
                self._write_one(item)
            self._snapshot_map(final=True)
            end = {**self._end_fields(), "interventions": self._count_interventions()}
            self._write("row", None, {"kind": "end", **end})
            self._flush(final=True)
            finish_walk_meta(
                self.store, self.walk, source="mission", unfinished=False,
                steps=self.steps, frames_failed=self.frames_failed,
                frames_without_rows=self.rows_failed, trace_rows_failed=self.trace_failed,
                rows_dropped=self.rows_dropped, frames_over_cap=self.over_cap,
                steps_unrecorded=self.unrecorded, recording_stopped=self.stopped,
                maps=self.maps, maps_failed=self.maps_failed,
                maps_skipped=self.maps_skipped, maps_read=self.maps_read,
                maps_read_failed=self.maps_read_failed,
                maps_read_skipped=self.maps_read_skipped, write_errors=self.write_errors,
                free_mb_at_stop=self.free_mb_at_stop, capture=self._capture,
                **{k: v for k, v in end.items() if v is not None})
        except Exception:  # noqa: BLE001
            logger.exception("mission recorder: finishing %s failed", self.walk)
        finally:
            self.finished.set()
