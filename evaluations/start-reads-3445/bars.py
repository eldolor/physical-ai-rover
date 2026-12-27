# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.445's bars 1 to 6 on run.py's rows: `python bars.py AFTER.json... --dev DEV_SAME.json`.
Every condition of the section's table; prints each miss, exits 1 on any."""
import collections
import json
import sys

STOPPED = "Stopped while the mission was being set up."
PERSON = "twin-dpad"
CASES, SAME_CASES = ("body", "dock", "odometry"), ("plain", "body", "dock", "second", "odometry")
COUNTS = {**{("stop", c, m): 10 for c in CASES for m in ("reads", "all")},
          **{("signal", c, m): 5 for c in CASES for m in ("reads", "all")},
          **{("through", c, "reads"): 5 for c in (*CASES, "both")},
          **{("same", c, None): 5 for c in SAME_CASES},
          **{("time", c, None): 1 for c in ("plain", "body", "odometry")}}
SOON_S = 0.5            # the brain's own part of a Stop, a second start, a signal
REQUEST_S = 10.0        # request_timeout_s: what a Stop's own unanswered `/stop` costs
EXIT_S = 7.5
VOLATILE = ("mission_id", "seconds_since_last_tick", "elapsed_s")


def steady(x):
    """An answer without what a clock or a counter puts in it."""
    return {k: steady(v) for k, v in x.items() if k not in VOLATILE} if isinstance(x, dict) else x


def known(row):
    """What a `same` run must share with dev's: the answer, what the runner knew, the commands."""
    return {"first": row["first"], "kept": row["kept"], "moves": row["moves"], "zones_sent": row["zones_sent"],
            "answer": steady(row["answer"])}


def misses(r, dev=None):
    """The conditions this run does not meet; `dev`: a dev run of the same case."""
    if "error" in r:
        return [f"error: {r['error']}"]
    cell, reads, want, most = r["cell"], r.get("mode") == "reads", {}, {}
    if cell == "stop":
        want = {"hung": True, "held_after_stop": True, "second": 409, "first": 409, "detail": STOPPED,
                "moves": 0, "missions": 0, "running": False, "on_loop": [], "next": 200, "next_moved": True,
                **({"stop": 200, "latch": PERSON, "lifts": ["resume", "relatch"]} if reads else {})}
        most = {"stop_sent_s": SOON_S, "second_s": SOON_S,
                "stop_answered_s": SOON_S + (0 if reads else REQUEST_S)}
    elif cell == "signal":
        want = {"moves": 0, "missions": 0, **({"latch": PERSON} if reads else {})}
        most = {"stop_sent_s": SOON_S, "exit_s": EXIT_S}
    elif cell == "through":
        want = {"first": 200, "on_loop": [], "moved": True}
        most = {"worst_status_s": SOON_S}
    elif cell == "same":
        want = {"on_loop": []}
    out = [f"{k}: {r.get(k)!r}, not {v!r}" for k, v in want.items() if r.get(k) != v]
    out += [f"{k}: {r.get(k)}, over {v}" for k, v in most.items() if r.get(k) is None or r[k] > v]
    if cell == "same":
        mine, theirs = known(r), known(dev) if dev else {}
        out += [f"{k} is not dev's" for k in mine if mine[k] != theirs.get(k)]
    if cell == "time":
        if r["n"] < 200:
            out.append(f"n: {r['n']}")
        if r["median_diff"] > 3.0:
            out.append(f"median_diff: {r['median_diff']}")
        if r["p90_branch"] > r["p90_dev"] + 5.0:
            out.append(f"p90: {r['p90_branch']} against {r['p90_dev']}")
    return out


def judge(rows, dev_rows):
    """Every miss, the runs missing or too many among them. The nth `same` run
    of a case is held against dev's nth."""
    dev = collections.defaultdict(list)
    for r in dev_rows:
        if r["cell"] == "same":
            dev[r["case"]].append(r)
    out, seen = [], collections.Counter()
    for r in rows:
        key = (r["cell"], r["case"], r.get("mode"))
        pair = dev[r["case"]][seen[key]:][:1] if r["cell"] == "same" else []
        seen[key] += 1
        out += [f"{key}: {m}" for m in misses(r, *pair)]
    codes = {r.get("code") for r in rows}
    if len(codes) != 1 or None in codes or any(str(c).endswith("+") for c in codes):
        out.append(f"not one committed version of control/: {sorted(map(str, codes))}")
    was = {r.get("code") for r in dev_rows}
    if len(was) != 1 or None in was or was & codes or any(str(c).endswith("+") for c in was):
        out.append(f"dev's rows are not of one other committed version: {sorted(map(str, was))}")
    return out + [f"{k}: {seen[k]} runs, not {COUNTS.get(k)}" for k in {*seen, *COUNTS} if seen[k] != COUNTS.get(k)]


if __name__ == "__main__":
    cut = sys.argv.index("--dev")
    load = lambda paths: [r for p in paths for r in json.load(open(p))]  # noqa: E731
    all_rows = load(sys.argv[1:cut])
    found = judge(all_rows, load(sys.argv[cut + 1:]))
    print("\n".join(found) or f"all bars met, {len(all_rows)} rows")
    sys.exit(bool(found))
