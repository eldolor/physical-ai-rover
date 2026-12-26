# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/ve-p90-3377/run.py -- 3.377.A on the desktop, over 3.136's
`board_run` (the snapshot, the lease, the restore and its check).

    python evaluations/ve-p90-3377/run.py arms            # quiet / perc / queue / both, and the phases
    python evaluations/ve-p90-3377/run.py steady          # 3.136.B's own window (P8 as it is defined)
    python evaluations/ve-p90-3377/run.py score <out>     # score an `arms` run again
    python evaluations/ve-p90-3377/run.py score-steady <out>

Nothing is measured on the desktop, so it takes the board lock alone
(3.136's amendment 10).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "evaluations/jetson-perf-3136"), str(ROOT)]

import split as sp  # noqa: E402

BENCH_DIR = "bench-3377"
# 3.385.D's retry: VE exported and built with Edge-LLM v0.12.1 on JetPack 7.2.1.
ENGINES = "$HOME/bench-385D2/VE/engines"
EDGELLM = "$HOME/bench-385D/ell121"
OLD = ROOT / "evaluations/jetpack-385/D/retry2/TVE121b-299.json"


def med(a):
    a = [x for x in a if x is not None]
    return round(statistics.median(a), 3) if a else None


def score_phases(rows: list) -> dict:
    """Per load and size: the encoder is what a cached ask saves before the
    first token, paired by frame."""
    out = {}
    for load in ("quiet", "perc"):
        for size in ("640x480", "320x200"):
            got = [r for r in rows if r["load"] == load and r["size"] == size]
            miss = {r["i"]: r for r in got if not r["cached"] and r["decision_s"]}
            hit = {r["i"]: r for r in got if r["cached"] and r["decision_s"]}
            both = sorted(set(miss) & set(hit))
            if not both:
                continue
            enc = [miss[i]["first_s"] - hit[i]["first_s"] for i in both]
            out[f"{load} {size}"] = {
                "n": len(both), "decision_p50": med(miss[i]["decision_s"] for i in both),
                "decision_p90": round(sp.pct([miss[i]["decision_s"] for i in both], 90), 3),
                "encoder_p50": med(enc), "encoder_p90": round(sp.pct(enc, 90), 3),
                "encoder_share_p50": med(e / miss[i]["decision_s"] for e, i in zip(enc, both)),
                "prefill_p50": med(hit[i]["first_s"] for i in both),
                "decode_p50": med(miss[i]["decision_s"] - miss[i]["first_s"] for i in both),
                "tail_p50": med(miss[i]["free_s"] - miss[i]["decision_s"] for i in both),
                "tokens_p50": med(miss[i]["tokens"] for i in both),
                "same_score": sum(abs((miss[i]["score"] or 0) - (hit[i]["score"] or 0)) <= 0.01 for i in both)}
    return out


def score_arms(board: Path) -> dict:
    rows = sp.rows(board / "arms.jsonl")
    old = {f"{r['walk']}/{r['frame']}": r["score"] for r in json.loads(OLD.read_text())["records"]}
    tele = sp.rows(board / "telemetry/sysfs.jsonl")
    perc = [(r["t0"], r["t1"]) for r in sp.rows(board / "perc.jsonl")]
    out = {}
    for arm in ("quiet", "perc", "queue", "both"):
        b = [r for r in rows if r["arm"] == arm and r["who"] == "bench"]
        m = [r for r in rows if r["arm"] == arm and r["who"] == "mission"]
        if not b:
            continue
        got = sp.summary(sp.split([(r["t0"], r["t1"]) for r in b], [(r["t0"], r["t1"]) for r in m]))
        spans = [(min(r["t0"] for r in b if r["block"] == k), max(r["t1"] for r in b if r["block"] == k))
                 for k in sorted({r["block"] for r in b})]

        def inside(t, spans=spans):
            return any(a <= t <= c for a, c in spans)
        pf = [c - a for a, c in perc if inside(a)]
        got |= {"block_p90": [round(sp.pct([r["t1"] - r["t0"] for r in b if r["block"] == k], 90), 3)
                              for k in sorted({r["block"] for r in b})],
                "unanswered": sum(r["status"] != "answered" for r in b),
                "flips": sum(r["score"] is None or (r["score"] >= 0.5) != ((old[r["frame"]] or 0) >= 0.5)
                             for r in b),
                "off": sum(r["score"] is None or abs(r["score"] - (old[r["frame"]] or 0)) > 0.01 for r in b),
                "mission_calls": len(m), "perception_frames": len(pf),
                "perception_p90_ms": round(1000 * sp.pct(pf, 90)) if pf else None,
                **sp.telemetry(tele, spans)}
        out[arm] = got
    return {"arms": out, "phases": score_phases(sp.rows(board / "phases.jsonl"))}


def run_3136():
    """3.136's run.py, by path: it has this file's name."""
    spec = importlib.util.spec_from_file_location("run3136", ROOT / "evaluations/jetson-perf-3136/run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def score_full(out: Path, rec: dict) -> dict:
    """P8 as defined, its answers against the same engines' own record
    (3.136's scorer compares with the 6.2.1 engines, so its `met` is not
    this window's)."""
    from tools.jetson.bench_local_vlm import compare
    got = sp.window(out / "board")
    ans = compare(json.loads((out / "board/vlm.json").read_text())["records"],
                  json.loads(OLD.read_text())["records"])
    return {"P8": {"p90_s": got["round_p90"], "bar_s": 1.5, "flips": len(ans["flips"]),
                   "off": len(ans["off"]), "missing": len(ans["missing"]),
                   "met": got["round_p90"] <= 1.5 and not ans["flips"] and not ans["missing"]},
            "p8_split": got, "rows_3136": run_3136().score_steady(out, rec)}


def finish(kind: str, out: Path, rec: dict) -> int:
    board = out / "board"
    s = {"oom": [(board / f).read_text().strip() for f in ("oom_start", "oom_end") if (board / f).exists()]}
    guard = (board / "guard.log").read_text().splitlines() if (board / "guard.log").exists() else []
    void = [line for line in guard if "VOID" in line]
    if void or rec.get("cmd_exit") != 0:
        # Not scored: a killed VLM's refused calls are a few ms each.
        s |= {"void": void or [f"the board command ended with {rec.get('cmd_exit')}"]}
    else:
        try:
            s |= score_arms(board) if kind == "arms" else score_full(out, rec)
        except (OSError, KeyError, ValueError) as e:
            s["void"] = [f"not scored: {type(e).__name__}: {e}"]
    if guard:
        s["guard_last"] = guard[-1]
    s["record"] = {k: rec.get(k) for k in ("sha", "cmd_exit", "cmd_s", "left_as_found",
                                           "as_found_differences", "restore_actions", "lease")}
    (out / "summary.json").write_text(json.dumps(s, indent=1) + "\n")
    print(json.dumps(s, indent=1))
    return 0 if "void" not in s and rec.get("left_as_found") else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("cmd", choices=("arms", "steady", "_arms", "_steady", "score", "score-steady"))
    ap.add_argument("out", nargs="?")
    ap.add_argument("--sha", default="HEAD")
    a = ap.parse_args(argv)
    if a.cmd.startswith("score"):
        out = Path(a.out)
        return finish("arms" if a.cmd == "score" else "steady", out,
                      json.loads((out / "record.json").read_text()))
    import boardrun as br
    if not a.cmd.startswith("_"):
        sha = subprocess.run(["git", "rev-parse", a.sha], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
        out = a.out or str(HERE / "board" / f"{a.cmd}-{time.strftime('%Y%m%d-%H%M')}")
        return br.locked([sys.executable, str(Path(__file__).resolve()), f"_{a.cmd}", out, "--sha", sha],
                         f"3.377.A {a.cmd}", desktop_mode="none")
    kind, out = a.cmd[1:], Path(a.out)
    env = f"ENGINES={ENGINES} EDGELLM={EDGELLM}"
    cmd = (f"{env} bash evaluations/ve-p90-3377/arms.sh $OUT" if kind == "arms" else
           f"{env} P2_S=120 WINDOW_S=1080 P1_S=300 bash evaluations/ve-p90-3377/steady_guarded.sh $OUT")
    rec = run_3136().board_run(kind, cmd, out, sha=a.sha, allow_sudo=True, stop_twin=True, bench_dir=BENCH_DIR)
    return finish(kind, out, rec)


if __name__ == "__main__":
    raise SystemExit(main())
