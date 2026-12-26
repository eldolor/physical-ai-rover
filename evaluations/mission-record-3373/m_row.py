# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.M: one run's row (counts only), printed by m_board.sh on the board.

    python3 m_row.py <run> <pair> <policy> <arm> <exit> <checkout> <out dir>

Standard library only: a copy runs outside both checkouts."""

import datetime
import json
import re
import statistics
import sys
from pathlib import Path

MIN_TICKS = 100     # the rule's floor for a p90
KEEP = ("window_s", "oom_events", "mem_min_mb", "wheel_moving_ticks", "wheel_late_ticks",
        "perception_fps", "perception_frames", "perception_p50_ms", "perception_p90_ms",
        "robot_health", "brain_health")


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def record(tree: Path, end: dict) -> dict:
    """The mission's own record: its size, and which steps hold the reads."""
    said = (end.get("record") or {}).get("dir")     # from the checkout, where the brain runs
    d = tree / (said or "")
    if not said or not d.is_dir():
        return {"record": None}
    meta = load(d / "meta.json")
    rows = []
    trace = d / "trace.jsonl"
    for line in trace.read_text().splitlines() if trace.exists() else []:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass                                    # a killed writer's last line
    steps = [r for r in rows if r.get("kind") == "step"]
    size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    took = meta.get("elapsed_s")
    return {"record": "kept" if meta.get("unfinished") is False else "unfinished",
            "revision": (meta.get("identity") or {}).get("git_revision"),
            "dirty": (meta.get("identity") or {}).get("dirty"),
            "steps": len(steps), "steps_with_inputs": sum("inputs" in r for r in steps),
            "frames": len(list(d.glob("frame-*.jpg"))),
            "maps_read": len(list((d / "sensors").glob("read-*.json"))),
            "frames_failed": meta.get("frames_failed"), "rows_dropped": meta.get("rows_dropped"),
            "dir_bytes": size, "elapsed_s": took,
            "mb_per_min": round(size / 1e6 / (took / 60), 3) if took else None}


def hardware(out: Path) -> dict:
    """tegrastats, a line a second from the stack's start to the mission's end."""
    try:
        text = (out / "tegrastats.log").read_text()
    except OSError:
        return {}
    gpu = [int(v) for v in re.findall(r"GR3D_FREQ (\d+)%", text)]
    tj = [float(v) for v in re.findall(r"tj@([\d.]+)C", text)]
    return {"gpu_load_mean_pct": round(statistics.mean(gpu), 1) if gpu else None,
            "tj_max_c": max(tj, default=None)}


def row(run, pair, policy, arm, rc, tree, out) -> dict:
    summary, end = load(Path(out) / "summary.json"), load(Path(out) / "mission_end.json")
    ticks = end.get("tick_time_s") or {}
    why = [w for bad, w in (
        (int(rc) != 0, f"exit {rc}"), (not summary.get("valid"), "the harness's rule"),
        ((ticks.get("n") or 0) < MIN_TICKS, f"under {MIN_TICKS} tick times")) if bad]
    return {"run": run, "pair": int(pair), "policy": policy, "arm": arm, "event": "ended",
            "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "rc": int(rc), "valid": not why, "why": why, "outcome": end.get("outcome"),
            "ticks": end.get("ticks"), "tick_time_s": end.get("tick_time_s"),
            **{k: summary.get(k) for k in KEEP}, **record(Path(tree), end), **hardware(Path(out))}


if __name__ == "__main__":
    print(json.dumps(row(*sys.argv[1:8])))
