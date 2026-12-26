# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/jetpack-385/E/g3_live.py

3.385.E criterion 3: 3.24's G3 live, on the Jetson, against the stack
`tools/jetson/README.md` section 4 brings up (robot :8000, brain
:8001/brain, the container `picar-ros`, `drive: ros`, `SIM_MAP=scaled_house`).
Run from the repo root with the secret in APP_SHARED_SECRET:

    python evaluations/jetpack-385/E/g3_live.py > g3.json

Two outages, so no measurement is taken while another holds the robot:

* Kill 1, during an `explore` mission: G3.1 (the mission ends `failed`
  naming ROS; seconds from the kill; truth unmoved over the next 2 s).
  Then `docker start`: G3.4 (seconds from the first fresh /wheels post to
  `ros_up`; a D-pad turn through ROS; a new mission runs a step).
* Kill 2, during a second mission: G3.2 (a D-pad FORWARD tried every 0.1 s
  from the kill; seconds to the first `executed` with ROS down). Then,
  after the D-pad's authority lapses, G3.3 (a brain `/action` is refused
  `ros_unavailable`; a mission started then ends `failed`, unmoved).

Prints one JSON object; the plan judges it against 3.385.E's bars.

3.385.E G3 fix: every phase ends its mission (stop, then wait until it is
no longer running) whatever happened in it, and a phase that raises is
recorded as its error, so one failure cannot cascade into the next phase's
`/mission/start` (the 409 of 2026-12-18 15:46). The first mission waits for
ROS to be up (a mission started before the actuator's first post is refused
`ros_unavailable` at once and measures nothing).
"""

import json
import math
import os
import subprocess
import threading
import time

import httpx

ROBOT = os.environ.get("PICAR_ROBOT_URL", "http://127.0.0.1:8000")
BRAIN = os.environ.get("PICAR_BRAIN_URL", "http://127.0.0.1:8001/brain")
CONTAINER = os.environ.get("PICAR_ROS_CONTAINER", "picar-ros")
SECRET = os.environ.get("APP_SHARED_SECRET", "")


def client(url):
    return httpx.Client(base_url=url, headers={"x-app-secret": SECRET}, timeout=30)


robot, brain = client(ROBOT), client(BRAIN)


def truth():
    t = robot.get("/world/truth").json()
    return t["x_m"], t["y_m"], t["heading_deg"]


def drive():
    return robot.get("/health").json().get("drive") or {}


def act(action, driver, **kw):
    return robot.post("/action", json={"action": action, **kw}, headers={"x-driver": driver}).json()


def status():
    return brain.get("/mission/status").json()


def end_mission(timeout=15.0):
    """Stop any mission and wait until it is no longer running; returns
    whether it ended."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if not status().get("running"):
                return True
            brain.post("/mission/stop")
        except (httpx.HTTPError, ValueError):    # ValueError: a body that is not JSON
            pass
        time.sleep(0.25)
    return False


def wait_ros_up(timeout=120.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if drive().get("ros_up"):
                return True
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(0.2)
    return False


def start_mission():
    end_mission()
    r = brain.post("/mission/start", json={"target_object": "purple elephant", "policy": "explore",
                                           "mission_time_limit_s": 300})
    r.raise_for_status()
    end = time.monotonic() + 30
    while time.monotonic() < end:           # running and past its first step
        s = status()
        if s.get("running") and (s.get("step") or 0) >= 1:
            return s
        time.sleep(0.2)
    return status()


def kill():
    subprocess.run(["docker", "kill", "-s", "KILL", CONTAINER], check=True, capture_output=True)
    return time.monotonic()


def ros_back():
    """docker start; seconds from the first fresh /wheels post to ros_up."""
    t_start = time.monotonic()
    subprocess.run(["docker", "start", CONTAINER], check=True, capture_output=True)
    first_post = up_at = None
    while time.monotonic() - t_start < 240 and up_at is None:
        d = drive()
        age = d.get("ros_post_age_s")
        now = time.monotonic()
        if first_post is None and age is not None and now - age > t_start:
            first_post = now - age
        if first_post is not None and d.get("ros_up"):
            up_at = now
        time.sleep(0.05)
    return {"container_start_to_first_post_s": round(first_post - t_start, 2) if first_post else None,
            "first_post_to_ros_up_s": round(up_at - first_post, 3) if up_at and first_post else None}


def wait_bridge():
    end = time.monotonic() + 120
    br = client(os.environ.get("PICAR_BRIDGE_URL", "http://127.0.0.1:8090"))
    while time.monotonic() < end:
        try:
            if br.get("/health").status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


def g31():
    if not wait_ros_up():
        # Nothing to kill: a mission now is refused `ros_unavailable` at once.
        return {"measured": False, "why": "ROS never came up (ros_up false for 120 s)"}
    time.sleep(2.0)                           # the pulse steady before a mission
    m = start_mission()
    t_kill = kill()
    ended = None
    while time.monotonic() - t_kill < 15:
        s = status()
        if not s.get("running") and s.get("outcome") not in (None, "idle", "running"):
            ended = time.monotonic()
            break
        time.sleep(0.05)
    at_end = truth()
    time.sleep(2.0)
    after = truth()
    moved = math.hypot(after[0] - at_end[0], after[1] - at_end[1])
    return {"ros_up_before": True, "mission_step_at_kill": m.get("step"),
            "ended_after_kill_s": round(ended - t_kill, 3) if ended else None,
            "outcome": s.get("outcome"), "end_reason": s.get("end_reason"),
            "log_tail": (s.get("log_tail") or [])[-2:],
            "moved_over_2s_after_end_m": round(moved, 4),
            "turned_over_2s_after_end_deg": round(abs((after[2] - at_end[2] + 180) % 360 - 180), 2)}


def g34():
    back = ros_back()
    wait_bridge()
    time.sleep(2.0)
    before = drive().get("verbs_through_ros")
    turn = act("RIGHT", "twin-dpad", angle=30)
    after = drive().get("verbs_through_ros")
    time.sleep(1.5)                          # the D-pad's authority lapses
    m = start_mission()
    time.sleep(5.0)
    s = status()
    end_mission()
    return {**back, "dpad_turn": {"executed": turn.get("executed"), "reason": turn.get("reason")},
            "verbs_through_ros_before_after": [before, after],
            "new_mission_running_after_5s": s.get("running"), "new_mission_step": s.get("step"),
            "new_mission_outcome": s.get("outcome")}


# 3.385.E third review: G3.2 is timed by the first WHEEL MOTION of the
# person's FORWARD through the fallback, read off the board's measured
# odometry (`/wheels` `position_rad`) at 50 Hz in a thread of its own.
WHEEL_POLL_S = 0.02
MOTION_MM = 2.0                     # both wheels forward this far past the send: moving


class WheelWatch(threading.Thread):
    """`/wheels` sampled as (t, left_rad, right_rad, left_cmd, right_cmd)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.samples, self.done = [], threading.Event()
        self.ros_up = []                 # (t, drive.ros_up), every fifth sample
        self.http = client(ROBOT)

    def ros_up_at(self, t):
        before = [u for at, u in self.ros_up if at <= t]
        return before[-1] if before else None

    def run(self):
        n = 0
        while not self.done.is_set():
            n += 1
            if n % 5 == 1:
                try:
                    self.ros_up.append((time.monotonic(),
                                        (self.http.get("/health").json().get("drive") or {}).get("ros_up")))
                except (httpx.HTTPError, ValueError):
                    pass
            try:
                w = self.http.get("/wheels").json()
                if w.get("usable"):
                    self.samples.append((time.monotonic(), w["left"]["position_rad"],
                                         w["right"]["position_rad"], w["left"]["velocity_rad_s"],
                                         w["right"]["velocity_rad_s"], w.get("wheel_radius_m")))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
            time.sleep(WHEEL_POLL_S)


def first_motion(samples, after):
    """Seconds (absolute) of the first sample at or after `after` with both
    wheels MOTION_MM forward of the last sample before it, the command onset
    the same way (both commands forward), and the travel in the 0.2 s before
    `after` (a robot still moving from nav2's goal makes the reading ambiguous)."""
    before = [x for x in samples if x[0] <= after]
    if not before:
        return None, None, None
    base = before[-1]
    r = base[5] or 0.0
    mm = lambda a, b: (b - a) * r * 1000.0          # noqa: E731
    pre = [x for x in before if x[0] >= after - 0.2]
    pre_mm = max(abs(mm(pre[0][1], base[1])), abs(mm(pre[0][2], base[2]))) if pre else None
    moved = next((x[0] for x in samples if x[0] > after
                  and mm(base[1], x[1]) >= MOTION_MM and mm(base[2], x[2]) >= MOTION_MM), None)
    cmd = next((x[0] for x in samples if x[0] > after and x[3] > 0 and x[4] > 0), None)
    return moved, cmd, pre_mm


def g32_g33():
    start_mission()
    watch = WheelWatch()
    watch.start()
    t_kill = kill()
    tries, first = [], None
    while time.monotonic() - t_kill < 5 and first is None:
        t_try = time.monotonic()
        r = act("FORWARD", "twin-dpad", speed=30, duration=0.2)
        t_acted = time.monotonic()
        d = drive()
        t = round(time.monotonic() - t_kill, 3)
        tries.append({"t": t, "sent_at": round(t_try - t_kill, 3),
                      "act_s": round(t_acted - t_try, 3), "health_s": round(time.monotonic() - t_acted, 3),
                      "executed": r.get("executed"), "reason": r.get("reason"),
                      "ros_up": d.get("ros_up")})
        if r.get("executed") and d.get("ros_up") is False:
            first = tries[-1]
            first["_sent_abs"] = t_try
        time.sleep(0.1)
    time.sleep(0.2)
    watch.done.set()
    watch.join(timeout=2.0)
    moved = cmd = pre_mm = None
    if first is not None:
        moved, cmd, pre_mm = first_motion(watch.samples, first.pop("_sent_abs"))
    # the mission under the outage, and the D-pad's authority lapsing
    time.sleep(3.0)
    s = status()
    ended_first = end_mission()               # G3.3 measures a mission of its own
    t0 = truth()
    brain_act = act("FORWARD", "brain", speed=30, duration=0.2)
    m = brain.post("/mission/start", json={"target_object": "purple elephant", "policy": "explore",
                                           "mission_time_limit_s": 120})
    end = time.monotonic() + (15 if m.is_success else 0)   # a refused start ran nothing
    s2 = {}
    while time.monotonic() < end:
        s2 = status()
        if not s2.get("running") and s2.get("outcome") not in (None, "idle", "running"):
            break
        time.sleep(0.1)
    t1 = truth()
    return {"g32": {"first_wheel_motion_s": round(moved - t_kill, 3) if moved else None,
                    "ros_up_at_motion": watch.ros_up_at(moved) if moved else None,
                    "its_command_onset_s": round(cmd - t_kill, 3) if cmd else None,
                    "moved_in_0_2s_before_send_mm": round(pre_mm, 2) if pre_mm is not None else None,
                    "wheel_samples": len(watch.samples),
                    "its_send_s": first["sent_at"] if first else None,
                    "its_call_returned_s": first["t"] if first else None,
                    "its_act_s": first["act_s"] if first else None, "tries": len(tries),
                    "first_tries": tries[:3], "last_try": tries[-1] if tries else None,
                    "mission_after_kill": {"outcome": s.get("outcome"), "end_reason": s.get("end_reason"),
                                           "running_3s_after": s.get("running"),
                                           "ended_by_stop_before_g33": ended_first}},
            "g33": {"brain_action": {"executed": brain_act.get("executed"), "reason": brain_act.get("reason")},
                    "mission_start_status": m.status_code,
                    "mission_start_detail": m.text[:300] if not m.is_success else None,
                    "mission_outcome": s2.get("outcome"), "mission_end_reason": s2.get("end_reason"),
                    "mission_step": s2.get("step"),
                    "moved_m": round(math.hypot(t1[0] - t0[0], t1[1] - t0[1]), 4)}}


def phase(out, name, fn):
    """Run one phase; whatever happens, its mission is ended before the next.
    Returns why the series must stop here, or None."""
    why = None
    try:
        got = fn()
        if isinstance(got, dict) and name == "g32_g33":
            out.update(got)
        else:
            out[name] = got
        if isinstance(got, dict) and got.get("measured") is False:
            why = f"not measured: {got.get('why')}"
    except Exception as e:  # noqa: BLE001 -- recorded, never cascaded
        out[name] = {"error": f"{type(e).__name__}: {e}"}
        why = f"raised {type(e).__name__}"
    finally:
        ended = end_mission()
        out.setdefault("mission_ended_after", {})[name] = ended
    if not ended:
        why = "its mission was still running 15 s after a stop"
    return why


def stop_anyway():
    """On an abort: one more stop, whatever the brain answers."""
    try:
        brain.post("/mission/stop")
    except httpx.HTTPError:
        pass


if __name__ == "__main__":
    out = {}
    for name, fn in (("g31", g31), ("g34", g34), ("g32_g33", g32_g33), ("g34_second", ros_back)):
        why = phase(out, name, fn)
        if why:
            # The later phases would measure nothing honest (a 409, a ROS
            # that never came up): stopped here, said so.
            stop_anyway()
            out["aborted_after"] = {"phase": name, "why": why}
            break
    print(json.dumps(out, indent=1))
