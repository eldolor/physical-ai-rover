# 3.288.F: the live Survey with a D-pad hold (desktop, DESKTOP-QUEUE D-27)

*Section: [3.288-dpad-ends-mission.md](../../docs/plans/ros-alignment/3.288-dpad-ends-mission.md),
"3.288.B live Survey (desktop)". The bars were written there before the run
(commit `6ad110ff9`, pushed to `plan/3.288-c-live-survey` first).*

Run 2026-12-03 on the desktop under `tools/desktop_lock.py exclusive`. The
stack: `uvicorn` robot server and brain from `dev` `b0cc296d3` (+ this
section's docs), the ROS container from the shared `vision-picar-ros:latest`,
`--network host`, `-v picar-maps:/maps`, `SIM_MAP=scaled_house`,
`ROBOT_DRIVE=ros WORLD_MODE=ros`, ROS domain 88, ports 11880/11881/11885. A
Survey through `POST /mission/start {"job": "survey", "policy": "explore",
"mission_time_limit_s": 1800}`. Load average at each start: 0.67 (run 1),
3.89 (run 2).

The person posts from 127.0.0.2, so the robot server's (timed) access log
tells the person's requests from the brain's (127.0.0.1). `/health`,
`/world/goal` and `/mission/status` were polled at 5 Hz. The raw logs and
samples stay out of the repo (only Markdown passes the docs gate); the lines
that decide each bar are below, and the harness at the end.

## Run 1: the nudge (12:01, outcome `exhausted`)

* `POST /wheels` as `twin-dpad` first: `{"executed": false, "reason":
  "not_the_actuator"}`. Under `drive: ros` a person's hold is taps through
  `/action`, as the twin sends it.
* The hold: 12:01:20.29 to the last tap's end at 12:01:26.21; three 15-degree
  turn taps (`LEFT`, `RIGHT`, `LEFT`), all executed. Each verb blocks for
  ~1.3 s, so three taps in ~6 s, not one per 0.4 s.
* The press cancelled nav2's goal at once (`canceled` at the 12:01:20.41
  poll); explore read that cancel as a wedge and queued its escape ("frontier
  goal canceled without moving; backing out", 12:01:20.482) a moment before
  the brain's first refusal (12:01:20.493) paused it.
* `paused` first read at 12:01:20.61 (0.32 s after the press), then on **34 of
  34** polls from the first refusal to the lapse.
* During the hold the brain posted `/action` 9 times (one per ~0.76 s), **all
  refused** `preempted`; **0** `POST /world/goal` from 12:01:17.12 to
  12:01:31.05. Nothing of the brain's executed.
* The lapse: `authority_holder` `twin-dpad` at 12:01:27.013, `null` at
  12:01:27.213. The brain logged "resumed: twin-dpad let go after 7.0 s" at
  12:01:27.454.
* After the resume the brain first ran the queued escape: a 90-degree `LEFT`
  through ROS, 12:01:27.45 to 12:01:30.60. Its next goal, at 12:01:31.053, was
  refused `preempted` by its own turn's authority ("brain is driving -- one
  autonomous driver at a time"); the retry at 12:01:31.655 was accepted:
  **4.44 s after the lapse** (4.64 s at most, by the poll's resolution).
* That goal succeeded (12:01:48, 2.52 m). The Survey went on to 18 goals and
  ended **`exhausted`** at 471 s, coverage 0.9962; `holds` `{count: 1,
  held_s: 7.0}`.

Robot server, 12:01:20-12:01:32 (heartbeats, polls and ROS's `/wheels` left out):

```
12:01:20.291 server WARNING refused (not_the_actuator) for twin-dpad: drive: ros -- only 'ros' writes the wheels; twin-dpad drives through /action
12:01:20.493 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:20.494 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:21.248 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:21.248 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:21.646 uvicorn.access INFO 127.0.0.2:46287 - "POST /action HTTP/1.1" 200
12:01:22.012 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:22.014 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:22.773 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:22.773 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:23.531 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:23.531 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:23.924 uvicorn.access INFO 127.0.0.2:46287 - "POST /action HTTP/1.1" 200
12:01:24.287 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:24.287 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:25.074 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:25.076 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:25.896 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:25.898 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:26.205 uvicorn.access INFO 127.0.0.2:46287 - "POST /action HTTP/1.1" 200
12:01:26.677 server WARNING refused (preempted) for brain: twin-dpad is driving -- brain is lower priority and was refused
12:01:26.677 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:27.453 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:30.602 uvicorn.access INFO 127.0.0.1:55622 - "POST /action HTTP/1.1" 200
12:01:31.053 server WARNING refused (preempted) for ros: brain is driving -- one autonomous driver at a time, so ros was refused until it lapses
12:01:31.053 uvicorn.access INFO 127.0.0.1:55624 - "POST /world/goal HTTP/1.1" 200
12:01:31.655 uvicorn.access INFO 127.0.0.1:55624 - "POST /world/goal HTTP/1.1" 200
```

Brain, the same span (epoch seconds; `mission=...` and long tails cut):

```
1796320880.479 explore {"event": "goal_ended", "kind": "frontier", "state": "canceled", "goal": [5.46, 0.89], "seconds": 3.4, "moved_m": 0.0, ...}
1796320880.482 explore {"event": "escape", "why": "wedged", "n": 1, "goal": [5.46, 0.89], "again": false, ...}
1796320880.482 explore frontier goal canceled without moving; backing out
1796320880.495 mission_runner paused: twin-dpad is driving -- the mission resumes when they let go (...)
1796320887.454 mission_runner resumed: twin-dpad let go after 7.0 s -- deciding again from here
1796320890.606 explore {"event": "verb", "action": "LEFT", "angle": 90, "executed": true, ... 'via': 'ros', 'turned_deg': -89.74}
1796320891.056 explore {"event": "goal_refused", "kind": "frontier", "goal": [4.21, 0.79], "reason": "preempted", ...}
1796320891.665 explore {"event": "goal_sent", "kind": "frontier", "goal": [4.21, 0.79], "rank": 3, ...}
```

## Run 2: Stop in a hold (13:03, outcome `cancelled`/`stop`)

A fresh stack (slam reloaded run 1's saved `scaled_house` map, "on the saved
map map-0ca84288, reloaded"; it does not bear on the Stop bar). The hold
began 13:03:39.17; two taps executed; at 13:03:43.575 the robot's
`POST /stop` as `twin-dpad` (the STOP bar's first half). The brain's next
command, at 13:03:43.873, was refused `person_stop`, and the mission ended
**`cancelled`**, `cancelled_by` **`stop`** ("stopped by a person: twin-dpad
pressed Stop -- autonomy stays stopped until a new mission starts"), 0.30 s
after the Stop. `POST /mission/stop` was not needed. `holds` `{count: 1,
held_s: 4.6}`.

## The harness (`live_3288.py nudge|stop OUTDIR`, from the repo root, `plan_section.py env` exported)

```python
"""3.288.F (D-27): a live Survey with a twin-dpad hold; run 2 with STOP in the hold.

    python live_3288.py nudge|stop OUTDIR
Run from the repo root with `plan_section.py env` exported, under the desktop's
exclusive lock.
"""
import json
import os
import subprocess
import sys
import threading
import time

import httpx

sys.path.insert(0, os.getcwd())
from tests import demo_explore as de  # noqa: E402

MODE, OUT = sys.argv[1], os.path.abspath(sys.argv[2])
os.makedirs(OUT, exist_ok=True)
HOUSE = "scaled_house"
ROBOT, BRAIN, BRIDGE = de.ROBOT, de.BRAIN, de.BRIDGE
CONTAINER, IMAGE = de.CONTAINER, "vision-picar-ros:latest"

LOGCFG = os.path.join(OUT, "uvicorn-log.json")
json.dump({
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"t": {"format": "%(asctime)s.%(msecs)03d %(name)s %(levelname)s %(message)s",
                         "datefmt": "%H:%M:%S"}},
    "handlers": {"o": {"class": "logging.StreamHandler", "formatter": "t",
                       "stream": "ext://sys.stdout"}},
    "root": {"handlers": ["o"], "level": "WARNING"},
    "loggers": {"uvicorn.access": {"handlers": ["o"], "level": "INFO", "propagate": False}},
}, open(LOGCFG, "w"))


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def stack():
    de._kill_ports()
    env = {k: v for k, v in os.environ.items() if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET")}
    env.update(SIM_MAP=HOUSE, SIM_MOVERS="", ROBOT_DRIVE="ros", WORLD_MODE="ros",
               ROS_BRIDGE_URL=f"http://127.0.0.1:{BRIDGE}", PICAR_LOG_LEVEL="WARNING")
    procs = [subprocess.Popen([sys.executable, "-m", "uvicorn", "robot.server:app", "--port", str(ROBOT),
                               "--host", "127.0.0.1", "--log-config", LOGCFG], env=env,
                              stdout=open(f"{OUT}/robot.log", "w"), stderr=subprocess.STDOUT)]
    benv = dict(env, ROBOT_URL=f"http://127.0.0.1:{ROBOT}", PICAR_LOG_LEVEL="INFO")
    procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "control.brain_server:app", "--port",
                                   str(BRAIN), "--host", "127.0.0.1", "--log-level", "warning"],
                                  env=benv, stdout=open(f"{OUT}/brain.log", "w"),
                                  stderr=subprocess.STDOUT))
    time.sleep(5)
    for p, port in zip(procs, (ROBOT, BRAIN)):
        if p.poll() is not None or str(p.pid) not in de._listeners(port):
            raise RuntimeError(f"port {port} not served by this run")
    subprocess.run(["docker", "run", "-d", "--name", CONTAINER, "--network", "host",
                    "-v", "picar-maps:/maps",
                    "-e", f"BRIDGE_PORT={BRIDGE}", "-e", "BRIDGE_HOST=127.0.0.1",
                    "-e", f"ROBOT_URL=http://127.0.0.1:{ROBOT}",
                    "-e", f"BRAIN_URL=http://127.0.0.1:{BRAIN}",
                    "-e", f"ROS_DOMAIN_ID={de.ROS_DOMAIN}",
                    IMAGE, "ros2", "launch", "picar_bringup", "picar.launch.py"],
                   capture_output=True, check=True)
    robot = httpx.Client(base_url=f"http://127.0.0.1:{ROBOT}", timeout=30)
    t0 = time.time()
    while time.time() - t0 < 180:
        try:
            if robot.get("/health").json()["drive"]["ros_up"] and robot.get("/world/map").json().get("usable"):
                log(f"stack up in {time.time() - t0:.0f} s")
                return robot
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    raise RuntimeError("stack did not come up")


def teardown():
    with open(f"{OUT}/ros.log", "w") as f:
        subprocess.run(["docker", "logs", CONTAINER], stdout=f, stderr=subprocess.STDOUT)
    de._kill_ports()


samples, stop_sampling = [], threading.Event()


def sampler():
    r = httpx.Client(base_url=f"http://127.0.0.1:{ROBOT}", timeout=5)
    b = httpx.Client(base_url=f"http://127.0.0.1:{BRAIN}", timeout=5)
    while not stop_sampling.is_set():
        t = time.time()
        s = {"t": round(t, 3)}
        try:
            st = b.get("/mission/status").json()
            ex = st.get("explore") or {}
            s.update(running=st.get("running"), outcome=st.get("outcome"),
                     cancelled_by=st.get("cancelled_by"), paused=st.get("paused"),
                     holds=st.get("holds"), step=st.get("step"),
                     goals_sent=ex.get("goals_sent"), goals_failed=ex.get("goals_failed"),
                     last_event=ex.get("last_event"), log_tail=(st.get("log_tail") or [])[-3:])
        except Exception as e:  # noqa: BLE001
            s["brain_err"] = repr(e)[:120]
        try:
            h = r.get("/health").json()
            s.update(holder=h.get("authority_holder"), driver=h.get("driver"),
                     refusals=h.get("refusal_counts"), latch=h.get("autonomy_latch"))
            g = r.get("/world/goal").json()
            s["goal"] = g.get("goal") if isinstance(g, dict) else g
        except Exception as e:  # noqa: BLE001
            s["robot_err"] = repr(e)[:120]
        samples.append(s)
        dt = 0.2 - (time.time() - t)
        if dt > 0:
            time.sleep(dt)


def main():
    robot = stack()
    brain = httpx.Client(base_url=f"http://127.0.0.1:{BRAIN}", timeout=60)
    # The person's posts from 127.0.0.2, so the access log tells them from the brain's.
    person = httpx.Client(base_url=f"http://127.0.0.1:{ROBOT}", timeout=10,
                          transport=httpx.HTTPTransport(local_address="127.0.0.2"))
    events = []

    def ev(name, **kw):
        events.append({"t": round(time.time(), 3), "ev": name, **kw})
        log(name, json.dumps(kw)[:300])

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    r = brain.post("/mission/start", json={"job": "survey", "policy": "explore",
                                           "mission_time_limit_s": 1800})
    ev("mission_start", code=r.status_code, body=r.text[:300])
    if r.status_code != 200:
        raise SystemExit(1)
    t0 = time.time()
    # Wait for the 2nd goal, then 3 s into it.
    while time.time() - t0 < 600:
        if samples and (samples[-1].get("goals_sent") or 0) >= 2:
            break
        time.sleep(0.2)
    else:
        ev("no_second_goal")
    time.sleep(3)
    w = person.post("/wheels", json={"left_rad_s": 0.0, "right_rad_s": 0.0},
                    headers={"x-driver": "twin-dpad"})
    ev("wheels_as_dpad", answer=w.json())
    hold_start = time.time()
    ev("hold_start")
    n, verb, stop_sent = 0, "LEFT", False
    hold_len = 5.0
    while time.time() - hold_start < hold_len:
        a = person.post("/action", json={"action": verb, "angle": 15},
                        headers={"x-driver": "twin-dpad"})
        ev("tap", verb=verb, answer={k: a.json().get(k) for k in ("executed", "reason", "detail")})
        n += 1
        verb = "RIGHT" if verb == "LEFT" else "LEFT"
        if MODE == "stop" and not stop_sent and time.time() - hold_start > 2.5:
            s = person.post("/stop", json={}, headers={"x-driver": "twin-dpad"})
            ev("robot_stop", answer=s.json())
            stop_sent = True
            break
        time.sleep(0.4)
    ev("hold_end", taps=n)
    if MODE == "stop":
        deadline = time.time() + 5
        while time.time() < deadline:
            if samples and samples[-1].get("running") is False:
                break
            time.sleep(0.2)
        if not (samples and samples[-1].get("running") is False):
            m = brain.post("/mission/stop")
            ev("mission_stop", code=m.status_code, body=m.text[:200])
    # Wait for the end.
    while time.time() - t0 < 1900:
        s = samples[-1] if samples else {}
        if s.get("running") is False and s.get("outcome") not in (None, "idle", "running"):
            break
        time.sleep(1)
    else:
        brain.post("/mission/stop")
        ev("harness_limit")
    time.sleep(1)
    final = brain.get("/mission/status").json()
    cov = de.coverage(robot, HOUSE)
    ev("end", outcome=final.get("outcome"), cancelled_by=final.get("cancelled_by"),
       coverage=cov, seconds=round(time.time() - t0))
    stop_sampling.set()
    th.join(2)
    final.pop("final_map", None)
    json.dump({"events": events, "final_status": {k: v for k, v in final.items()
                                                  if k not in ("map",)}, "coverage": cov},
              open(f"{OUT}/result.json", "w"), indent=1, default=str)
    with open(f"{OUT}/samples.jsonl", "w") as f:
        for s in samples:
            f.write(json.dumps(s, default=str) + "\n")


if __name__ == "__main__":
    try:
        main()
    finally:
        stop_sampling.set()
        teardown()
```

## G5 (3.288.H, 2026-12-04): run 1 again on the branch with G

Same harness (above, unchanged), the run-book of 3.288.G; numbers and the
verdict (every bar met; first accepted goal 1.51 s after the lapse against
4.44 s in run 1; no escape in the press; `goal_ended` `by: person`) are in
`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, "3.288.H results". The
lines that decide it, brain, 12-04 16:24 CST:

```
explore {"event": "goal_ended", "kind": "frontier", "state": "canceled", "by": "person", "goal": [1.3, 0.62], "seconds": 3.6, "moved_m": 0.01, ...}
explore frontier goal canceled by a person taking the robot; not the place's failure
mission_runner paused: twin-dpad is driving -- the mission resumes when they let go (...)
mission_runner resumed: twin-dpad let go after 7.7 s -- deciding again from here
explore {"event": "goal_refused", ... "reason": "preempted", ...}   (x2, the brain's own authority from the probe)
explore {"event": "goal_sent", "kind": "frontier", "goal": [1.3, 0.62], ...}   (accepted)
```
