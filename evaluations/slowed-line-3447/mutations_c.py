# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.447.C's bars C1, C2, C3, C8 and C10: its new tests on the fix, on `dev`'s
`robot/safety.py` three times, and with each planted fault, in copies of the tree.

    python evaluations/slowed-line-3447/mutations_c.py <out.json> [clock | wall]

`clock` runs C1 alone, which has no wall clock, four copies at a time. `wall`
runs the server's tests one copy at a time: give it the machine. With neither
word both run. The second part adds to the first's file. `$PICAR_3447_FIX`
names the fix's commit; without it the file on disk is a trial's.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common

common.DEV_SHA = "3edd3d703"
TEST = "tests/test_slowed_line_3447.py"
NOT_COPIED = ("evaluations/", "docs/", "docs-review/")
# part: (its tests, copies at a time, how many tests it must run)
PARTS = {"clock": ("test_c1_", 4, 11), "wall": ("test_c2_ or test_c3_ or test_c10_", 1, 6)}
SCRIPTS = tuple(f"evaluations/slowed-line-3447/{f}.py" for f in ("mutations_c", "common"))
# name: (the fault, the file, the text, what stands in its place)
FAULTS = {
    "restore-out": ("a vet that raises leaves the line it wrote", "robot/safety.py",
                    "            self._cap_bar_v = line\n            raise\n", "            raise\n"),
    "restore-clears": ("a vet that raises forgets the line", "robot/safety.py",
                       "            self._cap_bar_v = line\n            raise\n",
                       "            self._cap_bar_v = None\n            raise\n"),
    "failed-send-stands": ("a send that failed leaves the setpoint", "robot/hardware_robot.py",
                           "            if moving and not sent:\n                with self._lock:\n"
                           "                    self._cmd = (0.0, 0.0)\n",
                           "            if moving and not sent:\n"),
    "stale-stands": ("a write on stale feedback leaves the older setpoint", "robot/hardware_robot.py",
                     "self._cmd = (left_rad_s, right_rad_s) if fresh or not moving else (0.0, 0.0)\n",
                     "self._cmd = (left_rad_s, right_rad_s) if fresh or not moving else self._cmd\n"),
    "advance-after-a-raise": ("the loop feeds the board after a tick that raised", "robot/server.py",
                              "                logger.exception(\"wheel loop tick failed\")\n",
                              "                logger.exception(\"wheel loop tick failed\")\n"
                              "                robot.advance(dt)\n"),
}
RUNS = {"clock": ["fix", "dev-1", "dev-2", "dev-3", "restore-out", "restore-clears"],
        "wall": ["fix", "fix-2", "fix-3", "dev-1", *FAULTS]}


def edit(root, name):
    if name.startswith("dev"):
        (root / "robot/safety.py").write_text(common.source("dev"))
    elif name in FAULTS:
        _, file, old, new = FAULTS[name]
        text = (root / file).read_text()
        if text.count(old) != 1:
            raise SystemExit(f"{name}: its text is in {file} {text.count(old)} times")
        (root / file).write_text(text.replace(old, new))


def run(part, name):
    files = [f for f in common._git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
             if f and not f.startswith(NOT_COPIED)]
    with tempfile.TemporaryDirectory(prefix="picar-3447c-") as d:
        for f in files:
            if (common.ROOT / f).is_file():
                (Path(d) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(common.ROOT / f, Path(d) / f)
        edit(Path(d), name)
        p = subprocess.run([sys.executable, "-m", "pytest", TEST, "-q", "-p", "no:cacheprovider", "-rfEp",
                            "-k", PARTS[part][0]], cwd=d, capture_output=True, text=True, timeout=300,
                           env={**os.environ, "COLUMNS": "400"})
    lines = p.stdout.splitlines()
    if p.returncode not in (0, 1) or any(x.startswith("ERROR tests/") for x in lines):
        raise SystemExit(f"{part} {name}: pytest did not run its tests\n{p.stdout[-2000:]}{p.stderr[-2000:]}")
    ran = sum(x.startswith(("PASSED tests/", "FAILED tests/")) for x in lines)
    if ran != PARTS[part][2]:
        raise SystemExit(f"{part} {name}: {ran} tests ran, not {PARTS[part][2]}\n{p.stdout[-1000:]}")
    return name, {"fault": FAULTS[name][0] if name in FAULTS else "none" if name.startswith("fix") else "dev's safety.py",
                  "red": [x.split("::", 1)[1] for x in lines if x.startswith("FAILED")],
                  "green": [x.split("::", 1)[1] for x in lines if x.startswith("PASSED")]}


def judge(part, got) -> list:
    """(what, the tests or runs that break it): empty is met."""
    names = lambda xs: {x.split(" - ")[0] for x in xs}                    # noqa: E731
    fixes = [n for n in got if n.startswith("fix")]
    tests = names(got["fix"]["green"] + got["fix"]["red"])
    dev = names(got["dev-1"]["red"])
    caught = set().union(*(names(got[n]["red"]) for n in got if n in FAULTS))
    out = [("the fix all green", [n for n in fixes if got[n]["red"]] if tests else ["no test ran"]),
           ("every fault caught", [n for n in got if n in FAULTS and not got[n]["red"]]),
           ("every new test red under a fault", sorted(tests - caught))]
    if part == "clock":
        out.append(("C1: dev the same three times", [n for n in ("dev-2", "dev-3") if got[n] != got["dev-1"]]))
        out.append(("C1: dev red in every pair", sorted(tests - dev)))
    else:
        out.append(("C3 red on dev, C2 and C10 green", sorted(dev ^ {t for t in tests if t.startswith("test_c3_")})))
    return out


if __name__ == "__main__":
    out, parts = Path(sys.argv[1]), sys.argv[2:] or ["clock", "wall"]
    copied = (".", *(f":!{d}" for d in NOT_COPIED))
    if common.sha("fix") != "worktree":
        for paths in (copied, SCRIPTS):
            if (common._git("status", "--porcelain", "--", *paths)
                    or common._git("diff", "--name-only", common.sha("fix"), "--", *paths)):
                raise SystemExit("the record names a commit, but the tree it copies, or this script, is not that commit's")
    scripts = hashlib.sha256(b"".join((common.ROOT / f).read_bytes() for f in SCRIPTS)).hexdigest()[:12]
    head = {"dev": common.sha("dev"), "fix": common.sha("fix"), "scripts": scripts}
    doc = json.loads(out.read_text()) if out.exists() else {**head, "parts": {}}
    if {k: doc.get(k) for k in head} != head:
        raise SystemExit(f"{out} is of other commits or scripts")
    good = True
    for part in parts:
        with ThreadPoolExecutor(PARTS[part][1]) as pool:
            got = dict(pool.map(lambda n: run(part, n), RUNS[part]))
        doc["parts"][part] = got
        for n, r in got.items():
            print(f"{part} {n}: {r['fault']} -- {len(r['red'])} red, {len(r['green'])} green", flush=True)
            for x in r["red"]:
                print("   ", x[:200])
        for what, broken in judge(part, got):
            good &= not broken
            print("MISSED" if broken else "ok    ", part, what, broken or "", flush=True)
    out.write_text(json.dumps(doc, indent=1) + "\n")
    sys.exit(0 if good else 1)
