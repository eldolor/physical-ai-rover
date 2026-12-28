# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/wrong.py

3.444.C: does 3.374.C's unchanged fix (`44dfed1ca`) cause more wrong arrivals
than its base (`6e651461f`) on missions with a look-alike placed? It wraps
`unused.py`, `pair.py` and `diagnose.py` from outside; none of them changes.
The bars L1 to L4 and the definitions are in
`docs/plans/ros-alignment/3.444-held-turn-unused.md`, "3.444.C".

    python evaluations/arrival-3374/wrong.py starts --base BASE
    python evaluations/arrival-3374/wrong.py repeat --base BASE [--minutes M]
    python evaluations/arrival-3374/wrong.py pairs --base BASE --fix FIX [--minutes M]
    python evaluations/arrival-3374/wrong.py scope --base BASE --fix FIX [--minutes M]
    python evaluations/arrival-3374/wrong.py a0 --base BASE --fix FIX [--minutes M]
    python evaluations/arrival-3374/wrong.py status
    python evaluations/arrival-3374/wrong.py judge

A phase goes on from its rows, starts no mission after M minutes and keeps
every finished row on SIGTERM to the pid in results/look/run.pid. Exit codes:
0 done, 3 missions are left, 4 the list ran out short of NEED, 5 the base does
not repeat itself, 6 more than 5 of a phase's missions errored a first time (yes.json may allow
a phase more, on session management's word), 1 a refusal or a crash.

Nothing here prints an outcome or an arrival. Rows are packed (`seal`), so a
stray `cat` or `git diff` shows none either, and `judge` refuses until every
run of every phase is in. Every row carries the container it ran in, the tree's
commit and the hashes of this file and what it wraps. Records only.
"""

import base64
import fcntl
import hashlib
import json
import math
import os
import random
import signal
import subprocess
import sys
import threading
import time
import traceback
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import pair
import unused

Refused = unused.Refused
RESULTS = HERE / "results"
OUT = RESULTS / "look"
BASE, FIX = unused.BASE, unused.FIX
KIND = "graze"
SALTS = ["c1-", "c2-", "c3-"]   # one start a house a round, so at most 3 a house
HOUSE_SEED = "3444c-houses"
LOOK_FREE_M = 1.0               # a start's least distance to the look-alike
NEED = 400                      # held base missions for L1
REPEAT_N, REPEAT_SEED, REPEAT_FROM = 60, "3444c-repeat", 800
SCOPE_N, SCOPE_SEED = 60, "3444c-scope"
L1_LIMIT = 0.06
L3_LIMIT = 0.08                 # stricter than N1's 0.10: there are four times the missions
FEWEST_WRONG = 20               # base missions, held or not, with a wrong arrival, or L1 is not judged
FEWEST_FOUND = 60               # base finds among L3's missions, or L3 is not judged
Z = 1.96
MAX_FIRST_ERRORS = 5            # a phase; one more and it stops
LOST_S = 3600                   # a mission with no row by then is killed and errored
TRACE_CHARS = 2000              # of an errored mission's traceback, kept in its row
# The committed list's hash (`starts`); the section names the same.
LIST_SHA = "9c1b68f4ba47a934"
LEFT, SHORT, NOT_IDENTICAL, TOO_MANY_ERRORS, WRONG_TREE = 3, 4, 5, 6, 9
# phase: the arm, and the sides a mission needs, in order. `held`: the fix
# runs only where the base held a turn.
PHASES = {"repeat": ("A2", ("base", "again"), False), "pairs": ("A2", ("base", "fix"), True),
          "scope": ("A2", ("base", "fix"), False), "a0": ("A0", ("base", "fix"), True)}
FILES = [("A2", "base"), ("A2", "again"), ("A2", "fix"), ("A0", "base"), ("A0", "fix")]
# What two runs of one mission may differ in: wall time, and which run it was.
LOOSE = {"wall_s", "ran"}


# ---------- what a row carries ----------

def container():
    """This container: its kernel's boot id, hashed. A new one boots anew."""
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return hashlib.sha256(boot.encode()).hexdigest()[:12]


def harness():
    return {**{name: unused.sha(HERE / f"{name}.py") for name in ("wrong", "unused", "pair", "diagnose")},
            "list": LIST_SHA}


def commit_at(root):
    """The commit at `root`; a tracked file edited there refuses."""
    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], check=True,
                              capture_output=True, text=True,
                              start_new_session=True).stdout.strip()    # a Ctrl-C is not git's
    if git("status", "--porcelain", "--untracked-files=no"):
        raise Refused(f"{root} has uncommitted changes")
    return git("rev-parse", "HEAD")


def seal(row):
    return base64.b64encode(zlib.compress(json.dumps(row).encode())).decode()


def unseal(line):
    return json.loads(zlib.decompress(base64.b64decode(line)))


class Store:
    """The rows of every arm and side. Nothing is ever taken out: a mission may
    have rows of two containers, and two of one when the first errored."""

    def __init__(self, out, sample, now=None, repair=False, allowed=None):
        # The workers read `rows` while another adds one: every walk over it
        # holds this lock, and `Run` picks its next mission under it.
        self.out, self.now, self.lock = Path(out), now or harness(), threading.RLock()
        self.sample = sample            # the repeat's missions (`repeat_pick`)
        self.allowed = allowed or {}    # {phase: first errors it may have}
        self.seen = None                # `containers()`, until the next row
        self.rows = {name: {} for name in FILES}
        for name in FILES:
            for line in self.lines(self.path(name), repair):
                self.keep(name, unseal(line))

    def path(self, name):
        return self.out / f"{'-'.join(name)}.sealed"

    @staticmethod
    def lines(path, repair):
        """The whole lines. One cut short by a kill is not read, and only a
        phase, which holds run.lock, takes it out of the file (`repair`):
        `status` may be reading while a row is being written."""
        text = path.read_text() if path.exists() else ""
        whole = text[:text.rfind("\n") + 1]
        if whole != text and repair:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(whole)
            tmp.replace(path)
        return whole.splitlines()

    def keep(self, name, row):
        ran = row["ran"]
        commit = FIX if name[1] == "fix" else BASE
        if ran["harness"] != self.now or ran["commit"] != commit:
            raise Refused(f"{self.path(name)} holds rows of other code; move it first")
        self.seen = None
        self.rows[name].setdefault(row["key"], {}).setdefault(ran["container"], []).append(row)

    def add(self, name, row):
        with self.lock:
            self.keep(name, row)
            self.out.mkdir(parents=True, exist_ok=True)
            with self.path(name).open("a") as f:
                f.write(seal(row) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def tries(self, name, key, where):
        return self.rows[name].get(key, {}).get(where, [])

    def row(self, name, key, where):
        """The standing row of one container: a clean first one, or the second.
        None while there is none, or the second try is owed."""
        tries = self.tries(name, key, where)
        return None if not tries or (len(tries) == 1 and pair.errored(tries[0])) else tries[-1]

    def repeated(self, where):
        """Whether `where` has run the base twice on the whole sample."""
        return all(self.row(("A2", side), k, where) is not None
                   for k in self.sample for side in ("base", "again"))

    def containers(self):
        """Those that have repeated the base, in the order they began. A row of
        any other is used for nothing: it was lost before its check was in."""
        with self.lock:
            if self.seen is None:
                said = {}
                for name in FILES:
                    for by in self.rows[name].values():
                        for where, tries in by.items():
                            said[where] = min(said.get(where, math.inf), tries[0]["ran"]["at"])
                self.seen = [w for w in sorted(said, key=said.get) if self.repeated(w)]
            return self.seen

    def too_many(self, phase, here=None):
        """More first errors than the phase may have, over restarts: in `here` and
        the containers that repeated the base together, or in any one container.
        So one that stopped on errors inside its repeat stops the next ones too,
        and one lost there with fewer counts for nothing."""
        with self.lock:
            each = {}
            for by_key in self.rows.values():
                for by in by_key.values():
                    for where, tries in by.items():
                        if pair.errored(tries[0]) and tries[0]["ran"]["phase"] == phase:
                            each[where] = each.get(where, 0) + 1
            together = sum(each.get(where, 0) for where in {here, *self.containers()})
        return max(together, *each.values(), 0) > self.allowed.get(phase, MAX_FIRST_ERRORS)

    def size(self):
        with self.lock:
            return sum(len(t) for by in self.rows.values() for w in by.values() for t in w.values())


def held(row):
    """On a base row. Capped or not: the base standing still at the cap is where
    the fix goes on, and may reach the look-alike."""
    return not pair.errored(row) and row["held_turns"] >= 1


def whole(store, arm, key, sides, only_held, where):
    """Whether `where` has all this mission needs: the first side's row and,
    unless the fix runs only on held ones and this is none, the second's."""
    first = store.row((arm, sides[0]), key, where)
    if first is None:
        return False
    return (only_held and not held(first)) or store.row((arm, sides[1]), key, where) is not None


def unit(store, phase, key):
    """(first row, second row or None) of a whole mission, both of ONE
    container, the earliest that has it whole; None while none has."""
    arm, sides, only_held = PHASES[phase]
    for where in store.containers():
        if whole(store, arm, key, sides, only_held, where):
            first = store.row((arm, sides[0]), key, where)
            second = store.row((arm, sides[1]), key, where)
            return first, (None if only_held and not held(first) else second)
    return None


# ---------- the list ----------

def listed(out=OUT):
    path = Path(out) / "starts.json"
    if not path.exists():
        raise Refused(f"no {path}")
    if unused.sha(path) != LIST_SHA:
        raise Refused(f"{path} is {unused.sha(path)}, the pinned list is {LIST_SHA}")
    return json.loads(path.read_text())["starts"]


def used_before(results=RESULTS):
    """Every start in any row of 3.374's or 3.444's, and all of 3.444's list,
    run or not. This step's own folder is not read."""
    used = {(h, float(x), float(y), int(d))
            for h, x, y, d in json.loads((results / "unused/starts.json").read_text())["finds"]}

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
        if path.relative_to(results).parts[0] == OUT.name:
            continue
        text = path.read_text()
        for one_ in (text.splitlines() if path.suffix == ".jsonl" else [text]):
            if one_.strip():
                walk(json.loads(one_))
    return used


def far_from(look, x, y, cell_m=0.30):
    """`place_look`'s own rule for a start, on starts it never saw."""
    return math.dist((look[0] + 0.5, look[1] + 0.5), (x, y)) * cell_m >= LOOK_FREE_M


def house_starts(house):
    """{salt: the picker's starts at least LOOK_FREE_M from this house's
    look-alike}, or why the house is passed over. In the base tree's code."""
    sweep = pair._sweep()
    s37 = sweep._load_3237()
    try:
        world, _ = sweep.world_for(house, KIND, True)
        look = next(c for c, n in world.objects.items() if n == sweep.LOOK)
        return house, {salt: [s for s in s37.starts(house, False, salt=salt)
                              if far_from(look, s[0], s[1])] for salt in SALTS}
    except Exception as e:  # noqa: BLE001 -- counted, with why
        return house, f"{type(e).__name__}: {e}"[:200]


def build_list(order, by_house, used, salts=SALTS):
    """(the starts, what was passed over): a round a salt, in the houses'
    order, each house's first start of that salt no run has used."""
    out, seen, passed = [], set(used), []
    for salt in salts:
        for house in order:
            got = by_house[house]
            if isinstance(got, str):
                passed.append([house, salt, got])
                continue
            for x, y, heading in got[salt]:
                key = (house, float(x), float(y), int(heading))
                if key not in seen:
                    seen.add(key)
                    out.append([house, x, y, heading])
                    break
            else:
                passed.append([house, salt, "no unused start a metre from the look-alike"])
    return out, passed


def house_order(usable):
    houses = ["complex_house_hazards"] + [f"procthor:val:{i}" for i in usable]
    random.Random(HOUSE_SEED).shuffle(houses)
    return houses


def make_list(path):
    from multiprocessing import Pool

    from sim.maps.procthor import usable
    order = house_order(usable())
    with Pool(4) as pool:
        by_house = dict(pool.imap_unordered(house_starts, order, 8))
    starts, passed = build_list(order, by_house, used_before())
    path.write_text(json.dumps({"starts": starts, "passed_over": passed}, separators=(",", ":")) + "\n")
    print(f"{path}: {len(starts)} starts of {len({s[0] for s in starts})} houses, "
          f"{len(passed)} passed over, sha {unused.sha(path)}")


def task_of(arm, start):
    house, x, y, heading = start
    return f"{arm}-{KIND}-look", (arm, KIND, house, x, y, heading, True)


def key_of(start):
    """One key for both arms: the start."""
    return " ".join(map(str, start))


# ---------- the definitions, from rows alone ----------

def first_held(keys, store, need=NEED):
    """The first `need` held missions in the LIST's order. None until every
    earlier mission is whole, or when the list ends short."""
    got = []
    for k in keys:
        said = unit(store, "pairs", k)
        if said is None:
            return None
        if held(said[0]):
            got.append(k)
            if len(got) == need:
                return got
    return None


def repeat_pick(keys):
    """Drawn from the first REPEAT_FROM of the list, before any run."""
    some = keys[:REPEAT_FROM]
    return sorted(random.Random(REPEAT_SEED).sample(some, min(REPEAT_N, len(some))), key=some.index)


def scope_pick(keys, store, held_keys):
    """SCOPE_N base missions with no held turn, listed before the last held
    one, by seed. Reads base rows alone."""
    pool = [k for k in keys[:keys.index(held_keys[-1])]
            if not pair.errored(r := unit(store, "pairs", k)[0]) and not held(r)]
    if len(pool) < SCOPE_N:
        raise Refused(f"{len(pool)} missions with no held turn, {SCOPE_N} are needed")
    return sorted(random.Random(SCOPE_SEED).sample(pool, SCOPE_N), key=keys.index)


def differing(a, b):
    if pair.errored(a) or pair.errored(b):
        return ["errored"]
    return pair.differing(a, b, LOOSE)


def repeat_says(store):
    """{key: fields} that differ between any two of the base's rows of the
    repeat sample: the two runs of a container, and one container's to
    another's. None while no container has the sample whole."""
    out = {}
    wheres = store.containers()
    if not wheres:
        return None
    for k in store.sample:
        rows = [store.row(("A2", side), k, where) for where in wheres for side in ("base", "again")]
        fields = sorted({f for r in rows[1:] for f in differing(rows[0], r)})
        if fields:
            out[k] = fields
    return out


def wrong(row):
    """A mission with an arrival at the look-alike (`arrived_wrong` counts its
    frames). One errored twice cannot show that it had none, so it had."""
    return pair.errored(row) or bool(row.get("arrived_wrong"))


def wrong_find(row):
    """`found`, and the arrival that ended it was at the look-alike."""
    return pair.errored(row) or (row.get("outcome") == "found" and bool(row.get("last_arrival_wrong")))


def found(row):
    """The real target: a wrong find is none."""
    return not wrong_find(row) and row.get("outcome") == "found" and not row.get("capped")


def upper(ups, downs, n, houses):
    """d + 1.96 SE of a paired change. `ups` and `downs` name the missions that
    changed each way; `houses` gives every mission's house. SE is the larger of
    McNemar's and the same by house, since starts of a house share its
    look-alike's cell. With no change at all it is 0: see the section."""
    d = (len(ups) - len(downs)) / n
    plain = math.sqrt(max((len(ups) + len(downs)) / n - d * d, 0.0) / n)
    sums = {}
    for k, house in houses.items():
        got = sums.setdefault(house, [0, 0])
        got[0] += (k in ups) - (k in downs)
        got[1] += 1
    by_house = math.sqrt(sum((s - m * d) ** 2 for s, m in sums.values())) / n
    se = max(plain, by_house)
    return {"n": n, "houses": len(sums), "d": round(d, 4), "se_plain": round(plain, 4),
            "se_by_house": round(by_house, 4), "lower": round(d - Z * se, 4),
            "upper": round(d + Z * se, 4), "raw": d + Z * se, "raw_lower": d - Z * se}


def bar(keys, units, has, limit, worse_up, enough=True):
    """One paired bar over `keys`: `has` of a row, base against fix. `enough`:
    whether the base had enough to compare; if not, the bar is
    judged only when it is missed and the interval's lower end is over 0."""
    base = {k for k in keys if has(units[k][0])}
    fix = {k for k in keys if has(units[k][1])}
    only_fix, only_base = [k for k in keys if k in fix - base], [k for k in keys if k in base - fix]
    ups, downs = (only_fix, only_base) if worse_up else (only_base, only_fix)
    said = upper(set(ups), set(downs), len(keys), {k: k.split()[0] for k in keys}) if keys else None
    raw, lower = (said.pop("raw"), said.pop("raw_lower")) if said else (math.inf, 0.0)
    met = raw < limit
    # Too few can spoil a pass, and a miss that is only a wide interval; never
    # one where the whole interval is above no change.
    judged = bool(said) and (enough or (not met and lower > 0))
    return {**(said or {"n": 0}), "base": len(base), "fix": len(fix), "only_fix": only_fix,
            "only_base": only_base, "limit": limit, "judged": judged, "met": judged and met}


def verdict(keys, store):
    """Every bar, from the rows and the list. Only `judge` calls it."""
    held_keys = first_held(keys, store)
    units = {k: unit(store, "pairs", k) for k in keys[:keys.index(held_keys[-1]) + 1]}
    scope = {k: unit(store, "scope", k) for k in scope_pick(keys, store, held_keys)}
    a0 = {k: unit(store, "a0", k) for k in held_keys}
    finds = [k for k in held_keys if not units[k][0]["capped"]]
    # The scope's base row may be a later container's own, and error twice there:
    # that is no difference of the fix, and nothing to compare. Nor is an error of
    # the fix beside it a wrong find.
    no_base = [k for k, (a, _) in scope.items() if pair.errored(a)]
    differ = {k: f for k, (a, b) in scope.items() if k not in no_base and (f := differing(a, b))}
    bad = {"fix": [k for k in held_keys if wrong_find(units[k][1])]
           + [k for k, (_, b) in scope.items() if wrong_find(b) and not (k in no_base and pair.errored(b))],
           "base": [k for k in units if not pair.errored(units[k][0]) and wrong_find(units[k][0])]}
    clean = [k for k in units if not held(units[k][0]) and not pair.errored(units[k][0])]

    def total(field, side, over=held_keys, of=units):
        return sum(of[k][side].get(field) or 0 for k in over)
    # No bar. A0's fix row of a mission with no held turn in A0 is its base row:
    # nothing in the fix acts there (L4 is that check, for A2).
    a0 = {k: (a, a if b is None else b) for k, (a, b) in a0.items()}
    a0_ok = [k for k in held_keys if not pair.errored(a0[k][0])]
    beside = {
        "containers": store.containers(),
        "repeat": {"n": len(store.sample), "held": sum(
            held(store.row(("A2", "base"), k, store.containers()[0])) for k in store.sample)},
        "base_missions": len(units), "held": len(held_keys),
        "wrong_with_no_held_turn": sum(wrong(units[k][0]) for k in clean), "no_held_turn": len(clean),
        "capped": {side: [k for k in held_keys if units[k][i].get("capped")]
                   for i, side in enumerate(("base", "fix"))},
        "errored_twice": {"base": [k for k in units if pair.errored(units[k][0])],
                          "fix": [k for k in held_keys if pair.errored(units[k][1])]},
        "frames_at_the_look_alike": [total("arrived_wrong", 0), total("arrived_wrong", 1)],
        "target_contacts": [total("target_contacts", 0), total("target_contacts", 1)],
        "low_contacts": [total("low_contacts", 0), total("low_contacts", 1)],
        "wrong_lifted_a_base_cap": [k for k in held_keys if units[k][0].get("capped")
                                    and wrong(units[k][1]) and not wrong(units[k][0])],
        "A0": {"n": len(a0_ok), "held": sum(held(a0[k][0]) for k in a0_ok),
               "errored_twice": [k for k in held_keys if pair.errored(a0[k][0])],
               **{name: {f: v for f, v in bar(a0_ok, a0, has, limit, up).items()
                         if f not in ("met", "judged", "limit")}
                  for name, has, limit, up in (("wrong", wrong, L1_LIMIT, True),
                                               ("found", found, L3_LIMIT, False))},
               "wrong_finds": {side: [k for k in a0_ok if wrong_find(a0[k][i])]
                               for i, side in enumerate(("base", "fix"))}}}
    base_wrong = sum(wrong(a) for a, _ in units.values() if not pair.errored(a))
    base_found = sum(found(units[k][0]) for k in finds)
    said = {"L1": bar(held_keys, units, wrong, L1_LIMIT, True, base_wrong >= FEWEST_WRONG),
            "L2": {"n": len(held_keys) + len(scope), **bad, "met": not bad["fix"]},
            "L3": bar(finds, units, found, L3_LIMIT, False, base_found >= FEWEST_FOUND),
            "L4": {"n": len(scope), "differ": differ, "errored_on_base": no_base,
                   "judged": bool(differ) or not no_base, "met": not differ and not no_base}}
    return {**said, "all_met": all(said[b]["met"] for b in ("L1", "L2", "L3", "L4")), "beside": beside}


# ---------- what is left, and the refusals ----------

def missing(keys, store):
    """{phase: why it is not whole}. Says nothing of any result."""
    out = {}
    says = repeat_says(store)
    if says is None:
        out["repeat"] = "no container has run the sample twice"
    elif says:
        out["repeat"] = "the base does not repeat itself"
    for phase in PHASES:
        if store.too_many(phase):
            out[phase] = "too many first errors"
    held_keys = first_held(keys, store)
    if held_keys is None:
        return {**out, "pairs": f"the first {NEED} held missions are not in",
                "scope": "waits for pairs", "a0": "waits for pairs"}
    try:
        scope = scope_pick(keys, store, held_keys)
    except Refused as e:
        return {**out, "scope": str(e)}
    for phase, want in (("scope", scope), ("a0", held_keys)):
        left = sum(unit(store, phase, k) is None for k in want)
        if left:
            out[phase] = f"{left} missions left"
    return out


def the_yes(out):
    path = Path(out) / "yes.json"
    return json.loads(path.read_text()) if path.exists() else {}


def need_yes(out, now, is_committed=unused.committed):
    """No counted run without session management's yes to this harness and this
    list: yes.json names both, and is in git and pushed, as the list is. Returns
    its `first_errors`, {phase: n}: how session management lets a phase that
    stopped on errors go on."""
    path = Path(out) / "yes.json"
    said = the_yes(out)
    if not said.get("message") or said.get("harness") != now:
        raise Refused(f"{path} holds no yes to this harness and list")
    for p in (path, Path(out) / "starts.json", *(HERE / f"{n}.py" for n in ("wrong", "unused", "pair",
                                                                           "diagnose"))):
        if not is_committed(p):
            raise Refused(f"{p} is not committed and pushed")
    return said.get("first_errors") or {}


def wanted(phase, keys, store, here):
    """The phase's missions in list order, or a refusal. Reads no fix row."""
    if phase == "repeat":
        return store.sample
    if not store.repeated(here):
        raise Refused("this container has not repeated the base yet (repeat)")
    if repeat_says(store):
        raise Refused("the base does not repeat itself (repeat)")
    if phase == "pairs":
        return keys
    held_keys = first_held(keys, store)
    if held_keys is None:
        raise Refused(f"the first {NEED} held missions are not in (pairs)")
    return held_keys if phase == "a0" else scope_pick(keys, store, held_keys)


# ---------- running ----------

def env_for(root):
    return {**{k: v for k, v in os.environ.items() if not k.startswith("SIM_")},
            "PAIR_ROOT": str(Path(root).resolve())}


def mission(root, arm, start, running, stopping):
    """One mission in its own process, with that tree's code and none of the
    shell's `SIM_*`. Its row, or an errored one; None when we stopped it."""
    key = key_of(start)
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "child-one", arm,
                             json.dumps(start)], env=env_for(root), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, errors="replace",
                            start_new_session=True)
    running.add(proc)
    try:
        if stopping.is_set():       # it may have been set before `running` had this one
            end(proc)
        try:
            text, said = proc.communicate(timeout=LOST_S)
        except subprocess.TimeoutExpired:
            end(proc)
            _, said = proc.communicate()
            return {"key": key, "outcome": "exception", "error": f"no row in {LOST_S / 60:g} min",
                    "trace": said[-TRACE_CHARS:]}
    finally:
        running.discard(proc)
    if stopping.is_set() and proc.returncode:
        return None
    if proc.returncode == WRONG_TREE:
        raise Refused(f"a mission did not run {root}'s code")
    try:
        if proc.returncode:
            raise ValueError(f"exit code {proc.returncode}")
        return {**json.loads(text.splitlines()[-1]), "key": key}
    except (ValueError, IndexError) as e:
        return {"key": key, "outcome": "exception", "error": f"no row: {e}"[:300],
                "trace": said[-TRACE_CHARS:]}


def end(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class Run:
    """One phase in this container. `fly(side, start)` gives a mission's row,
    or None when the run is being stopped."""

    def __init__(self, phase, keys, starts, store, here, fly, until=math.inf, workers=4,
                 stopping=None):
        self.phase, self.keys, self.store, self.here = phase, keys, store, here
        self.starts = dict(zip(keys, starts))
        self.at = {k: i for i, k in enumerate(keys)}
        self.fly, self.until, self.workers = fly, until, workers
        self.arm, self.sides, self.only_held = PHASES[phase]
        self.want = wanted(phase, keys, store, here)
        self.lock, self.fault = store.lock, None
        self.threads = []
        self.stopping = stopping or threading.Event()

    def too_many(self):
        return self.store.too_many(self.phase, self.here)

    def is_done(self, key):
        """`pairs` and `a0` keep a mission another container has whole; the
        repeat is each container's own. Scope takes a whole one too."""
        if self.phase == "repeat":
            return whole(self.store, self.arm, key, self.sides, False, self.here)
        return unit(self.store, self.phase, key) is not None

    def owes(self, key):
        """A first try errored here and the second has not run."""
        return any(len(t) == 1 and pair.errored(t[0])
                   for side in self.sides for t in [self.store.tries((self.arm, side), key, self.here)])

    def needed(self, key):
        """In `pairs`, none behind NEED held ones."""
        if self.phase != "pairs":
            return True
        n = 0
        for k in self.keys[:self.at[key]]:
            said = unit(self.store, "pairs", k)
            n += said is not None and held(said[0])
            if n >= NEED:
                return False
        return True

    def may_start(self):
        return not (self.stopping.is_set() or self.fault or time.time() >= self.until or self.too_many())

    def do(self, key, again):
        """What the mission still needs here, in order. A side that errored is
        left for the pass that runs alone (`again`)."""
        for side in self.sides:
            name = (self.arm, side)
            row = self.store.row(name, key, self.here)
            if row is None:
                if self.store.tries(name, key, self.here) and not again:
                    return
                if not self.may_start():
                    return
                began = time.time()
                row = self.fly(side, self.starts[key])
                if row is None:
                    return
                n = len(self.store.tries(name, key, self.here)) + 1
                row["ran"] = {**row["ran"], "phase": self.phase, "try": n, "at": round(began, 1)}
                self.store.add(name, row)
                print(f"{self.phase} {self.arm} {side} {key}: {time.time() - began:.0f} s"
                      + (f", ERRORED: {row.get('error') or row.get('outcome')}" if pair.errored(row) else ""),
                      file=sys.stderr, flush=True)
                if pair.errored(row) and n == 1:        # the second try, or it is owed
                    return self.do(key, again) if again else None
            if side == self.sides[0] and self.only_held and not held(row):
                return

    def sweep(self, todo, workers, again):
        left = iter(todo)

        def work():
            try:
                while True:
                    with self.lock:
                        key = next(left, None)
                        if key is None or not self.may_start() or not self.needed(key):
                            return
                    self.do(key, again)
            except BaseException as e:  # noqa: BLE001 -- raised again below; the others start no more
                self.fault = self.fault or e
        self.threads = []
        for _ in range(workers):
            t = threading.Thread(target=work, daemon=True)
            self.threads.append(t)      # before it starts: a signal may come inside `start`
            t.start()
        for t in self.threads:
            while t.is_alive():         # so that a signal reaches the main thread
                t.join(0.5)
        if self.fault:
            raise self.fault

    def go(self):
        while True:
            before = self.store.size()
            self.sweep([k for k in self.want if self.owes(k)], 1, True)
            self.sweep([k for k in self.want if not self.is_done(k) and not self.owes(k)],
                       self.workers, False)
            self.sweep([k for k in self.want if self.owes(k)], 1, True)
            # A second try may move which missions are the first NEED.
            if self.store.size() == before or not self.may_start():
                return self.code()

    def code(self):
        if self.too_many():
            print(f"{self.phase}: too many missions errored a first time. The phase stops; session "
                  "management says what next.", file=sys.stderr, flush=True)
            return TOO_MANY_ERRORS
        if self.phase == "pairs":
            if first_held(self.keys, self.store) is not None:
                return 0
            return SHORT if all(self.is_done(k) for k in self.want) else LEFT
        if not all(self.is_done(k) for k in self.want):
            return LEFT
        if self.phase == "repeat" and (says := repeat_says(self.store)):
            print(f"the base does NOT repeat itself; fields that differ: {says}", file=sys.stderr)
            return NOT_IDENTICAL
        return 0


def run_phase(phase, roots, minutes=None, out=OUT):
    now = harness()
    starts = listed(out)
    allowed = need_yes(out, now)
    for side, commit in (("base", BASE), ("fix", FIX)):
        if side in roots and commit_at(roots[side]) != commit:
            raise Refused(f"{roots[side]} is not at {commit[:9]}")
    if {"fix"} & set(PHASES[phase][1]) - set(roots):
        raise Refused(f"{phase} needs --fix")
    here, stopping, running = container(), threading.Event(), set()
    lock = (Path(out) / "run.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Refused(f"another run is writing to {out}") from None
    arm = PHASES[phase][0]

    def fly(side, start):
        side_of = "fix" if side == "fix" else "base"
        root, commit = roots[side_of], FIX if side_of == "fix" else BASE
        row = mission(root, arm, start, running, stopping)
        # After it ran and before its row is kept: the code it ran is still that.
        if row is not None and (commit_at(root) != commit or harness() != now):
            raise Refused(f"the code changed while a mission ran; its row is not kept ({root})")
        return row and {**row, "ran": {"container": here, "commit": commit, "harness": now}}
    pid = Path(out) / "run.pid"
    pid.write_text(f"{os.getpid()}\n")
    run = None
    try:
        keys = [key_of(s) for s in starts]
        store = Store(out, repeat_pick(keys), now, True, allowed)
        until = math.inf if minutes is None else time.time() + minutes * 60
        workers = int(os.environ.get("SWEEP_WORKERS", "4"))
        run = Run(phase, keys, starts, store, here, fly, until, workers, stopping)
        code = run.go()
        status(out, store)
        return code
    except KeyboardInterrupt:           # SIGTERM or Ctrl-C (`pair.listen`)
        return LEFT
    finally:
        stopping.set()
        for proc in list(running):
            end(proc)
        for t in run.threads if run else ():    # one may hold a finished mission's row
            try:
                t.join(30)
            except RuntimeError:                # a signal kept it from starting
                pass
        pid.unlink(missing_ok=True)
        if run and run.fault:           # one that came while stopping, too
            raise run.fault


def keep_faults(sweep):
    """The list that every fault of the mission adds its text and traceback to:
    a `failed` end, and an exception out of the mission. `sweep.py`'s row has the
    outcome or the exception's own words alone, and it mutes the log."""
    from control.mission_runner import FAILED, MissionRunner
    faults, finish = [], MissionRunner._finish

    def noted(self, outcome, note, **kw):
        if outcome == FAILED:
            faults.append((note, traceback.format_exc() if sys.exc_info()[0] else ""))
        return finish(self, outcome, note, **kw)

    def watched(fn):
        def run(*args):
            try:
                return fn(*args)
            except Exception as e:
                faults.append((f"{type(e).__name__}: {e}", traceback.format_exc()))
                raise
        return run
    MissionRunner._finish = noted
    sweep._run, pair.job = watched(sweep._run), watched(pair.job)   # `sweep.run` and `unused.job` catch
    return faults


def with_why(row, faults):
    """An errored row says why. Never makes a row errored that was not."""
    if not pair.errored(row):
        return row
    none = f"outcome {row.get('outcome')}, {row.get('path_ticks')} ticks"
    note, trace = faults[-1] if faults else (none, "")
    return {**row, "error": row.get("error") or note[:300], "trace": trace[-TRACE_CHARS:]}


def child_one(arm, start):
    """One mission, in its own process. Prints its row, for the parent alone."""
    import brain.explore
    if not Path(brain.explore.__file__).resolve().is_relative_to(pair.ROOT):
        raise SystemExit(WRONG_TREE)
    kept = []
    sweep = pair._sweep()
    init = sweep._Frames.__init__

    def keep(frames, *a, **kw):
        init(frames, *a, **kw)
        kept.append(frames)
    sweep._Frames.__init__ = keep
    faults = keep_faults(sweep)
    row = with_why(unused.job(task_of(arm, start)), faults)
    if kept and not pair.errored(row):
        if not kept[0].look_cells:
            row["error"] = "no look-alike in the house"
        arrived = [r for r in kept[0].rows if r["state"] == "arrived"]
        row["last_arrival_wrong"] = bool(arrived and arrived[-1]["wrong"])
        row["first_wrong_s"] = next((r["t"] for r in arrived if r["wrong"]), None)
    print("\n" + json.dumps(row), flush=True)


def status(out=OUT, store=None):
    """How far each phase is. No outcome, no arrival."""
    keys = [key_of(s) for s in listed(out)]
    store = store or Store(out, repeat_pick(keys), allowed=the_yes(out).get("first_errors"))
    left = missing(keys, store)
    print(json.dumps({"here": container(), "containers": store.containers(),
                      "rows": {"-".join(n): sum(len(t) for by in store.rows[n].values() for t in by.values())
                               for n in FILES},
                      "held_pairs": sum((u := unit(store, "pairs", k)) is not None and held(u[0])
                                        for k in keys),
                      "missing": left}, indent=1), file=sys.stderr, flush=True)
    return left


def judge(out=OUT, is_committed=unused.committed):
    out = Path(out)
    keys = [key_of(s) for s in listed(out)]
    now = harness()
    allowed = need_yes(out, now, is_committed)
    store = Store(out, repeat_pick(keys), now, allowed=allowed)
    left = missing(keys, store)
    if left:
        raise Refused(f"not every run is in, so nothing is read: {left}")
    for name in FILES:
        if not is_committed(store.path(name)):
            raise Refused(f"{store.path(name)} is not committed and pushed")
    return verdict(keys, store)


def main(argv):
    if argv[:1] == ["child-one"] and len(argv) == 3:
        return child_one(argv[1], json.loads(argv[2]))
    if argv == ["child-starts"]:
        return make_list(OUT / "starts.json")
    words, flags = argv[:1], dict(zip(argv[1::2], argv[2::2]))
    if len(argv) % 2 != 1 or not words or set(flags) - {"--base", "--fix", "--minutes"}:
        raise SystemExit(__doc__)
    cmd = words[0]
    if cmd == "status" and not flags:
        status()
        return None
    if cmd == "judge" and not flags:
        said = judge()
        (OUT / "judge.json").write_text(json.dumps(said, indent=1) + "\n")
        return print(json.dumps(said, indent=1))
    if cmd == "starts" and set(flags) == {"--base"}:
        OUT.mkdir(parents=True, exist_ok=True)
        if (OUT / "starts.json").exists():
            raise Refused(f"{OUT / 'starts.json'} exists")
        if commit_at(flags["--base"]) != BASE:
            raise Refused(f"the list is built on the base {BASE[:9]}")
        raise SystemExit(subprocess.run([sys.executable, str(Path(__file__).resolve()), "child-starts"],
                                        env=env_for(flags["--base"]), check=False).returncode)
    if cmd in PHASES and "--base" in flags:
        pair.listen()
        roots = {n: Path(flags[f"--{n}"]).resolve() for n in ("base", "fix") if f"--{n}" in flags}
        minutes = flags.get("--minutes")
        raise SystemExit(run_phase(cmd, roots, None if minutes is None else float(minutes)))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
