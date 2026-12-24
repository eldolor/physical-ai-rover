# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/verb-budget-3410/paired_live.py -- 3.410 amendment 4, live: nooks 8
and 0 from the three-cell stand, the two code arms in turn.

    eval "$(python tools/plan_section.py env)"; export PICAR_ROS_NETWORK=host PICAR_LOCK_PRIORITY=normal
    python evaluations/verb-budget-3410/paired_live.py <out_dir> <branch_checkout> <dev_checkout> [per_nook=5]
    python evaluations/verb-budget-3410/paired_live.py --score <out_dir> <score.json>

One process, one stack and one hold of the desktop lock per trip, run from the
arm's own checkout, so each arm runs its own servers and its own copy of
3.228.C's harness. An invalid start is run again on the same arm and counted.
No stack starts once the stacks' own time (waiting for the lock left out)
could pass CAP_S. At let-go, still held, the harness reads what `wedged()`
reads, through a controller of its own over the robot's HTTP API: logging
only. Run again with the same `out_dir`, it goes on where it stopped.
"""
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CAP_S = 4 * 3600.0
STACK_S = 480.0                 # one stack's time, for the cap
# Arms and nooks both alternate, and neither arm always goes first.
BLOCK = (("dev", 8), ("branch", 8), ("branch", 0), ("dev", 0))
VERB = re.compile(r"verb target=(-?[\d.]+) final=(-?[\d.]+) in ([\d.]+)s")
LINED = re.compile(r"REVERSE lined up: (\w+) (\d+) deg")
CLAMP = re.compile(r"reverse clamped: ([\d.]+)cm <= ([\d.]+)cm \((\w+)\)")
REFUSED = re.compile(r"Blocked REVERSE: .*")


def let_go_probe():
    import brain.dock as docking
    from control.remote_robot import RemoteRobot
    from robot.safety import SafetyController
    try:
        robot = RemoteRobot(os.environ["PICAR_ROBOT_URL"])
        s = SafetyController(robot, min_distance_cm=5.0, self_box_cm=robot.lidar_self_box_cm())
        f, source = s.forward_clearance()
        return {"forward_cm": f, "forward_source": source, "bar_cm": s.min_distance_cm,
                "turn_room_cm": docking.turn_room_cm(s), "margin_cm": docking.TURN_MARGIN_CM,
                "wedged": docking.wedged(s)}
    except Exception as e:  # noqa: BLE001 -- a log line, never the trip's end
        return {"error": repr(e)[:300]}


def one(k, out_dir):
    here = Path.cwd()
    sys.path[:0] = [str(here), str(here / "evaluations" / "tight-home-3228c")]
    import run_nooks as rn
    real, probe = rn.drive_in, {}

    def drive_in(*a):
        out = real(*a)
        probe.update(let_go_probe())
        return out
    rn.drive_in = drive_in
    try:
        rec = rn.one(k, *rn.nooks(max(k, 9) + 1)[k], out_dir)
    finally:
        rn.dx._kill_ports()
    rec["let_go_probe"] = probe
    (out_dir / f"nook-{k}.json").write_text(json.dumps(rec, indent=1, default=str))


def stack_s(d):
    """A stack's own seconds: from its run directory's stamp to its record."""
    p = next(iter(d.glob("nook-*.json")), None)
    if p is None:
        return STACK_S
    began = datetime.strptime(Path(json.loads(p.read_text())["run_dir"]).name, "run-%Y%m%d-%H%M%S")
    return p.stat().st_mtime - began.timestamp()


def attempts(out_dir):
    return sorted((d for d in out_dir.iterdir() if d.is_dir()), key=lambda d: d.name)


def run(out_dir, checkouts, per_nook):
    out_dir.mkdir(parents=True, exist_ok=True)
    for turn in range(per_nook):
        for arm, k in (BLOCK if turn % 2 == 0 else BLOCK[::-1]):
            n = 0
            while True:
                n += 1
                d = out_dir / f"t{turn}-{arm}-n{k}-a{n}"
                if not d.exists():
                    used = sum(map(stack_s, attempts(out_dir)))
                    if used + STACK_S > CAP_S:
                        print(f"cap: {used / 3600:.2f} h of stacks; stopped before {d.name}", flush=True)
                        return
                    d.mkdir()
                    subprocess.run([sys.executable, "-W", "ignore", str(Path(__file__).resolve()),
                                    "--one", str(k), str(d)], cwd=checkouts[arm])
                p = d / f"nook-{k}.json"
                if p.exists() and json.loads(p.read_text())["valid"]:
                    break


def first_reverse(rec):
    """What the first REVERSE after let-go did, from the server's log."""
    log = Path(rec["run_dir"], "explore_robot.log")
    out = {"lined_up": None, "backed_cm": None, "s": None, "stopped_at": None, "refused": None}
    for ln in log.read_text(errors="replace").splitlines():
        try:
            if float(ln.split(" ", 1)[0]) < rec["let_go_wall"]:
                continue
        except ValueError:
            continue
        if m := LINED.search(ln):
            out["lined_up"] = f"{m[1]} {m[2]}"
        elif m := CLAMP.search(ln):
            out["stopped_at"] = [float(m[1]), float(m[2]), m[3]]
        elif m := REFUSED.search(ln):
            out["refused"] = m[0][:200]
            break
        elif (m := VERB.search(ln)) and abs(abs(float(m[1])) - 0.3) < 1e-6:   # a move, not a turn
            out["backed_cm"], out["s"] = round(-100 * float(m[2]), 1), float(m[3])
            if abs(float(m[2])) >= 0.02:
                break
    if out["backed_cm"] and not out["lined_up"] and out["stopped_at"]:
        out["straight_room_cm"] = round(out["backed_cm"] + out["stopped_at"][0], 1)
    return out


def score(out_dir, dest):
    rows = []
    for d in attempts(out_dir):
        turn, arm, nook, attempt = d.name.split("-")
        p = d / f"{nook.replace('n', 'nook-')}.json"
        row = {"trip": d.name, "arm": arm, "nook": int(nook[1:]), "attempt": int(attempt[1:])}
        if not p.exists():
            rows.append({**row, "valid": False, "invalid_why": "no record"})
            continue
        rec = json.loads(p.read_text())
        ret = (rec.get("status") or {}).get("return") or {}
        c, at = rec["centre"], rec["let_go_truth"]
        brain = Path(rec["run_dir"], "explore_brain.log").read_text(errors="replace")
        robot = Path(rec["run_dir"], "explore_robot.log").read_text(errors="replace")
        rows.append({**row, "valid": rec["valid"], "invalid_why": rec.get("invalid_why"),
                     "git": rec["health"].get("identity", {}).get("git_revision"),
                     "return": ret.get("state"), "reason": ret.get("reason"), "escapes": ret.get("escapes"),
                     "trip_s": ret.get("elapsed_s"), "end_err_m": rec["end_err_m"],
                     "from_centre_m": round(math.hypot(c[0] - at[0], c[1] - at[1]), 3),
                     "x_off_mm": round(1000 * (at[0] - c[0]), 1), "heading_deg": at[2],
                     "let_go": rec["let_go_probe"],
                     "first_reverse": first_reverse(rec) if rec["valid"] else None,
                     "timeouts": sum("POST /action failed" in x and "timed out" in x
                                     for x in brain.splitlines()),
                     "out_of_time": sum("out of time before its back-out" in x or "cut by time" in x
                                        for x in robot.splitlines()),
                     "run_dir": Path(rec["run_dir"]).name, "stack_s": round(stack_s(d))})
    table = {}
    for arm in ("dev", "branch"):
        for k in (8, 0):
            v = [r for r in rows if r["arm"] == arm and r["nook"] == k]
            good = [r for r in v if r["valid"]]
            table[f"{arm} nook {k}"] = {"valid": len(good), "docked": sum(r["return"] == "docked" for r in good),
                                        "invalid": len(v) - len(good)}
    docked = {arm: sum(table[f"{arm} nook {k}"]["docked"] for k in (8, 0)) for arm in ("dev", "branch")}
    valid = {arm: sum(table[f"{arm} nook {k}"]["valid"] for k in (8, 0)) for arm in ("dev", "branch")}
    total = {"table": table, "docked": docked, "valid": valid, "complete": min(valid.values()) >= 10,
             "branch_behind_by": docked["dev"] - docked["branch"], "scored": time.strftime("%F %T")}
    Path(dest).write_text(json.dumps({"total": total, "trips": rows}, indent=1))
    print(json.dumps(total, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "--one":
        one(int(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1] == "--score":
        score(Path(sys.argv[2]), sys.argv[3])
    else:
        run(Path(sys.argv[1]).resolve(), {"branch": sys.argv[2], "dev": sys.argv[3]},
            int(sys.argv[4]) if len(sys.argv) > 4 else 5)
