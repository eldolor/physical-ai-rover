# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/rover/contact_runs.py -- 3.331.C: the scripted driver for the attended
contact session (3.329.D). Its specification is the run-book's section 5
(`evaluations/mujoco-3329/rover/RUNBOOK.md`); its conditions are
`evaluations/mujoco-3329/rover/conditions.yaml`.

    python -m tools.rover.contact_runs --list
    python -m tools.rover.contact_runs --block B1 --out ~/runs-3331/<YYYYMMDD>/
    python -m tools.rover.contact_runs --block B6 --heldout S --out ...

On the Jetson, in tmux, beside the robot server (one clock: the run log's
monotonic times find a run's rows in the frame log, 3.331.B).

**An HTTP client, nothing more (rule 4).** It calls `POST /wheels`,
`POST /action`, `POST /stop`, `POST /autonomy/resume` (only after the user
types `yes`) and GET routes; every move is vetted by `robot/safety.py` in
the robot server. Driver name `brain` (autonomous rank, the section's
finding 3): a person's STOP latches it out on the server (3.84) and the
D-pad outranks it. `/wheels` is re-posted every 0.2 s (the watchdog is
1.0 s, so a dead driver stops the wheels within 1.0 s plus the board's
0.2 s heartbeat).

**Its own aborts**, each ending the run with `POST /stop`: the hold abort
(the wheels' travel under 25 % of the applied setpoint's for 1.0 s,
`robot/hold_run.py`'s HOLD_RATIO and HOLD_S, or `/health` `wheel_hold`
counting a hold), the time cap (1.2 x nominal + 1 s), a veto (the vet's
answer zero), a refusal (a person's stop, the tilt guard, the D-pad), a
record-mode run's third would-be trip (3.331.G), and Ctrl-C (or SIGTERM).

**Rehearsal only** (refused unless `/health` names a simulator house, i.e.
the fakes): `--auto` (no Enter between runs; a person's stop still waits
for `yes` on stdin), `--return` (drives back, through the same routes, after
each run so the fakes' lane is reused: on the day a person carries the
Rover back), `--once` (one run per condition) and `--first-run` (each
block's first run).
"""

import argparse
import itertools
import json
import math
import os
import signal
import statistics
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from robot.hold_run import HOLD_RATIO, HOLD_S        # noqa: E402  (pure constants)

CONDITIONS = os.path.join(ROOT, "evaluations", "mujoco-3329", "rover", "conditions.yaml")
SECRETS = os.path.expanduser("~/.vision-picar-local-secrets")

DRIVER = "brain"
# The only routes it POSTs; tests/test_contact_runs_3331.py reads the module.
POST_ROUTES = ("/wheels", "/action", "/stop", "/autonomy/resume")

WHEEL_RADIUS_M = 0.040          # the run-book: wheel rates are v / 0.040 m
TRACK_M = 0.172                 # the geometric track (amendment 1's 0.172)
POST_PERIOD_S = 0.2             # /wheels re-posted (watchdog 1.0 s)
TICK_S = 0.05                   # /odometry and /wheels polled at 20 Hz
HEALTH_PERIOD_S = 0.5           # /health at 2 Hz
SCAN_PERIOD_S = 0.1             # /scan at 10 Hz
HTTP_TIMEOUT_S = 0.5
LOOP_TIMEOUT_S = 0.15           # a GET inside a run: localhost, and never near the watchdog
CAP_FACTOR, CAP_PAD_S = 1.2, 1.0
PIVOT_COAST_MAX_S = 0.1         # conditions.yaml's pivot_coast_s at most this (3.401)
REST_M_S = 0.005                # rest: both wheels under this ...
REST_WINDOW_S = 0.15            # ... over three frames at 20 Hz
REST_WAIT_S = 4.0               # how long after the stop rest is waited for
ONSET_M = 0.002                 # motion onset: a wheel 2 mm from its start
AHEAD_DEG = 30.0                # the scan summary: nearest return within this of ahead
WOULD_TRIP_ABORT = 3            # record mode: the third would-be trip in a run
CV_LIMIT = 0.15                 # the 15 % rule's early warning (wheels)
COUNTDOWN_S = 3
LINK_ERRORS_END = 3             # consecutive failed /wheels posts end a run
STOP_TRIES = 3                  # /stop sent until executed, at most this often
TILT_WAIT_AUTO_S = 60.0         # --auto only: how long a trip is waited on
GATE_TRIES_AUTO = 20            # --auto: gate retries, 0.5 s apart
# robot/hardware_robot.py's MOVES_PER_SECOND_AT_FULL_SPEED: a FORWARD press
# is round(speed / 100 x 2.0 x duration) moves of the body's `verbs.step_m`
# (at least one). The press check on the fakes (3.331.C) pins the travel.
MOVES_PER_SECOND_AT_FULL = 2.0
# robot/interface.py's VERB_MAX_S: every verb is cut at 7 s (E0's speed-5
# creep with it: 0.21 m, not its one 0.30 m move; 3.331.C's finding). A
# test pins the two equal.
VERB_MAX_S = 7.0
STRAIGHT = ("stop", "drift", "edge", "short")
TYPES = STRAIGHT + ("pivot", "press")
GRID_KEYS = ("edge", "approach", "approach_deg", "angle_deg", "w", "v", "speed", "distance_m")
TILT_HELD = ("backing", "holding")
EDGES_HELD_OUT = ("R", "S", "T")      # section 7's rule never holds out M


class Interrupted(Exception):
    """SIGTERM, raised as Ctrl-C is."""


# ---------- the conditions ----------

@dataclass
class Condition:
    block: str
    id: str
    type: str
    params: dict
    runs: int
    station: str
    label: str
    heldout: bool = False

    def get(self, key, default=None):
        return self.params.get(key, default)

    @property
    def speed_m_s(self) -> Optional[float]:
        if self.type in STRAIGHT:
            return float(self.params["v"])
        if self.type == "pivot":
            return float(self.params["w"]) * WHEEL_RADIUS_M
        return None


def _fmt(key, value) -> str:
    if key == "v":
        return f"{float(value):.2f}"
    if key == "w":
        return f"w{float(value):g}"
    if key in ("angle_deg", "approach_deg"):
        return f"{float(value):g}deg"
    if key == "speed":
        return f"s{int(value)}"
    if key == "edge":
        return f"EDGE-{value}"
    if key == "distance_m":
        return f"{float(value):.2f}m"
    if key == "approach":
        return f"{value}"
    return str(value)


def _label(cid: str, p: dict) -> str:
    parts = [cid]
    for key in ("floor", "edge", "approach", "from_m", "approach_deg", "angle_deg", "w", "v",
                "speed", "distance_m"):
        if key in p and not (key == "from_m" and not p[key]):
            parts.append(f"from{float(p[key]):g}m" if key == "from_m" else _fmt(key, p[key]))
    if p.get("reverse"):
        parts.append("rev")
    if p.get("load"):
        parts.append("+load")
    return " ".join(parts)


def load_conditions(path: str = CONDITIONS) -> dict:
    """{"meta": {...}, "blocks": {name: {"station", "day", "requires", "conditions": [Condition]}}}.
    A list-valued GRID_KEYS entry is expanded, in the order written."""
    with open(path) as f:
        doc = yaml.safe_load(f)
    if doc.get("version") != 1:
        raise ValueError(f"{path}: version {doc.get('version')!r}, not 1")
    blocks = {}
    for name, b in doc["blocks"].items():
        conds = []
        for raw in b["conditions"]:
            raw = dict(raw)
            cid, ctype = raw.pop("id"), raw.pop("type")
            if ctype not in TYPES:
                raise ValueError(f"{path} {name} {cid}: type {ctype!r}")
            runs = int(raw.pop("runs"))
            station = raw.pop("station", b.get("station", ""))
            grid = [k for k in GRID_KEYS if isinstance(raw.get(k), list)]
            for combo in itertools.product(*(raw[k] for k in grid)):
                p = dict(raw)
                p.update(zip(grid, combo))
                _check(path, name, cid, ctype, p)
                conds.append(Condition(name, cid, ctype, p, runs, station, _label(cid, p),
                                       heldout=bool(p.get("heldout"))))
        blocks[name] = {"station": b.get("station", ""), "day": str(b.get("day", "")),
                        "requires": b.get("requires"), "conditions": conds}
    meta = {k: v for k, v in doc.items() if k != "blocks"}
    _check_coast(path, meta.get("pivot_coast_s"))
    return {"meta": meta, "blocks": blocks}


def _check_coast(path, coast):
    """`pivot_coast_s`: absent, or {fake, board}, each null or a number of
    seconds in [0, PIVOT_COAST_MAX_S] (a figure past that is a typo, not a
    coast: at w 5 it is 13 degrees)."""
    if coast is None:
        return
    if not isinstance(coast, dict) or set(coast) - {"fake", "board"}:
        raise ValueError(f"{path}: pivot_coast_s is {{fake: s, board: s}}, not {coast!r}")
    for k, v in coast.items():
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or not 0.0 <= v <= PIVOT_COAST_MAX_S:
            raise ValueError(f"{path}: pivot_coast_s.{k} {v!r} not in [0, {PIVOT_COAST_MAX_S}] s")


def _check(path, block, cid, ctype, p):
    need = {"stop": ("v",), "drift": ("v", "distance_m"), "edge": ("v",),
            "short": ("v", "distance_m"), "pivot": ("w", "angle_deg"), "press": ("speed",)}[ctype]
    for key in need:
        if key not in p:
            raise ValueError(f"{path} {block} {cid}: {ctype} needs {key}")
    if ctype == "press" and "travel_m" not in p and "duration_s" not in p:
        raise ValueError(f"{path} {block} {cid}: a press needs travel_m or duration_s")
    if "speed" in p and not (isinstance(p["speed"], int) and 1 <= p["speed"] <= 100):
        raise ValueError(f"{path} {block} {cid}: speed {p['speed']!r} must be a whole 1-100")
    for key in ("v", "w", "distance_m", "angle_deg", "travel_m", "duration_s"):
        if key in p and not (isinstance(p[key], (int, float)) and math.isfinite(p[key]) and p[key] > 0):
            raise ValueError(f"{path} {block} {cid}: {key} {p[key]!r} must be a positive number")


def select(block: dict, heldout: Optional[str]) -> list:
    """The block's conditions for this set-up: `fitted_only` dropped at the
    held-out edge, every condition at it marked held out."""
    out = []
    for c in block["conditions"]:
        at_heldout = heldout is not None and c.get("edge") == heldout
        if at_heldout and c.get("fitted_only"):
            continue
        if at_heldout:
            c = Condition(c.block, c.id, c.type, c.params, c.runs, c.station, c.label, heldout=True)
        out.append(c)
    return out


def needs_heldout(block: dict) -> bool:
    return any(c.get("edge") in EDGES_HELD_OUT for c in block["conditions"])


def press_plan(cond: Condition, step_m: float) -> dict:
    """The FORWARD press's duration, moves and expected travel, as the
    server's verb plan computes them (robot/hardware_robot.py verb_plan)."""
    speed = int(cond.get("speed"))
    per_s = speed / 100.0 * MOVES_PER_SECOND_AT_FULL       # moves a second
    if "duration_s" in cond.params:
        duration = float(cond.get("duration_s"))
    else:
        duration = float(cond.get("travel_m")) / step_m / per_s
    moves = max(1, round(per_s * duration)) if speed > 0 and duration > 0 else 0
    v = per_s * step_m
    travel = moves * step_m
    # The plan's own seconds (moves / per_s), with a tolerance: a plan of
    # exactly 7 s is not cut by float noise.
    cut = per_s > 0 and moves / per_s > VERB_MAX_S + 1e-9
    if cut:
        travel = v * VERB_MAX_S
    return {"speed": speed, "duration_s": round(duration, 3), "moves": moves,
            "travel_m": round(travel, 4), "v_m_s": round(v, 4),
            "nominal_s": round(travel / v, 3) if v > 0 else None, "verb_max_cut": cut}


# ---------- the server ----------

def read_secret() -> Optional[str]:
    for key in ("APP_SHARED_SECRET", "LOCAL_SECRET"):
        if os.environ.get(key):
            return os.environ[key]
    try:
        with open(SECRETS) as f:
            for line in f:
                line = line.strip()
                if line.startswith(("LOCAL_SECRET=", "export LOCAL_SECRET=")):
                    return line.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return None


class Server:
    """The robot server over HTTP, as driver `brain`. GETs answer None on
    any failure (the caller decides); POSTs only to POST_ROUTES."""

    def __init__(self, url: str, secret: Optional[str] = None, client=None):
        import httpx
        self._httpx = httpx
        self.client = client if client is not None else httpx.Client(base_url=url,
                                                                      timeout=HTTP_TIMEOUT_S)
        self.headers = {"x-driver": DRIVER}
        if secret:
            self.headers["x-app-secret"] = secret
        self.posted = []              # (path) of every POST sent, for the tests

    def get(self, path: str, timeout: float = HTTP_TIMEOUT_S) -> Optional[dict]:
        try:
            r = self.client.get(path, headers=self.headers, timeout=timeout)
            if r.status_code != 200:
                return None
            return r.json()
        except (self._httpx.HTTPError, ValueError):
            return None

    def post(self, path: str, body: Optional[dict] = None,
             timeout: float = HTTP_TIMEOUT_S) -> Optional[dict]:
        if path not in POST_ROUTES:
            raise ValueError(f"{path}: the driver posts only {POST_ROUTES}")
        self.posted.append(path)
        try:
            r = self.client.post(path, json=body, headers=self.headers, timeout=timeout)
            try:
                out = r.json()
            except ValueError:
                out = None
            if not 200 <= r.status_code < 300:
                # A 401 (a stale secret), 422 or 500 is a refusal, never a
                # success: FastAPI's `{"detail": ...}` carries no `executed`.
                return {"executed": False, "reason": f"http_{r.status_code}",
                        "detail": (out or {}).get("detail") if isinstance(out, dict) else None}
            return out if isinstance(out, dict) else {"answer": out, "status": r.status_code}
        except self._httpx.HTTPError as e:
            return {"executed": False, "reason": "http_error", "detail": str(e)}

    def wheels(self, left: float, right: float) -> Optional[dict]:
        return self.post("/wheels", {"left_rad_s": left, "right_rad_s": right})

    def stop(self) -> Optional[dict]:
        return self.post("/stop")


# ---------- the log ----------

class RunLog:
    """One JSONL file per block, every row flushed as written (a killed
    driver keeps all it wrote; the frame log keeps the rest)."""

    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self._f = open(path, "a", buffering=1)
        self._lock = threading.Lock()

    def write(self, row: dict) -> None:
        line = json.dumps(row, sort_keys=True, default=str)
        with self._lock:
            self._f.write(line + "\n")
            self._f.flush()

    def close(self) -> None:
        with self._lock:
            self._f.close()


def mono() -> float:
    return time.monotonic()


# ---------- one run ----------

@dataclass
class Sample:
    t: float
    odo_m: Optional[float]
    heading_deg: Optional[float]
    pos_l: Optional[float]
    pos_r: Optional[float]
    t_odo: Optional[float] = None       # when /odometry answered
    t_wh: Optional[float] = None        # when /wheels answered (the positions' time)


@dataclass
class Run:
    cond: Condition
    n: int
    attempt: int
    kind: str = "run"                  # "run", or "return" (rehearsal only)
    name: str = ""
    id: str = ""
    row: dict = field(default_factory=dict)


class Driver:
    def __init__(self, server: Server, log: RunLog, meta: dict, *, auto: bool = False,
                 rehearse_return: bool = False, stop_distance_m: Optional[float] = None,
                 ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = mono):
        self.s, self.log, self.meta = server, log, meta
        self.auto, self.rehearse_return = auto, rehearse_return
        self.stop_distance_m = stop_distance_m
        self.ask, self.say, self.sleep, self.clock = ask, say, sleep, clock
        self.fork: Optional[bool] = None
        self.track_scrub = None
        self.step_m = 0.30
        self.floor_v = float(meta.get("battery_floor_v", 11.2))
        self.stopping = False

    # ----- session -----

    def session(self, block: str, args: dict) -> dict:
        health = self.s.get("/health", timeout=3.0) or {}
        board = health.get("motor_board") or {}
        body = self.s.get("/body", timeout=3.0) or {}
        verbs = (body.get("verbs") or {}) if isinstance(body, dict) else {}
        if verbs.get("step_m"):
            self.step_m = float(verbs["step_m"])
        self.fork = board.get("fork_firmware")
        self.track_scrub = board.get("track_scrub")
        tilt = health.get("tilt") or {}
        row = {"type": "session", "block": block, "t": self.clock(), "wall": time.time(),
               "args": args, "mode": health.get("mode"), "sim_map": health.get("sim_map"),
               "identity": health.get("identity"), "fork_firmware": self.fork,
               "track_scrub": self.track_scrub, "frame_log": board.get("frame_log"),
               "command_route": board.get("command_route"), "tilt_record": tilt.get("record"),
               "step_m": self.step_m, "battery_floor_v": self.floor_v}
        self.log.write(row)
        return row

    # ----- polls -----

    def sample(self, between: Optional[Callable[[], None]] = None) -> Sample:
        """/odometry and /wheels, each with the loop's short timeout; `between`
        runs between the two (the standing command's re-post when due)."""
        t = self.clock()
        odo = self.s.get("/odometry", timeout=LOOP_TIMEOUT_S) or {}
        t_odo = self.clock()
        if between is not None:
            between()
        wh = self.s.get("/wheels", timeout=LOOP_TIMEOUT_S) or {}
        t_wh = self.clock()
        ok_o, ok_w = odo.get("usable"), wh.get("usable")
        return Sample(t, odo.get("distance_m") if ok_o else None,
                      odo.get("heading_deg") if ok_o else None,
                      (wh.get("left") or {}).get("position_rad") if ok_w else None,
                      (wh.get("right") or {}).get("position_rad") if ok_w else None,
                      t_odo, t_wh)

    def _scan(self, run: "Run", c: "Condition") -> Optional[float]:
        """One /scan: the whole scan logged on the runs that keep it (D6),
        and the nearest return within AHEAD_DEG of ahead."""
        sc = self.s.get("/scan", timeout=LOOP_TIMEOUT_S)
        if sc and c.get("whole_scan"):
            self.log.write({"type": "scan", "run": run.id, "t": self.clock(), "scan": sc})
        return nearest_ahead(sc)

    # ----- the gate before a run -----

    def gate(self) -> Optional[str]:
        """None when the run may start, else why not."""
        h1 = self.s.get("/health", timeout=2.0)
        if not h1:
            return "no /health"
        if h1.get("autonomy_latch"):
            return "person_stop latched"
        tilt = h1.get("tilt") or {}
        if tilt.get("state") in TILT_HELD:
            return f"tilt guard {tilt.get('state')}: press Clear on the twin"
        bat = self.s.get("/battery", timeout=2.0) or {}
        if not bat.get("usable") or bat.get("v") is None:
            return "battery unreadable"
        if float(bat["v"]) < self.floor_v:
            return f"battery {bat['v']} V under the floor {self.floor_v} V: charge"
        if not (self.s.get("/wheels") or {}).get("usable"):
            return "/wheels not usable"
        if not (self.s.get("/scan") or {}).get("usable"):
            return "/scan not usable"
        fl = ((h1.get("motor_board") or {}).get("frame_log") or {})
        if not fl:
            return "no frame log (ROBOT_FRAME_LOG unset): no run but the static measurements"
        self.sleep(0.25)
        h2 = self.s.get("/health", timeout=2.0) or {}
        fl2 = ((h2.get("motor_board") or {}).get("frame_log") or {})
        if not fl2 or fl2.get("rows", 0) <= fl.get("rows", 0):
            return "the frame log is not growing"
        if fl2.get("error") or fl2.get("capped"):
            return f"the frame log stopped ({fl2.get('error') or 'capped'})"
        return None

    def battery_v(self):
        b = self.s.get("/battery", timeout=2.0) or {}
        return {"v": b.get("v"), "at_rest": b.get("at_rest"), "level": b.get("level")}

    # ----- driving -----

    def drive(self, run: Run) -> dict:
        """One run, start to rest. Returns its row (also logged)."""
        c = run.cond
        h0 = self.s.get("/health", timeout=2.0) or {}
        board0 = h0.get("motor_board") or {}
        if board0.get("frames"):
            # Per run, from frames already read: before the first frame a
            # fork board reads as stock (`fork_firmware` is "a board
            # timestamp seen"), and a reboot can change what it runs.
            self.fork = board0.get("fork_firmware")
        tilt0 = h0.get("tilt") or {}
        record = bool(tilt0.get("record"))
        r = {"type": "run", "kind": run.kind, "run": run.id, "name": run.name,
             "block": c.block, "condition": c.label, "condition_id": c.id, "attempt": run.attempt,
             "n": run.n, "run_type": c.type, "station": c.station, "heldout": c.heldout,
             "params": c.params, "fork_firmware": self.fork, "track_scrub": self.track_scrub,
             "battery_at_rest": self.battery_v() if run.kind == "run" else None,
             "tilt_record": record, "would_trips_start": tilt0.get("would_trips") if record else None,
             "holds_start": (h0.get("wheel_hold") or {}).get("holds"),
             "tilt_trips_start": tilt0.get("trips"), "answers": [], "slowed": False,
             "outcome": None, "detail": None}
        run.row = r
        try:
            if c.type == "press":
                self._press(run, r, h0)
            else:
                self._wheels_run(run, r, h0)
        finally:
            # Logged even when Ctrl-C ends it (its stop already sent).
            if r["outcome"] is None:
                r["outcome"] = "interrupted"
            self.log.write(r)
        return r

    def _wheels_target(self, c: Condition):
        """(left, right) rad/s, the stop rule's quantity and target, the cap."""
        if c.type == "pivot":
            w = float(c.get("w"))
            angle = math.radians(float(c.get("angle_deg")))
            v = w * WHEEL_RADIUS_M
            nominal = angle * TRACK_M / (2 * v)
            sign = -1.0 if c.get("right") else 1.0          # a left turn unless `right`
            return (-sign * w, sign * w), angle, nominal
        v = float(c.get("v"))
        if c.type == "edge":
            dist = float(c.get("distance_m", 0.60))
        elif c.type == "stop":
            dist = float(c.get("distance_m", self.stop_distance_m
                               or self.meta.get("stop_distance_m", 1.0)))
        else:
            dist = float(c.get("distance_m"))
        w = v / WHEEL_RADIUS_M * (-1.0 if c.get("reverse") else 1.0)
        return (w, w), dist, dist / v

    def _wheels_run(self, run: Run, r: dict, h0: dict) -> None:
        c = run.cond
        (left, right), target, nominal = self._wheels_target(c)
        by_time = c.type == "pivot" and self.fork is False      # amendment 1: stock
        cap = CAP_FACTOR * nominal + CAP_PAD_S
        lead = 0.0
        if c.type == "pivot" and not by_time:
            coast_s, source = pivot_coast(self.meta, h0)
            lead = pivot_lead(coast_s, target, nominal)
            r.update({"pivot_coast_s": coast_s, "pivot_coast_source": source,
                      "pivot_lead_deg": round(math.degrees(lead), 3)})
            if source == "unknown":
                # Not a run of either figure: kept out of a coast count by its flag.
                add_flag(r, "coast: /health unread at the start, so no allowance")
            if not 0.0 <= lead < target:
                # Refused before the first post: the wheels never turn.
                r.update(outcome="refused:coast", detail=f"a lead of {math.degrees(lead):.1f} deg "
                         f"is not under the target's {math.degrees(target):.1f}")
                return
        r.update({"setpoint_rad_s": [left, right], "target": target,
                  "target_unit": "rad" if c.type == "pivot" else "m",
                  "stop_rule": "time" if by_time else ("wheel_angle" if c.type == "pivot" else "odometry"),
                  "nominal_s": round(nominal, 3), "cap_s": round(cap, 3)})
        s0 = self.sample()
        if s0.odo_m is None or s0.pos_l is None or s0.pos_r is None:
            r.update(outcome="refused:no_feedback", detail="/odometry or /wheels unusable at start")
            return
        r["start"] = {"t": s0.t, "wall": time.time(), "odo_m": s0.odo_m,
                      "heading_deg": s0.heading_deg, "pos_rad": [s0.pos_l, s0.pos_r]}
        hist = [s0]
        st = {"applied": None, "last_post": -1e9, "link_errors": 0}
        held_track = []                # (t, pos_l, pos_r, applied mean |rad/s|)
        last_health = s0.t
        last_scan = -1e9
        holds0 = r["holds_start"]
        would0 = r["would_trips_start"]
        trips0 = r["tilt_trips_start"]
        t0 = self.clock()
        r["t_start"] = t0
        outcome = detail = None
        scan_min = None

        def post_if_due():
            """The standing command, re-posted every POST_PERIOD_S -- called
            between the GETs too, so slow answers never stretch the gap
            toward the 1.0 s watchdog. (outcome, detail) ends the run."""
            now = self.clock()
            if now - st["last_post"] < POST_PERIOD_S:
                return None
            ans = self.s.wheels(left, right)
            st["last_post"] = now
            self.log.write({"type": "post", "run": run.id, "t": now, "path": "/wheels",
                            "body": [left, right], "answer": ans})
            got = (ans or {}).get("applied")
            r["answers"].append({"t": round(now, 4), "applied": got,
                                 "clamped": (ans or {}).get("clamped"),
                                 "executed": (ans or {}).get("executed"),
                                 "reason": (ans or {}).get("reason")})
            if not ans or ans.get("executed") is not True:
                reason = (ans or {}).get("reason", "no_answer")
                if reason == "http_error":
                    st["link_errors"] += 1
                    if st["link_errors"] >= LINK_ERRORS_END:
                        return "link_lost", (ans or {}).get("detail")
                    return None
                return refusal_outcome(reason), (ans or {}).get("detail")
            st["link_errors"] = 0
            if got is None:
                return "refused:no_applied", "the answer carried no applied command"
            try:
                applied = (float(got["left_rad_s"]), float(got["right_rad_s"]))
            except (KeyError, TypeError, ValueError):
                return "refused:bad_applied", f"an answer the driver cannot read: {got!r}"
            st["applied"] = applied
            if applied == (0.0, 0.0):
                return "stopped_short", ans.get("clamped") or "the vet answered zero"
            if abs(applied[0]) < abs(left) - 1e-9 or abs(applied[1]) < abs(right) - 1e-9:
                r["slowed"] = True
            return None

        try:
            while outcome is None:
                now = self.clock()
                out = post_if_due()
                if out:
                    outcome, detail = out
                    break
                pending = []
                s = self.sample(between=lambda: pending.append(post_if_due()))
                out = next((x for x in pending if x), None)
                if out:
                    outcome, detail = out
                    break
                if s.odo_m is None or s.pos_l is None or s.pos_r is None:
                    # 3.34 stops the wheels on stale feedback; the cap still runs.
                    self.log.write({"type": "poll", "run": run.id, "t": s.t, "usable": False})
                else:
                    hist.append(s)
                    self.log.write({"type": "poll", "run": run.id, "t": s.t, "odo_m": s.odo_m,
                                    "heading_deg": s.heading_deg, "pos_rad": [s.pos_l, s.pos_r]})
                    if "t_onset" not in r and max(abs(s.pos_l - s0.pos_l),
                                                  abs(s.pos_r - s0.pos_r)) * WHEEL_RADIUS_M >= ONSET_M:
                        r["t_onset"] = s.t
                    applied = st["applied"]
                    if applied is not None:
                        held_track.append((t_pos(s), s.pos_l, s.pos_r,
                                           (abs(applied[0]) + abs(applied[1])) / 2))
                        if held(held_track, t_pos(s)):
                            outcome, detail = "held", f"aborted at {s.t - t0:.2f} s"
                            break
                    # The stop rule, with the crossing predicted inside the next tick.
                    if not by_time:
                        done, wait = reached(c.type, s0, hist, target, self.clock(), lead)
                        if done:
                            if wait > 0:
                                self.sleep(wait)
                            outcome = "done"
                            break
                if by_time and self.clock() - t0 >= nominal:
                    outcome = "done"
                    break
                if now - last_health >= HEALTH_PERIOD_S:
                    out = post_if_due()
                    if out:
                        outcome, detail = out
                        break
                    last_health = now
                    out = self._health_check(run, holds0, would0, trips0)
                    if out:
                        outcome, detail = out
                        break
                if now - last_scan >= SCAN_PERIOD_S:
                    out = post_if_due()
                    if out:
                        outcome, detail = out
                        break
                    last_scan = now
                    ahead = self._scan(run, c)
                    if ahead is not None:
                        scan_min = ahead if scan_min is None else min(scan_min, ahead)
                if self.clock() - t0 >= cap:
                    outcome, detail = "cap", f"{cap:.2f} s"
                    break
                self.sleep(max(0.0, TICK_S - (self.clock() - now)))
        finally:
            # Every way out sends the stop first, Ctrl-C included.
            t_stop = self.clock()
            r["t_stop_sent"] = t_stop
            r["stop_answer"] = self.stop_hard(r)
            if outcome is None:
                outcome = "interrupted"
            r["outcome"], r["detail"] = outcome, detail
        r["scan_nearest_ahead_min_m"] = scan_min
        r["at_stop"] = at_send(hist, r["t_stop_sent"])
        r.update(self.rest_or_interrupted(run, r, hist))
        self._numbers(r, s0, c)

    def _health_check(self, run: Run, holds0, would0, trips0):
        h = self.s.get("/health")
        if not h:
            return None
        tilt = h.get("tilt") or {}
        hold = h.get("wheel_hold") or {}
        self.log.write({"type": "health", "run": run.id, "t": self.clock(),
                        "tilt_state": tilt.get("state"), "would_trips": tilt.get("would_trips"),
                        "tilt_trips": tilt.get("trips"), "wheel_hold": hold,
                        "last_stop_reason": h.get("last_stop_reason"),
                        "latch": h.get("autonomy_latch"),
                        "feedback": {k: (h.get("motor_board") or {}).get(k)
                                     for k in ("fresh", "frames", "imu_frames", "board_reboots")}})
        if h.get("autonomy_latch"):
            return "person_stop", f"{h['autonomy_latch'].get('by')} pressed Stop"
        if tilt.get("state") in TILT_HELD or (trips0 is not None and (tilt.get("trips") or 0) > trips0):
            return "tripped", tilt.get("last_trip")
        if holds0 is not None and (hold.get("holds") or 0) > holds0:
            return "held", {"wheel_hold": hold.get("last")}
        if would0 is not None and tilt.get("record"):
            now_w = tilt.get("would_trips") or 0
            if now_w - would0 >= WOULD_TRIP_ABORT:
                run.row["last_would_trip"] = tilt.get("last_would_trip")
                return "would_trip_abort", tilt.get("last_would_trip")
        return None

    def _rest(self, run: Run, hist: list) -> dict:
        """Wait for both wheels under REST_M_S over REST_WINDOW_S."""
        t_end = self.clock() + REST_WAIT_S
        while self.clock() < t_end:
            s = self.sample()
            if s.pos_l is not None and s.pos_r is not None and s.odo_m is not None:
                hist.append(s)
                self.log.write({"type": "poll", "run": run.id, "t": s.t, "odo_m": s.odo_m,
                                "heading_deg": s.heading_deg, "pos_rad": [s.pos_l, s.pos_r]})
                if at_rest(hist):
                    return {"t_rest": s.t, "rest": {"odo_m": s.odo_m, "heading_deg": s.heading_deg,
                                                    "pos_rad": [s.pos_l, s.pos_r]}}
            self.sleep(TICK_S)
        return {"t_rest": None, "rest": None}

    def _numbers(self, r: dict, s0: Sample, c: Condition) -> None:
        """The run's wheel numbers (the video's are 3.331.V's)."""
        rest = r.get("rest") or {}
        at = r.get("at_stop") or {}
        if rest.get("odo_m") is not None:
            r["travel_m"] = round(rest["odo_m"] - s0.odo_m, 4)
        if rest.get("odo_m") is not None and at.get("odo_m") is not None:
            r["wheel_stop_m"] = round(rest["odo_m"] - at["odo_m"], 4)
        pos = rest.get("pos_rad") or at.get("pos_rad")
        if pos and None not in pos:
            dl = (pos[0] - s0.pos_l) * WHEEL_RADIUS_M
            dr = (pos[1] - s0.pos_r) * WHEEL_RADIUS_M
            r["wheel_travel_m"] = [round(dl, 4), round(dr, 4)]
            r["wheel_angle_deg"] = round(math.degrees((dr - dl) / TRACK_M), 3)
        if r.get("t_start") is not None and r.get("t_rest") is not None:
            r["drive_s"] = round(r["t_rest"] - r["t_start"], 3)
        sp = c.speed_m_s
        if sp and r.get("slowed"):
            add_flag(r, "slowed: the vet applied less than the nominal speed")

    def _press(self, run: Run, r: dict, h0: dict) -> None:
        c = run.cond
        plan = press_plan(c, self.step_m)
        nominal = plan["nominal_s"] or 0.0
        backstop = 2 * nominal + 2.0
        r.update({"press": plan, "nominal_s": nominal, "cap_s": round(backstop, 3),
                  "stop_rule": "the verb's own"})
        if "travel_m" in c.params and abs(plan["travel_m"] - float(c.get("travel_m"))) > 1e-6:
            r.update(outcome="refused:plan", detail=f"a press at speed {plan['speed']} travels "
                     f"{plan['travel_m']} m, not {c.get('travel_m')} m")
            return
        s0 = self.sample()
        if s0.odo_m is None or s0.pos_l is None:
            r.update(outcome="refused:no_feedback", detail="/odometry or /wheels unusable at start")
            return
        r["start"] = {"t": s0.t, "wall": time.time(), "odo_m": s0.odo_m,
                      "heading_deg": s0.heading_deg, "pos_rad": [s0.pos_l, s0.pos_r]}
        hist = [s0]
        box = {}

        def call():
            box["answer"] = self.s.post("/action", {"action": "FORWARD", "speed": plan["speed"],
                                                    "duration": plan["duration_s"]},
                                        timeout=backstop + 2.0)
            box["t"] = self.clock()

        th = threading.Thread(target=call, daemon=True, name="press")
        t0 = self.clock()
        r["t_start"] = t0
        th.start()
        holds0, would0, trips0 = r["holds_start"], r["would_trips_start"], r["tilt_trips_start"]
        last_health = t0
        last_scan = -1e9
        scan_min = None
        outcome = detail = None
        try:
            while th.is_alive():
                now = self.clock()
                s = self.sample()
                if s.odo_m is not None and s.pos_l is not None:
                    hist.append(s)
                    self.log.write({"type": "poll", "run": run.id, "t": s.t, "odo_m": s.odo_m,
                                    "heading_deg": s.heading_deg, "pos_rad": [s.pos_l, s.pos_r]})
                    if "t_onset" not in r and max(abs(s.pos_l - s0.pos_l),
                                                  abs(s.pos_r - s0.pos_r)) * WHEEL_RADIUS_M >= ONSET_M:
                        r["t_onset"] = s.t
                if now - last_health >= HEALTH_PERIOD_S:
                    last_health = now
                    out = self._health_check(run, holds0, would0, trips0)
                    if out and out[0] != "held":         # 3.35's stall rule ends a verb itself
                        outcome, detail = out
                        break
                if now - last_scan >= SCAN_PERIOD_S:
                    last_scan = now
                    ahead = self._scan(run, c)
                    if ahead is not None:
                        scan_min = ahead if scan_min is None else min(scan_min, ahead)
                if now - t0 >= backstop:
                    outcome, detail = "cap", f"the verb outlived {backstop:.1f} s"
                    break
                self.sleep(max(0.0, TICK_S - (self.clock() - now)))
        finally:
            if outcome is not None or th.is_alive():
                r["t_stop_sent"] = self.clock()
                r["stop_answer"] = self.stop_hard(r)
                if outcome is None:
                    outcome = "interrupted"
        # The stop ends the verb in the server; its call returns soon after.
        th.join(timeout=backstop + 3.0 if outcome is None else 3.0)
        if th.is_alive():
            r["verb_alive_at_end"] = True
            add_flag(r, "the /action call had not returned when the run was recorded")
        ans = box.get("answer")
        r["action_answer"] = ans
        r["scan_nearest_ahead_min_m"] = scan_min
        r["t_verb_end"] = box.get("t")
        if outcome is None:
            if not ans or ans.get("executed") is False:
                outcome = refusal_outcome((ans or {}).get("reason", "no_answer"))
                detail = (ans or {}).get("detail")
            else:
                outcome = "done"
                detail = (ans or {}).get("result")
                if "(VERB_MAX_S)" in json.dumps(ans, default=str):
                    # The server cut the verb at its 7 s cap: done, but not its move.
                    r["verb_max_cut"] = True
                    add_flag(r, "the server cut the verb at VERB_MAX_S (7 s)")
        r["outcome"], r["detail"] = outcome, detail
        last = hist[-1]
        r["at_stop"] = at_send(hist, r.get("t_stop_sent") or r.get("t_verb_end") or last.t)
        r.update(self.rest_or_interrupted(run, r, hist))
        self._numbers(r, s0, c)

    # ----- around the runs -----

    def wait_person_stop(self) -> bool:
        """After a person's stop: refuse to go on until the user types `yes`
        (POST /autonomy/resume). False: the user ended the block. 3.399.R:
        the Stop mark is read before the question, so a Stop pressed while it
        is up is not lifted by its answer: the user is asked again."""
        while True:
            health = self.s.get("/health")
            a = self.ask("A person's STOP is latched. Type yes to resume (POST /autonomy/resume), "
                         "q to end the block: ").strip().lower()
            if a == "q":
                return False
            if a == "yes":
                if health is None:
                    self.say("   the robot server did not answer before the question: not resumed")
                    continue
                mark = health.get("stop_mark")      # none: a server older than it
                ans = self.s.post("/autonomy/resume", {"mark": mark} if mark else None)
                self.log.write({"type": "resume", "t": self.clock(), "mark": mark, "answer": ans})
                if not ans or ans.get("refused") or ans.get("executed") is False:
                    why = (ans or {}).get("refused") or (ans or {}).get("reason") or "no answer"
                    self.say(f"   not resumed ({why}): look at the robot, then answer again")
                    continue
                return True

    def wait_tilt_clear(self) -> bool:
        """After a trip: wait for the guard to read clear (a person presses
        Clear on the twin; the driver never clears it). Ctrl-C ends the
        wait; under --auto (the fakes) it gives up after TILT_WAIT_AUTO_S
        and the block ends. False: the block ends."""
        self.say("The tilt guard tripped. Press Clear on the twin's banner; waiting for it "
                 "to read clear (Ctrl-C ends the block).")
        t_end = self.clock() + TILT_WAIT_AUTO_S
        while True:
            h = self.s.get("/health", timeout=2.0) or {}
            if (h.get("tilt") or {}).get("state") not in TILT_HELD:
                return True
            if self.auto and self.clock() >= t_end:
                return False
            self.sleep(0.5)

    def stop_hard(self, r: dict) -> Optional[dict]:
        """POST /stop, tried up to STOP_TRIES times until the server says it
        executed; a run whose stop never got through is flagged (the wheels
        then stop on the watchdog, 1.0 s plus the board's 0.2 s, and the
        rest numbers are not the stop's)."""
        ans = None
        for k in range(STOP_TRIES):
            ans = self.s.stop()
            if (ans or {}).get("executed") is True:
                if k:
                    r["stop_tries"] = k + 1
                return ans
        r["stop_failed"] = True
        add_flag(r, "the stop never got through: the watchdog stopped the wheels")
        return ans

    def rest_or_interrupted(self, run: "Run", r: dict, hist: list) -> dict:
        """The rest wait; Ctrl-C during it marks the run interrupted (its
        stop is already sent) rather than leaving it `done` with no rest."""
        try:
            return self._rest(run, hist)
        except (KeyboardInterrupt, Interrupted):
            r["outcome"], r["detail"] = "interrupted", "during the rest wait"
            raise

    def return_lane(self, run: Run, row: dict) -> None:
        """Rehearsal only: drive back what the run drove, so the fakes'
        lane is reused (on the day a person carries the Rover back)."""
        c = run.cond
        if row.get("outcome") in ("person_stop", "tripped", "interrupted") or not row.get("rest"):
            return
        if c.type == "pivot":
            ang = row.get("wheel_angle_deg")
            if not ang or abs(ang) < 1.0:
                return
            p = {"w": 2.5, "angle_deg": abs(ang), "right": ang > 0}
            back = Condition(c.block, "return", "pivot", p, 1, c.station, "return pivot")
        else:
            travel = row.get("travel_m")
            if not travel or travel < 0.01:
                return
            reverse = not bool(c.get("reverse"))
            p = {"v": 0.2, "distance_m": travel, "reverse": reverse}
            back = Condition(c.block, "return", "drift", p, 1, c.station, "return")
        rr = Run(back, 1, 1, kind="return", name=f"return after {run.name}", id=f"{run.id}-return")
        self.drive(rr)


def add_flag(r: dict, msg: str) -> None:
    r["flag"] = f"{r['flag']}; {msg}" if r.get("flag") else msg


def nearest_ahead(sc: Optional[dict]) -> Optional[float]:
    if not sc or not sc.get("usable") or not sc.get("ranges_m"):
        return None
    a0, da = sc.get("angle_min_deg"), sc.get("angle_increment_deg")
    if a0 is None or not da:
        return None
    best = None
    for i, r in enumerate(sc["ranges_m"]):
        if r is None:
            continue
        a = (a0 + i * da + 180.0) % 360.0 - 180.0
        if abs(a) <= AHEAD_DEG and (best is None or r < best):
            best = r
    return best


def refusal_outcome(reason: str) -> str:
    if reason == "person_stop":
        return "person_stop"
    if reason == "tilt":
        return "tripped"
    return f"refused:{reason}"


def held(track: list, now: float) -> bool:
    """The hold abort: over the last HOLD_S, the wheels' mean travel under
    HOLD_RATIO of what the applied setpoints asked (robot/hold_run.py's
    rule, read from the driver's side of the wire)."""
    j = None                    # the newest sample at least HOLD_S old
    for k in range(len(track) - 1, -1, -1):
        if now - track[k][0] >= HOLD_S:
            j = k
            break
    if j is None:
        return False
    _, l_a, r_a, _ = track[j]
    asked = 0.0
    for k in range(j, len(track) - 1):
        asked += track[k][3] * (track[k + 1][0] - track[k][0])
    if asked <= 0:
        return False
    travel = (abs(track[-1][1] - l_a) + abs(track[-1][2] - r_a)) / 2
    return travel < HOLD_RATIO * asked


def reached(kind: str, s0: Sample, hist: list, target: float, now: Optional[float] = None,
            lead: float = 0.0):
    """(done, seconds to wait): done when the stop rule's quantity has reached
    the target, or will within the next tick at its current rate -- the
    crossing timed from when each reading was answered (a pivot's positions
    by `/wheels`, a straight run's distance by `/odometry`), waited for on
    the clock as it reads now. A pivot aims `lead` radians short of its
    target, for the coast between the stop's send and the wheels' rest
    (3.401: `pivot_lead()`); a straight run takes no lead."""
    pivot = kind == "pivot"
    if pivot:
        if not 0.0 <= lead < target:
            raise ValueError(f"a pivot's lead {lead!r} rad outside [0, {target!r})")
        target -= lead
    elif lead:
        raise ValueError(f"a {kind} run takes no lead")

    def q(s):
        if pivot:
            return abs(((s.pos_r - s0.pos_r) - (s.pos_l - s0.pos_l)) * WHEEL_RADIUS_M / TRACK_M)
        return abs(s.odo_m - s0.odo_m)

    def when(s):
        return t_pos(s) if pivot else t_dist(s)

    now_q = q(hist[-1])
    if now_q >= target:
        return True, 0.0
    if len(hist) >= 2:
        a, b = hist[-2], hist[-1]
        dt = when(b) - when(a)
        rate = (q(b) - q(a)) / dt if dt > 0 else 0.0
        if rate > 0:
            cross = when(b) + (target - now_q) / rate
            wait = cross - (when(b) if now is None else now)
            if wait <= TICK_S:
                return True, max(0.0, wait)
    return False, 0.0


def pivot_coast(meta: dict, health: dict):
    """(seconds or None, source): the coast a pivot's stop rule allows for
    (conditions.yaml `pivot_coast_s`, 3.401). Only under `/health` `mode`
    "hardware": with a simulator house (`sim_map`) behind it that is the
    fake board, and the fake's figure (the fake answers a stop when it
    arrives, up to one 10 ms loop before the firmware would, so its coast is
    not the board's); with none, the real board, and the board's figure,
    unset until 3.401.B. Any other mode (sim, mujoco, teleop: bodies neither
    figure was measured on) and an unread `/health` ("unknown") get no
    allowance."""
    h = health or {}
    mode = h.get("mode")
    if mode != "hardware":
        return None, (mode or "unknown")
    source = "fake" if h.get("sim_map") else "board"
    val = (meta.get("pivot_coast_s") or {}).get(source)
    return (None if val is None else float(val)), source


def pivot_lead(coast_s: Optional[float], angle_rad: float, nominal_s: float) -> float:
    """The coast in radians of wheel angle at the commanded pivot rate
    (`angle / nominal` is 2 w r / track)."""
    if not coast_s:
        return 0.0
    return coast_s * angle_rad / nominal_s


def t_pos(s: Sample) -> float:
    """When a sample's wheel positions were answered (`/wheels`)."""
    return s.t if s.t_wh is None else s.t_wh


def t_dist(s: Sample) -> float:
    """When a sample's odometry was answered (`/odometry`)."""
    return s.t if s.t_odo is None else s.t_odo


def speeds(hist: list) -> Optional[list]:
    """Each wheel's measured speed (m/s) over the last ~0.1 s of polls."""
    if len(hist) < 2:
        return None
    b = hist[-1]
    a = hist[-2]
    for s in reversed(hist[:-1]):
        a = s
        if t_pos(b) - t_pos(s) >= 0.1:
            break
    dt = t_pos(b) - t_pos(a)
    if dt <= 0 or None in (a.pos_l, b.pos_l, a.pos_r, b.pos_r):
        return None
    return [round((b.pos_l - a.pos_l) * WHEEL_RADIUS_M / dt, 4),
            round((b.pos_r - a.pos_r) * WHEEL_RADIUS_M / dt, 4)]


def at_send(hist: list, t: float) -> dict:
    """The wheels at the stop's send: the last poll carried forward to `t` on
    the measured speeds (a poll is up to a tick old, and the stop rule may
    have waited inside the tick for the predicted crossing)."""
    last = hist[-1]
    sp = speeds(hist)
    out = {"t": t, "speed_m_s": sp, "last_poll": {"t": last.t, "odo_m": last.odo_m,
                                                   "pos_rad": [last.pos_l, last.pos_r]}}
    if sp is None or last.odo_m is None or last.pos_l is None:
        out.update(odo_m=last.odo_m, pos_rad=[last.pos_l, last.pos_r])
        return out
    # Each reading carried from when it was answered (review of bf9a651d5).
    # The path grows with the mean travel: a pivot's opposite wheels add none.
    dt_o = max(0.0, t - t_dist(last))
    dt_w = max(0.0, t - t_pos(last))
    out["odo_m"] = round(last.odo_m + abs(sp[0] + sp[1]) / 2 * dt_o, 4)
    out["pos_rad"] = [last.pos_l + sp[0] / WHEEL_RADIUS_M * dt_w,
                      last.pos_r + sp[1] / WHEEL_RADIUS_M * dt_w]
    return out


def at_rest(hist: list) -> bool:
    """Both wheels under REST_M_S over the last REST_WINDOW_S (three frames)."""
    b = hist[-1]
    a = None
    for s in reversed(hist[:-1]):
        if t_pos(b) - t_pos(s) >= REST_WINDOW_S:
            a = s
            break
    if a is None:
        return False
    dt = t_pos(b) - t_pos(a)
    lim = REST_M_S * dt / WHEEL_RADIUS_M
    return abs(b.pos_l - a.pos_l) <= lim and abs(b.pos_r - a.pos_r) <= lim


def cv(values: list) -> Optional[float]:
    vals = [abs(v) for v in values if v is not None]
    if len(vals) < 2 or statistics.mean(vals) == 0:
        return None
    return statistics.stdev(vals) / statistics.mean(vals)


def cv_quantity(c: Condition) -> Optional[str]:
    if c.type in ("stop",):
        return "wheel_stop_m"
    if c.type == "pivot":
        return "wheel_angle_deg"
    return None


# ---------- a block ----------

def plan_runs(conds: list, once: bool = False, first_run: bool = False) -> list:
    runs = []
    for c in conds:
        for n in range(1, (1 if once else c.runs) + 1):
            runs.append((c, n))
    return runs[:1] if first_run else runs


def run_block(drv: Driver, name: str, conds: list, *, once=False, first_run=False,
              rerun_attempts: Optional[dict] = None) -> list:
    rows = []
    by_cond: dict = {}
    queue = plan_runs(conds, once, first_run)
    rerun_attempts = rerun_attempts if rerun_attempts is not None else {}
    skip_conds = set()
    # Every run's id is unique in the log, across a redo and across a block
    # started again into the same (appended) file: the block's start, a
    # random tag and a count of the runs this block drove.
    nonce = f"{int(time.time())}-{uuid.uuid4().hex[:6]}"
    seq = itertools.count(1)

    def finish(c: Condition, attempt: int) -> None:
        """The 15 % rule's early warning, once a condition's runs are over --
        however its last run ended (done, skipped, a person's stop)."""
        qty = cv_quantity(c)
        if not qty or once or first_run:
            return
        done = [x.get(qty) for x in by_cond.get((c.label, attempt), []) if x["outcome"] == "done"]
        val = cv(done) if len(done) >= 5 else None
        drv.log.write({"type": "cv", "condition": c.label, "attempt": attempt, "quantity": qty,
                       "n": len(done), "cv": val})
        if val is None:
            return
        drv.say(f"   wheel CV of {qty} over {len(done)} runs: {100 * val:.1f} %")
        if val > CV_LIMIT and attempt == 1 and not drv.auto and drv.ask(
                f"   over 15 %: re-run this condition's {c.runs} runs at the block's end? y/N: "
        ).strip().lower() == "y":
            rerun_attempts[c.label] = 2
            queue.extend((c, k) for k in range(1, c.runs + 1))

    def skipped(run, why, rest=False):
        drv.log.write({"type": "skipped", "run": run.id, "name": run.name, "t": drv.clock(),
                       "why": why, "rest_of_condition": rest})

    current = None                  # (condition, attempt) whose runs are under way
    i = 0
    while True:
        if i >= len(queue):
            if current is None:
                break
            finish(*current)        # may queue a re-run: then the loop goes on
            current = None
            continue
        c, n = queue[i]
        i += 1
        attempt = rerun_attempts.get(c.label, 1)
        if current is not None and (current[0].label, current[1]) != (c.label, attempt):
            finish(*current)
        current = (c, attempt)
        if c.label in skip_conds and attempt == 1:
            continue
        run = Run(c, n, attempt, name=f"{c.label} r{n}" + (f" (attempt {attempt})" if attempt > 1 else ""),
                  id=f"{name}|{c.label}|a{attempt}|r{n}|{nonce}.{next(seq)}")
        drv.say(f"\n== {run.name}   station {c.station}" + ("   HELD OUT" if c.heldout else ""))
        drv.say(f"   {where(c)}")
        if not drv.auto:
            a = drv.ask("Enter to drive, s skip, c skip the rest of this condition, n note, q end the block: ")
            a = a.strip().lower()
            while a == "n":
                note = drv.ask("note: ")
                drv.log.write({"type": "note", "run": run.id, "t": drv.clock(), "note": note})
                a = drv.ask("Enter to drive, s skip, c skip the rest, q end: ").strip().lower()
            if a == "q":
                drv.log.write({"type": "block_end", "t": drv.clock(), "why": "q"})
                return rows
            if a in ("s", "c"):
                skipped(run, "the user", rest=a == "c")
                if a == "c":
                    skip_conds.add(c.label)
                continue
        why = drv.gate()
        tries = 0
        while why:
            drv.say(f"   not ready: {why}")
            if why == "person_stop latched":
                if not drv.wait_person_stop():
                    drv.log.write({"type": "block_end", "t": drv.clock(), "why": "q"})
                    return rows
            elif drv.auto:
                tries += 1
                if tries >= GATE_TRIES_AUTO:
                    break
                drv.sleep(0.5)
            else:
                a = drv.ask("Enter to check again, s skip, q end the block: ").strip().lower()
                if a == "q":
                    drv.log.write({"type": "block_end", "t": drv.clock(), "why": "q"})
                    return rows
                if a == "s":
                    break
            why = drv.gate()
        if why:
            skipped(run, f"gate: {why}")
            continue
        if not drv.auto:
            for k in range(COUNTDOWN_S, 0, -1):
                drv.say(f"   {k} ... (STOP in hand)")
                drv.sleep(1.0)
        row = drv.drive(run)
        rows.append(row)
        by_cond.setdefault((c.label, attempt), []).append(row)
        drv.say(f"   {row['outcome']}" + (f" ({row['detail']})" if row.get("detail") else "")
                + summary(row))
        if row.get("flag"):
            drv.say(f"   FLAG: {row['flag']}")
        if row["outcome"] == "person_stop":
            if not drv.wait_person_stop():
                drv.log.write({"type": "block_end", "t": drv.clock(), "why": "q"})
                return rows
            if not drv.auto and drv.ask("Redo this run? y/N: ").strip().lower() == "y":
                queue.insert(i, (c, n))
            continue
        if row["outcome"] == "tripped" and not drv.wait_tilt_clear():
            drv.log.write({"type": "block_end", "t": drv.clock(), "why": "the tilt guard never cleared"})
            return rows
        if drv.rehearse_return:
            drv.return_lane(run, row)
    drv.log.write({"type": "block_end", "t": drv.clock(), "why": "done"})
    return rows


def where(c: Condition) -> str:
    bits = [f"station {c.station}"]
    if c.get("edge"):
        bits.append(f"at the 0.30 m mark before EDGE-{c.get('edge')}"
                    if c.type == "edge" else f"EDGE-{c.get('edge')}")
    if c.get("approach_deg") is not None and c.get("edge"):
        bits.append(f"{c.get('approach_deg')} degrees to the edge")
    if c.get("from_m") is not None:
        bits.append(f"{c.get('from_m')} m from the edge")
    if c.get("approach"):
        bits.append(f"approach {c.get('approach')}, start mark 0.10 m off")
    if c.get("load"):
        bits.append("the 0.5 kg load strapped on")
    if c.get("reverse"):
        bits.append("reversing")
    return "; ".join(bits)


def summary(row: dict) -> str:
    out = []
    for key, fmt in (("travel_m", "travel {:.3f} m"), ("wheel_stop_m", "stop {:.3f} m"),
                     ("wheel_angle_deg", "wheel angle {:.1f} deg"), ("drive_s", "{:.2f} s")):
        if row.get(key) is not None:
            out.append(fmt.format(row[key]))
    return ("; " + ", ".join(out)) if out else ""


# ---------- the command ----------

def list_blocks(doc: dict, heldout: Optional[str]) -> None:
    est = doc["meta"].get("estimates_s", {})
    for name, b in doc["blocks"].items():
        conds = select(b, heldout) if heldout or not needs_heldout(b) else b["conditions"]
        n = sum(c.runs for c in conds)
        secs = sum(c.runs * est.get(estimate_key(c), 50) for c in conds)
        print(f"{name:6s} day {b['day']:3s} {len(conds):3d} conditions {n:4d} runs "
              f"~{secs / 60:.0f} min   {b['station']}")
        if b.get("requires"):
            print(f"       requires: {b['requires']}")


def estimate_key(c: Condition) -> str:
    if c.get("estimate"):
        return c.get("estimate")
    if c.type == "press" and c.get("approach"):
        return "board"
    return c.type


def fakes_only(server: Server) -> Optional[str]:
    h = server.get("/health", timeout=3.0) or {}
    if not h.get("sim_map"):
        return "refused: --auto, --return, --once and --first-run are for the fakes only " \
               "(/health names no simulator house)"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--block", help="the block to run (see --list)")
    ap.add_argument("--list", action="store_true", help="the blocks, their runs and estimates")
    ap.add_argument("--conditions", default=CONDITIONS)
    ap.add_argument("--out", default=os.path.expanduser("~/runs-3331"),
                    help="the run log's directory (<block>.jsonl)")
    ap.add_argument("--url", default=os.environ.get("ROBOT_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--heldout", choices=EDGES_HELD_OUT,
                    help="the held-out edge, chosen at set-up (section 7's rule)")
    ap.add_argument("--only", help="run only this condition (its label, as --list --verbose prints)")
    ap.add_argument("--stop-distance", type=float,
                    help="stop runs' distance (0.60 on a short rug, recorded)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--auto", action="store_true", help="fakes only: no Enter between runs")
    ap.add_argument("--return", dest="ret", action="store_true",
                    help="fakes only: drive back after each run")
    ap.add_argument("--once", action="store_true", help="fakes only: one run per condition")
    ap.add_argument("--first-run", action="store_true", help="fakes only: the block's first run")
    args = ap.parse_args(argv)

    doc = load_conditions(args.conditions)
    if args.list:
        list_blocks(doc, args.heldout)
        if args.verbose:
            for name, b in doc["blocks"].items():
                for c in (select(b, args.heldout) if args.heldout else b["conditions"]):
                    print(f"  {name}: {c.label} x{c.runs}" + ("  (held out)" if c.heldout else ""))
        return 0
    if not args.block or args.block not in doc["blocks"]:
        ap.error(f"--block one of {', '.join(doc['blocks'])}")
    block = doc["blocks"][args.block]
    if needs_heldout(block) and not args.heldout:
        ap.error(f"{args.block} has edges R, S or T: --heldout names the held-out edge "
                 "(section 7's rule: sort by height, the second highest unless M, then the second lowest)")
    conds = select(block, args.heldout)
    if args.only:
        conds = [c for c in conds if c.label == args.only]
        if not conds:
            ap.error(f"--only {args.only!r}: no such condition in {args.block}")

    server = Server(args.url, read_secret())
    if args.auto or args.ret or args.once or args.first_run:
        why = fakes_only(server)
        if why:
            print(why, file=sys.stderr)
            return 2
    if args.stop_distance is not None and not 0 < args.stop_distance <= 1.0:
        ap.error("--stop-distance in (0, 1.0] m")
    path = os.path.join(os.path.expanduser(args.out), f"{args.block}.jsonl")
    log = RunLog(path)
    drv = Driver(server, log, doc["meta"], auto=args.auto, rehearse_return=args.ret,
                 stop_distance_m=args.stop_distance)

    def on_term(signum, frame):
        raise Interrupted()

    # A `nohup ... &` job starts with SIGINT ignored, and Python then installs no
    # KeyboardInterrupt handler: Ctrl-C would never reach the stop below (3.393).
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, on_term)
    try:
        sess = drv.session(args.block, {k: v for k, v in vars(args).items()})
        print(f"{args.block}: {len(conds)} conditions; log {path}; fork firmware "
              f"{sess['fork_firmware']}; tilt record {sess['tilt_record']}")
        if block.get("requires"):
            print(f"requires: {block['requires']}")
        if drv.fork is False:
            print("STOCK firmware (amendment 1): pivots stop by time; the wheel angle is checked later")
        run_block(drv, args.block, conds, once=args.once, first_run=args.first_run)
        return 0
    except (KeyboardInterrupt, Interrupted):
        # The stop first, then the record.
        server.stop()
        log.write({"type": "interrupted", "t": mono()})
        print("\nstopped (POST /stop sent)", file=sys.stderr)
        return 130
    finally:
        log.close()


if __name__ == "__main__":
    sys.exit(main())
