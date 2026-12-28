# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bars 1 and 4's red runs: `tests/test_slowed_line_3447.py` on `dev`'s
`robot/safety.py`, three times, on the fix as it is (all green), then on the fix with one
rule taken out at a time.

    python evaluations/slowed-line-3447/mutations.py <out.json> [workers]

Each run is a copy of the tracked tree in a temporary folder; the checkout is
never changed. A mutation that turns no test red is a rule nothing guards,
and the script exits 1.
"""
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

TEST = "tests/test_slowed_line_3447.py"
NOT_COPIED = ("evaluations/", "docs/", "docs-review/")
# name: (the rule taken out, the text, what stands in its place)
MUTATIONS = {
    "no-memory": ("a re-vet is judged at the line it was asked at",
                  "        mem = self._cap_bar_v if revet else None\n", "        mem = None\n"),
    "new-command-keeps-it": ("a new command sets its own line",
                             "        mem = self._cap_bar_v if revet else None\n",
                             "        mem = self._cap_bar_v\n"),
    "direction-ignored": ("a change of direction drops it",
                          "        if mem is not None and (mem > 0) != (v > 0):\n", "        if False:\n"),
    "remembered-only-when-capped": ("every straight command is remembered, not only a capped one",
                                    "        self._cap_bar_v = math.copysign(asked, v)\n        return self._cap_bar_v\n",
                                    "        self._cap_bar_v = math.copysign(asked, v) if capped or mem is not None else None\n"
                                    "        return math.copysign(asked, v)\n"),
    "verbs-speed-without-a-cap": ("a verb's asked speed is read only under a live cap",
                                  "        if capped and self._asked_v_m_s is not None:\n",
                                  "        if self._asked_v_m_s is not None:\n"),
    "verbs-speed-never": ("under a cap a verb's asked speed raises the line",
                          "        if capped and self._asked_v_m_s is not None:\n", "        if False:\n"),
    "verbs-speed-not-remembered": ("...and the raised line is remembered",
                                   "            asked = max(asked, abs(self._asked_v_m_s))\n"
                                   "        self._cap_bar_v = math.copysign(asked, v)\n        return self._cap_bar_v\n",
                                   "            self._cap_bar_v = math.copysign(asked, v)\n"
                                   "            return math.copysign(max(asked, abs(self._asked_v_m_s)), v)\n"
                                   "        self._cap_bar_v = math.copysign(asked, v)\n        return self._cap_bar_v\n"),
    "tilt-keeps-the-old-line": ("the tilt guard's back-off is a new command",
                                "revet=revet and reason is None)", "revet=revet)"),
    "zero-read-back-ignored": ("a zero, read back or sent, forgets it",
                               "        if v == 0:\n            self._cap_bar_v = None\n        else:\n",
                               "        if v != 0:\n"),
    "rest-ignored": ("the loop's rest forgets it",
                     "next move is a new one, barred at its own speed.\"\"\"\n        self._cap_bar_v = None\n",
                     "next move is a new one, barred at its own speed.\"\"\"\n"),
    "veto-forgets": ("the vet does not forget as it zeroes",
                     "                v, reason = 0.0, clamp if reason is None else f\"{reason}; {clamp}\"\n",
                     "                v, reason = 0.0, clamp if reason is None else f\"{reason}; {clamp}\"\n"
                     "                self._cap_bar_v = None\n"),
    "line-of-the-scaled-speed": ("the line is the asked speed's, not the capped one's",
                                 "            need = self.required_clearance_cm(v_bar, creep=self._creep_asked)\n",
                                 "            need = self.required_clearance_cm(v if cap is not None else v_bar, creep=self._creep_asked)\n"),
    "creep-for-anyone": ("the creep margin is only for a verb asked at creep speed",
                         "            need = self.required_clearance_cm(v_bar, creep=self._creep_asked)\n",
                         "            need = self.required_clearance_cm(v_bar, creep=True)\n"),
    "creep-for-nobody": ("a verb asked at creep speed has the creep margin",
                         "            need = self.required_clearance_cm(v_bar, creep=self._creep_asked)\n",
                         "            need = self.required_clearance_cm(v_bar, creep=False)\n"),
}


# Bar 1's cases on `dev`: red where the line moves with the speed, green at the 20 cm stop's flat line.
BAR1_RED = {f"[{v}-{stop}-{way}]" for v, stop in (("0.1", "5.0"), ("0.3", "5.0"), ("0.6", "5.0"), ("0.6", "20.0"))
            for way in ("ahead", "astern")}


def mutated(name):
    if name.startswith("dev"):
        return common.source("dev")
    if name == "the-fix":
        return common.source("fix")
    text = common.source("fix")
    _, old, new = MUTATIONS[name]
    if text.count(old) != 1:
        raise SystemExit(f"{name}: its text is in robot/safety.py {text.count(old)} times")
    return text.replace(old, new)


def run(name):
    files = [f for f in common._git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
             if f and not f.startswith(NOT_COPIED)]
    with tempfile.TemporaryDirectory(prefix="picar-3447-") as d:
        for f in files:
            if (common.ROOT / f).is_file():
                (Path(d) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(common.ROOT / f, Path(d) / f)
        (Path(d) / "robot/safety.py").write_text(mutated(name))
        p = subprocess.run([sys.executable, "-m", "pytest", TEST, "-q", "-p", "no:cacheprovider", "-rfEp"],
                           cwd=d, capture_output=True, text=True, timeout=600,
                           env={**os.environ, "COLUMNS": "400"})      # each failure's message, uncut
    red = [re.sub(rf"^(FAILED|ERROR) {TEST}::", "", x) for x in p.stdout.splitlines()
           if x.startswith(("FAILED", "ERROR"))]
    if p.returncode not in (0, 1) or any(x.startswith("ERROR") for x in p.stdout.splitlines()):
        # Not a test turned red: the copy did not run.
        raise SystemExit(f"{name}: pytest did not run its tests\n{p.stdout[-2000:]}{p.stderr[-2000:]}")
    ran = [x.split("::", 1)[1] for x in p.stdout.splitlines() if x.startswith("PASSED")]
    rule = {"the-fix": "none: the fix as it is"}.get(name, "all: dev's code")
    return name, {"rule": MUTATIONS[name][0] if name in MUTATIONS else rule,
                  "red": red, **({"green": ran} if name == "the-fix" else {}), "summary": re.sub(r" in [\d.]+s.*", "", p.stdout.splitlines()[-1])}


if __name__ == "__main__":
    names = ["the-fix", "dev-1", "dev-2", "dev-3", *MUTATIONS]
    for n in names:
        mutated(n)
    copied = (".", *(f":!{d}" for d in NOT_COPIED))
    if common.sha("fix") != "worktree" and (
            common._git("status", "--porcelain", "--", *copied)
            or common._git("diff", "--name-only", common.sha("fix"), "--", *copied)):
        raise SystemExit("the record names a commit, but the tree it copies is not that commit's")
    with ThreadPoolExecutor(int(sys.argv[2]) if len(sys.argv) > 2 else 4) as pool:
        got = dict(pool.map(run, names))
    same = got["dev-1"] == got["dev-2"] == got["dev-3"]
    out = {"dev": common.sha("dev"), "fix": common.sha("fix"), "dev_runs_same_output": same, "runs": got}
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1) + "\n")
    for n, r in got.items():
        print(f"{n}: {r['rule']} -- {r['summary']}")
        for x in r["red"]:
            print("   ", x[:230])
    dead = [n for n, r in got.items() if not r["red"] and n != "the-fix"]
    green = not got["the-fix"]["red"]
    bar1 = {re.search(r"\[.*?\]", x)[0] for x in got["dev-1"]["red"] if x.startswith("test_bar1_")}
    # Bar 4: each of its tests is red under some rule taken out (bar 1's 20 cm cases are green on both arms by design).
    reds = {x.split(" - ")[0] for n, r in got.items() if n in MUTATIONS for x in r["red"]}
    vacuous = [x for x in got["the-fix"]["green"] if x not in reds and not x.startswith("test_bar1_")]
    print("the fix all green:", green, "| dev's three runs the same:", same, "| guarded by nothing:", dead or "none",
          "| bar 1's cases red on dev are the expected 8:", bar1 == BAR1_RED,
          "| tests no rule turns red:", vacuous or "none")
    sys.exit(bool(dead) or bool(vacuous) or not got["the-fix"]["green"] or not same or not green or bar1 != BAR1_RED)
