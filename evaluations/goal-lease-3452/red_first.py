# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452: each new test seen red. The test file is run in throwaway copies of the tree:
on `dev`'s robot/ and control/, and with one fault planted at a time.

    python evaluations/goal-lease-3452/red_first.py SCRATCH_DIR [PLANT ..]
"""
import concurrent.futures
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS = "tests/test_goal_lease_end_3452.py"
S, N, G = "robot/server.py", "control/remote_navigator.py", "control/mission_runner.py"
PLANTS = {   # name: (file, the code, the fault)
    "gen not checked": (S, 'if lease["gen"] == goal_stop["gen"]:    # no Stop, move or goal since', "if True:"),
    "release takes the goal's lock": (S, "        key, gen = (driver, lid), None\n",
                                      "        key, gen = (driver, lid), None\n        with goal_stop_lock:\n            pass\n"),
    "release latches": (S, '                lease["owner"] = None\n                if lease["gen"]',
                        '                lease["owner"] = None\n                _count_lapse(driver, 0.0, 0.0)\n                if lease["gen"]'),
    "release ends whatever is live": (S, 'if released or (retired and lease["owner"] is None and lease["id"] == lid):',
                                      'if True:\n                lease["gen"] = goal_stop["gen"]'),
    "unleased goal spared": (S, 'if released or (retired and lease["owner"] is None and lease["id"] == lid):', "if released:"),
    "release clears a Stop": (S, "            released = lease[\"owner\"] is not None and (",
                              "            goal_stop[\"autonomy_stopped\"] = None\n            released = lease[\"owner\"] is not None and ("),
    "late beat heard": (S, 'if is_autonomy(driver) and (driver, x_lease_id.strip()) not in lease["retired"]:',
                        'if is_autonomy(driver):\n                if (driver, x_lease_id.strip()) in lease["retired"]:\n'
                        '                    lease["retired"].remove((driver, x_lease_id.strip()))'),
    "no lapse before the bridge": (S, "if (not over and beat is not None and at - beat > watchdog_timeout", "if (False"),
    "a late loop read as silence": (S, "and not late and (lease", "and (lease"),
    "a dead brain latches the next mission": (S, 'return bool(m and m["open"] and beat < m["opened_at"])', "return False"),
    "a settled loop trusted": (S, '(free or goal_stop["over"] == goal_stop["gen"])', "free"),
    "a verb takes the release's hold": (S, 'in (goal_stop["ending"], lease["post_hold"])', 'in (goal_stop["ending"],)'),
    "no lapse as it lands": (S, "armed, at = beat is not None, time.monotonic()",
                             "at = time.monotonic(); armed = beat is not None and at - beat <= watchdog_timeout"),
    "cancel sent all the same": (G, "        if not retired:\n            self.cancel_own()\n            return\n",
                                 "        self.cancel_own()\n        if not retired:\n            return\n"),
    "older server's answer taken as retired": (N, 'r.json().get("retired") is True', "True"),
    "no hold for a post on its way": (S, 'if gen is None and lease["posting"] == key:', "if False:"),
    "the hold is never lifted": (S, "                goal_stop[\"hold\"] = False\n        if gen is not None:",
                                 "                pass\n        if gen is not None:"),
    "no clear answer read as a refusal": (S, "if ours and reply is None and (", "if False and ("),
    "a restarted server says no cancel is needed": (S, 'known = key in lease["taken"]', "known = retired"),
    "a Stop's hold lifted": (S, 'ours = lease["post_hold"] == goal_stop["gen"]\n            free = goal_stop["ending"] is None ', "ours = free = True "),
    "the note not cleared": (S, 'key, lease["posting"] = lease["posting"], None', 'key = lease["posting"]'),
    "the hold binds a person": (S, "if driver == DRIVER_ROS and (goal_stop[\"hold\"]", "if (goal_stop[\"hold\"]"),
    "a goal taken late is kept": (S, 'over = (autonomy and goal_stop["stops"] == stops', "over = (False"),
    "a taken goal leaves the hold": (S, 'goal_stop["gen"] += 1\n                                goal_stop["hold"] = False', 'goal_stop["gen"] += 1'),
    "no clear answer, and no cancel is needed": (S, 'lease["taken"].discard(key)', "pass"),
    "a release that ended the goal asks for a cancel": (S, '                        lease["taken"].add(key)     # whatever', "                        pass    # whatever"),
    "one try": (N, "RELEASE_TRIES = 3 ", "RELEASE_TRIES = 1 "),
    "the beats' flag refuses goals": (N, "if self._over.is_set():", "if self._beats_stop.is_set():"),
    "a goal after the release": (N, "if self._over.is_set():", "if False:"),
}


def run(name, scratch):
    at = Path(scratch) / re.sub(r"\W+", "-", name)
    at.mkdir(parents=True)
    # The code is copied; everything else is linked, read only by the tests.
    ref = "origin/dev" if name == "dev" else "HEAD"
    code = ["robot", "control", "tests"]
    tar = subprocess.run(["git", "archive", ref, "--", *code], cwd=REPO, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(at, filter="data")
    for other in REPO.iterdir():
        if other.name not in (*code, ".git", ".claude"):
            (at / other.name).symlink_to(other)
    (at / TESTS).write_text((REPO / TESTS).read_text())
    if name != "dev":
        for f in (S, N, G):
            (at / f).write_text((REPO / f).read_text())
    if name in PLANTS:
        f, a, b = PLANTS[name]
        text = (at / f).read_text()
        assert text.count(a) == 1, (name, text.count(a))
        (at / f).write_text(text.replace(a, b))
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-W", "ignore", "-p", "no:cacheprovider", TESTS],
                         cwd=at, capture_output=True, text=True).stdout
    return name, sorted(set(re.findall(r"^FAILED \S+::(\S+)", out, re.M))), out.strip().splitlines()[-1]


if __name__ == "__main__":
    red = set()
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, failed, last in pool.map(lambda n: run(n, sys.argv[1]), sys.argv[2:] or ["the branch", "dev", *PLANTS]):
            red |= set(failed)
            print(f"{name}: {last}\n    " + "\n    ".join(failed or ["-"]), flush=True)
    every = set(re.findall(r"^def (test_\w+)", (REPO / TESTS).read_text(), re.M))
    print("never red:", sorted(every - {re.sub(r"\[.*", "", t) for t in red}) or "none")
