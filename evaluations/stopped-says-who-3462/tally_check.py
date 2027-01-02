# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Does `tally.py`'s judge miss what it must? One good row of each cell (a trial's), made into a full count, then spoiled.

    python evaluations/stopped-says-who-3462/tally_check.py TRIAL.jsonl"""
import contextlib
import io
import json
import sys

import tally

rows = [json.loads(x) for x in open(sys.argv[1])]
full = [{**r, "run": i} for r in rows for i in range(tally.ARMS[r["arm"]][3])]


def posts(detail=None):
    return [{"voided": None, "cmds": [{"reason": "stopped" if detail and i == 0 else None, "detail": detail}], "ill": []} for i in range(200)]


def spoil(cell, **new):
    return [{**r, **new} if (r["arm"], r["cell"], r["run"]) == ("new", cell, 3) else r for r in full]


NAMED, UNNAMED = "the watchdog stopped this command as it was applied", "a stop landed while this command was applied"
CASES = [  # rows, wheel rows, the bars that must be missed (by how they begin), "NOT SEEN" said
    (full, posts(NAMED), set(), False), (full, posts(), set(), True), (full, posts(UNNAMED), {"8"}, False),
    (full, posts(NAMED)[:199] + [{"voided": None, "broke": "x"}], {"8"}, False),
    (full, posts(NAMED)[:199] + [{**posts()[0], "ill": ["/wheels 500"]}], {"8"}, False),
    (full[:-1], None, {"engineer"}, False),
    (spoil("watchdog", note=tally.STOP), None, {"new", "4"}, False), (spoil("ended", note=tally.DOG), None, {"new", "4"}, False),
    (spoil("ended", kind="refused"), None, {"9"}, False), (spoil("ended", posts=[]), None, {"9"}, False),
    (spoil("ended", void="x"), None, {"new"}, False),
]
for i, (r, w, want, unseen) in enumerate(CASES):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        bad = tally.judge(r, w)
    said = out.getvalue().splitlines()
    missed = {x.split()[1].rstrip(":") for x in said if x.startswith("MISSED")}
    assert missed == want and bad == bool(want) and any(x.startswith("NOT SEEN") for x in said) == unseen, (i, missed, said)
print(f"{len(CASES)} of {len(CASES)} judged as they must be")
