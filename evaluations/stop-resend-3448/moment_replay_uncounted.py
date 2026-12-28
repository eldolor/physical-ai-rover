# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448, why four counted `moment` runs did not move. Nothing here is counted.

    python evaluations/stop-resend-3448/moment_replay_uncounted.py OUT.jsonl --arm branch|dev --repo TREE \\
        --other TREE_OF_THE_OTHER_ARM --stacks 16/27/36/48/0-16/17-27

Each part of --stacks is one pair of servers, and the counted run numbers (i) it makes, in turn, with the
count's own `moving_mission`. A run that does not move is watched for WATCH_S more. Then, with the robot
left where it stands, the mission is stopped and started again: by the same brain, by a new process of
the same code (it has ended no mission, so no thread of one is left), and by one of the other arm's.
"""
import argparse
import importlib.util
import json
import random
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("run_3448", HERE / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)
gap = run.gap
WATCH_S = 20.0
AGAIN_S = 6.0


def said(c):
    m = c.get("/mission/status").json()
    return {**{k: m.get(k) for k in ("running", "outcome", "error", "step")}, "log": (m.get("log_tail") or [])[-6:]}


def first_turn(st, t0):
    turns = [m["t"] for m in gap.old.json_rows(st.root / "motion") if m["moving"] and m["t"] >= t0]
    return round(turns[0] - t0, 3) if turns else None


def pose(st):
    p = httpx.get(st.robot + "/world/pose", timeout=5).json()
    return [round(p[k], 2) for k in ("x_m", "y_m", "heading_deg")]


def server_says(st):
    """What the robot server answers to each verb where the robot stands, and what it reads there."""
    out = {"distance": httpx.get(st.robot + "/distance", timeout=5).json()}
    for verb in ("RIGHT", "LEFT", "FORWARD", "REVERSE"):
        before = pose(st)
        r = httpx.post(st.robot + "/action", json={"action": verb}, headers={"x-driver": "twin-dpad"}, timeout=30)
        out[verb] = [r.status_code, r.json(), before, pose(st)]
    return out


def new_brain(st, tree, name):
    base = {k: v for k, v in gap.os.environ.items() if not k.startswith(("PICAR_", "ROBOT_", "ROS_"))}
    base.update(MAP_HOLD_S="0", RUN_DIR=str(st.root), NOGO_DIR=str(st.root / "nogo"))
    port = gap.free_port()
    st._serve("gap_brain:app", port, Path(tree), gap.old.brain_env(base, st.root / name, st.robot))
    url = f"http://127.0.0.1:{port}"
    gap.old.up(url, st.procs[-1])
    return url


def again(st, url):
    """A start from where the robot stands: does it turn a wheel, and what does the brain say?"""
    with httpx.Client(base_url=url, timeout=60) as c:
        t0, at = time.time(), pose(st)
        code = st.start(c).status_code
        time.sleep(AGAIN_S)
        out = {"from": at, "start": code, "first_turn_s": first_turn(st, t0), **said(c)}
        c.post("/mission/stop")
        time.sleep(gap.QUIET_S)
        return out


def stack_of(a, runs, note):
    st = run.Stack(a.repo, None, "drop")
    try:
        with httpx.Client(base_url=st.brains[0], timeout=60) as c:
            for i in runs:
                seed = run.COUNTED["seed"] + i
                row = {"arm": a.arm, "stack": f"{runs[0]}-{runs[-1]}", "nth": i - runs[0], "i": i, "seed": seed,
                       "rep": a.rep, "from": pose(st)}
                t0 = time.time()
                try:
                    row["delay_s"] = run.moving_mission(st, c, random.Random(seed))
                    row["first_turn_s"] = first_turn(st, t0)
                    row["stop_at"] = round(time.time() - t0, 4)
                    row["stop"] = c.post("/mission/stop").status_code
                    time.sleep(gap.QUIET_S)
                    row["asked"] = [[round(p["t"] - t0, 4), p["path"]] for p in st.posts()
                                    if p["t"] >= t0 and p["path"] in ("/action", "/stop")][-8:]
                    row["last_turn_s"] = round(gap.old.json_rows(st.root / "motion")[-1]["t"] - t0, 4)
                    note(row)
                    continue
                except AssertionError as e:
                    row["error"] = str(e)
                row["at_error"] = said(c)
                time.sleep(WATCH_S)
                row.update(first_turn_s=first_turn(st, t0), watched_s=round(time.time() - t0, 1), later=said(c),
                           posts=[[round(p["t"] - t0, 2), p["path"], p.get("body")] for p in st.posts()
                                  if p["t"] >= t0][:30],
                           server_log=(st.root / "log").read_text()[-1500:])
                c.post("/mission/stop")
                time.sleep(gap.QUIET_S)
                row["again"] = {"same brain": again(st, st.brains[0]),
                                "new brain, same code": again(st, new_brain(st, a.repo, "b8")),
                                "new brain, other arm": again(st, new_brain(st, a.other, "b9"))}
                row["server_says"] = server_says(st)
                note(row)
                return runs[i - runs[0] + 1:]           # what is left, on servers of its own, as in the count
            return []
    finally:
        st.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    for x in ("--arm", "--repo", "--other", "--stacks"):
        ap.add_argument(x, required=True)
    ap.add_argument("--rep", type=int, default=0)
    a = ap.parse_args()
    assert "uncounted" in Path(a.out).name
    code = run.reads.code_of(a.repo)
    with open(a.out, "a", buffering=1) as f:
        for part in a.stacks.split("/"):
            lo, _, hi = part.partition("-")
            runs = range(int(lo), int(hi or lo) + 1)
            while runs:
                runs = stack_of(a, runs, lambda row: f.write(json.dumps({**row, "code": code}) + "\n"))


if __name__ == "__main__":
    main()
