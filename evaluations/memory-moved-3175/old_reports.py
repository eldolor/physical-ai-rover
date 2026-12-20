# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/memory-moved-3175/old_reports.py -- 3.175.I criterion I6: a report
saved before the place history (no `history` on any row) seeds a mission as
`dev` did.

`draw(n)` makes n old-form reports by a seeded draw: labels from a small
vocabulary (some sharing a name, so the target match takes several), beliefs
across the carry bar, `seen_seq` as integers, None, out of range or not a
number, and votes. `answer(report)` seeds an `Inventory` from it the way
`MissionRunner._seed_inventory` does and returns what a mission reads: each
carried landmark's label, position, belief, votes and `seen_seq`, and the
recall list `MissionRunner._recall_carried` hands explore for the drawn target.

    python evaluations/memory-moved-3175/old_reports.py freeze OUT.json

wrote `old-reports-ref-15ebf960e.json` on `dev` `15ebf960e`, before any of
3.175.I's code; `tests/test_place_history_3175i.py` compares every later tree
against it. 3.175.J's J6 passes `now` (`answer(report, now=...)`), so a
report with no `t` is seeded at a time with the fade on.
"""

import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

N_REPORTS = 200
SEED = 3175
FRAME = "map-3175i"
LABELS = ("mug", "red mug", "keys", "towel", "water bottle", "chair", "sofa", "pet bowl")


def draw(n=N_REPORTS, seed=SEED):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        head = rng.randint(0, 9)
        rows = []
        for _ in range(rng.randint(0, 9)):
            label = rng.choice(LABELS)
            kind = rng.random()
            seen = (rng.randint(0, head) if kind < 0.6 else None if kind < 0.75
                    else head + rng.randint(1, 3) if kind < 0.85 else rng.choice([1.5, "3", True]))
            votes = {label: rng.randint(1, 30)}
            if rng.random() < 0.3:
                votes[rng.choice(LABELS)] = rng.randint(1, 10)
            rows.append({"label": label, "x_m": round(rng.uniform(-5, 5), 3),
                         "y_m": round(rng.uniform(-5, 5), 3),
                         "belief": round(rng.uniform(0.3, 0.995), 3),
                         "seen_seq": seen, "votes": votes,
                         "room": rng.choice(["kitchen", "hallway", "unknown"])})
        reported = [r for r in rows if r["belief"] >= 0.8]
        out.append({"frame_id": FRAME, "carry_seq": head, "mission_id": f"m{i}",
                    "reported": reported, "candidates": [r for r in rows if r not in reported],
                    # Mostly a name the report holds, so most draws recall something.
                    "target": (rng.choice(reported)["label"].split()[-1]
                               if reported and rng.random() < 0.8 else rng.choice(LABELS[:5]))})
    return out


def answer(report, now=None):
    from brain.inventory import Inventory
    from brain.memory import MissionMemory
    from control.mission_runner import MissionRunner

    inv = Inventory()
    if now is None:
        inv.seed(FRAME, report)
    else:                                  # 3.175.J (J6): seeded at a time, fade on
        inv.seed(FRAME, report, now=now)
    handed = {}

    class Agent:
        recall = []

        def recall_from(self, places, later=()):
            handed["first"] = [list(p) for p in places]
            handed["later"] = [list(p) for p in later]
            self.recall = list(places) + list(later)

    me = SimpleNamespace(agent=Agent(), memory=MissionMemory("find", target_object=report["target"]),
                         inventory=inv)
    MissionRunner._recall_carried(me)
    return {"landmarks": [{"label": lm.label, "x": round(lm.x, 6), "y": round(lm.y, 6),
                           "belief": round(lm.belief, 9),
                           "votes": {k: round(v, 9) for k, v in sorted(lm.votes.items())},
                           "seen_seq": lm.seen_seq} for lm in inv.landmarks],
            "recall": handed.get("first", []), "later": handed.get("later", []),
            "carry_seq": inv.carry_seq}


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "freeze":
        Path(a[1]).write_text("[\n" + ",\n".join(json.dumps(answer(r), separators=(",", ":")) for r in draw()) + "\n]\n")
    else:
        sys.exit(__doc__)
