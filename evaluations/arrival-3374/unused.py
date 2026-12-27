# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/unused.py

3.444: 3.374.C's unchanged fix (`44dfed1ca` against `6e651461f`) on missions
3.374 never used. It wraps `pair.py`'s job and `diagnose.py`'s end-thread
hold from outside; neither file changes. The bars N1, N2 and N3 and the
definitions are in `docs/plans/ros-alignment/3.444-held-turn-unused.md`.

    python evaluations/arrival-3374/unused.py starts --root BASE
    python evaluations/arrival-3374/unused.py endcheck --root BASE
    python evaluations/arrival-3374/unused.py base --root BASE [--minutes M]
    python evaluations/arrival-3374/unused.py pick
    python evaluations/arrival-3374/unused.py repeat --root BASE [--minutes M]
    python evaluations/arrival-3374/unused.py fix --root FIX [--minutes M]
    python evaluations/arrival-3374/unused.py surveys-base --root BASE [--minutes M]
    python evaluations/arrival-3374/unused.py surveys-fix --root FIX [--minutes M]
    python evaluations/arrival-3374/unused.py judge

A run goes on from its rows, starts no mission after M minutes, keeps every
finished row on SIGTERM to the pid in the folder's run.pid, and exits 3 while
missions are left, 4 when the list ran out short of 100 (N1 is not judged), 5
when N2's repeat differs, 6 once more than 5 of a phase's missions have errored
a first time (over restarts too); a refusal or a crash is 1. An errored mission
is run once more, alone: its first row goes to <set>.errored.jsonl, the second
stands. A mission with no row after LOST_S gets an errored row. Rows are in
`results/unused/`. Records only.
"""

import fcntl
import hashlib
import io
import json
import math
import os
import random
import signal
import subprocess
import sys
import threading
import time
from multiprocessing import Pool
from multiprocessing import TimeoutError as NoRow
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import diagnose  # noqa: E402
import pair  # noqa: E402

RESULTS = HERE / "results"
OUT = RESULTS / "unused"
BASE = "6e651461f1d9210ab099f7a1acb0d54188900da5"
FIX = "44dfed1cab68a54a5b9336437ec2d234aa07e19b"
ARM = "A2-graze"
SALTS = ["u1-", "u2-"]          # round 1 and round 2: one start a house each
HOUSE_SEED = "3444-houses"      # the houses' one shuffle
CEILING = 900                   # base missions, and the length of the list
NEED = 100                      # held, uncapped base missions for N1
N2_N = 55
N2_SEED = "3374-unused-n2"
SURVEYS = 100                   # houses, from usable()[300:]
SURVEY_FROM = 300
ROOM_GOOD = pair.ROOM_GOOD      # 0.95, 3.70 S2's bar, as F3 counted rooms
COVERAGE_LOSS = 0.01
N1_LIMIT = 0.10
NOT_IDENTICAL = 5               # exit code: N2's repeat differs
TOO_MANY_ERRORS = 6             # exit code: the phase stops
MAX_FIRST_ERRORS = 5            # first errors a phase may have, and errored base surveys
LOST_S = 3600                   # no row for this long: a mission hung or its worker died
# The committed list's hash (`starts`); the section file names the same.
LIST_SHA = "884f08456e4278f5"
# Used missions of results/pair/base/A2-graze.jsonl, all `found`, so the end
# thread has a live arrival to end. The first six were named by hand (three with
# a held turn, three without); the next six are the section's seeded pick.
ENDCHECK = [f"A2 graze {m} False" for m in (
    "procthor:val:4 21.5 15.5 210", "procthor:val:5 3.5 15.5 240",
    "complex_house_hazards 25.5 6.5 75", "procthor:val:4 4.5 13.5 240",
    "procthor:val:4 23.5 16.5 225", "procthor:val:5 12.5 21.5 120",
    "procthor:val:11 34.5 41.5 60", "procthor:val:13 21.5 10.5 0",
    "procthor:val:5 17.5 10.5 45", "procthor:val:5 3.5 14.5 240",
    "procthor:val:0 13.5 20.5 210", "procthor:val:13 8.5 32.5 240")]
FIRST_SIX = 6                   # the end thread must move in these and in the rest
ENDCHECK_HELD = 6               # how many of ENDCHECK have a held turn
ENDCHECK_SEED = "3444-endcheck-2"
# phase: (folder of its rows, set, the commit it runs)
PHASES = {"base": ("base", ARM, BASE), "repeat": ("again", ARM, BASE), "fix": ("fix", ARM, FIX),
          "surveys-base": ("surveys-base", "surveys", BASE),
          "surveys-fix": ("surveys-fix", "surveys", FIX)}


class Refused(SystemExit):
    pass


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def harness():
    """What every side must share: this file, what it wraps, and the list."""
    return {"pair": sha(HERE / "pair.py"), "diagnose": sha(HERE / "diagnose.py"),
            "unused": sha(__file__), "list": LIST_SHA}


def listed(out=OUT):
    path = out / "starts.json"
    if not path.exists():
        raise Refused(f"no {path}")
    if sha(path) != LIST_SHA:
        raise Refused(f"{path} is {sha(path)}, the pinned list is {LIST_SHA}")
    return json.loads(path.read_text())


# ---------- the list ----------

def used_starts(results=RESULTS):
    """Every (house, x, y, heading) any of 3.374's results holds."""
    used = set()

    def walk(x):
        if isinstance(x, dict):
            if {"house", "x", "y", "heading"} <= x.keys():
                used.add((x["house"], float(x["x"]), float(x["y"]), int(x["heading"])))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for path in sorted(results.rglob("*.json*")):
        if OUT.name in path.relative_to(results).parts:
            continue
        text = path.read_text()
        for one in (text.splitlines() if path.suffix == ".jsonl" else [text]):
            if one.strip():
                walk(json.loads(one))
    return used


def build_starts(picker, houses, used, salts=SALTS, n=CEILING):
    """(the first `n` starts, the houses passed over). One round a salt: each
    house in the given order gives the first unused start the picker has for
    that salt, so a house gives one start a round. A house whose picker raises,
    or has none unused, is passed over."""
    out, seen, passed = [], set(used), []
    for salt in salts:
        for house in houses:
            try:
                got = picker(house, salt)
            except Exception as e:  # noqa: BLE001 -- counted, with why
                passed.append([house, salt, f"{type(e).__name__}: {e}"[:200]])
                continue
            for x, y, heading in got:
                key = (house, float(x), float(y), int(heading))
                if key not in seen:
                    seen.add(key)
                    out.append([house, x, y, heading])
                    break
            else:
                passed.append([house, salt, "no unused start"])
            if len(out) == n:
                return out, passed
    raise Refused(f"the salts give only {len(out)} unused starts of {n}")


def house_order(usable):
    """Every house, shuffled once."""
    houses = ["complex_house_hazards"] + [f"procthor:val:{i}" for i in usable]
    random.Random(HOUSE_SEED).shuffle(houses)
    return houses


def make_list(root_out):
    """In a child with PAIR_ROOT set: the picker and the houses are the base
    tree's."""
    sweep = pair._sweep()
    s37 = sweep._load_3237()

    def picker(house, salt):
        s37.TARGET = sweep.target_of(house, "graze")
        sweep._env("graze", s37.TARGET)
        return s37.starts(house, False, salt=salt)
    from sim.maps.procthor import usable
    finds, passed = build_starts(picker, house_order(usable()), used_starts())
    os.environ.pop("SIM_LIDAR_GRAZE", None)
    surveys = []
    for i in usable()[SURVEY_FROM:]:
        n = pair.scatter(f"procthor:val:{i}", True)
        os.environ.pop("SIM_LOW_SCATTER", None)
        if n:                       # a house with no room for a low thing is passed over
            surveys.append([i, n])
        if len(surveys) == SURVEYS:
            break
    root_out.write_text(json.dumps({"finds": finds, "passed_over": passed, "surveys": surveys},
                                   separators=(",", ":")) + "\n")
    print(f"{root_out}: {len(finds)} finds, {len({p[0] for p in passed})} houses passed over, "
          f"{len(surveys)} surveys, sha {sha(root_out)}")


def find_task(start):
    house, x, y, heading = start
    return (ARM, ("A2", "graze", house, x, y, heading, False))


def survey_task(entry):
    return ("surveys", (f"procthor:val:{entry[0]}", None, "spacing", True))


def key_of_start(start):
    return pair.key_of(find_task(start))


def all_keys(data):
    return [key_of_start(s) for s in data["finds"]]


def survey_keys(data):
    return [pair.key_of(survey_task(e)) for e in data["surveys"]]


# ---------- the definitions, from rows alone ----------

def qualifies(row):
    """Held and uncapped, on a base row."""
    return not pair.errored(row) and row["held_turns"] >= 1 and not row["capped"]


def found(row):
    """A capped mission is never a find."""
    return row.get("outcome") == "found" and not row.get("capped")


def first_hundred(keys, rows, need=NEED):
    """The first `need` qualifying base missions in the LIST's order, never
    the order they finished. None until every earlier mission has its row, or
    when the list ends short."""
    got = []
    for k in keys:
        if k not in rows:
            return None
        if qualifies(rows[k]):
            got.append(k)
            if len(got) == need:
                return got
    return None


def enough(i, good, need=NEED):
    """Whether mission `i` of the list is not needed: `need` qualifying
    missions already sit before it. `good`: the indexes that qualified."""
    return sum(j < i for j in good) >= need


def n2_pick(keys, rows, hundred, n=N2_N, seed=N2_SEED):
    """(the pool, the 55): no held turn, uncapped, no error, listed no later
    than the 100th; picked by seed, given in list order."""
    at = {k: i for i, k in enumerate(keys)}
    last = at[hundred[-1]]
    pool = [k for k in keys[:last + 1] if not pair.errored(rows[k])
            and rows[k]["held_turns"] == 0 and not rows[k]["capped"]]
    if len(pool) < n:
        raise Refused(f"N2's pool holds {len(pool)} missions, {n} are needed")
    return pool, sorted(random.Random(seed).sample(pool, n), key=at.get)


def picked(keys, rows):
    hundred = first_hundred(keys, rows)
    if hundred is None:
        raise Refused(f"the base's first {NEED} are not in")
    pool, two = n2_pick(keys, rows, hundred)
    at = {k: i for i, k in enumerate(keys)}
    last = at[hundred[-1]]
    return {"first100": hundred, "n2": two, "n2_pool": len(pool), "last_index": last,
            "capped": [k for k in keys[:last + 1] if rows[k].get("capped")],
            "errored": [k for k in keys[:last + 1] if pair.errored(rows[k])],
            "past_100th": [k for k in keys[last + 1:] if k in rows]}


def n1(hundred, base, fix):
    """None until the fix has all 100. A base row here is never errored; an
    errored fix row (errored twice) is a mission without a find."""
    if any(k not in fix or k not in base or pair.errored(base[k]) for k in hundred):
        return None
    wins = {k for k in hundred if not pair.errored(fix[k]) and found(fix[k])}
    lost = [k for k in hundred if found(base[k]) and k not in wins]
    gained = [k for k in hundred if k in wins and not found(base[k])]
    n = len(hundred)
    d = (len(lost) - len(gained)) / n
    se = math.sqrt(max((len(lost) + len(gained)) / n - d * d, 0.0) / n)
    split = {name: {way: sum((fix[k].get("charged_held", 0) > 0) == charged for k in ks)
                    for way, ks in (("lost", lost), ("gained", gained))}
             for name, charged in (("charged", True), ("not_charged", False))}
    house = lambda k: base[k].get("house", k)  # noqa: E731
    by_house = {}
    for way, ks in (("lost", lost), ("gained", gained)):
        for k in ks:
            by_house.setdefault(house(k), {"lost": 0, "gained": 0})[way] += 1
    return {"n": n, "found_base": sum(found(base[k]) for k in hundred),
            "found_fix": len(wins), "lost": lost, "gained": gained,
            "d": round(d, 4), "se": round(se, 4), "upper": round(d + 1.96 * se, 4),
            "by_charge": split, "houses": len({house(k) for k in hundred}), "by_house": by_house,
            "fix_capped_base_not_found": [k for k in hundred
                                          if fix[k].get("capped") and not found(base[k])],
            "met": d + 1.96 * se < N1_LIMIT}


def identical(keys, a, b):
    """{key: fields that differ, all but `wall_s`}; a missing or errored row
    is named too."""
    out = {}
    for k in keys:
        if k not in a or k not in b:
            out[k] = ["missing"]
        elif pair.errored(a[k]) or pair.errored(b[k]):
            out[k] = ["errored"]
        elif (fields := pair.differing(a[k], b[k], {"wall_s"})):
            out[k] = fields
    return out


def rooms(base, fix):
    """(lost, gained) room names, as F3 counted them: at least 95% of its
    floor labeled right."""
    a, b = base.get("per_room") or {}, fix.get("per_room") or {}
    good = lambda rows, r: rows.get(r, 0.0) >= ROOM_GOOD  # noqa: E731
    both = sorted(a.keys() | b.keys())
    return ([r for r in both if good(a, r) and not good(b, r)],
            [r for r in both if good(b, r) and not good(a, r)])


def held_surveys(keys, base):
    return [k for k in keys if not pair.errored(base[k]) and base[k]["held_turns"] >= 1]


def n3(keys, base, fix):
    """A survey errored twice on the base is listed apart; on the fix it ends
    other than it did."""
    if any(k not in base for k in keys):
        return None
    held = held_surveys(keys, base)
    errored = [k for k in keys if pair.errored(base[k])]
    why = None
    if len(errored) > MAX_FIRST_ERRORS:
        why = f"{len(errored)} base surveys errored twice"
    elif all(base[k]["capped"] for k in held):
        why = "no uncapped base survey had a held turn"
    if any(k not in fix for k in held):
        return None if why is None else {"surveys": len(keys), "held": len(held),
                                         "errored_on_base": errored, "not_judged": why,
                                         "met": False}
    ends, coverage, lost, gained, caps, capped = [], [], [], [], [], []
    judged = [k for k in held if not base[k]["capped"]]
    for k in judged:
        a, b = base[k], fix[k]
        if pair.errored(b) or a.get("outcome") != b.get("outcome"):
            ends.append(k)
        if pair.errored(b):
            continue
        if a["coverage"] - b["coverage"] > COVERAGE_LOSS + 1e-9:
            coverage.append(k)
        down, up = rooms(a, b)
        lost += [f"{k}: {r}" for r in down]
        gained += [f"{k}: {r}" for r in up]
        if b["capped"]:
            caps.append(k)
    for k in held:
        if base[k]["capped"]:
            capped.append({"key": k, **{side: {f: r.get(f) for f in
                                               ("outcome", "coverage", "capped", "held_turns",
                                                "per_room", "error")}
                                        for side, r in (("base", base[k]), ("fix", fix[k]))}})
    said = {"surveys": len(keys), "held": len(held), "judged": len(judged),
            "errored_on_base": errored,
            "ends_other": ends, "coverage_lost": coverage, "rooms_lost": lost,
            "rooms_gained": gained, "fix_capped": caps, "capped_on_base": capped,
            "met": not (ends or coverage or caps) and len(lost) - len(gained) <= 1}
    return said if why is None else {**said, "not_judged": why, "met": False}


# ---------- rows, marks and the refusals ----------

def rows_in(folder, name):
    path = folder / f"{name}.jsonl"
    if not path.exists():
        return {}
    return {r["key"]: r for r in (json.loads(x) for x in path.read_text().splitlines() if x)}


def mark_of(folder, name):
    path = folder / f"{name}.code"
    return json.loads(path.read_text()) if path.exists() else None


def open_set(folder, name, now):
    """(the standing rows, the first rows of errored missions), or a refusal:
    other code."""
    paths = [folder / f"{name}.jsonl", folder / f"{name}.errored.jsonl"]
    mark = folder / f"{name}.code"
    if any(p.exists() for p in paths):
        if mark_of(folder, name) != now:
            raise Refused(f"{paths[0]} holds rows of other code; move it first")
    else:
        mark.write_text(json.dumps(now) + "\n")
    return tuple({r["key"]: r for r in pair.kept(p)} for p in paths)


def check_mark(folder, name, commit):
    mark = mark_of(folder, name)
    if mark is None or mark != {"commit": commit, **harness()}:
        raise Refused(f"{folder / name}: its code mark is not {commit[:9]} with this harness")


def committed(path):
    """In git, unchanged since, and its last commit on a remote-tracking branch."""
    def git(*args):
        return subprocess.run(["git", "-C", str(Path(path).parent), *args],
                              capture_output=True, text=True)
    path = Path(path).resolve()
    if not path.exists() or git("ls-files", "--error-unmatch", str(path)).returncode:
        return False
    if git("status", "--porcelain", "--", str(path)).stdout.strip():
        return False
    last = git("log", "-1", "--format=%H", "--", str(path)).stdout.strip()
    return bool(last) and bool(git("branch", "-r", "--contains", last).stdout.strip())


def need_committed(is_committed, *paths):
    """Each path, and beside a set's rows the first rows of its errored ones."""
    aside = [p.with_name(f"{p.stem}.errored.jsonl") for p in paths if p.suffix == ".jsonl"]
    for p in [*paths, *(p for p in aside if p.exists())]:
        if not is_committed(p):
            raise Refused(f"{p} is not committed and pushed")


def need_endcheck(out):
    path = out / "endcheck.json"
    said = json.loads(path.read_text()) if path.exists() else {}
    if said.get("passed") is not True or said.get("mark") != {"commit": BASE, **harness()}:
        raise Refused("the end-thread check has not passed with this harness (endcheck)")


def need_pick(out, data, is_committed):
    """N2's pick, pushed, and still what the base's rows give."""
    check_mark(out / "base", ARM, BASE)
    need_committed(is_committed, out / "pick.json", out / "base" / f"{ARM}.jsonl",
                   out / "base" / f"{ARM}.code")
    pick = json.loads((out / "pick.json").read_text())
    now = picked(all_keys(data), rows_in(out / "base", ARM))
    if any(pick[f] != now[f] for f in ("first100", "n2")):
        raise Refused("pick.json is not what the base's rows give")
    return pick


def need_repeat(out, pick):
    check_mark(out / "again", ARM, BASE)
    differs = identical(pick["n2"], rows_in(out / "base", ARM), rows_in(out / "again", ARM))
    if differs:
        raise Refused(f"N2 is not readable: the base's repeat differs: {differs}")


def plan(phase, out=OUT, is_committed=committed):
    """The phase's missions in order, or a refusal. Reads no fix row."""
    data = listed(out)
    if phase == "base":
        need_endcheck(out)
        return [find_task(s) for s in data["finds"]]
    if phase == "surveys-base":
        need_endcheck(out)
        return [survey_task(e) for e in data["surveys"]]
    if phase in ("repeat", "fix"):
        pick = need_pick(out, data, is_committed)
        want = set(pick["n2"])
        if phase == "fix":
            need_repeat(out, pick)
            want |= set(pick["first100"])
        return [find_task(s) for s in data["finds"] if key_of_start(s) in want]
    if phase == "surveys-fix":
        need_repeat(out, need_pick(out, data, is_committed))
        check_mark(out / "surveys-base", "surveys", BASE)
        need_committed(is_committed, out / "surveys-base" / "surveys.jsonl",
                       out / "surveys-base" / "surveys.code")
        base = rows_in(out / "surveys-base", "surveys")
        keys = survey_keys(data)
        if any(k not in base for k in keys):
            raise Refused("the base's surveys are not all in")
        want = set(held_surveys(keys, base))
        return [survey_task(e) for e in data["surveys"] if pair.key_of(survey_task(e)) in want]
    raise Refused(f"no phase {phase!r}")


# ---------- running ----------

def count_charged(tally):
    """Wraps `pair.Watch.install` so that a failure charged on the retry rule
    in a tick with a held turn is counted (`charged_held`). Records only."""
    install = pair.Watch.install

    def installed(watch):
        install(watch)
        from brain.explore import ExploreAgent
        choose = ExploreAgent._choose_tick
        fails = []

        def chosen(agent, frame, scene):
            book = agent.retry
            if "fail" not in vars(book):
                fail = book.fail

                def counted(*a, **k):
                    fails.append(1)
                    return fail(*a, **k)
                book.fail = counted
            held, n = watch.held, len(fails)
            out = choose(agent, frame, scene)
            if watch.held > held and len(fails) > n:
                tally["charged_held"] += 1
            return out
        ExploreAgent._choose_tick = chosen
        return watch
    pair.Watch.install = installed


def job(task):
    """`pair.job` with `diagnose.py`'s end-thread hold, one mission a process.
    An exception out of the mission is an errored row."""
    import brain.explore
    # A harness fault, never a mission's: the run fails and writes no row.
    if not Path(brain.explore.__file__).resolve().is_relative_to(pair.ROOT):
        raise RuntimeError(f"brain was imported from {brain.explore.__file__}, not {pair.ROOT}")
    try:
        trace = diagnose.Trace(io.StringIO(), False)
        trace.install(pair, task[0], task[1], True)
        # Nothing is written untraced, but `tick` still walks every one of
        # explore's events on every tick: a capped survey would take hours.
        trace.tick = lambda *a: None
        tally = {"charged_held": 0}
        count_charged(tally)
        return {**pair.job(task), **tally}
    except Exception as e:  # noqa: BLE001 -- the row says so, and it runs once more
        return {"key": pair.key_of(task), "outcome": "exception",
                "error": f"{type(e).__name__}: {e}"[:600]}


def unchanged(still_now, now):
    """Whether the code is still `now`. A dirty tree (`pair.code()`'s
    SystemExit) says no at once; any other failure, a failing git too, is tried
    once more after a second and then says no."""
    for attempt in (1, 2):
        try:
            return still_now() == now
        except SystemExit:
            return False
        except Exception:  # noqa: BLE001 -- one retry, then the mark is spoiled
            if attempt == 1:
                time.sleep(1)
    return False


def run_set(folder, name, tasks, now, until=math.inf, find_stop=False, keys=None,
            workers=4, mission=job, still_now=None):
    """Missions in list order, going on from the rows there. `find_stop`: hand
    out none once NEED qualifying ones sit before it. An errored mission's
    first row is set aside and it runs once more, alone; the second stands.
    Returns the standing rows."""
    folder.mkdir(parents=True, exist_ok=True)
    rows, firsts = open_set(folder, name, now)
    path, aside = folder / f"{name}.jsonl", folder / f"{name}.errored.jsonl"
    at = {k: i for i, k in enumerate(keys or [])}
    good = [at[k] for k, r in rows.items() if find_stop and qualifies(r)]

    def needed(task):
        return not (find_stop and enough(at[pair.key_of(task)], good))

    def take(row):
        key = row["key"]
        again = pair.errored(row) and key not in firsts
        with (aside if again else path).open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(folder.name, key, row.get("outcome"), "held", row.get("held_turns"),
              row.get("error") or "", file=sys.stderr, flush=True)
        if again:
            firsts[key] = row
            return
        rows[key] = row
        if find_stop and qualifies(row):
            good.append(at[key])

    def too_many():
        return len(firsts) > MAX_FIRST_ERRORS       # counted over restarts too

    def pooled(these, n):
        left = list(these)
        while left and time.time() < until and not too_many():
            room, stop = threading.Semaphore(n), threading.Event()
            handed, out = set(), {}                 # `out`: handed out, no row yet

            def handed_out():
                for t in left:
                    while not room.acquire(timeout=0.5):
                        if stop.is_set():
                            return
                    if stop.is_set() or time.time() >= until or too_many() or not needed(t):
                        return
                    key = pair.key_of(t)
                    handed.add(key)
                    out[key] = t
                    yield t
            lost = []
            with Pool(n, signal.signal, (signal.SIGTERM, signal.SIG_DFL), 1) as pool:
                try:
                    coming = pool.imap_unordered(mission, handed_out())
                    while True:
                        try:
                            row = coming.next(timeout=LOST_S)
                        except StopIteration:
                            break
                        except NoRow:               # leaving the block ends its workers
                            lost = list(out)
                            break
                        out.pop(row["key"], None)
                        take(row)
                        room.release()
                finally:
                    stop.set()
                    if still_now is not None:
                        if not unchanged(still_now, now):
                            (folder / f"{name}.code").write_text(json.dumps({"mixed": now}) + "\n")
                            raise Refused(f"the code changed while {path} was written: move it")
            if not lost:
                return
            for key in lost:
                take({"key": key, "outcome": "exception",
                      "error": f"no row in {LOST_S / 60:g} min"})
            left = [t for t in left if pair.key_of(t) not in handed]

    def run_again():
        for t in tasks:
            key = pair.key_of(t)
            if key in firsts and key not in rows and needed(t):
                pooled([t], 1)
    run_again()                 # left by a stopped run
    pooled([t for t in tasks if pair.key_of(t) not in rows and pair.key_of(t) not in firsts],
           workers)
    run_again()
    if too_many():
        print(f"{folder.name}: {len(firsts)} missions errored a first time, more than "
              f"{MAX_FIRST_ERRORS}: the phase stops. Session management says what next.",
              file=sys.stderr, flush=True)
        raise SystemExit(TOO_MANY_ERRORS)
    return rows


def finish(phase, rows, tasks, keys=None, out=OUT):
    """The exit code of a run that ended on its own."""
    if phase == "base":
        n = sum(qualifies(r) for r in rows.values())
        print(f"{phase}: {len(rows)} rows, {n} held and uncapped", file=sys.stderr, flush=True)
        if first_hundred(keys, rows) is not None:
            return 0
        return 4 if len(rows) == len(keys) else 3
    left = [t for t in tasks if pair.key_of(t) not in rows]
    print(f"{phase}: {len(rows)} rows, {len(left)} left", file=sys.stderr, flush=True)
    if phase == "repeat" and not left:
        pick = json.loads((out / "pick.json").read_text())
        differs = identical(pick["n2"], rows_in(out / "base", ARM), rows)
        print(f"N2 repeat: {'identical' if not differs else f'DIFFERS: {differs}'}", file=sys.stderr)
        return NOT_IDENTICAL if differs else 0
    return 3 if left else 0


def child(phase, until):
    """In its own process: PAIR_ROOT is set, so `pair` imports that tree."""
    folder, name, commit = PHASES[phase]

    def now():
        code = pair.code()
        return {"commit": code["commit"], **harness()}
    mark = now()
    if mark["commit"] != commit:
        raise Refused(f"{phase} runs {commit[:9]}, {pair.ROOT} is at {mark['commit'][:9]}")
    tasks = plan(phase)
    data = listed()
    finds = phase == "base"
    keys = all_keys(data) if finds else None
    workers = int(os.environ.get("SWEEP_WORKERS", "4"))
    rows = run_set(OUT / folder, name, tasks, mark, until, finds, keys, workers, still_now=now)
    raise SystemExit(finish(phase, rows, tasks, keys))


def spawn(root, *words, lock_in=None):
    """A child of this file with the tree's code and none of the shell's
    `SIM_*`; its exit code. SIGTERM here reaches it."""
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SIM_")},
           "PAIR_ROOT": str(Path(root).resolve())}
    fds, pid = (), None
    if lock_in is not None:
        lock_in.mkdir(parents=True, exist_ok=True)
        lock = (lock_in / "run.lock").open("w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused(f"another run is writing to {lock_in}") from None
        fds, pid = (lock.fileno(),), lock_in / "run.pid"
        pid.write_text(f"{os.getpid()}\n")
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *words],
                            env=env, pass_fds=fds)
    try:
        return proc.wait()
    except BaseException:
        proc.terminate()
        proc.wait()
        raise
    finally:
        if pid is not None:
            pid.unlink(missing_ok=True)


# ---------- the end-thread check ----------

def without_choice_ms(tick):
    """A traced tick less `choice_ms` in explore's events, by that name and
    there only: the wall time explore took to choose."""
    if "events" not in tick:
        return tick
    return {**tick, "events": [{k: v for k, v in e.items() if k != "choice_ms"}
                               for e in tick["events"]]}


def same_before_end(still, as_is):
    """Two traces of one mission: every traced tick alike, none extra, but for
    `choice_ms` in explore's events."""
    ticks = [[without_choice_ms(x) for x in diagnose.lines(p) if "tick" in x]
             for p in (still, as_is)]
    return bool(ticks[0]) and ticks[0] == ticks[1]


def endcheck_passed(said):
    """Every mission alike before its end, none errored, the held side's end
    thread takes no step, ENDCHECK_HELD had a held turn -- and on the other side
    it did step at least once in the first six and once in the rest, or a half
    compared nothing. `said` is in ENDCHECK's order."""
    return (len(said) == len(ENDCHECK)
            and all(s["same"] and not any(s["error"]) and s["end_thread_steps"][0] == 0
                    for s in said)
            and sum(s["held_turns"] > 0 for s in said) == ENDCHECK_HELD
            and all(any(s["end_thread_steps"][1] > 0 for s in half)
                    for half in (said[:FIRST_SIX], said[FIRST_SIX:])))


def endcheck(root, out=OUT, workers=4):
    from concurrent.futures import ThreadPoolExecutor
    if (out / "endcheck.json").exists():
        raise Refused(f"{out / 'endcheck.json'} exists: a run is never written over")
    listed(out)
    code = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                           check=True, capture_output=True, text=True).stdout.strip()
    if code != BASE or dirty:
        raise Refused(f"endcheck runs the base {BASE[:9]}, unedited")
    folder = out / "endcheck"
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(i, k, end) for i, k in enumerate(ENDCHECK) for end in ("still", "as-is")]

    def one(j):
        i, key, end = j
        return subprocess.run(
            [sys.executable, str(HERE / "diagnose.py"), "one", ARM, key, "--root", str(root),
             "--out", str(folder / f"{i}-{end}.jsonl"), "--end", end],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    with ThreadPoolExecutor(workers) as pool:
        if any(pool.map(one, jobs)):
            raise Refused(f"a traced mission failed; see {folder}")
    said = []
    for i, key in enumerate(ENDCHECK):
        still, as_is = (folder / f"{i}-{end}.jsonl" for end in ("still", "as-is"))
        rows = [diagnose.lines(p) for p in (still, as_is)]
        said.append({"key": key, "same": same_before_end(still, as_is),
                     "ticks": sum("tick" in x for x in rows[0]),
                     "held_turns": rows[0][-1]["row"]["held_turns"],
                     "error": [r[-1]["row"].get("error") for r in rows],
                     "end_thread_steps": [r[-2]["end_thread_steps"] for r in rows]})
    passed = endcheck_passed(said)
    result = {"passed": passed, "as_is_moved": sum(s["end_thread_steps"][1] > 0 for s in said),
              "mark": {"commit": code, **harness()}, "missions": said}
    (out / "endcheck.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0 if passed else 1


# ---------- the verdict ----------

def judge(out=OUT):
    data = listed(out)
    keys = all_keys(data)
    for folder, name, commit in PHASES.values():
        if (out / folder / f"{name}.jsonl").exists():
            check_mark(out / folder, name, commit)
    base = rows_in(out / "base", ARM)
    said = {"N1": None, "N2": None, "N3": None, "errored_twice": {}, "errored_once": {}}
    for folder, name, _ in PHASES.values():
        twice = [k for k, r in rows_in(out / folder, name).items() if pair.errored(r)]
        first = list(rows_in(out / folder, f"{name}.errored"))
        if twice:
            said["errored_twice"][folder] = twice
        if first:
            said["errored_once"][folder] = [k for k in first if k not in twice]
    hundred = first_hundred(keys, base)
    if hundred is None:
        said["note"] = f"the base's first {NEED} are not in: N1 and N2 are not judged"
    else:
        pick = picked(keys, base)
        said["capped_base"] = pick["capped"]
        said["errored_base"] = pick["errored"]
        said["past_100th"] = pick["past_100th"]
        said["N1"] = n1(hundred, base, rows_in(out / "fix", ARM))
        again, fix = rows_in(out / "again", ARM), rows_in(out / "fix", ARM)
        repeat = identical(pick["n2"], base, again)
        differs = identical(pick["n2"], base, fix)
        ran = all(k in again and k in fix for k in pick["n2"])
        said["N2"] = None if repeat or not ran else {
            "n": len(pick["n2"]), "differ": differs, "met": not differs}
        said["N2_repeat_differs"] = repeat
    said["N3"] = n3(survey_keys(data), rows_in(out / "surveys-base", "surveys"),
                    rows_in(out / "surveys-fix", "surveys"))
    return said


def main(argv):
    if argv[:1] == ["child-set"] and len(argv) == 3:
        pair.listen()
        return child(argv[1], float(argv[2]))
    if argv[:1] == ["child-starts"] and len(argv) == 1:
        return make_list(OUT / "starts.json")
    words, flags = argv[:1], dict(zip(argv[1::2], argv[2::2]))
    if len(argv) % 2 != 1 or not words or set(flags) - {"--root", "--minutes"}:
        raise SystemExit(__doc__)
    cmd, root = words[0], flags.get("--root")
    if cmd == "judge" and not flags:
        said = judge()
        (OUT / "judge.json").write_text(json.dumps(said, indent=1) + "\n")
        return print(json.dumps(said, indent=1))
    if cmd == "pick" and not flags:
        data = listed()
        check_mark(OUT / "base", ARM, BASE)
        path = OUT / "pick.json"
        if path.exists():
            raise Refused(f"{path} exists; the pick is made once")
        pick = picked(all_keys(data), rows_in(OUT / "base", ARM))
        path.write_text(json.dumps(pick, indent=1) + "\n")
        return print(f"{path}: N2's pool {pick['n2_pool']}, past the 100th {len(pick['past_100th'])}."
                     " Commit and push it and the base's rows before any fix run.")
    if cmd == "starts" and root:
        OUT.mkdir(parents=True, exist_ok=True)
        if (OUT / "starts.json").exists():
            raise Refused(f"{OUT / 'starts.json'} exists")
        raise SystemExit(spawn(root, "child-starts"))
    if cmd == "endcheck" and root:
        raise SystemExit(endcheck(Path(root).resolve()))
    if cmd in PHASES and root:
        pair.listen()
        minutes = flags.get("--minutes")
        until = math.inf if minutes is None else time.time() + float(minutes) * 60
        raise SystemExit(spawn(root, "child-set", cmd, str(until), lock_in=OUT / PHASES[cmd][0]))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
