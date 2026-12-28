# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/rises.py

3.444.C: the paired rise a mission, fix minus base, in contacts with low
things, contacts with the target and missions capped, over the 400 held
missions of L1, each with its 95% interval. No bar: session management's rule
on them is in `docs/plans/ros-alignment/3.444-held-turn-unused.md`, "Also
printed, no bar", and so is the formula.

    python evaluations/arrival-3374/rises.py

It refuses until `wrong.py judge` has given its verdict and judge.json is
committed and pushed. It reads the rows through `wrong.py`. Records only.
"""

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import pair
import unused
import wrong

FIELDS = ("low_contacts", "target_contacts", "capped")
Z = 1.96


def rise(pairs):
    """The mean of fix minus base over (base, fix) numbers, and its interval,
    as 3.444.B's was computed. `above`: the interval lies wholly above 0."""
    x = [int(b) - int(a) for a, b in pairs]
    n = len(x)
    if not n:
        return {"n": 0, "above": False}
    mean = sum(x) / n
    half = Z * math.sqrt(sum((v - mean) ** 2 for v in x) / n) / math.sqrt(n)
    return {"n": n, "base": sum(int(a) for a, _ in pairs), "fix": sum(int(b) for _, b in pairs),
            "more": sum(v > 0 for v in x), "fewer": sum(v < 0 for v in x), "rise": round(mean, 4),
            "lower": round(mean - half, 4), "upper": round(mean + half, 4), "above": mean - half > 0}


def rises(units):
    """`units`: {key: (base row, fix row)}. A pair whose fix errored twice has
    no contacts to compare: it is left out and listed."""
    out = [k for k, (_, b) in units.items() if pair.errored(b)]
    kept = [u for k, u in units.items() if k not in out]
    said = {f: rise([(a[f], b[f]) for a, b in kept]) for f in FIELDS}
    return {"wholly_above_0": [f for f in FIELDS if said[f]["above"]], **said, "errored_on_the_fix": out}


def main(out=wrong.OUT, is_committed=unused.committed):
    out = Path(out)
    path = out / "judge.json"
    if not path.exists() or not is_committed(path):
        raise wrong.Refused(f"no verdict yet: {path} is not there, committed and pushed")
    # `judge` again, with its own refusals: the rows are the ones it judged.
    if json.loads(json.dumps(wrong.judge(out, is_committed))) != json.loads(path.read_text()):
        raise wrong.Refused(f"{path} is not what the rows give")
    keys = [wrong.key_of(s) for s in wrong.listed(out)]
    store = wrong.Store(out, wrong.repeat_pick(keys))
    return rises({k: wrong.unit(store, "pairs", k) for k in wrong.first_held(keys, store)})


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit(__doc__)
    text = json.dumps(main(), indent=1)
    (wrong.OUT / "rises.json").write_text(text + "\n")
    print(text)
