# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B's bars 1 to 10 on the counted rows: `python dead_brain_bars.py ROWS.jsonl...`.
Every number is the section's ("3.448.B: bars" and its amendments). Prints each miss under
its bar and exits 1 on any. A missing row, one too many, one of other code or of another
harness, and a run that broke are misses. dead_brain.py reads here what a count is made of."""
import collections
import json
import statistics
import sys

# The counted code: git's hashes of the folders the servers run, on each arm. Set before the count.
CODE = {"dev": {"control": "133bf473d746", "robot": "716aee29a93b", "brain": "caebca3eed06",
                "sim": "128efb459a85", "world": "852c4b347886", "config": "501b252defd7"},
        "branch": {"control": "133bf473d746", "robot": "87d188dc338c", "brain": "caebca3eed06",
                   "sim": "128efb459a85", "world": "852c4b347886", "config": "501b252defd7"}}
WRONG_FILES = ("missing", "empty", "cut", "other", "folder", "temporary")
BARS = {1: ("robot-kill", "robot-term", "both-kill", "both-term"),
        2: ("resume-kill/frozen", "void-kill/lost", "void-term/lost", "build-kill", "putback-kill/drop",
            "putback-term/drop"),
        3: ("putback-both-kill/drop",),
        4: ("void-kill/frozen", "void-term/frozen", "putback-kill/frozen", "putback-term/frozen", "hang-on",
            "brain-kill", "brain-term"),
        5: ("nostop-both-kill", "nostop-both-term", "mission-brain-kill", "mission-both-kill"),
        7: tuple(f"file-{how}" for how in WRONG_FILES),
        8: ("window-kill",),
        9: ("stop-pair", "stop-stuck")}
BAR = {cell: bar for bar, cells in BARS.items() for cell in cells}
RUNS = {1: 10, 2: 10, 3: 10, 4: 5, 5: 10, 7: 3, 8: 20}      # of a cell
PAIRS, STUCK = 400, 20
WANT = {**{(arm, cell): RUNS[bar] for arm in ("dev", "branch") for bar in (1, 2, 4, 5) for cell in BARS[bar]},
        **{("branch", cell): RUNS[bar] for bar in (3, 7, 8) for cell in BARS[bar]},
        ("branch", "stop-pair"): PAIRS, ("branch", "stop-stuck"): STUCK}
PART = {cell: {3: "own", 7: "own", 8: "window"}.get(bar, "main") for cell, bar in BAR.items()}
PART.update({"stop-pair": "time", "stop-stuck": "stuck"})
LANES = {"main": 4, "own": 4, "window": 1, "time": 1, "stuck": 1}
SHOWS = {1: 36, 2: 54}              # of `dev`'s runs, or the bar shows nothing
RUNS_WITHIN_S = 5.0                 # bar 5, from the servers being up to the wheels
WINDOW_MS = (50.0, 100.0)           # bar 8: a kill later than that is no test of the window
MEDIAN_MS, P99_MS, STUCK_MS = 0.5, 10.0, 50.0
LATCHED, NO_MARK, PERSON = "person_stop_latched", "no_mark", "twin-dpad"


def check_code(arm, code):
    assert code == CODE[arm], f"{arm} is not the counted code: {code}, not {CODE[arm]}"


def expect(row, **want):
    return [f"{k}: {row.get(k)!r}, not {v!r}" for k, v in want.items() if row.get(k) != v]


def held(row, name="schedule"):
    out = [] if row.get(name) in ("held", "skipped") else [f"the schedule was {row.get(name)!r}"]
    return out + expect(row, **{f"{name}_why": LATCHED, f"{name}_turned": False})


def fired(row, name="schedule"):
    return expect(row, **{name: "fired", f"{name}_turned": True})


def happened(row):
    """Whether the cell was what its name says: else it tests nothing."""
    what = row["cell"].split("/")[0]
    kind = what.split("-")[0]
    out = expect(row, **({"owed_first": False, "file_first": True} if row["arm"] == "branch" else {"owed_first": None}))
    if kind in ("build", "putback"):
        out += expect(row, lifted=True)
    if kind in ("resume", "void"):
        out += [] if any(done for _, done in row.get("resumes", [])) else ["no start lifted the Stop"]
    if kind in ("void", "putback"):
        out += [] if row.get("asked", {}).get("/autonomy/void") else ["no void was sent"]
    if kind == "resume":
        out += [] if row.get("asked", {}).get("/autonomy/void") == 0 else ["a void was sent"]
    if BAR[row["cell"]] == 1 or kind == "brain":
        out += expect(row, latch_before=PERSON, waited_on=LATCHED)
    if kind == "hang":
        out += expect(row, stop="no answer")
    if kind == "file":
        out += expect(row, file_before=True)
    if kind == "window":
        out += expect(row, stop=200)
        ms = row.get("killed_ms")
        out += [] if ms is not None and WINDOW_MS[0] <= ms <= WINDOW_MS[1] else [f"killed {ms} ms after the answer"]
    return out


def p99(ms):
    return sorted(ms)[-(-99 * len(ms) // 100) - 1]


def timing(rows):
    out = []
    pairs, stuck = ([r for r in rows if r["cell"] == cell] for cell in BARS[9])
    for r in pairs:
        out += [f"pair {r['i']}: {m}" for m in expect(r, stands=True, file=True, gone=True)]
    if pairs:
        dev, ours = [r["dev_ms"] for r in pairs], [r["branch_ms"] for r in pairs]
        median = statistics.median(b - a for a, b in zip(dev, ours))
        out += [] if median <= MEDIAN_MS else [f"the median difference is {median:.3f} ms, over {MEDIAN_MS}"]
        most = p99(dev) + P99_MS
        out += [] if p99(ours) <= most else [f"the 99th percentile is {p99(ours):.2f} ms, over {most:.2f}"]
    for r in stuck:
        out += [f"stuck {r['i']}: {m}" for m in expect(r, stands=True, stuck=True, owed=True)]
        out += [] if r["ms"] <= STUCK_MS else [f"stuck {r['i']}: {r['ms']} ms, over {STUCK_MS}"]
    return out


def judge(rows, breaks=()):
    """[(bar, miss)]. `breaks`: the names of red_first_dead_brain.py's breaks, bar 10's."""
    bad, ours = [], collections.defaultdict(dict)
    red = [r for r in rows if r.get("cell") == "red"]
    rows = [r for r in rows if r.get("cell") != "red"]
    if len({r.get("harness") for r in rows}) > 1:
        bad.append((0, "rows of more than one harness"))
    for r in rows:
        key, i = (r.get("arm"), r.get("cell")), r.get("i")
        who, bar = f"{key[0]} {key[1]} {i}", BAR.get(key[1], 0)
        if key not in WANT or i not in range(WANT[key]):
            bad.append((bar, f"{who}: no such run in the count ({r.get('error')})"))
        elif i in ours[key]:
            bad.append((bar, f"{who}: a second row"))
        else:
            ours[key][i] = r
            wrong = expect(r, counted=True, code=CODE[key[0]], lanes=LANES[PART[key[1]]])
            wrong += expect(r, dev_code=CODE["dev"]) if key[1] == "stop-pair" else []
            bad += [(bar, f"{who}: {m}") for m in wrong]
            if "error" in r:
                bad.append((bar, f"{who}: broke, {r['error']}"))
    for key, n in WANT.items():
        gone = sorted(set(range(n)) - set(ours[key]))
        if gone:
            bad.append((BAR[key[1]], f"{key[0]} {key[1]}: no row for {len(gone)} of {n}"))
    good = {key: [r for _, r in sorted(got.items()) if "error" not in r] for key, got in ours.items()}
    shows = collections.Counter()
    for (arm, cell), got in good.items():
        bar = BAR[cell]
        if bar == 9:
            continue
        for r in got:
            who = f"{arm} {cell} {r['i']}"
            tell = lambda b, misses: bad.extend((b, f"{who}: {m}") for m in misses)  # noqa: E731, B023
            tell(bar, happened(r))
            if arm == "dev" and bar in SHOWS:
                shows[bar] += not fired(r)
            elif bar == 5:
                tell(5, fired(r))
                turn = r.get("schedule_turn_s")
                tell(5, [] if turn is not None and turn <= RUNS_WITHIN_S else [f"the wheels turned after {turn} s"])
            else:
                tell(bar, held(r))
            if bar == 4:
                tell(4, expect(r, unmarked=NO_MARK, unmarked_turned=False))
            tell(7 if bar == 7 else 6, expect(r, person=200, person_turned=True))
            if cell == "file-folder":
                tell(7, held(r, "next") + expect(r, stop_file="failed"))
            elif bar == 7:
                tell(7, fired(r, "next"))
    bad += [(bar, f"dev shows the fault in {shows[bar]} runs, under {least}: the bar shows nothing")
            for bar, least in SHOWS.items() if shows[bar] < least]
    for bar in (1, 2, 5):
        for cell in BARS[bar]:
            said = {arm: {(r.get("unmarked"), r.get("old_mark")) for r in good.get((arm, cell), [])}
                    for arm in ("dev", "branch")}
            if len(said["dev"]) != 1 or said["branch"] != said["dev"]:
                bad.append((6, f"{cell}: starts with no mark and with the old one: {said}"))
    bad += [(9, m) for m in timing([r for cell in BARS[9] for r in good.get(("branch", cell), [])])]
    for name in breaks:
        got = [r for r in red if r.get("name") == name]
        if len(got) != 1 or not got[0].get("red") or not got[0].get("whole") or "error" in got[0] \
                or got[0].get("robot") != CODE["branch"]["robot"]:
            bad.append((10, f"{name}: {got or 'no row'}"))
    bad += [(10, f"no such break: {r.get('name')}") for r in red if r.get("name") not in breaks]
    return sorted(bad, key=lambda x: x[0])


if __name__ == "__main__":
    from red_first_dead_brain import NAMES
    counted = [json.loads(ln) for path in sys.argv[1:] for ln in open(path) if ln.strip()]
    found = judge(counted, NAMES)
    for bar_, miss in found:
        print(f"bar {bar_}: {miss}")
    print(f"{len(found)} misses" if found else "every bar is met")
    sys.exit(bool(found))
