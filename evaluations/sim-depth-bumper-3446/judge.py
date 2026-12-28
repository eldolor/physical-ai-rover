"""3.446: the bars, judged from the rows of the two arms.

    python evaluations/sim-depth-bumper-3446/judge.py <rows> [seed]        (B's seed if none is given)

<rows>/base and <rows>/branch hold what each script kept (`run.sh` in B, seed 3446; `run.py` in C). Bars 5, 9, 11 and 12
are commands of their own; every other bar is here. Exit 1 if any misses.
"""
import gzip
import json
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from tests import footprint_sweep as fs  # noqa: E402

ROOT = Path(sys.argv[1])
SEED = (sys.argv[2:] or ["3446"])[0]
missed = []


def load(arm, name):
    with gzip.open(ROOT / arm / f"{name}.jsonl.gz", "rt") as f:
        return [json.loads(line) for line in f]


def bar(n, ok, text):
    if not ok:
        missed.append(n)
    print(f"bar {n}: {'met' if ok else 'MISSED'}: {text}")


if SEED != "3446":                  # C's rows come from `run.py`: every piece whole, one size, its rows unchanged
    import run
    of = {"scripts": set(), "python": set(), "container": set()}
    for arm, name, cmds, files in run.pieces(int(SEED), 1):
        stamp = json.loads((ROOT / arm / f"{name}.done.json").read_text())
        assert stamp["divisor"] == 1 and stamp["seed"] == int(SEED) and stamp["commands"] == cmds, stamp
        assert stamp["commit"].split() == [(ROOT / a / "commit").read_text().strip() for a in
                                           {"both": ("base", "branch"), "step": ("branch",)}.get(arm, (arm,))], stamp
        assert stamp["rows"] == {f: run.sha(ROOT / f) for f in files}, f"{arm} {name}: the rows were changed"
        for k in of:
            of[k].add(stamp[k])
    assert len(of["scripts"]) == len(of["python"]) == 1, of
    print("scripts", *of["scripts"], "python", *of["python"], "containers", *sorted(of["container"]))

commits = [(ROOT / arm / "commit").read_text().split() for arm in ("base", "branch")]
assert all(len(c) == 1 for c in commits), f"an arm was not a clean commit: {commits}"
assert commits[0] != commits[1], "both arms are the same commit"
print("base", *commits[0], "branch", *commits[1])

# 1, 2: kind, pan, zone, reading less truth, truth, heading
e = load("branch", f"errors-{SEED}")
assert len(e) > 100_000, len(e)
for kind, near in (("row", 0.15), ("scalar", 32.5)):
    d = [r[3] for r in e if r[0] == kind]
    bar(1, sum(v > 0.05 for v in d) == 0, f"{kind}: {sum(v > 0.05 for v in d)} of {len(d)} over 0.05 above, worst {max(d):+.3f}")
    bar(2, min(d) >= -near, f"{kind}: nearest {min(d):+.3f} (bar -{near})")

# 3: true room, forward_clearance (None: nothing in range), source, scalar
old, new = load("base", f"veto-{SEED}"), load("branch", f"veto-{SEED}")
assert [r[0] for r in old] == [r[0] for r in new], "the two arms saw other poses"
assert len(new) == 4 * 60 * 24, len(new)
inf = float("inf")
close = [(r[0], inf if r[1] is None else r[1]) for r in new if r[0] <= 40.0]
bar(3, max(v - t for t, v in close) <= 0.6, f"veto: worst {max(v - t for t, v in close):+.3f} over {len(close)} poses to 40 cm")
for line in (5.0, 6.5, 19.5, 20.0, 34.5):
    b, a = ([inf if r[1] is None else r[1] for r in rows] for rows in (old, new))
    fresh = [r[0] for x, y, r in zip(b, a, new) if x <= line < y]
    bar(3, not any(t <= line for t in fresh), f"line {line:g}: newly allowed {len(fresh)}, true room at or under it "
        f"{sum(t <= line for t in fresh)}; newly refused {sum(y <= line < x for x, y in zip(b, a))}")
disc = load("branch", "disc")
bar(3, max(r[0] for r in disc) <= 1.0 and max(r[1] for r in disc) <= 0.0,
    f"disc: row {max(r[0] for r in disc):+.2f}, scalar {max(r[1] for r in disc):+.2f}")

# 4, 6
for stop, floor in (("5", 4.5), ("20", 18.0)):
    for speed, lag in (("0.1", 0), ("0.3", 0), ("0.1", 2)):
        name = f"truth-{stop}cm-{speed}ms-lag{lag}-{SEED}"
        b, a = load("base", name), load("branch", name)
        assert [r["job"] for r in b] == [r["job"] for r in a] and len(a) == 1440
        touch = sum(r["min_G"] < min(r["G0"], fs.G_BAR_CM) - 1e-6 for r in a)
        moved = [r["T_after_move"] for r in a if "T_after_move" in r]
        bar(4, touch == 0 and min(moved) >= floor, f"{name}: {len(a)} runs, contacts {touch}, least room {min(moved):.2f} (bar {floor})")
        # Bar 4's runs, the lagged ones too (B judged only those with no lag).
        travel = [statistics.fmean(r["travel"] for r in rows) for rows in (b, a)]
        room = [statistics.median(r["last_T"] for r in rows if r["why"] and "T_after_move" in r) for rows in (b, a)]
        bar(6, travel[1] >= travel[0] and room[1] <= room[0], f"{name}: mean travel {travel[0]:.3f} to {travel[1]:.3f}, "
            f"median room at the stop {room[0]:.2f} to {room[1]:.2f}")
    b, a = load("base", f"astern-{stop}cm-{SEED}"), load("branch", f"astern-{stop}cm-{SEED}")
    bar(4, a == b and len(a) == 1440, f"astern at {stop}: {sum(x != y for x, y in zip(a, b))} of {len(a)} runs differ")

# 7
pairs = []
for stop in ("5", "20"):
    b, a = load("base", f"missions-{stop}cm-{SEED}"), load("branch", f"missions-{stop}cm-{SEED}")
    assert [r["job"] for r in b] == [r["job"] for r in a] and len(a) == 120
    pairs += [(x["found"], y["found"]) for x, y in zip(b, a)]
    cells = [statistics.fmean(r["cells"] for r in rows) for rows in (b, a)]
    least = [min(r["least"] for r in rows) for rows in (b, a)]
    bar(7, cells[1] >= 0.85 * cells[0] and least[1] >= min(1.0, least[0]),
        f"stop {stop}: cells {cells[0]:.2f} to {cells[1]:.2f} ({cells[1] / cells[0]:.3f}), least gap {least[0]:.2f} to {least[1]:.2f}, "
        f"FORWARDs refused {sum(r['refused'] for r in b)} to {sum(r['refused'] for r in a)}")
found = [sum(p[k] for p in pairs) for k in (0, 1)]
bar(7, len(pairs) == 240 and found[1] >= found[0] - 8, f"finds of {len(pairs)}: {found[0]} to {found[1]}; gained "
    f"{sum(y > x for x, y in pairs)}, lost {sum(x > y for x, y in pairs)}")
b, a = ([r["outcome"] for r in load(arm, "explore-300-360")] for arm in ("base", "branch"))
bar(7, len(a) == len(b) == 60 and a.count("found") >= b.count("found"), f"explore: found {b.count('found')} to {a.count('found')} of {len(a)}")

# 8, 10
b, a = load("base", f"digest-{SEED}"), load("branch", f"digest-{SEED}")
bar(8, a == b and len(a) == 4 and all(r["poses"] == 500 for r in a), f"{sum(x[k] != y[k] for x, y in zip(a, b) for k in x)} of {sum(len(x) - 2 for x in a)} digests differ")
step = load("step", f"digest-{SEED}")
assert len(step) == len(a) == 4
bar(8, all(x["jpeg"] != y["jpeg"] for x, y in zip(step, a)), "its own check: another FPV_STEP changes every picture's hash")
b, a = load("base", f"noise-{SEED}"), load("branch", f"noise-{SEED}")
bar(10, a == b and len(a) == 800, f"{sum(x != y for x, y in zip(a, b))} of {len(a)} poses drop other readings")

# 13: `same.py cost` in turn, one line a run
cost = {arm: [float(line.split()[2]) for line in (ROOT / arm / "cost.txt").read_text().splitlines()] for arm in ("base", "branch")}
assert len(cost["base"]) == len(cost["branch"]) == 5, cost
ratio = statistics.median(cost["branch"]) / statistics.median(cost["base"])
bar(13, ratio <= 1.25, f"median {statistics.median(cost['base']):.3f} to {statistics.median(cost['branch']):.3f} ms, {ratio:.2f} times")

# 14
for arm in ("base", "branch"):
    rows = load(arm, "live-scaled_house")
    bar(14, len(rows) == 4 and all(r["clean"] and not r["contact"] and r["reads_per_s"] >= 10 and r["longest_wait_s"] <= 0.5 for r in rows), arm)
    for r in rows:
        print("   ", {k: r[k] for k in ("stop_cm", "turn_deg", "outcome", "path_m", "least_gap_cm", "reads_per_s", "longest_wait_s")})

# 15: trips home from a nook, a pair where either arm got in; a pair is one nook, depth and way in
if SEED != "3446":
    DEPTHS = ("4 to 8 cm", "8 to 13 cm", "13 to 19 cm")
    b, a = load("base", f"nooks-{SEED}"), load("branch", f"nooks-{SEED}")
    same = ("house", "nook", "seed", "depth", "runway", "want_cm")
    assert [[r[k] for k in same] for r in b] == [[r[k] for k in same] for r in a], "the two arms made other trips"
    assert len({(r["house"], r["seed"], r["depth"], r["runway"]) for r in a}) == len(a) == 1440
    docked, trips = lambda r: r["return"] == "docked", [(x, y) for x, y in zip(b, a) if x["in_nook"] or y["in_nook"]]  # noqa: E731
    touch = sum(y["min_gap_cm"] <= 0.0 for y in a)          # every trip, one that did not get in too
    bar(15, touch == 0 and len(trips) >= 1300, f"{len(trips)} pairs, {touch} contacts on the branch; in the nook on one arm only "
        f"{sum(x['in_nook'] != y['in_nook'] for x, y in trips)}")
    split = [("all", 0.01, trips)]
    split += [(h, 0.02, [t for t in trips if t[0]["house"] == h]) for h in sorted({r["house"] for r in a})]
    split += [(name, 0.02, [t for t in trips if t[0]["depth"] == k]) for k, name in enumerate(DEPTHS)]
    for name, share, some in split:
        lost, won = sum(docked(x) > docked(y) for x, y in some), sum(docked(y) > docked(x) for x, y in some)
        most, by = math.floor(share * len(some)), {}
        for x, y in some:
            by[x["house"], x["seed"]] = by.get((x["house"], x["seed"]), 0) + docked(y) - docked(x)
        bar(15, lost - won <= most, f"{name}: docked {sum(docked(x) for x, _ in some)} to {sum(docked(y) for _, y in some)} of {len(some)}; "
            f"lost {lost}, gained {won}, net {lost - won} fewer (at most {most}); nooks with fewer {sum(v < 0 for v in by.values())}, "
            f"with more {sum(v > 0 for v in by.values())}")

print("MISSED: bars " + ", ".join(map(str, sorted(set(missed)))) if missed else "every bar judged here is met")
sys.exit(bool(missed))
