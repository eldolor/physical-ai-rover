#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424: ONE live survey at the 5 cm stop, or a refusal.

    python evaluations/live-surveys-5cm-3424/survey.py            # one survey
    python evaluations/live-surveys-5cm-3424/survey.py --check    # the checks that need no stack or lock

It takes the exclusive desktop lock (normal priority) for this process only,
copies the saved map fresh, starts 3.173.C's stack and mission
(`evaluations/autonomy-3158/B/rehearsal.py`), asks the running servers the
section's start-up checks, and adds rows to `surveys.jsonl`. The section
(`docs/plans/ros-alignment/3.424-live-surveys-5cm.md`) holds the bars, the
invalid rule and the cap; `score.py` scores them.

Rows: `begun` once every start-up check passed (from then on the survey
counts), then `counted` with the numbers, or one `invalid`.

Exit 0: a counted survey; 3: an invalid one; 4: refused, nothing ran and no
row; 1: it died. A dead one that had begun still counts.
"""
import argparse
import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SECTION = "3.424"
OUT = HERE / "surveys.jsonl"
RAW = Path.home() / "picar-traces-3424"
NIGHTLY = Path.home() / ".local/state/vision-picar/nightly-latest.txt"
HOUSE = "home_first_floor_stairs"
SURVEYS = 5
CENTRAL = ZoneInfo("America/Chicago")
STOP_CM = 5.0
GOAL_CLEARANCE_M = 0.1765            # half the Rover's length + the stop: the brain's own number
OFF_WAIT_S = 120.0
LOAD_MAX, LOAD_WAIT_S = 4.0, 300.0   # 3.79's line, as 3.172.E used it
START_V = 11.9
CAP_S = 3.5 * 3600                   # stack time, every survey, invalid ones too
SURVEY_S = 35 * 60                   # what one more needs under the cap
LOST_S = 45 * 60                     # charged for a survey that died before it wrote its time
# The nightly starts at 1:00 AM Central: no survey from 12:20 AM until its verdict.
QUIET_FROM, NIGHTLY_AT, NIGHTLY_LAST = datetime.time(0, 20), datetime.time(1, 0), datetime.time(5, 0)
# The map: a copy of 3.172.E's volume, as 3.173.C's was. The hash is of every
# file in it, taken 2026-12-24; its last write is 2026-11-11 03:03 UTC.
MAP_FROM, MAP_TO = "picar-maps-3172e", "picar-maps-3424"
MAP_SHA = "6ed1f47a07a5d3ad77cbaf24176ef7fcc7096ce6dced63b48c41ead89f5cb448"
MAP_ID, MAP_VERSION = "map-ebe48c68", 7
IMAGE = "vision-picar-ros:plan-3.424"
IMAGE_TREE = "f01721f8ac2028efdcebe3064d1213624d9afa3a"   # service/slam, as built (dev 3afa1e57a)
PRODUCT = ("brain", "control", "robot", "sim", "world", "config", "service/slam")
# Settings a shell could carry in, and every credential: a survey runs as shipped.
STRIP = ("SIM_", "EXPLORE_", "TIER_", "STAIRS_", "ROBOT_", "WORLD_", "NAVIGATE_", "RECORDING_",
         "FIND_", "MISSION_", "ARRIVAL_", "PLANNER", "RECHARGE_", "PICAR_LOG", "PICAR_KEEP",
         "AWS_", "ANTHROPIC_", "VISION_", "LOCAL_", "APP_SHARED", "PICAR_HEAVY_LOCK", "INVENTORY_",
         "SCHEDULE_", "INTERVENTION_", "METRICS_", "LOG_FORMAT", "ROUTE_PREFIX")


class Refused(Exception):
    """Nothing ran."""


class Invalid(Exception):
    """A start-up check of the section's list failed."""


# ---------- the refusals, as plain functions ----------

def nightly_blocks(now, first_line):
    """Why a survey may not start at `now` (Central), or None."""
    t = now.time()
    if QUIET_FROM <= t < NIGHTLY_AT:
        return "the nightly starts at 1:00 AM: no survey starts from 12:20 AM"
    words = (first_line or "").split()
    tonight = len(words) >= 3 and words[0] == now.date().isoformat()
    if tonight and words[2] == "RUNNING":
        return "nightly-latest.txt says RUNNING"
    if NIGHTLY_AT <= t < NIGHTLY_LAST and not tonight:
        return "the nightly has no verdict yet"
    return None


def stack_time(rows):
    """Stack seconds used so far; a begun survey with no end is charged LOST_S."""
    ended = {r["run"] for r in rows if r["status"] != "begun"}
    return (sum(r.get("stack_s") or 0 for r in rows if r["status"] != "begun")
            + LOST_S * sum(r["status"] == "begun" and r["run"] not in ended for r in rows))


def book_blocks(rows, build):
    """Why the rows so far allow no other survey, or None."""
    begun = [r for r in rows if r["status"] == "begun"]
    if len(begun) >= SURVEYS:
        return f"{SURVEYS} surveys have counted"
    used = stack_time(rows)
    if used + SURVEY_S > CAP_S:
        return f"the cap: {used / 3600:.2f} h of stack time used of {CAP_S / 3600:.1f}"
    if begun and begun[0]["build"] != build:
        return "the product code or the image is not the first counted survey's"
    return None


def server_fault(robot_health, brain_health, bridge_health, volts):
    """Which start-up check the running servers fail (3 to 6), or None."""
    if robot_health.get("min_distance_cm") != STOP_CM:
        return f"the robot server's stop is {robot_health.get('min_distance_cm')} cm, not {STOP_CM}"
    if robot_health.get("mode") != "sim" or robot_health.get("sim_map") != HOUSE:
        return f"the robot server stands in {robot_health.get('mode')} {robot_health.get('sim_map')}"
    if brain_health.get("room_label_source") != "frame":
        return f"the brain names rooms from {brain_health.get('room_label_source')!r}, a paid source"
    r = (bridge_health.get("slam") or {}).get("reload") or {}
    if (r.get("result"), r.get("map_id"), r.get("version")) != ("matched", MAP_ID, MAP_VERSION):
        return (f"the saved map did not match: {r.get('result')} {r.get('map_id')} "
                f"v{r.get('version')} {r.get('reason') or ''}").strip()
    if volts is None or volts < START_V:
        return f"the battery starts at {volts} V"
    return None


def small_room_fault(said, clearance_m):
    """Check 8, on what the brain's log said first (`truth.small_rooms`)."""
    if said == "sent":
        return "a small-room goal was sent"
    if said is None:
        return f"the brain did not say in {OFF_WAIT_S:.0f} s that the small-room goal is off"
    if abs(clearance_m - GOAL_CLEARANCE_M) > 1e-6:
        return f"the brain's goal clearance is {clearance_m} m, not {GOAL_CLEARANCE_M}"
    return None


# ---------- what they read ----------

def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def docker(*args):
    p = subprocess.run(["docker", *args], capture_output=True, text=True)
    if p.returncode:
        raise Refused(f"docker {args[0]}: {p.stderr.strip()[:300]}")
    return p.stdout.strip()


def this_build():
    dirty = git("status", "--porcelain", "--", *PRODUCT)
    if dirty:
        raise Refused(f"uncommitted product code:\n{dirty}")
    trees = {p: git("rev-parse", f"HEAD:{p}") for p in PRODUCT}
    if trees["service/slam"] != IMAGE_TREE:
        raise Refused("service/slam is not what the image was built from: rebuild it and set IMAGE_TREE")
    return {"trees": trees, "image": docker("image", "inspect", IMAGE, "--format", "{{.Id}}")}


def in_volume(script, *mounts):
    args = [x for m in mounts for x in ("-v", m)]
    return docker("run", "--rm", "--network", "none", *args, "--entrypoint", "sh", IMAGE, "-c", script)


HASH = "find . -type f -exec sha256sum {} + | sort | sha256sum | cut -d' ' -f1"


def fresh_map():
    """The working copy, made again from the source, which is mounted read-only."""
    got = in_volume(f"rm -rf /to/* /to/.[!.]* && cp -a /from/. /to/ && cd /to && {HASH}",
                    f"{MAP_FROM}:/from:ro", f"{MAP_TO}:/to")
    if got != MAP_SHA:
        raise Refused("the saved map is not the one 3.173.C started from (its hash differs)")


def read_rows():
    return [json.loads(x) for x in OUT.read_text().splitlines()] if OUT.exists() else []


def add_row(row):
    with OUT.open("a") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def nightly_line():
    try:
        return NIGHTLY.read_text().splitlines()[0]
    except (OSError, IndexError):
        return None


def may_start():
    why = nightly_blocks(datetime.datetime.now(CENTRAL), nightly_line())
    if why:
        raise Refused(why)
    build = this_build()
    why = book_blocks(read_rows(), build)
    if why:
        raise Refused(why)
    docker("volume", "inspect", MAP_FROM, MAP_TO)
    return build


def wait_for_load():
    """Check 1. Under the lock: what ran before it is still in the average."""
    end = time.monotonic() + LOAD_WAIT_S
    while os.getloadavg()[0] > LOAD_MAX:
        if time.monotonic() > end:
            raise Invalid(f"load {os.getloadavg()[0]:.2f} after {LOAD_WAIT_S:.0f} s")
        time.sleep(5)
    return round(os.getloadavg()[0], 2)


def set_environment():
    for k in list(os.environ):
        if k.startswith(STRIP):
            del os.environ[k]
    sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(HERE)]
    import plan_section
    os.environ.update({k: str(v) for k, v in plan_section.resources(SECTION).items()})
    kept = RAW / "brain-state"
    os.environ.update(
        ROS_IMAGE=IMAGE, PICAR_ROS_NETWORK="host", EXPLORE_LOGDIR=str(RAW),
        PICAR_LOCK_PRIORITY="normal", INVENTORY_DIR=str(kept / "inventory"),
        SCHEDULE_DIR=str(kept / "schedules"), MISSION_RECORD_DIR=str(kept / "missions"),
        INTERVENTION_DIR=str(kept / "interventions"),
        EXPLORE_CHOICE_DIR=str(kept / "explore-choices"),
        # No credential reaches a server, so no paid call can be made.
        AWS_EC2_METADATA_DISABLED="true", AWS_CONFIG_FILE="/dev/null",
        AWS_SHARED_CREDENTIALS_FILE="/dev/null")


class StepServer:
    """`demo_explore`'s `subprocess`: its robot server is `step_server:app`,
    its container gets the map volume. Everything else is the real module's."""

    def __init__(self, with_maps):
        self.run = with_maps
        self.log = None

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def Popen(self, cmd, **kw):  # noqa: N802
        if "robot.server:app" in cmd:
            k = cmd.index("robot.server:app")
            cmd = [*cmd[:k], "step_server:app", "--app-dir", str(HERE), *cmd[k + 1:]]
            kw["env"] = {**kw["env"], "PICAR_STEP_LOG": self.log}
        return subprocess.Popen(cmd, **kw)


class Brain:
    """The brain's client, noting when the mission started."""

    def __init__(self, client):
        self.client, self.started = client, None

    def get(self, *a, **k):
        return self.client.get(*a, **k)

    def post(self, path, **k):
        at = time.time()
        r = self.client.post(path, **k)
        if path == "/mission/start" and r.status_code == 200:
            self.started = at
        return r


def one_survey(build, run, load):
    """Start the stack, check it, run the survey, tear it down, work it out."""
    from http.server import ThreadingHTTPServer

    import httpx
    sys.path.insert(0, str(ROOT / "evaluations" / "autonomy-3158" / "B"))
    import rehearsal as R
    import truth
    R.VOLUME = MAP_TO
    de = R.de
    steps = RAW / f"{run}-steps.bin"
    de.subprocess = StepServer(R._with_maps)
    subprocess.run = R._run                     # rehearsal's patch was module-wide
    de.subprocess.log = str(steps)
    port = R.free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), R.Standins)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    os.environ.update(LOCAL_VLM_URL=f"http://127.0.0.1:{port}", VISION_URL=f"http://127.0.0.1:{port}")
    row = {"run": run, "status": "invalid", "at": datetime.datetime.now().isoformat(timespec="seconds"),
           "head": git("rev-parse", "--short=9", "HEAD"), "build": build, "load": load}
    checked, stop_watch, fault = threading.Event(), threading.Event(), []
    t_stack = time.time()
    brain = watcher = died = end = t_end = None
    try:
        try:
            robot = de.stack(HOUSE)
        except RuntimeError as e:
            raise Invalid(f"the stack did not come up: {e}")
        brain = Brain(httpx.Client(base_url=f"http://127.0.0.1:{de.BRAIN}", timeout=60))
        bridge = httpx.get(f"http://127.0.0.1:{de.BRIDGE}/health", timeout=10).json()
        row["reload"] = (bridge.get("slam") or {}).get("reload")
        why = server_fault(robot.get("/health").json(), brain.get("/health").json(), bridge, R.volts(robot))
        if why:
            raise Invalid(why)
        objects = robot.get("/sim/objects").json()["objects"]
        log = f"{de.RUN_DIR}/explore_brain.log"

        def watch():
            """Check 8, beside the mission: passed, the survey counts; failed, it is stopped."""
            while not stop_watch.wait(0.5):
                said, clearance = truth.small_rooms(log)
                late = brain.started is not None and time.time() - brain.started > OFF_WAIT_S
                if said is None and not late:
                    continue
                why = small_room_fault(said, clearance)
                if why is None:
                    add_row({**row, "status": "begun"})
                    checked.set()
                else:
                    fault.append(why)
                    brain.client.post("/mission/stop")
                return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        out = R.mission(robot, brain, HOUSE, {"job": "survey"})
        t_end = time.time()
        stop_watch.set()
        watcher.join(timeout=70)
        # 3.173.C's numbers, read about twice a second, under names that say so.
        polled = ("contacts", "inside_samples", "samples", "min_gap_cm", "fell", "overhang_cm")
        row["mission"] = {(f"polled_{k}" if k in polled else k): v for k, v in out.items()
                          if k not in ("run_dir", "budget", "log_tail")}
        row["things_moved"] = robot.get("/sim/objects").json()["objects"] != objects
        end = robot.get("/world/truth").json()
        row["wheel_loop"] = robot.get("/health").json().get("wheel_loop")
        time.sleep(1.5)                          # the recorder writes four times a second
        if "start" in out:
            raise Invalid(f"/mission/start answered {out['start']}: {out.get('detail')}")
        if not checked.is_set():
            raise Invalid(fault[0] if fault else "the survey ended before the brain said the "
                                                 "small-room goal is off")
        row["status"] = "counted"
    except Invalid as e:
        row["invalid"] = str(e)
    except BaseException as e:  # noqa: BLE001 -- recorded, then raised again below
        died = e
        row["error"] = f"{type(e).__name__}: {e}"[:300]
        row["status"] = "counted" if checked.is_set() else "invalid"
        if row["status"] == "invalid":
            row["invalid"] = "the harness died before the start-up checks passed"
    finally:
        t_end = t_end or time.time()
        stop_watch.set()
        if watcher is not None:
            watcher.join(timeout=70)
        if checked.is_set():
            row["status"] = "counted"            # passed while the harness was dying
            row.pop("invalid", None)
        try:
            de._kill_ports()
        finally:
            httpd.shutdown()
            httpd.server_close()
            row["stack_s"] = round(time.time() - t_stack)
            row["raw"] = Path(de.RUN_DIR).name if de.RUN_DIR else None
            try:
                if brain is not None and brain.started and steps.exists():
                    row["t0"], row["t1"] = round(brain.started, 3), round(t_end, 3)
                    recs = truth.read_steps(steps)
                    row["truth"] = truth.analyse(recs, truth.events(f"{de.RUN_DIR}/explore_brain.log"),
                                                 R.build_world(HOUSE), brain.started, t_end)
                    if recs and end:
                        # The recorder's last pose against the server's own truth.
                        row["truth"]["end_error_m"] = round(
                            ((recs[-1][1] * 0.3 - end["x_m"]) ** 2
                             + (recs[-1][2] * 0.3 - end["y_m"]) ** 2) ** 0.5, 4)
            except Exception as e:  # noqa: BLE001 -- the raw file stays; score.py --redo reads it
                row["truth_error"] = f"{type(e).__name__}: {e}"[:300]
            add_row(row)
    if died is not None:
        raise died
    return row


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="the checks that need no stack or lock, then stop")
    a = ap.parse_args(argv)
    try:
        build = may_start()
        if a.check:
            got = in_volume(f"cd /from && {HASH}", f"{MAP_FROM}:/from:ro")
            if got != MAP_SHA:
                raise Refused("the source map changed")
            print("may start; build", json.dumps(build))
            return 0
        RAW.mkdir(exist_ok=True)
        set_environment()
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))     # so `finally` runs
        import desktop_lock
        desktop_lock.hold_for_life("exclusive", f"{SECTION} one live survey", priority="normal")
        may_start()                              # the wait may have been hours
        run = time.strftime("%Y%m%d-%H%M%S")
        try:
            load = wait_for_load()
        except Invalid as e:
            add_row({"run": run, "status": "invalid", "invalid": str(e), "stack_s": 0, "build": build})
            print(f"INVALID: {e}", flush=True)
            return 3
        build = may_start()
        if shutil.disk_usage(RAW).free < 5e9:
            raise Refused("under 5 GB free for the raw logs")
        fresh_map()
    except Refused as e:
        print(f"REFUSED: {e}", flush=True)
        return 4
    row = one_survey(build, run, load)
    t = row.get("truth") or {}
    print(run, row["status"], row.get("invalid") or "", (row.get("mission") or {}).get("outcome"),
          "contacts", t.get("contacts"), "min gap", t.get("min_gap_cm"), "cm; rooms",
          len(t.get("rooms_entered_s") or {}), f"; stack {row['stack_s']} s", flush=True)
    return 0 if row["status"] == "counted" else 3


if __name__ == "__main__":
    sys.exit(main())
