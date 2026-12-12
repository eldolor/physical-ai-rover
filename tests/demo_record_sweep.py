# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/demo_record_sweep.py

PLAN-ros-alignment.md 3.335.B, run by hand: the demonstration recorder's
criteria 2-8 through the real robot server on the fake body
(`SIM_MOTOR_BOARD=fake`, `SIM_LIDAR=fake`, `tests/manual_contact_runs_3331.py`'s
`FakeStack`), driven over HTTP as the twin's D-pad drives (driver
`twin-dpad`).

    python tools/desktop_lock.py exclusive --why 3.335.B -- \\
        python tests/demo_record_sweep.py all --out evaluations/demos-3335/run.json

`drive`:  the same seeded 10-minute drive twice, recorder off then on.
          Criteria 2 (every command once, with its answer), 3 (stamps),
          4 (late wheel-loop ticks, off against on), 6 (bytes a minute),
          7 (streams present).
`kill`:   20 runs, the robot server SIGKILLed mid-episode; criterion 5.
`floor`:  the free-space floor above the free disk: no episode (criterion 6).
`export`: three recorded episodes through tools/demo_export.py, read back
          (criterion 8).

Episodes go to a temporary directory and are never committed; only the
numbers go to `--out`.
"""

import argparse
import json
import os
import random
import shutil
import signal
import statistics
import sys
import tempfile
import time

import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from robot import demo_recorder as dr                   # noqa: E402
from tests.manual_contact_runs_3331 import FakeStack    # noqa: E402

SIM_MAP = "scaled_house"
DRIVER = "twin-dpad"
WHEELS_RAD_S = 3.0
WHEELS_HZ = 10.0


def config(path, **demo):
    raw = yaml.safe_load(open(os.path.join(REPO_ROOT, "config", "robot.yaml")))
    raw["demo"] = {**raw.get("demo", {}), **demo}
    with open(path, "w") as f:
        yaml.safe_dump(raw, f)
    return path


def stack(run_dir, record: bool, **demo):
    cfg = config(os.path.join(run_dir, "robot.yaml"), **demo)
    return FakeStack(run_dir, sim_map=SIM_MAP,
                     ROBOT_CONFIG_PATH=cfg, DEMO_RECORD="1" if record else "0",
                     DEMO_DIR=os.path.join(run_dir, "demos"))


class Drive:
    """A person at the D-pad: verbs at a person's pace, into walls until the
    veto says no, then a turn; now and then a stretch of `/wheels` (the
    joystick step C will add); one pause past `pause_s` in the middle."""

    def __init__(self, st, seed: int):
        self.st = st
        self.rng = random.Random(seed)
        self.sent = []            # (kind, action or (l, r), answer) in order

    def post(self, path, body=None):
        import httpx
        try:
            r = httpx.post(self.st.url + path, json=body, timeout=30,
                           headers={"x-driver": DRIVER, "x-app-secret": self.st.secret})
            answer = r.json() if r.status_code == 200 else {"http_status": r.status_code}
        except httpx.HTTPError as e:
            answer = {"transport": str(e)}
        return answer

    def verb(self, action, **kw):
        a = self.post("/action", {"action": action, **kw})
        self.sent.append(("verb" if action != "STOP" else "verb", action, a))
        return a

    def wheels(self, seconds, left, right):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            a = self.post("/wheels", {"left_rad_s": left, "right_rad_s": right})
            self.sent.append(("wheels", (left, right), a))
            time.sleep(1.0 / WHEELS_HZ)
        a = self.post("/wheels", {"left_rad_s": 0.0, "right_rad_s": 0.0})
        self.sent.append(("wheels", (0.0, 0.0), a))

    def run(self, seconds: float, pause_at: float, pause_s: float):
        t0 = time.monotonic()
        paused = False
        blocked = False
        n = 0
        while time.monotonic() - t0 < seconds:
            if not paused and time.monotonic() - t0 > pause_at:
                time.sleep(pause_s)
                paused = True
            n += 1
            r = self.rng.random()
            if n % 25 == 0:
                turn = self.rng.choice([(WHEELS_RAD_S, -WHEELS_RAD_S), (-WHEELS_RAD_S, WHEELS_RAD_S)])
                self.wheels(1.0, *turn)
                self.wheels(1.5, WHEELS_RAD_S, WHEELS_RAD_S)
            elif blocked or r < 0.15:
                a = self.verb(self.rng.choice(["LEFT", "RIGHT"]), angle=self.rng.choice([30, 45, 90]))
                blocked = False
            elif r < 0.22:
                self.verb("REVERSE", speed=40, duration=0.4)
            elif r < 0.25:
                self.verb("STOP")
            else:
                a = self.verb("FORWARD", speed=60, duration=0.6)
                blocked = not a.get("executed", False)
            time.sleep(self.rng.uniform(0.3, 1.2))
        self.verb("STOP")


def health(st):
    import httpx
    return httpx.get(st.url + "/health", timeout=5,
                     headers={"x-app-secret": st.secret}).json()


def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def judge_commands(sent, samples):
    """Criterion 2: order-matched, the recorder's notes against what the
    client sent and was answered."""
    rec = sorted((c for s in samples for c in s["commands"]), key=lambda c: c["seq"])
    seqs = [c["seq"] for c in rec]
    dup = len(seqs) - len(set(seqs))
    mismatched = 0
    i = 0
    matched = 0
    for kind, what, answer in sent:
        if i >= len(rec):
            break
        c = rec[i]
        same_kind = c["kind"] == kind or (kind == "verb" and c["kind"] == "stop")
        same_what = (c.get("action") == what if kind == "verb"
                     else (c.get("left_rad_s"), c.get("right_rad_s")) == what)
        same_answer = (c["outcome"].get("executed") == answer.get("executed")
                       and c["outcome"].get("reason") == answer.get("reason"))
        if same_kind and same_what and same_answer:
            matched += 1
        else:
            mismatched += 1
        i += 1
    fates = {}
    for c in rec:
        fates[c["fate"]] = fates.get(c["fate"], 0) + 1
    verbs = sum(1 for k, _, _ in sent if k == "verb")
    return {"sent": len(sent), "verbs_sent": verbs, "recorded": len(rec),
            "missing": max(0, len(sent) - len(rec)), "extra": max(0, len(rec) - len(sent)),
            "duplicated": dup, "mismatched": mismatched, "matched": matched,
            "fates": fates,
            "refused_answers": sum(1 for _, _, a in sent if a.get("executed") is False),
            "transport_errors": sum(1 for _, _, a in sent if "transport" in a)}


def judge_samples(samples):
    lags = {"frame": [], "scan": [], "odometry": []}
    srcs = {}
    full = 0
    missing = {}
    for s in samples:
        for k in lags:
            row = s.get(k) or {}
            if "wall" in row:
                lags[k].append(abs(row["wall"] - s["wall"]) * 1000.0)
                srcs.setdefault(k, set()).add(row.get("src"))
        if not any(m in dr.STREAMS_REQUIRED for m in s["missing"]):
            full += 1
        for m in s["missing"]:
            missing[m] = missing.get(m, 0) + 1
    periods = [b["mono"] - a["mono"] for a, b in zip(samples, samples[1:])
               if b["mono"] - a["mono"] < 1.0]
    return {
        "samples": len(samples),
        "lag_ms": {k: {"p50": pct(v, 50), "p95": pct(v, 95), "max": max(v) if v else None,
                       "n": len(v), "src": sorted(srcs.get(k, []))} for k, v in lags.items()},
        "all_streams_pct": round(100.0 * full / len(samples), 2) if samples else None,
        "missing": missing,
        "period_s": {"median": statistics.median(periods) if periods else None,
                     "p95": pct(periods, 95)},
    }


def drive_once(out_dir, record: bool, seconds: float, seed: int, pause_s=10.0):
    run = os.path.join(out_dir, "on" if record else "off")
    os.makedirs(run, exist_ok=True)
    with stack(run, record, pause_s=pause_s) as st:
        h0 = health(st)["wheel_loop"]
        d = Drive(st, seed)
        t0 = time.monotonic()
        d.run(seconds, pause_at=seconds / 2, pause_s=pause_s + 2.0)
        wall_s = time.monotonic() - t0
        time.sleep(pause_s + 2.0)            # the last episode's pause
        h1 = health(st)["wheel_loop"]
    result = {"record": record, "seconds": round(wall_s, 1),
              "late_ticks": h1["late_ticks"] - h0["late_ticks"],
              "moving_ticks": h1["moving_ticks"] - h0["moving_ticks"],
              "max_dt_s": h1["max_dt_s"]}
    if record:
        eps = [dr.read_episode(e) for e in dr.episodes(os.path.join(run, "demos"))]
        samples = [s for e in eps for s in e["samples"]]
        rec_s = sum(e["meta"].get("ended_wall", 0) - e["meta"]["started_wall"] for e in eps)
        nbytes = sum(e["meta"].get("bytes", 0) for e in eps)
        frames = [s["frame"]["bytes"] for s in samples if "bytes" in s["frame"]]
        result.update({
            "episodes": [{k: e["meta"].get(k) for k in ("episode", "ended", "samples",
                                                        "commands", "bytes", "drivers")}
                          for e in eps],
            "commands": judge_commands(d.sent, samples),
            "streams": judge_samples(samples),
            "disk": {"bytes": nbytes, "recorded_s": round(rec_s, 1),
                     "mb_per_min": round(nbytes / (1 << 20) / (rec_s / 60.0), 2) if rec_s else None,
                     "frame_bytes_median": statistics.median(frames) if frames else None},
        })
    else:
        result["commands_sent"] = len(d.sent)
        result["demos_dir_exists"] = os.path.exists(os.path.join(run, "demos"))
    return result


def kills(out_dir, n=20, seed=7):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        run = os.path.join(out_dir, f"kill-{i:02d}")
        os.makedirs(run, exist_ok=True)
        st = stack(run, True, pause_s=30.0)
        try:
            d = Drive(st, seed + i)
            for _ in range(rng.randint(3, 8)):
                d.verb(rng.choice(["LEFT", "RIGHT", "FORWARD"]), speed=50, duration=0.4)
                time.sleep(rng.uniform(0.05, 0.4))
            time.sleep(rng.uniform(0.0, 0.4))
            robot = st.procs[-1]
            os.killpg(robot.pid, signal.SIGKILL)
            robot.wait(timeout=10)
        finally:
            st.close()
        eps = dr.episodes(os.path.join(run, "demos"))
        got = []
        for e in eps:
            try:
                r = dr.read_episode(e)
                got.append({"ok": True, "samples": len(r["samples"]), "cut_last": r["cut_last"],
                            "bad_inner": r["bad_inner"], "unfinished": r["unfinished"]})
            except Exception as ex:  # noqa: BLE001 -- an episode that does not read back is the finding
                got.append({"ok": False, "error": str(ex)})
        rows.append({"run": i, "episodes": got})
        shutil.rmtree(run, ignore_errors=True)
    flat = [e for r in rows for e in r["episodes"]]
    return {"runs": n, "episodes": len(flat),
            "read_back": sum(1 for e in flat if e["ok"]),
            "cut_last": sum(1 for e in flat if e.get("cut_last")),
            "bad_inner": sum(e.get("bad_inner", 0) for e in flat),
            "runs_without_episode": sum(1 for r in rows if not r["episodes"]),
            "samples_min": min((e["samples"] for e in flat if e["ok"]), default=None),
            "rows": rows}


def floor(out_dir):
    run = os.path.join(out_dir, "floor")
    os.makedirs(run, exist_ok=True)
    free = shutil.disk_usage(run).free / (1 << 20)
    with stack(run, True, min_free_mb=free + 100_000) as st:
        d = Drive(st, 1)
        for a in ("LEFT", "RIGHT", "LEFT"):
            d.verb(a, angle=30)
            time.sleep(0.3)
        time.sleep(1.0)
    written = dr.episodes(os.path.join(run, "demos"))
    log = open(os.path.join(run, "robot.log")).read()
    return {"free_mb": round(free), "floor_mb": round(free + 100_000),
            "episodes_written": len(written),
            "refusal_logged": "below the floor" in log}


def export(out_dir):
    run = os.path.join(out_dir, "export")
    os.makedirs(run, exist_ok=True)
    with stack(run, True, pause_s=2.0) as st:
        d = Drive(st, 3)
        for i in range(3):
            for a in ("FORWARD", "LEFT", "FORWARD", "RIGHT"):
                d.verb(a, speed=50, duration=0.5, angle=45)
                time.sleep(0.4)
            time.sleep(3.0)
    eps = dr.episodes(os.path.join(run, "demos"))
    import pyarrow.parquet as pq
    from tools import demo_export
    ds = os.path.join(run, "dataset")
    info = demo_export.export(eps[:3], ds)
    checks = []
    for e in range(info["total_episodes"]):
        t = pq.read_table(os.path.join(ds, "data", "chunk-000", f"episode_{e:06d}.parquet"))
        rows = t.to_pylist()
        ts = [r["timestamp"] for r in rows]
        checks.append({"frames": len(rows),
                       "action_shape": sorted({len(r["action"]) for r in rows}),
                       "state_shape": sorted({len(r["observation.state"]) for r in rows}),
                       "scan_shape": sorted({len(r["observation.scan"]) for r in rows}),
                       "timestamps_increase": all(b > a for a, b in zip(ts, ts[1:])),
                       "jpeg": rows[0]["observation.images.front"]["bytes"][:2] == b"\xff\xd8"})
    return {"episodes_recorded": len(eps), "total_episodes": info["total_episodes"],
            "total_frames": info["total_frames"], "image_shape":
            info["features"]["observation.images.front"]["shape"],
            "frames_read_back": sum(c["frames"] for c in checks), "episodes": checks,
            "dropped_no_frame": info["demo_export"]["dropped_no_frame"]}


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["all", "drive", "kill", "floor", "export"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--kills", type=int, default=20)
    ap.add_argument("--seed", type=int, default=3335)
    ap.add_argument("--keep", help="keep episodes here (never in the repo)")
    a = ap.parse_args()
    work = a.keep or tempfile.mkdtemp(prefix="picar-3335b-")
    res = {"date": time.strftime("%Y-%m-%d"), "source": "simulator: robot server on the fake "
           "body (SIM_MOTOR_BOARD=fake, SIM_LIDAR=fake), " + SIM_MAP, "seed": a.seed}
    try:
        if a.what in ("all", "drive"):
            res["off"] = drive_once(work, False, a.minutes * 60, a.seed)
            print(json.dumps(res["off"]), flush=True)
            res["on"] = drive_once(work, True, a.minutes * 60, a.seed)
            print(json.dumps({k: v for k, v in res["on"].items() if k != "episodes"}), flush=True)
        if a.what in ("all", "kill"):
            res["kill"] = kills(work, a.kills)
            print(json.dumps({k: v for k, v in res["kill"].items() if k != "rows"}), flush=True)
        if a.what in ("all", "floor"):
            res["floor"] = floor(work)
            print(json.dumps(res["floor"]), flush=True)
        if a.what in ("all", "export"):
            res["export"] = export(work)
            print(json.dumps(res["export"]), flush=True)
    finally:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(res, f, indent=1, default=str)
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
