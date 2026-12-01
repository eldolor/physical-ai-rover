# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-latency-3272/board_3272.py

3.272.A's board run, on the desktop:

    python evaluations/vlm-latency-3272/board_3272.py lat [--wait] [--sha REV]
    python evaluations/vlm-latency-3272/board_3272.py score <out>

`lat` takes the exclusive desktop lock and the board lock (3.136's
`boardrun.locked`), then 3.136's `board_run` (snapshot, this commit at
~/bench-3272, the lease, the twin's units stopped, telemetry, restore and
the as-found check) around `lat_p7.sh`. The record lands in
`board/lat-<stamp>/` here: 3.136's `record.json`, the bench's `board/`, and
`summary.json` (3.136's `lat_score` for P7 and validity, plus
`score_3272`'s breakdown).
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAT_DIR = HERE.parent / "jetson-perf-3136"
sys.path.insert(0, str(LAT_DIR))
sys.path.insert(0, str(HERE))

import boardrun as br  # noqa: E402

PY = sys.executable
BENCH = "bench-3272"
LAT_ARGS = ("--p7", "20", "--p6", "0", "--p5", "0")


def summarise(out: Path, rec: dict) -> dict:
    import lat_score
    import score_3272
    s = lat_score.score(out / "board")
    summary = {"P7": s["P7"], "validity": s["validity"], "breakdown": score_3272.score(out / "board"),
               "record": {k: rec.get(k) for k in ("sha", "cmd_exit", "cmd_s", "left_as_found",
                                                  "as_found_differences", "lease", "desktop_load")}}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def lat_inner(a) -> int:
    from run import board_run
    out = Path(a.out)
    args = " ".join(shlex.quote(x) for x in LAT_ARGS)
    rec = board_run("lat3272", f"bash evaluations/vlm-latency-3272/lat_p7.sh $OUT {args}", out,
                    sha=a.sha, allow_sudo=True, stop_twin=True, bench_dir=BENCH)
    rec["desktop_lock"] = "exclusive"
    (out / "record.json").write_text(json.dumps(rec, indent=1))
    summary = summarise(out, rec)
    print(json.dumps({k: v for k, v in summary.items() if k != "validity"}, indent=1)[:6000])
    return 0 if rec.get("cmd_exit") == 0 and rec.get("left_as_found") else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("lat", "_lat"):
        t = sub.add_parser(name)
        t.add_argument("--sha", default="HEAD")
        t.add_argument("--out", default=None)
        t.add_argument("--wait", action="store_true", help="wait for the desktop lock")
    sc = sub.add_parser("score")
    sc.add_argument("out")
    a = ap.parse_args(argv)
    if a.cmd == "lat":
        sha = subprocess.run(["git", "rev-parse", a.sha], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
        out = a.out or str(HERE / "board" / f"lat-{time.strftime('%Y%m%d-%H%M')}")
        return br.locked([PY, str(Path(__file__).resolve()), "_lat", "--sha", sha, "--out", out],
                         "3.272.A P7 breakdown", desktop_mode="exclusive", desktop_wait=a.wait)
    if a.cmd == "_lat":
        return lat_inner(a)
    out = Path(a.out)
    rec = json.loads((out / "record.json").read_text()) if (out / "record.json").exists() else {}
    print(json.dumps(summarise(out, rec), indent=1)[:12000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
