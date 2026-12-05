# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (harness 3.338.B): the recorded run for ONE engine, untimed.
A1's run_all pattern: one test per subprocess, in the engine's own venv
(R1I's .engines/venv-<engine>, common.engine_python), the machine's load
recorded before and after, and a failure written beside a good result as
<test>-<variant>.error.json, never over it.

    python3 run_r1.py <engine> [--tests pivot,H1,...] [--variants point,...]
                      [--quick] [--points plausible|all|ID,...] [--results DIR]
                      [--plan a13]      # amendment 13's run set (3.338): scenes and hold
                      [--shard i/n]     # with --plan a13: scenes only, units k % n == i
                                        # to <test>-<variant>.s<i>of<n>.shard (3.338.G);
    then: python3 protocol.py merge-shards --out <test>-<variant>.json <the n .shard files>
    python3 run_r1.py <engine> --timed ...     # the timed-runs worker's timed.py

Results: R1/results/<engine>/<test>-<variant>.json (schema.json). The pivot
narrowing runs first: every scene reads its plausible points (3.332: "The
pivot narrows P before any J is judged"). Nothing here is a timed number:
3.332 takes every timed number one engine at a time on a quiet container,
which is timed.py's job.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
import scenes as S  # noqa: E402

TESTS = ["pivot", *S.SCENES, "hold", "hash", "e1", "e1b", "e5", "e7", "e8"]
TIMEOUT_S = 12 * 3600


def python_for(engine: str) -> str:
    return sys.executable if engine == "fake" else str(C.engine_python(engine))


def variants(engine: str) -> dict:
    """The adapter's variants and abilities, asked in its own venv."""
    try:
        p = subprocess.run([python_for(engine), str(HERE / "protocol.py"), engine, "variants"],
                           cwd=HERE, capture_output=True, text=True, check=True)
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError) as e:
        err = getattr(e, "stderr", "") or str(e)
        raise SystemExit(f"{engine}: its adapter did not load in {python_for(engine)} "
                         f"(R1I's setup.sh installs it):\n{err[-2000:]}")


def shard_path(results: Path, engine: str, test: str, variant: str, i: int, n: int) -> Path:
    """A shard's file: not .json, so the page never reads it as a record."""
    return results / engine / f"{test}-{variant}.s{i}of{n}.shard"


def run(engine: str, test: str, variant: str, results: Path, extra=(), out=None) -> dict:
    out = out or results / engine / f"{test}-{variant}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, R1_RESULTS=str(results))
    load0 = os.getloadavg()
    t0 = time.time()
    try:
        p = subprocess.run([python_for(engine), str(HERE / "protocol.py"), engine, test,
                            "--variant", variant, "--out", str(out), *extra], cwd=HERE,
                           capture_output=True, text=True, timeout=TIMEOUT_S, env=env)
    except subprocess.TimeoutExpired:
        p = subprocess.CompletedProcess([], 1, "", f"timed out after {TIMEOUT_S} s")
    err = out.with_name(out.stem + ".error.json")
    res = None
    if p.returncode == 0:
        try:
            res = json.loads(out.read_text())
        except (OSError, ValueError) as e:
            p = subprocess.CompletedProcess(p.args, 1, p.stdout, f"{p.stderr}\nno record: {e}")
    if res is None:
        # never over a good result: the failure goes beside it, and says that
        # the result beside it (if any) is from an earlier run
        res = {"test": test, "engine": engine, "variant": variant,
               "error": p.stderr[-3000:] or p.stdout[-3000:], "pass": False,
               "earlier_result_kept": out.exists()}
        target = err
    else:
        target = out
        if err.exists():
            err.unlink()
    res["load_before"] = list(load0)
    res["load_after"] = list(os.getloadavg())
    res["run_wall_s"] = time.time() - t0
    target.write_text(json.dumps(res) + "\n")
    print(f"{engine:8} {variant:12} {test:6} pass={res.get('pass', '--')} "
          f"{res['run_wall_s']:.0f}s load {load0[0]:.1f}->{res['load_after'][0]:.1f}"
          + (f"  ERROR {res['error'][-200:]!r}" if "error" in res else ""), flush=True)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("engine", choices=C.ENGINES + ("fake",))
    ap.add_argument("--tests")
    ap.add_argument("--variants")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--points")
    ap.add_argument("--shard", help="i/n with --plan a13, scenes only (3.338.G)")
    ap.add_argument("--plan", choices=("frozen", "a13"), default="frozen",
                    help="a13: amendment 13's fixed run set for the scenes and hold, from the "
                         "committed subset-<variant>.json (refused with --quick or --points)")
    ap.add_argument("--results", default=str(C.ROUND_DIR / "results"))
    ap.add_argument("--timed", action="store_true",
                    help="hand over to harness/timed.py (the timed-runs worker's)")
    a, rest = ap.parse_known_args(argv)
    if a.timed:
        try:
            import timed  # noqa: F401  (the timed-runs worker's module)
        except ImportError:
            ap.error("--timed: harness/timed.py is not on this branch; timed numbers are the "
                     "timed-runs worker's, one engine at a time on a quiet container (3.332)")
        return int(timed.main([a.engine, *rest]) or 0)
    if rest:
        ap.error(f"unrecognised arguments: {' '.join(rest)}")
    info = variants(a.engine)
    vs = a.variants.split(",") if a.variants else info["variants"]
    unknown = [v for v in vs if v not in info["variants"]]
    if unknown:
        ap.error(f"{a.engine} has no variant {unknown} (it has {info['variants']})")
    tests = [t for t in (a.tests or ",".join(TESTS)).split(",") if t]
    bad = [t for t in tests if t not in TESTS]
    if bad:
        ap.error(f"unknown tests {bad}; known: {TESTS}")
    a13 = a.plan == "a13"
    if a13 and (a.quick or a.points):
        ap.error("--plan a13 is refused with --quick or --points: amendment 13 fixes its points "
                 "from the subset file and never rescales seeds (3.338)")
    if a13 and "pivot" in tests:
        if a.tests:                    # named: refused; the default list: left out
            ap.error("--plan a13 never re-runs `pivot`: a new pivot record changes the sha256 "
                     "the committed subset is fixed on (amendment 13)")
        tests = [t for t in tests if t != "pivot"]
    shard = None
    if a.shard:
        try:
            shard = tuple(int(x) for x in a.shard.split("/"))
        except ValueError:
            shard = ()
        if len(shard) != 2 or not 0 <= shard[0] < shard[1]:
            ap.error(f"--shard {a.shard!r}: want i/n with 0 <= i < n")
        if not a13 or not a.tests or any(t not in S.SCENES for t in tests):
            ap.error("--shard needs --plan a13 and --tests naming scenes only (3.338.G)")
    extra = (["--quick"] if a.quick else []) + ["--points", a.points or "plausible"]
    failed = 0
    for v in vs:
        for t in tests:
            if t == "pivot":
                ex = ["--quick"] if a.quick else []
            elif a13 and (t in S.SCENES or t == "hold"):
                ex = ["--plan", "a13"]
            elif t in S.SCENES or t == "hold":
                ex = extra
            else:
                ex = ["--quick"] if a.quick else []
            out = None
            if shard:
                ex = ex + ["--shard", f"{shard[0]}/{shard[1]}"]
                out = shard_path(Path(a.results), a.engine, t, v, *shard)
            res = run(a.engine, t, v, Path(a.results), ex, out=out)
            failed += "error" in res
            if t == "pivot" and "error" in res:
                # never judge scenes on an older narrowing (3.332: the pivot narrows P first)
                print(f"{a.engine} {v}: pivot failed; its scenes are not run", flush=True)
                break
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
