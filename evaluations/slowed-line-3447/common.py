# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/slowed-line-3447/common.py -- 3.447.B's harness, the shared part
(`docs/plans/ros-alignment/3.447-slowed-move-keeps-line.md`, Criteria).

**Two arms from fixed commits.** `robot/safety.py` is the only product file
3.447 changes, so an arm is that file's text at a commit, loaded with
`git show`: `dev` at `DEV_SHA` (B's base) and `fix` at `$PICAR_3447_FIX` (a
commit; `worktree` reads the file on disk, for trials only and never for a
counted run). `check_arms()` refuses to run when any other file the runs
load differs between the two commits, or from what is checked out.

**The clock.** `hold()` plays one held `/wheels` command as
`robot/server.py` does: a post is vetted as a new command (`revet=False`)
where it lands, and every 50 ms the wheel loop reads the standing speeds
back, vets them with `revet=True`, writes them and moves the body. Posts are
on a millisecond clock with a phase against the loop's, one phase a start.

**Rows** are appended to a JSONL file as each run ends; a run already in the
file is not run again, so a sweep cut short resumes. The file's first line
names the arms and the seed, and a file of other arms or seed is refused.
"""

import hashlib
import importlib.util
import json
import logging
import math
import os
import subprocess
import sys
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)       # refusals are data here

DEV_SHA = "a08eca813"                   # origin/dev merged into the branch: B's base
FIX = os.environ.get("PICAR_3447_FIX", "worktree")
COUNTED_SEED = 3447
LOOP_MS = 50.0
WATCHDOG_MS = 1000.0
HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
# What a run loads besides robot/safety.py: must be the same on both arms.
SHARED = ("robot", "sim", "brain", "control", "world", "bodies", "config", "tests/footprint_sweep.py",
          "tests/ros_verb_sweep.py", "tests/dock_sweep.py", "tests/wedged_bar_sweep.py",
          "tests/tight_home_sweep.py", "tests/drop_sweep.py", "tests/test_explore.py", "tests/__init__.py")


HERE = Path(__file__).resolve().parent
JUDGED = {"full": False}                # `size()` sets it


def _git(*args) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True,
                          text=True).stdout


def sha(arm: str) -> str:
    ref = DEV_SHA if arm == "dev" else FIX
    return ref if ref == "worktree" else _git("rev-parse", "--short=9", ref).strip()


def source(arm: str) -> str:
    ref = sha(arm)
    if ref == "worktree":
        return (ROOT / "robot/safety.py").read_text()
    return _git("show", f"{ref}:robot/safety.py")


def check_arms(seed) -> None:
    fix = sha("fix")
    if seed == COUNTED_SEED and fix == "worktree":
        raise SystemExit("seed 3447 is the counted one: name the fix's commit in PICAR_3447_FIX")
    refs = [sha("dev")] + ([] if fix == "worktree" else [fix])
    for ref in refs:
        other = [f for f in _git("diff", "--name-only", ref, "--", *SHARED).split()
                 if f != "robot/safety.py"]
        if other:
            raise SystemExit(f"files a run loads differ from {ref}: {other}")
    if seed == COUNTED_SEED and _git("status", "--porcelain", "--", *SHARED, str(HERE / "*.py")):
        raise SystemExit("a counted run is of committed files only")


def digest() -> str:
    """The files a run loads besides robot/safety.py, this script included,
    as one short hash. It heads every rows file: rows of an edited harness
    are never mixed with older ones, nor one arm's compared with the other's."""
    out = hashlib.sha256()
    files = _git("ls-files", "--cached", "--others", "--exclude-standard", "--", *SHARED).split("\n")
    for f in [HERE / "common.py", HERE / Path(sys.argv[0]).name, *(ROOT / f for f in sorted(files))]:
        if f == ROOT / "robot/safety.py" and sha("fix") != "worktree":
            continue                             # the arms' own, named by commit
        if f.suffix in (".py", ".yaml", ".json") and f.is_file():
            out.update(f.name.encode() + b"\0" + f.read_bytes())
    return out.hexdigest()[:12]


def load(arm: str):
    """`robot.safety` at the arm's commit, as a module of its own."""
    spec = importlib.util.find_spec("robot.safety")
    module = importlib.util.module_from_spec(spec)
    exec(compile(source(arm), f"{spec.origin}@{sha(arm)}", "exec"), module.__dict__)
    return module


def install(arm: str):
    """Make the arm's module THE `robot.safety` of this process, before
    anything else imports it."""
    if "robot.safety" in sys.modules:
        raise RuntimeError("robot.safety is imported already: install the arm first")
    module = load(arm)
    sys.modules["robot.safety"] = module
    import robot
    robot.safety = module
    return module


def acting(safety, v_read: float) -> bool:
    """Is the memory about to give this re-vet a higher line than the speed
    read back has? (Read before the vet. On `dev` it can be, under a cap.)"""
    m = safety._cap_bar_v
    return bool(m and v_read and m * v_read > 0
                and safety.required_clearance_cm(m) > safety.required_clearance_cm(v_read))


def watch(safety) -> dict:
    """The clearance each vet judged by, kept as it is read (no extra read)."""
    seen = {"cm": None}

    def keep(real):
        def read(*a, **k):
            answer = real(*a, **k)
            seen["cm"] = answer[0]
            return answer
        return read
    safety.forward_clearance = keep(safety.forward_clearance)
    safety.reverse_clearance = keep(safety.reverse_clearance)
    return seen


def hold(robot, safety, v, omega, every, phase, seconds, watchdog=False, on_tick=None) -> dict:
    """One held command. `every` ms between posts, 0: sent once. Returns the
    counts: `act` ticks where the memory gave the higher line, `slowed` and
    `clamped` whether the loop did either, `rest` when it stopped."""
    ws = robot.get_wheel_state()
    radius, track = ws["wheel_radius_m"], ws["track_width_m"]
    half = omega * track / 2.0
    command = ((v - half) / radius, (v + half) / radius)
    out = {"act": 0, "slowed": 0, "clamped": 0, "stopped": False, "ticks": 0, "first": None}
    post, still = 0.0, 0
    for k in range(1, int(seconds * 1000 / LOOP_MS) + 1):
        now = k * LOOP_MS + phase
        while post is not None and post < now:
            left, right, why = safety.vet_wheel_velocity(*command)
            robot.set_wheel_velocity(left, right)
            if out["first"] is None:
                out["first"] = [round((left + right) / 2 * radius, 6), why]
            post = post + every if every else None
        if watchdog and not every and now > WATCHDOG_MS:
            robot.set_wheel_velocity(0.0, 0.0)
        ws = robot.get_wheel_state()
        a, b = ws["left"]["velocity_rad_s"], ws["right"]["velocity_rad_s"]
        if a == 0 and b == 0:
            safety.forget_cap_bar()              # server.py's wheel loop, at rest
            still += 1
            if still > 7:                        # 400 ms: past any post at 300 ms
                out["stopped"] = True
                break
            continue
        still = 0
        read = (a + b) / 2 * radius
        out["act"] += acting(safety, read)
        left, right, why = safety.vet_wheel_velocity(a, b, revet=True)
        if (left, right) != (a, b):
            robot.set_wheel_velocity(left, right)
            out["slowed"] = 1
        out["clamped"] |= bool(why)
        out["ticks"] += 1
        if on_tick:
            on_tick((left + right) / 2 * radius)
        robot.advance(LOOP_MS / 1000.0)
        if on_tick:
            on_tick(None)
    return out


def head_of(seed, arm=None) -> dict:
    head = {"head": True, "seed": seed, "dev": sha("dev"), "fix": sha("fix"), "files": digest()}
    return {**head, "arm": arm} if arm else head


def read_rows(path, seed, arm=None) -> list:
    """A finished file's rows, its first line checked."""
    lines = Path(path).read_text().splitlines()
    if json.loads(lines[0]) != head_of(seed, arm):
        raise SystemExit(f"{path} is of {lines[0]}, not {head_of(seed, arm)}")
    return [json.loads(x) for x in lines[1:]]


def sweep(path, seed, jobs, run, workers, arm=None) -> list:
    """`run(job)` for every job not in `path` yet; rows are written as they
    end. A job is a dict whose `key` names it."""
    path = Path(path)
    head = head_of(seed, arm)
    rows = {}
    if path.exists():
        lines = path.read_text().split("\n")
        if json.loads(lines[0]) != head:
            raise SystemExit(f"{path} is of {lines[0]}, not {head}")
        for i, line in enumerate(lines[1:]):
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:                   # a row cut short by a kill: run it again
                if i != len(lines) - 2:
                    raise
                continue
            rows[r["key"]] = r
        # The same key at another size is another start.
        for j in jobs:
            old = rows.get(j["key"], {})
            moved = [k for k in j if k in old and old[k] != json.loads(json.dumps(j[k]))]
            if moved:
                raise SystemExit(f"{path}: {j['key']} was run with another {moved}: not the same size")
        # A cut last line must not have the next row written onto it.
        whole_ = path.with_name(path.name + ".tmp")
        whole_.write_text("\n".join([lines[0], *map(json.dumps, rows.values())]) + "\n")
        whole_.replace(path)
    else:
        path.write_text(json.dumps(head) + "\n")
    left = [j for j in jobs if j["key"] not in rows]
    if left:
        with get_context("fork").Pool(workers) as pool, open(path, "a") as f:
            for r in pool.imap_unordered(run, left, chunksize=1):
                rows[r["key"]] = r
                f.write(json.dumps(r) + "\n")
                f.flush()
    return [rows[j["key"]] for j in jobs]


def line_cm(stop, v) -> float:
    """The line of a move asked at `v`, worked out here and not asked of the
    controller. To 0.1 cm, as `required_clearance_cm()` rounds it."""
    return max(stop, round(3.0 + 100.0 * (0.25 * abs(v) + v * v), 1))


def whole(rows, expected) -> None:
    """No verdict on a set with runs missing: an empty one would meet every
    "0" bar."""
    if len(rows) != expected or not rows:
        raise SystemExit(f"{len(rows)} runs of {expected}: no bar is judged")


def size(seed, full) -> None:
    """The counted seed is run at the counted size only, and nothing else is
    judged: a trial's lines say so, at any size."""
    if seed == COUNTED_SEED and not full:
        raise SystemExit("seed 3447 is run at the counted size only")
    JUDGED["full"] = seed == COUNTED_SEED


def verdict(bar, what, ok, detail) -> bool:
    word = ("met   " if ok else "FAILED") if JUDGED["full"] else ("trial, holds " if ok else "trial, MISSES")
    print(f"bar {bar} {word} {what}: {detail}", flush=True)
    return ok
