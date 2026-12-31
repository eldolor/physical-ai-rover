# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B's bar 10: the robot server broken one part at a time, each in a copy of the tree,
and whether the tests named for that part then fail.

    python evaluations/stop-resend-3448/red_first_dead_brain.py ROWS.jsonl [--only WORD]

`whole`: every test of tests/test_stop_owed_3448.py passes in a copy with nothing broken.
`red`: a named test failed. A break whose text is no longer in the code is a row with `error`.
The file is made anew each time."""
import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
TEST = "tests/test_stop_owed_3448.py"
SERVER, KEEPER = "robot/server.py", "robot/stop_owed.py"
# (name, file, the code, the broken code, the tests' -k)
BREAKS = [
    ("a Stop sets nothing", SERVER, "                    stop_owed.set() ", "                    pass  #", "a_stop_is_owed_after"),
    ("the server's own Stop sets it", SERVER, "if clean_tap(x_stop_tap) != NO_TAP and not isinstance(", "if not isinstance(",
     "nobody_tapped"),
    ("Shut down's Stop sets it", SERVER, " and not isinstance(x_stop_tap, _ShutDownTap):", ":", "shut_down"),
    ("a start alone clears it", SERVER, "            else:                           # the lift, in",
     "            else:\n                stop_owed.clear()  #", "whose_brain_died"),
    ("the first command does not clear it", SERVER, "            stop_owed.clear()\n", "            pass\n", "search_that_drove"),
    ("a schedule is refused under a latch alone", SERVER, "(was is not None or stop_owed.owed)", "was is not None",
     "a_stop_is_owed_after"),
    ("a person's start is refused too", SERVER, "PERSON_STOP if not req.lift and (was is not None or stop_owed.owed)",
     "PERSON_STOP if stop_owed.owed or (not req.lift and was is not None)", "persons_start_after"),
    ("the thread is not started", SERVER, "        stop_owed.start() ", "        pass  #", "a_stop_is_owed_after"),
    ("the end does not wait", SERVER, "            stop_owed.close() ", "            pass  #", "end_of_the_server"),
    ("no file read at the start", KEEPER, "self.owed = path is not None and said is not True",
     "self.owed = False", "does_not_say_so"),
    ("part of the line is enough", KEEPER, "f.read(len(NOTHING_OWED) + 1) == NOTHING_OWED",
     "f.read().startswith(NOTHING_OWED[:9])", "does_not_say_so"),
    ("an unreadable file is good news", KEEPER, 'read as a Stop owed", self.path, e)\n            return None',
     'read as a Stop owed", self.path, e)\n            return True', "unreadable"),
    ("no look before the rename", KEEPER, "        if self.owed:                       # a Stop meanwhile",
     "        if False:  #", "while_the_file_is_written"),
    ("no look after the rename", KEEPER, "        if self.owed:                       # a Stop between",
     "        if False:  #", "between_the_look"),
    ("a start is not looked for after a removal", KEEPER,
     "            if self.owed == self._on_disk:\n", "            self._changed.clear()\n            if self.owed == self._on_disk:\n",
     "while_the_file_is_removed"),
    ("a file that stays is not emptied", KEEPER,
     '        except OSError:\n            with open(self.path, "wb") as f:',
     '        except OSError:\n            raise\n            with open(self.path, "wb") as f:', "cannot_be_removed"),
    ("a failure is not tried again", KEEPER, "                self._changed.wait(RETRY_S)     # a Stop does not wait for the next try\n                self._changed.set()",
     "                pass", "tried_until"),
    ("a change not made safe is left", KEEPER, "        self._on_disk = None                # from", "        self._on_disk = False  #",
     "not_made_safe"),
    ("a Stop waits for the next try", KEEPER, "                self._changed.wait(RETRY_S)", "                self._closing.wait(RETRY_S)",
     "next_try"),
    ("a failure outlives its mending", KEEPER, "self._write()\n                    self._failed = False\n", "self._write()\n",
     "as_the_mending"),
    ("a file that was not read is trusted", KEEPER, "= None if path is not None and said is None else self.owed", "= self.owed",
     "unreadable"),
    ("a failure is not said", KEEPER, "                    self._failed = True", "                    pass", "tried_until"),
    ("a Stop does the disk itself", KEEPER, "        self.owed = True\n        self._changed.set()",
     "        self.owed = True\n        self._remove()", "stuck_disk"),
    ("off is not said", KEEPER, '"off" if self.path is None else ', "", "off_is_said"),
]
NAMES = tuple(b[0] for b in BREAKS)


def run(k, change=None):
    """(pytest's code, the tests that failed) in a copy with that one change."""
    with tempfile.TemporaryDirectory(prefix="r3448b-") as tmp:
        root = Path(tmp)
        for e in REPO.iterdir():
            if e.name in ("robot", "tests"):
                shutil.copytree(e, root / e.name, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
            elif e.name not in (".git", ".claude", "recordings"):
                (root / e.name).symlink_to(e)
        if change is not None:
            file, code, broken = change
            (root / file).write_text((root / file).read_text().replace(code, broken))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:warnings",
                            TEST, "-k", k], cwd=root, capture_output=True, text=True, timeout=150,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode, [ln.split(" ")[1].split("::")[-1] for ln in r.stdout.splitlines() if ln.startswith("FAILED ")]


def one(row, base):
    name, file, code, broken, k = row
    got = {**base, "name": name, "test": k}
    there = (REPO / file).read_text().count(code)
    if there != 1:
        return {**got, "red": False, "error": f"the code is there {there} times"}
    try:
        rc, failed = run(k, (file, code, broken))
    except subprocess.TimeoutExpired:
        return {**got, "red": False, "error": "its test hung"}
    return {**got, "red": rc == 1 and bool(failed), "failed": failed}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--only", default="")
    ap.add_argument("--lanes", type=int, default=4)
    a = ap.parse_args()
    git = lambda *w: subprocess.run(["git", *w], cwd=REPO, capture_output=True, text=True, check=True).stdout  # noqa: E731
    base = {"cell": "red", "robot": git("rev-parse", "HEAD:robot").strip()[:12]
            + ("+" if git("status", "--porcelain", "robot", TEST) else "")}
    rc, failed = run("")
    base["whole"] = rc == 0
    print("whole:", base["whole"], failed, flush=True)
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool, open(a.out, "w", buffering=1) as f:
        for row in pool.map(lambda b: one(b, base), [b for b in BREAKS if a.only in b[0]]):
            f.write(json.dumps(row) + "\n")
            print(json.dumps({k: v for k, v in row.items() if k in ("name", "red", "error", "failed")}), flush=True)


if __name__ == "__main__":
    main()
