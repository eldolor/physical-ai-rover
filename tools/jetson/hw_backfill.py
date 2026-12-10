# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/jetson/hw_backfill.py -- 3.367.E: rebuild metrics rollups (3.366's
format) for runs that happened before `picar-metrics` existed, from what
those runs left behind. Every rollup it writes says so: `source:
"reconstructed"` and a `provenance` naming each input file by name and
sha256, so the Lab's Board health tab can label it and nobody reads it as
the logger's measurement.

Inputs (copies off the board; nothing here touches the board):

* `--missions DIR`: one folder per mission (`<mission id>/report.json`,
  `debrief.json`, as the brain saves them under `recordings/what-i-saw/`).
  The mission's start is its id's UTC time; its end is the report's
  `ended`; its outcome and target are the report's.
* `--frames FILE...`: the robot server's motor-board frame logs
  (`robot/frame_log.py`, 3.331.B; the rows are `robot/board_http.py`'s).
  Per mission, the rows inside its window:
  - `robot.link.wheel_queued`: `tx` wheel rows, written when a command is
    queued, before a newer one may replace it unsent (review: never call
    these "sent");
  - `robot.link.wheel_delivered`: `dl` rows of kind `wheel`, not a repeat,
    with no error: distinct wheel commands the board answered;
  - `robot.link.stale_stops`: wheel commands queued as a stop because the
    command route was stale (`refused`);
  - `robot.link.send_errors`: `dl` rows with an error, of any kind,
    retries and re-asserts included: failed send attempts, not commands;
  - `robot.link.cmd_rtt`: sent to answered, for the delivered wheel
    commands above;
  - `robot.link.rx_gap`: the time between two lines read off the board,
    within one file (a robot server restart between files is not a gap).
  `frame_coverage` is the share of the window with a row within
  `COVER_GAP_S` (any file), so a hole or a file stopped at its size cap
  shows.
* `--tegrastats FILE`: a `tegrastats` log (local time, `--tz`). One day
  part (`--day-part`, default 900, so it never takes the logger's own part
  numbers) of the UTC day it falls in: temperatures, rails, CPU and GPU
  load, swap, and RAM used as `mem.ram_used` (the logger's `mem.available`
  is MemAvailable, a different quantity).
* `--spot FILE`: single readings taken by hand (JSON list of
  `{"wall", "metrics": {name: [value, unit]}, "source"}`), each added to
  the mission whose window holds it, with n = 1.

Counts are stored as one value (lo = hi = mean, n = 1): a count over a
mission, not a sampled counter, so `rise` is 0 and the late-ticks rule
never reads them.

    python -m tools.jetson.hw_backfill --missions M --frames F1 F2 \\
        --tegrastats T.log --spot spot.json --out OUT
"""

from __future__ import annotations

import argparse
import bisect
import datetime as dt
import hashlib
import json
import os
import re
import sys
from typing import Optional
from zoneinfo import ZoneInfo

MISSION_RE = re.compile(r"^(\d{8})t(\d{6})(?:\.(\d+))?z-", re.IGNORECASE)
COVER_GAP_S = 2.0       # rows further apart than this leave the time between them uncovered
SOURCE = "reconstructed"


def sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def mission_start(mid: str) -> Optional[float]:
    m = MISSION_RE.match(mid)
    if not m:
        return None
    t = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    frac = float("0." + m.group(3)) if m.group(3) else 0.0
    return t.timestamp() + frac


class Marks:
    """lo/hi with their times, a mean and a count: one metric's marks."""

    def __init__(self, unit: str):
        self.unit, self.lo, self.hi, self.lo_at, self.hi_at, self.sum, self.n = unit, None, None, None, None, 0.0, 0

    def add(self, v: float, at: float):
        if self.lo is None or v < self.lo:
            self.lo, self.lo_at = v, at
        if self.hi is None or v > self.hi:
            self.hi, self.hi_at = v, at
        self.sum += v
        self.n += 1

    def out(self) -> Optional[dict]:
        if not self.n:
            return None
        return {"unit": self.unit, "lo": round(self.lo, 3), "lo_at": round(self.lo_at, 3),
                "hi": round(self.hi, 3), "hi_at": round(self.hi_at, 3),
                "mean": round(self.sum / self.n, 3), "n": self.n}


def count(value: int, at: float) -> dict:
    return {"unit": "count", "lo": value, "lo_at": round(at, 3), "hi": value,
            "hi_at": round(at, 3), "mean": value, "n": 1}


def read_frames(paths: list) -> list:
    """[(path, rows)] with each file's rows as parsed dicts, in file order."""
    out = []
    for p in paths:
        rows = []
        with open(p) as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("wall"), (int, float)):
                    rows.append(row)
        rows.sort(key=lambda r: r["wall"])
        out.append((p, rows, [r["wall"] for r in rows]))
    return out


def _window(rows: list, walls: list, start: float, end: float) -> list:
    return rows[bisect.bisect_left(walls, start):bisect.bisect_right(walls, end)]


def coverage(walls: list, start: float, end: float) -> float:
    """The share of [start, end] within COVER_GAP_S of some row."""
    if end <= start:
        return 0.0
    covered, edge = 0.0, start
    for w in walls:
        if w < start - COVER_GAP_S or w > end + COVER_GAP_S:
            continue
        lo, hi = max(edge, w - COVER_GAP_S / 2), min(end, w + COVER_GAP_S / 2)
        if hi > lo:
            covered += hi - lo
            edge = hi
    return round(min(1.0, covered / (end - start)), 4)


def link_metrics(files: list, start: float, end: float):
    """The link metrics of one window, its coverage and the rows used."""
    queued = delivered = stale = errors = 0
    rtt, gap = Marks("ms"), Marks("ms")
    used, all_walls = 0, []
    for _, rows, walls in files:
        prev_rx = None
        for r in _window(rows, walls, start, end):
            w = r["wall"]
            used += 1
            all_walls.append(w)
            d = r.get("dir")
            if d == "tx" and isinstance(r.get("cmd"), dict) and r["cmd"].get("T") == 1:
                queued += 1
                if r.get("refused") is True:
                    stale += 1
            elif d == "dl":
                if r.get("error"):
                    errors += 1
                elif (r.get("kind") == "wheel" and r.get("repeat") is False
                      and isinstance(r.get("answered"), (int, float))
                      and isinstance(r.get("sent"), (int, float))):
                    delivered += 1
                    rtt.add((r["answered"] - r["sent"]) * 1000.0, w)
            elif d == "rx":
                if prev_rx is not None:
                    gap.add((w - prev_rx) * 1000.0, w)
                prev_rx = w
    metrics = {"robot.link.wheel_queued": count(queued, end),
               "robot.link.wheel_delivered": count(delivered, end),
               "robot.link.stale_stops": count(stale, end),
               "robot.link.send_errors": count(errors, end)}
    for name, m in (("robot.link.cmd_rtt", rtt), ("robot.link.rx_gap", gap)):
        if m.out():
            metrics[name] = m.out()
    return metrics, coverage(sorted(all_walls), start, end), used


def missions(mdir: str, files: list, spots: list, frame_prov: list) -> list:
    out = []
    for mid in sorted(os.listdir(mdir)):
        rpath = os.path.join(mdir, mid, "report.json")
        if not os.path.isfile(rpath):
            continue
        with open(rpath) as f:
            report = json.load(f)
        start, end = mission_start(mid), report.get("ended")
        if start is None or not isinstance(end, (int, float)):
            print(f"skipped {mid}: no start in its id or no numeric `ended`", file=sys.stderr)
            continue
        metrics, coverage, used = link_metrics(files, start, end) if files else ({}, 0.0, 0)
        spot_src, spot_marks = [], {}
        for s in spots:
            if start <= s["wall"] <= end:
                for name, (value, unit) in s["metrics"].items():
                    spot_marks.setdefault(name, Marks(unit)).add(float(value), s["wall"])
                spot_src.append(s["source"])
        for name, m in spot_marks.items():
            if name in metrics:
                raise ValueError(f"{mid}: a reading by hand names {name}, which the logs give")
            metrics[name] = m.out()
        out.append({
            "schema": 1, "kind": "mission", "id": mid, "part": 1, "job": report.get("job"),
            "start_wall": round(start, 3), "end_wall": round(end, 3), "rows": used,
            "boot_ids": [], "revisions": [], "metrics": metrics,
            "source": SOURCE, "outcome": report.get("outcome"),
            "provenance": {"report": f"recordings/what-i-saw/{mid}/report.json sha256 {sha(rpath)[:16]}",
                           "frames": frame_prov, "frame_coverage": coverage, "spot": spot_src,
                           "tool": "tools/jetson/hw_backfill.py (3.367.E)"},
        })
    return out


TEG_TIME = re.compile(r"^(\d\d-\d\d-\d{4} \d\d:\d\d:\d\d) ")
TEG = {
    "mem.ram_used": (re.compile(r"RAM (\d+)/\d+MB"), "MB"),
    "mem.swap_used": (re.compile(r"SWAP (\d+)/\d+MB"), "MB"),
    "gpu.load": (re.compile(r"GR3D_FREQ (\d+)%"), "%"),
    "temp.cpu": (re.compile(r"\bcpu@([\d.]+)C"), "C"),
    "temp.gpu": (re.compile(r"\bgpu@([\d.]+)C"), "C"),
    "temp.tj": (re.compile(r"\btj@([\d.]+)C"), "C"),
    "temp.soc0": (re.compile(r"\bsoc0@([\d.]+)C"), "C"),
    "temp.soc1": (re.compile(r"\bsoc1@([\d.]+)C"), "C"),
    "temp.soc2": (re.compile(r"\bsoc2@([\d.]+)C"), "C"),
    "power.VDD_IN": (re.compile(r"VDD_IN (\d+)mW/"), "mW"),
    "power.VDD_CPU_GPU_CV": (re.compile(r"VDD_CPU_GPU_CV (\d+)mW/"), "mW"),
    "power.VDD_SOC": (re.compile(r"VDD_SOC (\d+)mW/"), "mW"),
}
CPU = re.compile(r"CPU \[([^\]]*)\]")


def tegrastats_day(path: str, tz: str, part: int) -> list:
    """One day part per UTC day the log touches."""
    zone = ZoneInfo(tz)
    days: dict = {}
    prev = None
    with open(path) as f:
        for line in f:
            m = TEG_TIME.match(line)
            if not m:
                continue
            local = dt.datetime.strptime(m.group(1), "%m-%d-%Y %H:%M:%S")
            t = local.replace(tzinfo=zone).timestamp()
            if prev is not None and t < prev:
                # The repeated hour after a fall-back: the second pass.
                t = local.replace(tzinfo=zone, fold=1).timestamp()
            prev = t
            day = dt.datetime.fromtimestamp(t, tz=dt.timezone.utc).strftime("%Y%m%d")
            d = days.setdefault(day, {"rows": 0, "start": t, "end": t, "marks": {}})
            d["rows"] += 1
            d["start"], d["end"] = min(d["start"], t), max(d["end"], t)
            for name, (rx, unit) in TEG.items():
                v = rx.search(line)
                if v:
                    d["marks"].setdefault(name, Marks(unit)).add(float(v.group(1)), t)
            c = CPU.search(line)
            if c:
                cores = [(int(a), int(b)) for a, b in re.findall(r"(\d+)%@(\d+)", c.group(1))]
                if cores:
                    d["marks"].setdefault("cpu.busy_avg", Marks("%")).add(sum(a for a, _ in cores) / len(cores), t)
                    d["marks"].setdefault("cpu.busy_max", Marks("%")).add(max(a for a, _ in cores), t)
                    d["marks"].setdefault("cpu.mhz_max", Marks("MHz")).add(max(b for _, b in cores), t)
    out = []
    for day, d in sorted(days.items()):
        out.append({
            "schema": 1, "kind": "day", "id": day, "part": part, "job": None,
            "start_wall": round(d["start"], 3), "end_wall": round(d["end"], 3), "rows": d["rows"],
            "boot_ids": [], "revisions": [],
            "metrics": {k: m.out() for k, m in sorted(d["marks"].items()) if m.out()},
            "source": SOURCE, "outcome": None,
            "provenance": {"tegrastats": f"{os.path.basename(path)} sha256 {sha(path)[:16]}",
                           "tz": tz, "tool": "tools/jetson/hw_backfill.py (3.367.E)"},
        })
    return out


def safe_name(rid: str, part: int) -> str:
    from control.hw_rollup_routes import object_name
    return object_name(rid, part)


def write(out_dir: str, rollups: list, force: bool = False) -> list:
    from control.hw_rollup_routes import HwRollup
    paths = []
    for r in rollups:
        HwRollup.model_validate(r)                 # the route's own check, before anything is written
        sub = os.path.join(out_dir, "metrics-hw-" + r["kind"])
        os.makedirs(sub, exist_ok=True)
        p = os.path.join(sub, safe_name(r["id"], r["part"]))
        if r["kind"] == "day" and os.path.exists(p) and not force:
            with open(p) as f:
                old = (json.load(f).get("provenance") or {}).get("tegrastats")
            if old != (r.get("provenance") or {}).get("tegrastats"):    # a re-run of the same log is fine
                raise FileExistsError(f"{p} holds another log: pass --day-part, or --force")
        with open(p, "w") as f:
            f.write(json.dumps(r, indent=1, sort_keys=True) + "\n")
        paths.append(p)
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--missions")
    ap.add_argument("--frames", nargs="*", default=[])
    ap.add_argument("--tegrastats")
    ap.add_argument("--tz", default="America/Chicago")
    ap.add_argument("--day-part", type=int, default=900)
    ap.add_argument("--spot")
    ap.add_argument("--out", required=True)
    ap.add_argument("--force", action="store_true", help="write over an existing day part")
    a = ap.parse_args(argv)
    files = read_frames(a.frames)
    frame_prov = [f"{os.path.basename(p)} sha256 {sha(p)[:16]}" for p in a.frames]
    spots = []
    if a.spot:
        with open(a.spot) as f:
            spots = json.load(f)
    rollups = []
    if a.missions:
        rollups += missions(a.missions, files, spots, frame_prov)
    if a.tegrastats:
        rollups += tegrastats_day(a.tegrastats, a.tz, a.day_part)
    for p in write(a.out, rollups, force=a.force):
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
