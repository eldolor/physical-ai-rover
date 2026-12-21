# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/ve-p90-3377/split.py -- 3.377.A: a local VLM round trip split
into its queue wait and its own service time.

The runtime serves one request at a time (`service/local_vlm/driver.py`'s
lock). So a call that starts while another client's call is still out waits
until that one ends; the rest is its own. `wait` is read from the two
clients' stamps, on one clock.

    python evaluations/ve-p90-3377/split.py records   # 3.136.B's windows on JetPack 6.2.1

3.136's bench stamped only the P8 stretch's end, not each call, so its calls
are laid back to back from that stamp; the unknown gap between the last call
and the stamp (0-1 s) is the one that gives the own times the least spread.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[2]
BOARD_3136 = ROOT / "evaluations/jetson-perf-3136/board"
GAP_S = 0.0015              # between two of the bench's calls


def pct(a: Sequence[float], q: float) -> float:
    a = sorted(a)
    return a[max(0, math.ceil(len(a) * q / 100) - 1)] if a else float("nan")


def rows(path: Path) -> list:
    """A JSON-lines file; a line cut short by a killed writer is skipped."""
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def split(calls: Sequence[tuple], others: Sequence[tuple]) -> list:
    """`(wait, own)` in seconds for each `(t0, t1)` in `calls`. The wait ends
    at the latest end, inside the call, of an `others` call already out when
    it started. (Two clients: at most one is ahead.)"""
    out = []
    for a, c in calls:
        w = max([y - a for x, y in others if x < a < y < c], default=0.0)
        out.append((w, c - a - w))
    return out


def lay_back(ms: Sequence[float], end: float, others: Sequence[tuple]) -> tuple:
    """The bench's calls placed on the clock from their durations alone."""
    best = None
    for k in range(51):
        t, iv = end - 0.02 * k, []
        for d in reversed(ms):
            iv.append((t - d / 1e3, t))
            t -= d / 1e3 + GAP_S
        iv.reverse()
        sd = statistics.pstdev(o for _, o in split(iv, others))
        if best is None or sd < best[0]:
            best = (sd, 0.02 * k, iv)
    return best


def summary(sp: Sequence[tuple]) -> dict:
    w, o = [x[0] for x in sp], [x[1] for x in sp]
    t = [a + b for a, b in sp]
    return {"n": len(sp), "round_p50": round(pct(t, 50), 3), "round_p90": round(pct(t, 90), 3),
            "waited": sum(x > 0 for x in w), "wait_p50": round(pct(w, 50), 3),
            "wait_p90": round(pct(w, 90), 3), "own_p50": round(pct(o, 50), 3),
            "own_p90": round(pct(o, 90), 3)}


def window(board: Path) -> dict:
    """One steady.sh window's P8 stretch, split."""
    ms = [r["ms"] for r in json.loads((board / "vlm.json").read_text())["records"]]
    s, e = (float((board / f).read_text()) for f in ("p8_start", "p8_end"))
    mission = [(r["t0"], r["t1"]) for r in rows(board / "shim.jsonl") if r["k"] == "vlm"]
    inside = [x for x in mission if x[1] > s and x[0] < e]
    sd, gap, iv = lay_back(ms, e, inside)
    got = summary(split(iv, inside)) | {"own_sd": round(sd, 3), "end_gap_s": round(gap, 2)}
    free = [b - a for (a, b), (w, _) in zip(iv, split(iv, inside)) if w == 0]
    got |= {"not_waited_p90": round(pct(free, 90), 3), "mission_calls": len(inside),
            "mission_call_p50_outside": round(pct([y - x for x, y in mission if y <= s or x >= e], 50), 3)}
    return got | telemetry(rows(board / "telemetry/sysfs.jsonl"), [(s, e)])


def telemetry(tele: Sequence[dict], spans: Sequence[tuple]) -> dict:
    """Clocks, heat and memory inside `spans`. The sampler writes null for a
    read that failed: each figure is over the reads that worked. The cap is
    the lowest seen, so a cap that throttling lowers shows."""
    ts = [r for r in tele if any(a <= r["t"] <= b for a, b in spans)]
    gpu = [r["gpu_hz"] for r in ts if r.get("gpu_hz") and None not in r["gpu_hz"]]
    tj = [t for r in ts if (t := (r.get("temps") or {}).get("tj-thermal")) is not None]
    mem = [r["mem_mb"] for r in ts if r.get("mem_mb") is not None]
    return {"tele_n": len(ts), "gpu_n": len(gpu), "gpu_below_cap": sum(a < b for a, b in gpu),
            "gpu_cap_mhz": min((b for _, b in gpu), default=0) / 1e6 or None,
            "tj_max_c": max(tj) / 1e3 if tj else None, "mem_min_mb": min(mem, default=None)}


def main(argv) -> int:
    if argv[1:] != ["records"]:
        print(__doc__)
        return 2
    out = {}
    for run in sorted(BOARD_3136.glob("run*")):
        b = run / "board"
        if all((b / f).exists() for f in ("vlm.json", "shim.jsonl", "p8_start", "p8_end")):
            out[run.name] = window(b)
            print(run.name, json.dumps(out[run.name]))
    (Path(__file__).parent / "records-621.json").write_text(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
