# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.453: the judge of `pool.py` fed made-up rows. The good set passes all eight bars; each bad
row, one change to it, misses its own bar. Then the verdict and the fix rule, from made-up rows too.

    python evaluations/thread-pool-3453/judge_check.py
"""
import copy
import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("pool_3453", Path(__file__).with_name("pool.py"))
pool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pool)


def good(c, i):
    full, blind = c in pool.FULL, c == "healthy-blind"
    r = {"cell": c, "run": i, "attempt": 0, "voided": None, "stop": "200", "size": 40, "used_max": 40 if full else 38 if c == "fill-34" else 5,
         "full_s": 10.0 if full else 0.0, "span_s": pool.LONG.get(c, (0, 12.0))[1], "samples": 1.0, "filled_at_s": None,
         "arrived_ms": 3.0, "stop_jobs": 2, "stop_queued_ms": 1.0, "answer_ms": 9.0, "wheels_ms": 0.0, "after_ran_ms": 0.0,
         "taps": [[-250.0, 10.0]] * (pool.CELLS.get(c.split("@")[0], ({}, 0, 0))[2:] or (0,))[0],
         "routes": {"page GET /health": [2.0, 0.0], "page GET /frame": [1.4, 0.0], "brain POST /autonomy/heartbeat": [3.9, 0],
                    "scan GET /scan": [8.7, 0.0], "nav2 POST /wheels": [17.0, 0.0], "page GET /world/pose": [0.2, 2.0],
                    "brain GET /world/pose": [0.7, 2.0]}}
    if full:
        r.update(stop_queued_ms=3000.0, answer_ms=3005.0)
    if blind:
        r.update(size=None, used_max=None, arrived_ms=None, stop_jobs=0, stop_queued_ms=0.0, routes={})
    return r


JOBS = [j for part in pool.plan() for j in part]
GOOD = [good(*j) for j in JOBS]
NEVER = {"stop": "no answer", "answer_ms": None, "stop_queued_ms": 0, "stop_jobs": 0, "after_ran_ms": None}
BAD = [     # (the bar, the cell, what is wrong)
    (1, "hang", None),
    (1, "slow", {"voided": "nothing drove at the tap", "attempt": 2}),
    (2, "hang", {"size": 100}),
    (3, "hang", {"routes": {**good("hang", 0)["routes"], "page GET /frame": [0.1, 0.0]}}),
    (3, "healthy", {"routes": {**good("hang", 0)["routes"], "nav2 POST /wheels": [2.0, 0.0]}}),
    (3, "hang-place", {"routes": {**good("hang", 0)["routes"], "brain GET /world/pose": [0.7, 0.1]}}),
    (3, "hang-tap1", {"taps": []}),
    (3, "hang-taps@ros", {"taps": [[-250.0, 10.0]] * 7}),
    (4, "fill-60", {"used_max": 39}),
    (4, "fill-240", {"full_s": 3.0}),
    (4, "fill-240", {"answer_ms": 900.0, "stop_queued_ms": 890.0}),
    (4, "fill-34", {"used_max": 6}),
    (5, "healthy", {"used_max": 20}),
    (5, "healthy", {"answer_ms": 400.0, "stop_queued_ms": 390.0}),
    (5, "healthy-taps", {"wheels_ms": 900.0}),
    (5, "healthy@ros", NEVER),
    (6, "hang-taps", {"answer_ms": 700.0}),
    (6, "hang", {"stop_jobs": 1}),
    (8, "hang-long", {"span_s": 40.0}),
    (8, "drip-long", {"span_s": 90.0}),
]


def missed(rows):
    return {n for n, m in pool.judge(rows)[0].items() if m}


def main():
    wrong = [] if not missed(GOOD) else [f"the good set misses {pool.judge(GOOD)[0]}"]
    for bar, cell, change in BAD:
        rows = copy.deepcopy(GOOD)
        k = next(i for i, r in enumerate(rows) if r["cell"] == cell)
        if change is None:
            rows.pop(k)
        else:
            rows[k].update(change)
        if missed(rows) != {bar}:
            wrong.append(f"bar {bar}, {cell} {change}: missed {missed(rows)}")
    # cells judged by their median need every run changed
    for bar, cell, change in ((4, "fill-60", {"stop_queued_ms": 5.0, "answer_ms": 9.0}), (7, "healthy-blind", {"answer_ms": 60.0}),
                              (7, "healthy-blind", NEVER)):
        rows = [{**r, **change} if r["cell"] == cell else r for r in GOOD]
        if missed(rows) != {bar}:
            wrong.append(f"bar {bar}, all of {cell} {change}: missed {missed(rows)}")
    for peak, want in ((30, "no"), (31, "close"), (39, "close"), (40, "yes")):
        rows = copy.deepcopy(GOOD)
        next(r for r in rows if r["cell"] == "refuse")["used_max"] = peak
        if pool.judge(rows)[1]["fills"] != want:
            wrong.append(f"{peak} of 40 in use is not said to be {want!r}")
    for cell, change, late in (("hang", {}, False), ("hang", {"answer_ms": 501.0, "arrived_ms": 495.0}, True), ("slow", {"wheels_ms": 501.0}, True),
                               ("hang-taps", {"after_ran_ms": 201.0}, True), ("fill-60", {"wheels_ms": 900.0}, False), ("fill-240", NEVER, False),
                               ("hang-tap1@ros", {"wheels_ms": 990.0}, True),
                               *((c, NEVER, True) for c in ("hang", "refuse", "hang-taps", "hang-tap1", "hang-long", "drip-long")),
                               ("hang-long", {**NEVER, "stop": "nothing to press"}, True),
                               ("hang", {"stop": "TypeError: Failed to fetch"}, True)):
        rows = copy.deepcopy(GOOD)
        next(r for r in rows if r["cell"] == cell).update(change)
        if bool(pool.judge(rows)[1]["calls for a fix row"]) != late:
            wrong.append(f"the fix rule on {cell} {change} is not {late}")
        if "stop" in change and missed(rows):       # counted, not void: it misses no bar of its own
            wrong.append(f"{cell} {change} missed {missed(rows)}")
        if "stop" in change and len(pool.judge(rows)[1]["STOP with no answer (inf below)"]) != 1:
            wrong.append(f"{cell} {change} is not named as unanswered")
    # an unanswered STOP is never void, and a voided attempt beside its good run is reported and costs no bar
    for cell in ("hang", "hang-tap1", "fill-240", "healthy", "hang-long"):
        if pool.why_void(cell, {**good(cell, 0), **NEVER, "search": "running", "goal_live": True, "moving_at_tap": True}):
            wrong.append(f"an unanswered STOP in {cell} is void")
    gone = {**good("hang", 0), "voided": "the search had ended (failed) before the tap"}
    rows = [*copy.deepcopy(GOOD), gone]
    if missed(rows) or len(pool.judge(rows)[1]["voided attempts"]) != 1:
        wrong.append("a voided attempt beside its good run is not only reported")
    # a tap cell's STOP is told in two halves, and one that never arrived is the longest wait
    for change, want in (({"arrived_ms": 700.0, "answer_ms": 709.0}, ([3.0, 700.0], [6.0, 9.0])),
                         ({**NEVER, "arrived_ms": None}, ([3.0, float("inf")], [6.0, float("inf")]))):
        rows = copy.deepcopy(GOOD)
        next(r for r in rows if r["cell"] == "hang-taps").update(change)
        got = pool.judge(rows)[1]["hang-taps"]
        got = got["in the browser, tap to server, ms"], got["at the server, arrival to answer, ms"]
        if got != want:
            wrong.append(f"the halves of {change} are {got}, not {want}")
    # full is every thread in use for a second, not for one sample
    for used, want in (([39, 40] * 100, None), ([39] * 10 + [40] * 40, None), ([39] * 10 + [40] * 60, 0.2)):
        got = pool.full_since([{"t": i * 0.02, "used": u, "size": 40} for i, u in enumerate(used)])
        if got != want:
            wrong.append(f"{used[:12]}... x {len(used)} is full since {got}, not {want}")
    # every attempt is a row with its reason, three at most, and a restart goes on where it stopped
    ended = {**good("hang", 0), "search": "failed", "goal_live": True, "moving_at_tap": True}
    for tried, runs, want in ((0, [ended, {**ended, "search": "running"}], [True, False]), (0, [ended] * 9, [True] * 3), (2, [ended] * 9, [True])):
        left = iter(runs)
        pool.one = lambda *a, **k: next(left)
        got = list(pool.counted(("hang", 0), tried))
        if [bool(r["voided"]) for r in got] != want or [r["attempt"] for r in got] != list(range(tried, tried + len(want))):
            wrong.append(f"attempts after {tried}: {[(r['attempt'], r['voided']) for r in got]}")
    print("\n".join(wrong) or f"judge_check: the good set passes, {len(BAD) + 3} bad ones each miss their bar, the verdict and the fix rule hold")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
