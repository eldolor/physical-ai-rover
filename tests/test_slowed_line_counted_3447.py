# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.447.B's counted runs, pinned (seed 3447, simulator, one cloud container).

Each script's own report is made again from the recorded rows
(`evaluations/slowed-line-3447/rows-3447/`) and must print what the counted
run printed, with every bar met. So neither the rows, nor a limit in a
script, can change without a red test. The behavior itself is held by
`tests/test_slowed_line_3447.py`.

A report reads the rows alone. The scripts load both arms by commit as they
are imported (`git show`), and a clone need not hold either commit. So
`STAND_IN` takes the place of `robot.safety` here: it hands out the four names
that the sweeps' modules take at import, and any use of one, or of another
name, raises. The record therefore stays green when `robot/safety.py` changes.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "evaluations" / "slowed-line-3447"
ROWS = HERE / "rows-3447"
FIX = "dd40da741"

# The four names are `tests/footprint_sweep.py`'s and `tests/ros_verb_sweep.py`'s.
STAND_IN = """
import sys, types
def no(*a, **k):
    raise AssertionError("a report used robot.safety: it may read the rows alone")
class NoClass(type):
    __call__ = no
    def __getattr__(cls, name):
        no() if not name.startswith("__") else None
        raise AttributeError(name)
class NoNumber:
    __eq__ = __bool__ = __str__ = __repr__ = __format__ = __float__ = __add__ = __radd__ = __mul__ = __rmul__ = no
    __sub__ = __rsub__ = __truediv__ = __rtruediv__ = __lt__ = __le__ = __gt__ = __ge__ = no
class SafetyViolation(Exception):
    __init__ = no
class StandIn(types.ModuleType):
    def __getattr__(self, name):
        no() if not name.startswith("__") else None
        raise AttributeError(name)
stand = StandIn("robot.safety")
stand.SafetyController = NoClass("SafetyController", (), {})
stand.SafetyViolation = SafetyViolation
stand.VERB_MIN_MOVE_M, stand.VERB_MIN_TURN_DEG = NoNumber(), NoNumber()
import robot
sys.modules["robot.safety"] = robot.safety = stand
"""

MAKE = """
import sys
sys.path[:0] = [sys.argv[1], sys.argv[3]]
""" + STAND_IN + """
import gzip, json, sys
from pathlib import Path
import common
common.install = common.load = lambda arm: stand
def rows(name, arm=None):
    head, *out = (json.loads(x) for x in gzip.open(Path(sys.argv[1]) / "rows-3447" / f"{name}.jsonl.gz", "rt"))
    assert (head["seed"], head["dev"], head["fix"], head.get("arm")) == (3447, "a08eca813", "dd40da741", arm), head
    return out
what = sys.argv[2]
common.size(3447, True)
if what == "line":
    import line; ok = line.report(rows("line"), 1)
elif what == "chain":
    import chain; ok = chain.report(rows("chain"), chain.FULL)
elif what == "retrace":
    import retrace; ok = retrace.report(rows("retrace"), 50, retrace.ROWS)
else:
    import trips; ok = trips.report(what, 3447, rows(f"{what}_dev", f"dev {what}"), rows(f"{what}_fix", f"fix {what}"))
sys.exit(not ok)
"""


def _judged(text):
    return [x for x in text.splitlines() if x.startswith("bar ")]


# A report does not read every field of a row, so the files are pinned too.
SHA256 = {
    "rows-3447/chain.jsonl.gz": "4b1837c68c8a5602",
    "rows-3447/find_dev.jsonl.gz": "0e01c4d395a9920b",
    "rows-3447/find_fix.jsonl.gz": "f0d47e6643233159",
    "rows-3447/line.jsonl.gz": "72ed365f5de123cf",
    "rows-3447/nook_dev.jsonl.gz": "7984f0dbe7403887",
    "rows-3447/nook_fix.jsonl.gz": "42181512bc3e0356",
    "rows-3447/retrace.jsonl.gz": "09ecdab583df4784",
    "rows-3448/find_dev.jsonl.gz": "bd4ac230458b4d41",
    "rows-3448/find_fix.jsonl.gz": "98030d97a271f361",
}


def test_the_recorded_rows_are_the_counted_ones():
    found = {f"{f.parent.name}/{f.name}": hashlib.sha256(f.read_bytes()).hexdigest()[:16]
             for d in ("rows-3447", "rows-3448") for f in (HERE / d).glob("*.gz")}
    assert found == SHA256


@pytest.mark.parametrize("what, lines", [("line", 7), ("chain", 16), ("retrace", 21), ("nook", 1), ("find", 3)])
def test_the_recorded_rows_still_give_the_counted_verdicts(what, lines):
    made = subprocess.run([sys.executable, "-c", MAKE, str(HERE), what, str(ROOT)], capture_output=True, text=True, timeout=300)
    assert made.returncode == 0, made.stdout[-2000:] + made.stderr[-2000:]
    assert made.stdout == (ROWS / f"{what}.txt").read_text()
    bars = _judged(made.stdout)
    assert len(bars) == lines and all(" met " in x for x in bars), bars


@pytest.mark.parametrize("use", ["robot.safety.SafetyController()", "robot.safety.SafetyController.vet_wheel_velocity",
                                 "robot.safety.VERB_MIN_MOVE_M * 100", "robot.safety.SafetyViolation('x')",
                                 "robot.safety.SAFETY_SCAN_RANGE_M"])
def test_the_stand_in_raises_on_any_use(use):
    made = subprocess.run([sys.executable, "-c", f"{STAND_IN}\n{use}"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert made.returncode == 1 and "it may read the rows alone" in made.stderr, made.stderr[-1000:]


def test_the_trips_home_by_start_go_to_nobody():
    """M106, term 3."""
    made = subprocess.run([sys.executable, str(HERE / "trips_home.py"), "3447", str(ROWS / "find_dev.jsonl.gz"),
                           str(ROWS / "find_fix.jsonl.gz")], capture_output=True, text=True, timeout=300)
    assert made.returncode == 0, made.stdout[-2000:] + made.stderr[-2000:]
    assert made.stdout == (ROWS / "trips_home.txt").read_text()
    assert "fewer docked with the fix 20, more 19, the same 441; two-sided sign test p = 1.0000" in made.stdout


@pytest.mark.parametrize("seed, code, line", [
    ("3447", 1, "starts that lose a trip 16, gain one 7, the same 161; one-sided sign test p = 0.0466"),
    ("3448", 0, "starts that lose a trip 12, gain one 14, the same 158; one-sided sign test p = 0.7214")])
def test_the_check_of_complex_house(seed, code, line):
    """M107: judged at seed 3448 alone. Seed 3447's rows are the known answer
    that shows the script can fail."""
    rows = HERE / f"rows-{seed}"
    made = subprocess.run([sys.executable, str(HERE / "house_check.py"), seed, str(rows / "find_dev.jsonl.gz"),
                           str(rows / "find_fix.jsonl.gz")], capture_output=True, text=True, timeout=300)
    assert made.returncode == code, made.stdout[-2000:] + made.stderr[-2000:]
    judged = [x for x in made.stdout.splitlines() if x.startswith("complex_house (judged)")]
    assert len(judged) == 1 and judged[0].endswith(line)
    if seed == "3448":
        assert made.stdout == (rows / "house_check.txt").read_text()


def test_the_live_runs_and_the_cost():
    live = json.loads((ROWS / "live.json").read_text())
    assert live["counted"] and live["at"] == live["fix"] == FIX
    assert [h["d"] for h in live["held"]] == [1, 1, 1, -1, -1, -1]
    assert all(h["reads_cm"] >= 17.9 and h["slow_moved_cm"] > 0.5 for h in live["held"])
    assert (live["mission"]["outcome"], live["mission"]["contacts"], live["mission"]["min_gap_cm"]) == ("found", 0, 4.17)
    cost = (ROWS / "cost.txt").read_text()
    assert "bar 13 met    one vet's cost: 1.005 times dev's" in cost
    assert "guarded by nothing: none" in (ROWS / "mutations.txt").read_text()


def test_each_counted_command_ran_once_to_its_end():
    ran = [x.split() for x in (ROWS / "done.txt").read_text().splitlines() if " rc " in x]
    names = [x[0] for x in ran]
    assert names == ["mutations", "cost", "criteria", "live", "line", "chain", "retrace", "nook_dev", "nook_fix", "nook",
                     "find_dev", "find_fix", "find", "trips_home"]
    assert all(x[2] == "0" for x in ran)
