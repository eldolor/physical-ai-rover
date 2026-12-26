# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
drills.py

Fault injection, so the failsafes can be *shown* rather than only tested.

Every stage of this project is supposed to be verifiable from the digital
twin. For most of Stage 2 that is easy -- start a mission from the phone
and watch the robot move. B3.2 (the AWS link dies) and B3.3 (the brain
loop hangs) are the exceptions: they are the two behaviors that matter
most on hardware, and neither can be provoked by pressing anything. You
would have to unplug the internet at the right moment, or ship a bug.

So the brain accepts an optional `fault` on POST /mission/start, and the
twin exposes it as a "failsafe drill" picker. Each drill breaks exactly
one thing and leaves every other guard in place, so what you watch happen
is the real failsafe firing, not a simulation of one:

    vision_error   every vision call raises      -> B3.2 failure budget
    vision_hang    every vision call never returns -> B3.2 per-call timeout
    tick_hang      the loop stops returning      -> B3.3 dead-man
    route_outage   the motor board's command route delivers nothing for a
                   while (3.353.F, the 12-08 gym's ~110 s Wi-Fi outage)
                                                  -> the route-health gate

Two deliberate constraints. **Drills are fail-safe by construction**: each
one can only end a mission with the robot stopped, which is the same thing
the guards do on their own -- there is no drill that makes the robot move.
And they run on *shortened* timeouts (`drill_vision_timeout_s`,
`drill_tick_timeout_s`), because a demonstration that takes 60 seconds of
staring at a phone does not get watched. The guard being exercised is
identical; only the deadline is shorter.

`brain.allow_drills` in config/robot.yaml turns the whole surface off for
a deployment where nobody should be able to end someone else's mission.
"""

import logging
import time
from typing import Callable

from control.mission_runner import MissionRunner
# 3.429: a drill's port is kept from other programs until its server binds
# it (3.426's method); binding 0 and closing left a gap anyone could take.
from control.ports import free_port as _free_port
from robot.motion import SafetyViolation

logger = logging.getLogger("drills")

NONE = "none"
VISION_ERROR = "vision_error"
VISION_HANG = "vision_hang"
TICK_HANG = "tick_hang"
ROUTE_OUTAGE = "route_outage"

FAULTS = (NONE, VISION_ERROR, VISION_HANG, TICK_HANG, ROUTE_OUTAGE)

# 3.353.F: the route_outage drill's window, from the mission's start, and how
# long a refused verb takes to come back (the 12-08 stall: 0.6 s + the settle).
ROUTE_OUTAGE_AFTER_S = 10.0
ROUTE_OUTAGE_S = 20.0
ROUTE_OUTAGE_VERB_S = 0.8

# How far past the deadline a drill overshoots. Long enough that the guard
# is unambiguously what fired, short enough that the abandoned thread is
# gone seconds later rather than lingering for the life of the process.
OVERSHOOT = 3.0


class DrillNotAllowed(RuntimeError):
    """A fault was requested on a brain that has drills switched off."""


class TickHangRunner(MissionRunner):
    """Drill: a mission whose loop stops coming back.

    The first tick runs normally -- so the twin shows the mission alive and
    stepping before it freezes, which is what makes the dead-man's job
    legible -- and every tick after it blocks. Nothing else is disabled:
    the robot is idle and healthy, the brain process is alive and
    responsive, and only B3.3 can tell that anything is wrong. That is
    precisely the failure robot/server.py's watchdog cannot see.
    """

    def __init__(self, *args, hang_s: float = 10.0, **kwargs):
        super().__init__(*args, **kwargs)
        self.hang_s = hang_s
        # Its own count (3.76 N1): it shared MissionRunner's `_ticks`, so the
        # runner read its first tick as its second -- no camera centring --
        # and status counted every tick twice.
        self._drill_ticks = 0

    def tick(self) -> bool:
        self._drill_ticks += 1
        if self._drill_ticks > 1:
            logger.warning(f"drill: hanging this tick for {self.hang_s}s")
            time.sleep(self.hang_s)
        return super().tick()


class RouteOutageRobot:
    """Drill (3.353.F): the brain's robot client answers as the 12-08 gym's
    route outage did, for `length_s` from `after_s` after it was made.

    The window is timed from when the wrapper is made, which is when the
    brain builds the mission's runner (POST /mission/start). In it every
    move verb (FORWARD, REVERSE, LEFT, RIGHT) comes back blocked "the wheels
    did not carry it out" after `verb_s` -- nothing is sent to the robot --
    and `get_health()`'s `motor_board.command` says the route has answered
    nothing since the window opened (`last_delivered_age_s`) and its last
    request just failed (`last_failed_age_s` 0). Every other call (the stop,
    the camera's looks, reads, a nav2 goal through the world, which a tiered
    find does not send) is the real client's. Outside the window the client
    is unchanged.
    """

    VERBS = ("drive_forward", "reverse", "turn_left", "turn_right")

    def __init__(self, robot, after_s: float = ROUTE_OUTAGE_AFTER_S,
                 length_s: float = ROUTE_OUTAGE_S, verb_s: float = ROUTE_OUTAGE_VERB_S,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self._robot = robot
        self._clock, self._sleep = clock, sleep
        t0 = clock()
        self.down_from, self.down_until = t0 + after_s, t0 + after_s + length_s
        self.verb_s = verb_s
        self.refused = 0

    def down(self) -> bool:
        return self.down_from <= self._clock() < self.down_until

    def __getattr__(self, name):
        if name.startswith("__") or name == "_robot":
            raise AttributeError(name)      # a copy or pickle before __init__ (review)
        attr = getattr(self._robot, name)
        if name in self.VERBS:
            def verb(*args, **kwargs):
                if not self.down():
                    return attr(*args, **kwargs)
                self._sleep(self.verb_s)
                self.refused += 1
                raise SafetyViolation(
                    f"Blocked {name}: stopped after 0.0 through ROS -- the wheels did not "
                    "carry it out (drill: route_outage, nothing was sent)")
            return verb
        return attr

    def get_health(self) -> dict:
        health = self._robot.get_health()
        if not self.down():
            return health
        board = dict(health.get("motor_board") or {})
        board["command"] = {**(board.get("command") or {}),
                            "last_delivered_age_s": round(self._clock() - self.down_from, 3),
                            "last_failed_age_s": 0.0}
        return {**health, "motor_board": board}


def vision_fn_for(fault: str, timeout_s: float) -> Callable[[dict], dict]:
    """The stand-in vision call for a B3.2 drill."""
    if fault == VISION_ERROR:
        def erroring(frame: dict) -> dict:
            raise RuntimeError("drill: simulated vision service failure")
        return erroring

    def hanging(frame: dict) -> dict:
        time.sleep(timeout_s * OVERSHOOT)
        return {}
    return hanging


def apply(fault: str, kwargs: dict, config: dict) -> tuple:
    """Fold a drill into the runner arguments the brain server built.

    Returns (runner_class, kwargs, tick_timeout_s). With no fault this is
    the identity: the production path and the drill path build the same
    object, so a drill cannot quietly become a different mission.
    """
    fault = fault or NONE
    if fault not in FAULTS:
        raise ValueError(f"Unknown fault: {fault!r}. Known drills: {', '.join(FAULTS)}")
    if fault != NONE and not config.get("allow_drills", True):
        raise DrillNotAllowed(
            "Failsafe drills are disabled on this brain (brain.allow_drills)."
        )

    tick_timeout_s = config["tick_timeout_s"]
    if fault == NONE:
        return MissionRunner, kwargs, tick_timeout_s

    logger.warning(f"starting a {fault} failsafe drill")
    if fault == ROUTE_OUTAGE:
        return (
            lambda robot, *a, **kw: MissionRunner(RouteOutageRobot(robot), *a, **kw),
            kwargs,
            tick_timeout_s,
        )
    if fault == TICK_HANG:
        tick_timeout_s = config["drill_tick_timeout_s"]
        return (
            lambda *a, **kw: TickHangRunner(*a, hang_s=tick_timeout_s * OVERSHOOT, **kw),
            kwargs,
            tick_timeout_s,
        )

    drill_timeout = config["drill_vision_timeout_s"]
    kwargs = {
        **kwargs,
        "vision_fn": vision_fn_for(fault, drill_timeout),
        "vision_timeout_s": drill_timeout,
    }
    return MissionRunner, kwargs, tick_timeout_s


# ---------- 3.268 Y4: the SIGTERM drill ----------
#
# Not a mission fault (FAULTS above is the twin's picker, and drills there
# end missions): this one ends the ROBOT SERVER, gracefully, while it is
# driving, and times how long the motor board takes to read zero setpoints.
# It runs the car's code path -- `HardwareRobot` on the fake board's pty
# (ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake) -- with the simulator as its own
# programs (3.36), and reads the board's own setpoint log (3.257), stamped on
# the host's one monotonic clock. Every program is a subprocess: this module
# is imported by the brain server, which must import no backend and no
# simulator (CLAUDE.md rule 5).
#
#     python tools/desktop_lock.py exclusive --why "3.268 Y4 SIGTERM" -- \
#         python -m control.drills sigterm --runs 20 --log evaluations/y4-sigterm-3268/run.json

SIGTERM_BAR_S = 0.100           # 3.268 (b): zero setpoints within 100 ms of the signal
SIGTERM_DRIVE_RAD_S = 2.0       # the standing command a run drives at
SIGTERM_WAIT_S = 2.0            # no zero by this long after the signal: the run is invalid
SIGTERM_DRIVE_S = 0.3           # driven this long before the signal
SIGTERM_START_TIMEOUT_S = 60.0  # a program not healthy by then fails the drill
SIGTERM_MAX_FAILED_IN_A_ROW = 3  # a broken set-up, not a bad run: stop there


# How a robot server is launched: plain uvicorn (every harness), or as
# service/tunnel/run.sh (and so systemd's picar-stack) launches it.
LAUNCHERS = {"uvicorn": ("-m", "uvicorn"),
             "locked_serve": ("-m", "robot.locked_serve", "uvicorn")}


def _program(module_app: str, port: int, env: dict, launcher: str = "uvicorn"):
    import subprocess
    import sys
    return subprocess.Popen(
        [sys.executable, *LAUNCHERS[launcher], module_app, "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        env=env, start_new_session=True)


def _wait_healthy(http, proc, url: str, timeout_s: float = SIGTERM_START_TIMEOUT_S) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{url}: exited early ({proc.returncode})")
        try:
            r = http.get(f"{url}/health", timeout=1.0)
            if r.status_code == 200:
                return r.json()
        except Exception:  # noqa: BLE001 -- not up yet
            pass
        time.sleep(0.1)
    raise RuntimeError(f"{url}: not healthy in {timeout_s:g} s")


def _stop_program(proc, sig=None) -> None:
    import os
    import signal
    import subprocess
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, sig or signal.SIGTERM)
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    except ProcessLookupError:
        pass


def sigterm_run(http, body_url: str, env: dict, sign: float = 1.0,
                launcher: str = "uvicorn") -> dict:
    """One run: a robot server up, driving, then SIGTERM. Returns the run's
    record: `latency_ms` from the signal to the board's first zero setpoint
    after it, that zero's `cause` (`T:1` is a command, `heartbeat` is the
    board's own stop), and `valid` with the reason when not."""
    import os
    import signal

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    proc = _program("robot.server:app", port, env, launcher)
    rec = {"valid": False}
    try:
        _wait_healthy(http, proc, url)
        cmd = {"left_rad_s": sign * SIGTERM_DRIVE_RAD_S, "right_rad_s": sign * SIGTERM_DRIVE_RAD_S}
        hdr = {"x-driver": "brain"}
        # The board must be streaming feedback before /wheels will drive (3.34).
        deadline = time.monotonic() + 10.0
        while True:
            r = http.post(f"{url}/wheels", json=cmd, headers=hdr, timeout=2.0).json()
            if r.get("executed"):
                break
            if time.monotonic() > deadline:
                rec["reason"] = f"never drove: {r}"
                return rec
            time.sleep(0.1)
        driving_until = time.monotonic() + SIGTERM_DRIVE_S
        while time.monotonic() < driving_until:
            time.sleep(0.1)
            http.post(f"{url}/wheels", json=cmd, headers=hdr, timeout=2.0)
        # Only what is new from here on is read in the window (review: the
        # whole log, parsed 100 times a second, loaded the host being timed).
        prior = http.get(f"{body_url}/board/setpoints", timeout=2.0).json()
        last_seq = prior[-1]["seq"] if prior else 0
        t0 = time.monotonic()
        os.kill(proc.pid, signal.SIGTERM)
        zero = None
        log = prior[-1:]
        while time.monotonic() - t0 < SIGTERM_WAIT_S:
            log = prior[-1:] + http.get(f"{body_url}/board/setpoints",
                                        params={"after": last_seq}, timeout=2.0).json()
            zero = next((e for e in log if e["t"] > t0 and e["left"] == 0 and e["right"] == 0),
                        None)
            if zero is not None:
                break
            time.sleep(0.01)
        before = [e for e in log if e["t"] <= t0]
        moving = bool(before) and (before[-1]["left"] != 0 or before[-1]["right"] != 0)
        try:
            proc.wait(timeout=15)
            rec["exit_s"] = round(time.monotonic() - t0, 3)
            rec["returncode"] = proc.returncode
        except Exception:  # noqa: BLE001 -- recorded; killed below
            rec["exit_s"] = None
        if not moving:
            rec["reason"] = "the board's setpoint was zero at the signal"
        elif zero is None:
            rec["reason"] = f"no zero setpoint within {SIGTERM_WAIT_S:g} s"
        else:
            rec.update(valid=True, latency_ms=round((zero["t"] - t0) * 1000, 1),
                       cause=zero["cause"])
        return rec
    finally:
        _stop_program(proc, signal.SIGKILL if proc.poll() is None else None)


def sigterm_drill(runs: int = 20, log_path: str = None, sim_map: str = "starter_house",
                  launcher: str = "uvicorn") -> dict:
    """3.268 (b): `runs` SIGTERM runs against one simulated body; the log
    records the host (cores, load before and after, commit) beside every run.
    Pass: every run valid and the max latency within SIGTERM_BAR_S."""
    import json
    import os
    import platform
    import subprocess

    import httpx

    load_before = os.getloadavg()
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        commit = None
    shm = f"picar_drill_{os.getpid()}"
    base = {k: v for k, v in os.environ.items()
            if k not in ("APP_SHARED_SECRET", "ROBOT_DRIVE", "ROBOT_SERIAL")}
    base.update({"SIM_MAP": sim_map, "SIM_BODY_SHM": shm})
    body_port = _free_port()
    body_url = f"http://127.0.0.1:{body_port}"
    body = _program("sim.body_server:app", body_port, base)
    sensors = None
    results = []
    with httpx.Client() as http:
        try:
            _wait_healthy(http, body, body_url)
            # 3.429: picked only now, because a reservation lasts 60 s
            # (TIME_WAIT) and the body may take up to 60 s to be healthy.
            sensor_port = _free_port()
            sensor_url = f"http://127.0.0.1:{sensor_port}"
            sensors = _program("sim.sensor_server:app", sensor_port, base)
            _wait_healthy(http, sensors, sensor_url)
            # PICAR_INSECURE (3.267, Y19): `mode: hardware` refuses to start
            # without APP_SHARED_SECRET. Safe here and only here: this env is
            # always the FAKE board (SIM_MOTOR_BOARD=fake, set just below), on
            # 127.0.0.1; never copy it to a real board's launch.
            env = {**base, "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake",
                   "WORLD_MODE": "none", "SIM_BODY_URL": body_url,
                   "SIM_SENSORS_URL": sensor_url, "PICAR_INSECURE": "1"}
            failed_in_a_row = 0
            for i in range(runs):
                try:
                    rec = sigterm_run(http, body_url, env, sign=1.0 if i % 2 == 0 else -1.0,
                                      launcher=launcher)
                    failed_in_a_row = 0
                except Exception as e:  # noqa: BLE001 -- one run's failure is a record
                    logger.exception(f"sigterm drill run {i + 1} failed")
                    rec = {"valid": False, "reason": repr(e)}
                    failed_in_a_row += 1
                rec["run"] = i + 1
                results.append(rec)
                logger.warning(f"sigterm drill run {i + 1}/{runs}: {rec}")
                if failed_in_a_row >= SIGTERM_MAX_FAILED_IN_A_ROW:
                    logger.error("sigterm drill: %d runs failed in a row -- stopped",
                                 failed_in_a_row)
                    break
        finally:
            for p in (sensors, body):
                if p is not None:
                    _stop_program(p)
    valid = [r for r in results if r.get("valid")]
    lat = sorted(r["latency_ms"] for r in valid)
    summary = {
        "runs": runs, "attempted": len(results), "stopped_early": len(results) < runs,
        "valid": len(valid),
        "max_ms": lat[-1] if lat else None,
        "median_ms": lat[len(lat) // 2] if lat else None,
        "min_ms": lat[0] if lat else None,
        "causes": sorted({r["cause"] for r in valid}),
        "bar_ms": SIGTERM_BAR_S * 1000,
        "passed": bool(lat) and len(valid) == runs and lat[-1] <= SIGTERM_BAR_S * 1000,
        "host": {"node": platform.node(), "cores": os.cpu_count(),
                 "load_before": [round(x, 2) for x in load_before],
                 "load_after": [round(x, 2) for x in os.getloadavg()],
                 "python": platform.python_version(), "commit": commit,
                 "sim_map": sim_map, "launcher": launcher},
    }
    out = {"summary": summary, "runs": results}
    if log_path:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        with open(log_path, "w") as f:
            json.dump(out, f, indent=2)
    return out


def main(argv=None) -> int:
    import argparse
    import json
    p = argparse.ArgumentParser(prog="python -m control.drills",
                                description="3.268: the robot server's SIGTERM drill")
    p.add_argument("drill", choices=["sigterm"])
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--log", default=None, help="where to write the JSON log")
    p.add_argument("--map", default="starter_house")
    p.add_argument("--launcher", choices=sorted(LAUNCHERS), default="uvicorn")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    out = sigterm_drill(a.runs, a.log, a.map, a.launcher)
    print(json.dumps(out["summary"], indent=2))
    return 0 if out["summary"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
