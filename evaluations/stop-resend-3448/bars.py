# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448's bars 1 to 9 on the counted rows: `python bars.py ROWS.jsonl...`. Every number is
the section's. Prints each miss under its bar, exits 1 on any. Bar 5's second count (M125,
the cell `moment2`) is judged apart, and its extra starts are printed: a record, no bar."""
import collections
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("red_first_3448", HERE / "red_first.py")
_red = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_red)
BREAKS = {b[0]: b[1] for b in _red.BREAKS}          # bar 9's: name -> what it stands for
# The counted code: git's hash of `control/` on each arm. Not HEAD's, which moves on.
CODE = {"dev": "8604c45138ab", "branch": "a3d1dbf35a27"}
AGAIN = 2                       # a run that tests nothing is made again at most so often
PERSON = "twin-dpad"
MODES, BACKS = ("drop", "frozen", "slow"), (6.0, 17.0)
GRID = [(m, b) for m in MODES for b in BACKS]
N = 10
HELD_AT_LEAST = 25              # bar 1, of 60
LATCH_S = 5.0
CONFIRM_S = 2.5                 # bars 3 and 4: a 2xx by then is an answered Stop
ANSWER_S, ANSWER_MOST_S = 2.8, 5.0
LEAVES_S = 0.1                  # bars 3 and 5
POLL_S = 0.25
ZONES_S = 10.0
BEFORE_S = 0.5
MOVE_AFTER_S = 0.05             # bar 5
WATCHED_S, WHEELS_S = 10.0, 0.15     # bar 6
TIME_PAIRS, TIME_MS = 100, {"stop_arrives_ms": 5.0, "stop_ms": 10.0, "start_ms": 3.0}
EXIT_S = 7.5
# "The D-pad verb runs its full distance": all its seconds, and within this of the same verb undisturbed.
FULL = 0.95
RED = ("part 1", "part 2", "part 3", "part 4", "a 401 to the /stop", "a 500 to the /stop",
       "a proxy's 404 to the relatch", "zones over the dock", "a mid-mission /stop",
       "a mission's own end, the server silent")
NEWER, TERM = ("newer-stop", "newer-dpad", "newer-start"), ("term-putback", "term-stop")
BAR = {"relatch": 1, **dict.fromkeys(NEWER, 2), "idle": 3, "running": 4, "zones": 4, "before": 4,
       "moment": 5, "board": 6, "time": 7, **dict.fromkeys(TERM, 8), "red": 9}
SEEDS = range(3448001, 3449000)
SECOND_CELLS = ("moment2", "moment2-began", "moment2-extra", "moment2-extra-stop", "moment2-dev")
SECOND_SEEDS = range(3449001, 3449061)      # run i has the i-th
# (arm, cell) -> (mode, length) -> runs.
WANT = {**{(arm, cell): {g: N for g in GRID} for arm in ("dev", "branch") for cell in ("relatch", "idle", "running")},
        **{(arm, "board"): {g: 5 for g in GRID} for arm in ("dev", "branch")},
        **{(arm, "moment"): {(None, None): 60} for arm in ("dev", "branch")},
        **{("branch", c): {("drop", back): N} for c, back in (
            ("zones", 17.0), ("before", 6.0), ("newer-stop", 17.0), ("newer-start", 17.0), ("newer-dpad", 27.0),
            ("term-putback", 2.0), ("term-stop", 2.0))}}


def ok(end):
    return isinstance(end, int) and 200 <= end < 300


def confirmed(row):
    """Whether the first `/stop` this Stop sent got its 2xx within 2.5 s of the Stop."""
    asks = row["stop_asks"]
    return bool(asks) and ok(asks[0][2]) and asks[0][1] <= CONFIRM_S


def one_stop(row):
    """One `/stop` left, while the person waited, and no other by itself. A server that
    answers every request in 2 s was heard: else nothing here tests a Stop that is."""
    asks = row["stop_asks"]
    out = [] if len(asks) == 1 else [f"{len(asks)} /stop left"]
    out += [] if asks and asks[0][0] <= row["stop_s"] else ["no /stop left before the answer"]
    return out + ([] if row["mode"] != "slow" or confirmed(row) else ["a server that answers in 2 s was not heard"])


def expect(row, **want):
    return [f"{k}: {row.get(k)!r}, not {v!r}" for k, v in want.items() if row.get(k) != v]


def most(name, got, limit):
    return [] if got is not None and got <= limit else [f"{name}: {got}, over {limit}"]


def running(r):
    heard, code = confirmed(r), r["stop"]["code"]
    first_ok = bool(r["stop_asks"]) and ok(r["stop_asks"][0][2])
    out = one_stop(r) + expect(r, bad_polls=[])
    out += [] if code == 200 and r["stop"]["stopped"] is True else [f"the Stop: {code}, stopped {r['stop']['stopped']}"]
    said = r["stop"]["robot_answered"]
    out += [] if said is heard else [f"robot_answered: {said}, not {heard}"]
    out += most("the Stop's answer", r["stop_s"], ANSWER_MOST_S if heard else ANSWER_S)
    for path in ("/health", "/mission/status"):
        out += most(path, r["worst"].get(path), POLL_S)
    return out + expect(r, again=200, again_sent=0 if first_ok else 1, next=200, next_moved=True)


def relatch(r):
    # From the server's return. The latch is first read when the refused start has answered.
    seen_s = None if r["latch_s"] is None else max(r["latch_s"], round(r["start_s"] - r["back_at"], 2))
    return most("the latch", seen_s, LATCH_S) + expect(
        r, lifted=True, latch=PERSON, unmarked_start=409, next=200, next_moved=True)


def idle(r):
    heard = confirmed(r)
    out = one_stop(r) + most("the Stop's answer", r["stop_s"], ANSWER_S)
    out += [] if (r["stop"]["code"], r["stop"]["robot_answered"]) == ((200, True) if heard else (503, False)) \
        else [f"the Stop: {r['stop']['code']}, {r['stop']['robot_answered']}, and heard is {heard}"]
    out += most("the /stop left", r["stop_asks"][0][0] if r["stop_asks"] else None, LEAVES_S)
    return out + expect(r, next=200, next_moved=True)


def newer(r):
    said = [v.get("latched") for v in r["void_said"]]
    out = expect(r, counts=True) + decision_lost(r["cell"], r)
    if r["cell"] == "newer-stop":
        out += [f"a void latched over it: {said}"] if any(said) or not said else []
    elif r["cell"] == "newer-start":
        out += [f"a void latched over it: {said}"] if any(said) or not said else []
    return out


def decision_lost(cell, r):
    """Whether the newer decision stood: asked of a run that does not count too. There a
    void may have latched before it, which is no miss, so `void_said` is not read here."""
    out = expect(r, lifted=True)
    if cell == "newer-stop":
        return out + expect(r, latch=PERSON, same_mark=True, next=200, next_moved=True)
    if cell == "newer-start":
        return out + expect(r, newer=200, latch=None, moved_after=True, newer_running=True)
    verb = r["verb"].get("result") or {}
    whole = r["verb"].get("executed") is True and verb.get("moved", 0) >= verb.get("requested", 1)
    out += [] if whole else [f"the verb was cut: {r['verb']}"]
    return out + ([] if r["distance_m"] >= FULL * r["full_m"] > 0 else [f"{r['distance_m']} m of {r['full_m']}"])


def uncounted(rows):
    """(how many by (arm, cell, mode), what such runs show all the same). M121: a move
    after a Stop, or a newer decision lost, is not dropped as "tests nothing"."""
    many, found = collections.Counter(), []
    for r in rows:
        if not r["cell"].endswith("-uncounted"):
            continue
        cell = r["cell"].removesuffix("-uncounted")
        many[r["arm"], cell, r["mode"]] += 1
        what = [f"a run of {cell} is never made again"]
        if cell in NEWER:
            # The Stop was back before the start came, which has no mark: rightly refused.
            refused = cell == "newer-start" and (r["void_first"], r["newer"], r["latch"]) == (True, 409, PERSON)
            what = [] if refused else decision_lost(cell, r)
        elif cell == "board":
            moved = r["turning_at_stop"] or r["moved_after"] or any(a[1] or a[2] for a in r["after"])
            what = [f"the wheels turned, and stood at {r['still_at']} s"] if moved else []
        found += [f"{r['arm']} {cell} {r['mode']} {r['back_s']} {r['i']} {w}" for w in what]
    return many, found


def misses(r):
    """What one branch run does not meet."""
    cell = r["cell"]
    if cell == "relatch":
        return relatch(r)
    if cell in NEWER:
        return newer(r)
    if cell == "idle":
        return idle(r)
    if cell == "running":
        return running(r)
    if cell == "zones":
        # `zones_in`: the mission left the one over its dock out, or the restore had no work.
        return running(r) + expect(r, zones_in=["z1"]) + most("the zones", r["zones_back_s"], ZONES_S)
    if cell == "before":
        got = r["stop"]
        return ([] if (r["first"]["robot_answered"], got["code"], got["robot_answered"]) == (True, 200, None)
                else [f"the Stops: {r['first']['robot_answered']}, {got['code']}, {got['robot_answered']}"]) \
            + most("the answer", r["stop_s"], BEFORE_S) + expect(r, stop_asks=[], next=200, next_moved=True)
    if cell in ("moment", "moment2"):
        late = [t for t in r["late_moves"] or [] if t > MOVE_AFTER_S]
        return most("the /stop came", r["arrived_s"], LEAVES_S) + ([f"moves after it: {late}"] if late else [])
    if cell == "board":
        return board(r)
    if cell in TERM:
        return most("the exit", r["exit_s"], EXIT_S) + (expect(r, latch=PERSON) if cell == "term-putback" else
                                                       expect(r["stop"], robot_answered=False))
    return []


def board(r):
    return ([] if r["watched_s"] >= WATCHED_S else [f"watched {r['watched_s']} s"]) + (
        [] if r["still_at"] is not None else ["the wheels never stood"]) + (
        [] if r["turning_at_stop"] or r["moved_after"] else ["the wheels never turned: it tests nothing"])


def answered_put_back(r):
    return any(ok(ask[2]) for ask in r["relatch_asks"])


def judge(rows):
    """[(bar, miss)]: every miss, a run missing or too many among them."""
    out, seen = [], collections.Counter()
    add = lambda bar, *what: out.append((bar, " ".join(map(str, what))))  # noqa: E731
    codes = {arm: {r.get("code", "?+") for r in rows if r["arm"] == arm} for arm in ("dev", "branch")}
    for arm, got in codes.items():
        if got != {CODE[arm]}:
            add(0, arm, "is not the counted code:", sorted(got), "for", CODE[arm])
    again = collections.Counter((r["arm"], r["cell"].removesuffix("-uncounted"), r["mode"], r["back_s"], r["i"])
                                for r in rows if r["cell"].endswith("-uncounted"))
    for k, n in again.items():
        if n > AGAIN:
            add(BAR[k[1]], k, f"was made again {n} times")
    if any(r["cell"].startswith("moment2") for r in rows):
        add(5, "rows of the second count are among the first's")
        rows = [r for r in rows if not r["cell"].startswith("moment2")]
    rows = [r for r in rows if not r["cell"].endswith("-uncounted")]        # `uncounted()` reads the rest of them
    keys = collections.Counter((r["arm"], r["cell"], r.get("mode"), r.get("back_s"), r.get("i")) for r in rows
                               if r["cell"] != "red")
    for k, n in keys.items():
        if n > 1:
            add(BAR[k[1]], k, f"is there {n} times")
    bad = [r for r in rows if "error" in r]
    for r in bad:
        add(BAR[r["cell"]], r["arm"], r["cell"], r.get("mode"), r.get("i"), "error:", r["error"])
    rows = [r for r in rows if "error" not in r]
    for r in rows:
        want = WANT.get((r["arm"], r["cell"]))
        if want is not None:
            seen[(r["arm"], r["cell"], r["mode"], r["back_s"])] += 1
            if (r["mode"], r["back_s"]) not in want:
                add(BAR[r["cell"]], r["arm"], r["cell"], r["mode"], r["back_s"], "is no run of the count")
            if r["seed"] not in SEEDS:
                add(BAR[r["cell"]], r["arm"], r["cell"], "seed", r["seed"], "is not the count's")
            if r["arm"] == "branch":
                try:
                    found = misses(r)
                except (KeyError, TypeError, IndexError) as e:
                    found = [f"the row is not whole: {e!r}"]
                for m in found:
                    add(BAR[r["cell"]], r["cell"], r["mode"], r["back_s"], r["i"], m)
    for (arm, cell), want in WANT.items():
        for (mode, back), n in want.items():
            if seen[(arm, cell, mode, back)] != n:
                add(BAR[cell], arm, cell, mode, back, f"has {seen[(arm, cell, mode, back)]} runs, not {n}")
    # The same moments on both arms.
    at = {arm: {(r["cell"], r["mode"], r["back_s"], r["i"]): r["seed"] for r in rows
                if r["arm"] == arm and ("dev", r["cell"]) in WANT} for arm in ("dev", "branch")}
    for k in sorted(set(at["dev"]) & set(at["branch"]), key=str):
        if at["dev"][k] != at["branch"][k]:
            add(BAR[k[0]], k, "has another seed on dev")
    pick = lambda arm, cell: [r for r in rows if (r["arm"], r["cell"]) == (arm, cell)]  # noqa: E731
    # 1: what the change is for, and the put-back really held.
    held = sum(bool(r["voids"][0] or r["voids"][1]) for r in pick("branch", "relatch"))
    if held < HELD_AT_LEAST:
        add(1, f"the put-back was held in {held}, under {HELD_AT_LEAST}")
    for r in pick("dev", "relatch"):
        if not answered_put_back(r) and r["latch"] is not None:
            add(1, "dev kept a latch whose put-back got no answer:", r["mode"], r["back_s"], r["i"])
    # 6: against dev, in each mode.
    for r in pick("dev", "board"):
        for m in board(r):
            add(6, "dev", r["mode"], r["i"], m)
    for mode in MODES:
        dev, branch = ([r["still_at"] for r in pick(arm, "board") if r["mode"] == mode and r["still_at"] is not None]
                       for arm in ("dev", "branch"))
        if dev and branch and max(branch) > max(dev) + WHEELS_S:
            add(6, mode, f"the wheels stood at {max(branch)} s, on dev at {max(dev)}")
    # 7
    timed = pick("branch", "time")
    if len(timed) != 1:
        add(7, f"{len(timed)} timings, not 1")
    for r in timed:
        if not {"pairs", "dev_code", *TIME_MS} <= set(r):
            add(7, "the timing's row is not whole")
            continue
        if r["pairs"] < TIME_PAIRS:
            add(7, f"{r['pairs']} pairs")
        if r["dev_code"] != CODE["dev"]:
            add(7, "timed against", r["dev_code"])
        for k, limit in TIME_MS.items():
            pairs = sorted(b - a for a, b in zip(r[k]["dev"], r[k]["branch"]))
            n = len(pairs)
            median = (pairs[(n - 1) // 2] + pairs[n // 2]) / 2 if pairs else None
            if n != r["pairs"] or median > limit:
                add(7, f"{k}: a median of {median} ms over {n} pairs, limit {limit}")
    # 9
    red = [r for r in rows if r["cell"] == "red"]
    for r in red:
        if r["red"] is not True:
            add(9, r["name"], "broken, and no test failed")
    names = collections.Counter(r["name"] for r in red)
    for name in sorted(set(names) | set(BREAKS)):
        if names[name] != 1 or name not in BREAKS:
            add(9, f"the break {name!r} has {names[name]} rows")
    for part in RED:
        if not any(r["part"] == part for r in red):
            add(9, "no test was seen red for", part)
    return out


def judge_second(rows):
    """Every miss of bar 5's second count: 60 runs an arm, on servers of their own. Not the extra starts'."""
    out, began = [], {(r["arm"], r.get("i", -1)) for r in rows if r["cell"] == "moment2-began"}
    rows = [r for r in rows if r["cell"] not in SECOND_CELLS[1:]]
    for arm in ("dev", "branch"):
        mine = [r for r in rows if r["arm"] == arm]
        made = collections.Counter(r.get("i", -1) for r in mine)
        out += [f"{arm} {i} began, no row" if not made[i] and (arm, i) in began else
                f"{arm} {i} is there {made[i]} times" for i in sorted({*made, *range(len(SECOND_SEEDS))})
                if made[i] != 1 or not 0 <= i < len(SECOND_SEEDS)]
        for r in mine:
            what = [] if r["cell"] == "moment2" else [f"a row of {r['cell']}"]
            what += [] if r.get("code") == CODE[arm] else [f"the code {r.get('code')}, not {CODE[arm]}"]
            what += [] if r["seed"] == SECOND_SEEDS[0] + r.get("i", -1) else [f"seed {r['seed']} is not the count's"]
            if "error" in r:
                what.append(f"error: {r['error']}")
            elif arm == "branch" and r["cell"] == "moment2":
                try:
                    what += misses(r)
                except (KeyError, TypeError, IndexError) as e:
                    what.append(f"the row is not whole: {e!r}")
            out += [f"{arm} {r.get('i')} {w}" for w in what]
    return out


def after_its_end(r):
    """A Stop of a mission that had ended by itself sends nothing: the end's own /stop was answered,
    and then `robot_answered` is null. False or true, a /stop was owed or sent."""
    return r.get("arrived_s", 0) is None and r["stop"]["code"] == 200 and r["stop"].get("robot_answered") is None \
        and r["stop"]["outcome"] not in ("cancelled", "running")


def extras(rows):
    """(what to print of the extra starts, what of it is for session management): of the branch's, a start
    that stood where dev's brain moved or was not tried, a Stop outside bar 5's limits, and any not on record."""
    said, tell = [], []
    for arm in ("dev", "branch"):
        mine = [r for r in rows if r["arm"] == arm]
        ours = [r for r in mine if r.get("code") == CODE[arm] and r["seed"] == SECOND_SEEDS[0] + r.get("i", -1)]
        of = {cell: collections.defaultdict(list) for cell in SECOND_CELLS}
        for r in ours:
            if r["cell"] in of:
                of[r["cell"]][r["i"]].append(r)
        whole = {i: xs[0] for i, xs in of["moment2-extra"].items() if len(xs) == 1 and "first_turn_s" in xs[0]}
        stood = {i: x for i, x in whole.items() if x["first_turn_s"] is None}
        said.append(f"{arm}: {len(whole)} extra starts, {len(stood)} stood, "
                    f"{sum(x['ended'] is True for x in whole.values())} ended by themselves within the watch")
        if len(mine) > len(ours):
            said.append(f"{arm}: {len(mine) - len(ours)} rows are not the count's, and left out here")
        ran = sorted({i for got in of.values() for i in got})
        lines = [f"{arm} {i}: NO RECORD of its extra start: "
                 f"{[x.get('broke', 'twice') for x in of['moment2-extra'][i]] or 'no row'}"
                 for i in ran if i not in whole]
        for i in ran:
            stops = of["moment2-extra-stop"][i]
            if len(stops) == 1 and after_its_end(stops[0]):
                said.append(f"{arm} {i}: the extra mission had ended before its Stop, which sent no /stop")
            elif len(stops) == 1 and "arrived_s" in stops[0]:
                lines += [f"{arm} {i}: the extra mission's Stop: {m}" for m in misses({**stops[0], "cell": "moment2"})]
            else:
                lines.append(f"{arm} {i}: NO RECORD of the extra mission's Stop: "
                             f"{[x.get('broke', 'twice') for x in stops] or 'no row'}")
        said += lines
        tell += lines if arm == "branch" else []
        for i, x in stood.items():
            devs = of["moment2-dev"][i]
            dev = devs[0] if len(devs) == 1 else {}
            tried = dev.get("from") == x["from"] and 200 <= (dev.get("start") or 0) < 300
            end = "moved from there" if tried and dev["first_turn_s"] is not None else \
                "stood there too" if tried else f"was not tried from there ({devs})"
            line = f"{arm} {i}: stood at {x['from']} (start {x['start']}, {x.get('error') or x['outcome']}); " \
                   f"dev's brain {end}"
            said.append(line)
            if arm == "branch" and end != "stood there too":
                tell.append(line)
    return said, tell


def read(*paths):
    return [json.loads(ln) for p in paths for ln in open(p) if ln.strip()]


if __name__ == "__main__":
    counted = read(*sys.argv[1:])
    second = [r for r in counted if r["cell"].startswith("moment2")]
    counted = [r for r in counted if not r["cell"].startswith("moment2")]
    bad = []
    if second:
        bad = judge_second(second)
        said, tell = extras(second)
        print("BAR 5, THE SECOND COUNT:", *(bad or ["met"]), sep="\n  ")
        print("The extra starts, a record and no bar:", *said, sep="\n  ")
        for what in tell:
            print("OF THE BRANCH'S EXTRA STARTS, for session management:", what)
        if not counted:
            sys.exit(bool(bad or tell))
        print("THE FIRST COUNT, all nine bars:")
        bad += tell
    found = judge(counted)
    for bar, miss in found:
        print(f"bar {bar}: {miss}")
    print(f"{len(found)} misses" if found else "every bar is met")
    many, shown = uncounted(counted)
    for (arm, cell, mode), n in sorted(many.items()):
        print(f"uncounted, made again: {arm} {cell} {mode}: {n}")
    print(f"uncounted in all: {sum(many.values())}")
    for what in shown:
        print("AN UNCOUNTED RUN SHOWS, for session management:", what)
    sys.exit(bool(found or shown or bad))
