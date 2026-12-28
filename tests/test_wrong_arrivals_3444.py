# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.444.C: the harness of the fix's own wrong arrivals (`evaluations/
arrival-3374/wrong.py`): the list, the bars and their pass chances, what is
refused, and what a stopped run or a lost container leaves. No mission runs."""

import importlib.util
import json
import math
import random
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("wrong3444", HERE / "wrong.py")
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
NOW = {"wrong": "h"}


def starts_of(n, a_house=1):
    return [[f"h{i // a_house}", i + 0.5, 1.5, 0] for i in range(n)]


def row(held=0, capped=False, outcome="exhausted", wrong=0, **more):
    return {"held_turns": held, "capped": capped, "outcome": outcome, "path_ticks": 10,
            "path": "p", "arrived_wrong": wrong, "last_arrival_wrong": False, **more}


BAD = {"outcome": "exception", "error": "x"}


@pytest.fixture
def small(monkeypatch):
    """40 starts, 10 held ones needed, samples of 4 and 5."""
    for name, value in (("NEED", 10), ("REPEAT_N", 4), ("REPEAT_FROM", 12), ("SCOPE_N", 5),
                        ("FEWEST_WRONG", 0), ("FEWEST_FOUND", 0)):
        monkeypatch.setattr(w, name, value)
    monkeypatch.setattr(w.first_held, "__defaults__", (10,))
    starts = starts_of(40)
    return starts, [w.key_of(s) for s in starts]


class Sim:
    """Missions made up: `says(arm, side, i)` is the row. Every other mission
    of A2 has a held turn, every fourth of A0."""

    def __init__(self, tmp_path, small, says=None, where="one", need=None):
        self.starts, self.keys = small
        self.out, self.where, self.flown, self.lock = tmp_path, where, [], threading.Lock()
        self.says = says or (lambda arm, side, i: row(held=i % 2 if arm == "A2" else i % 4 == 1))

    def store(self):
        return w.Store(self.out, w.repeat_pick(self.keys), NOW)

    def go(self, phase, store=None, workers=1, **kw):
        arm, store = w.PHASES[phase][0], store or self.store()

        def fly(side, start):
            i = self.starts.index(start)
            with self.lock:
                self.flown.append((phase, side, i))
            said = self.says(arm, side, i)
            return said and {"key": w.key_of(start), **said, "ran": {
                "container": self.where, "commit": w.FIX if side == "fix" else w.BASE, "harness": NOW}}
        return w.Run(phase, self.keys, self.starts, store, self.where, fly, workers=workers, **kw).go()

    def all(self):
        return [self.go(p) for p in ("repeat", "pairs", "scope", "a0")]


# ---------- the list ----------

def test_the_committed_list_is_the_pinned_one_and_holds_no_used_start():
    from sim.maps.procthor import usable
    starts = w.listed()
    at = {(h, float(x), float(y), int(d)) for h, x, y, d in starts}
    assert len(starts) == len(at) == 1713
    used = w.used_before()
    assert len(used) >= 900 + 55 and not at & used
    order = w.house_order(usable())
    assert [s[0] for s in starts] == order * 3          # a round a salt, every house in each


def test_the_first_starts_are_the_pickers_and_stand_a_metre_from_the_look_alike():
    """Four houses of the list again, through the picker, in this checkout."""
    sweep = w.pair._sweep()
    starts = w.listed()
    n = len(starts) // 3
    try:
        for i in (0, 1, 2, 3):
            house, by_salt = w.house_starts(starts[i][0])
            world, _ = sweep.world_for(house, w.KIND, True)
            look = [c for c, name in world.objects.items() if name == sweep.LOOK]
            assert len(look) == 1
            for turn, salt in enumerate(w.SALTS):
                _, x, y, heading = starts[i + turn * n]
                assert (x, y, heading) in by_salt[salt]
                assert math.dist((look[0][0] + 0.5, look[0][1] + 0.5), (x, y)) * 0.30 >= 1.0
    finally:
        w.os.environ.pop("SIM_LIDAR_GRAZE", None)


def test_a_start_near_the_look_alike_is_not_taken():
    assert not w.far_from((10, 10), 13.5, 10.5) and w.far_from((10, 10), 13.9, 10.5)


def test_a_round_takes_each_house_its_first_unused_start():
    by = {"a": {"s": [(1.5, 1.5, 0), (2.5, 1.5, 15)], "t": []}, "b": "RuntimeError: no cell"}
    got, passed = w.build_list(["b", "a"], by, {("a", 1.5, 1.5, 0)}, salts=["s", "t"])
    assert got == [["a", 2.5, 1.5, 15]]
    assert [p[:2] for p in passed] == [["b", "s"], ["b", "t"], ["a", "t"]]


def test_a_changed_list_is_refused(tmp_path):
    (tmp_path / "starts.json").write_text('{"starts": []}')
    with pytest.raises(SystemExit):
        w.listed(tmp_path)


# ---------- the bars ----------

def test_upper_is_mcnemars_when_every_house_gives_one():
    houses = {f"k{i}": f"h{i}" for i in range(400)}
    ups, downs = {f"k{i}" for i in range(20)}, {f"k{i}" for i in range(20, 30)}
    said = w.upper(ups, downs, 400, houses)
    d = 10 / 400
    assert said["raw"] == pytest.approx(d + 1.96 * math.sqrt((30 / 400 - d * d) / 400))
    assert said["se_by_house"] == said["se_plain"]


def test_flips_that_cluster_in_houses_widen_it_and_opposite_ones_never_narrow_it():
    houses = {f"k{i}": f"h{i // 2}" for i in range(400)}
    same = w.upper({f"k{i}" for i in range(20)}, set(), 400, houses)
    assert same["se_by_house"] > 1.3 * same["se_plain"]
    against = w.upper({f"k{i}" for i in range(0, 20, 2)}, {f"k{i}" for i in range(1, 20, 2)}, 400, houses)
    assert against["se_by_house"] == 0 and against["raw"] == pytest.approx(1.96 * against["se_plain"], abs=1e-3)


@pytest.mark.parametrize("more,fewer,met", [(0, 0, True), (16, 0, True), (17, 0, False),
                                            (24, 12, True), (26, 12, False)])
def test_l1_is_the_upper_end_under_six_points(more, fewer, met):
    keys = [w.key_of(s) for s in starts_of(400)]
    units = {k: (row(1, wrong=more <= i < more + fewer or i >= 380), row(1, wrong=i < more or i >= 380))
             for i, k in enumerate(keys)}
    said = w.bar(keys, units, w.wrong, w.L1_LIMIT, True)
    assert said["judged"]
    assert (len(said["only_fix"]), len(said["only_base"])) == (more, fewer)
    assert said["met"] is met


@pytest.mark.parametrize("few_wrong,few_found", [(4, 3), (5, 3), (4, 4), (5, 4)])
def test_a_bar_with_almost_nothing_on_the_base_is_not_judged_and_not_met(
        tmp_path, small, monkeypatch, few_wrong, few_found):
    """4 of the 19 base missions up to the last one needed have a wrong arrival,
    none of them held (the look-alike works); 3 of the held ones are finds."""
    monkeypatch.setattr(w, "FEWEST_WRONG", few_wrong)
    monkeypatch.setattr(w, "FEWEST_FOUND", few_found)
    sim = Sim(tmp_path, small, lambda arm, side, i: row(
        held=i % 2, wrong=i in (0, 2, 4, 6), outcome="found" if i in (1, 3, 5) else "exhausted"))
    assert sim.all() == [0, 0, 0, 0]
    said = w.verdict(sim.keys, sim.store())
    assert said["L1"]["judged"] is said["L1"]["met"] is (few_wrong == 4)
    assert said["L3"]["judged"] is said["L3"]["met"] is (few_found == 3)
    assert said["L1"]["base"] == 0 and said["L3"]["base"] == 3


@pytest.mark.parametrize("more", [17, 23, 60])
def test_too_few_on_the_base_never_hides_a_clear_miss(more):
    keys = [w.key_of(s) for s in starts_of(400)]
    units = {k: (row(1), row(1, wrong=i < more)) for i, k in enumerate(keys)}
    said = w.bar(keys, units, w.wrong, w.L1_LIMIT, True, enough=False)
    assert said["judged"] and not said["met"]
    units = {k: (row(1), row(1)) for k in keys}
    assert not w.bar(keys, units, w.wrong, w.L1_LIMIT, True, enough=False)["judged"]


def test_the_lower_end_is_read_unrounded():
    keys = [w.key_of(s) for s in starts_of(340)]
    yes = row(1, outcome="found")
    units = {k: (yes if i < 57 else row(1), yes if 57 <= i < 95 else row(1)) for i, k in enumerate(keys)}
    said = w.bar(keys, units, w.found, w.L3_LIMIT, False, enough=False)
    assert said["lower"] == 0.0 and said["judged"] and not said["met"]


def test_too_few_and_a_wide_interval_with_no_change_is_not_a_miss():
    keys = [w.key_of(s) for s in starts_of(50)]
    yes = row(1, outcome="found")
    units = {k: (yes if i < 3 else row(1), yes if 3 <= i < 6 else row(1)) for i, k in enumerate(keys)}
    said = w.bar(keys, units, w.found, w.L3_LIMIT, False, enough=False)
    assert said["d"] == 0 and said["upper"] > w.L3_LIMIT and not said["judged"] and not said["met"]


def test_l1_counts_missions_not_frames_and_an_errored_fix_against_it():
    assert w.wrong(row(1, wrong=9)) is True and w.wrong(row(1)) is False and w.wrong(BAD)
    assert not w.found(BAD) and not w.found(row(outcome="found", capped=True))
    assert w.wrong_find(BAD) and w.wrong_find(row(outcome="found", last_arrival_wrong=True))
    assert not w.found(row(outcome="found", last_arrival_wrong=True)) and w.found(row(outcome="found"))
    assert not w.wrong_find(row(outcome="exhausted", last_arrival_wrong=True, wrong=3))


def chance(flip, rise, limit, n, paired=0, by_house=True):
    """A bar's exact pass chance: a mission turns worse with (flip + rise) / 2
    and better with (flip - rise) / 2. `paired` of the `n` come two to a house
    and always flip together; the rest have a house each."""
    worse, better = (flip + rise) / 2, (flip - rise) / 2

    def units(m):
        def lg(k):
            return math.lgamma(k + 1)

        def part(k, p):
            return 0.0 if k == 0 else k * math.log(p) if p > 0 else -math.inf
        said = ((a, b, lg(m) - lg(a) - lg(b) - lg(m - a - b) + part(a, worse) + part(b, better)
                 + part(m - a - b, 1 - flip)) for a in range(m + 1) for b in range(m + 1 - a))
        return [(a, b, math.exp(p)) for a, b, p in said if p > -18]
    total, m1, m2 = 0.0, n - paired, paired // 2
    singles = units(m1)
    for c, e, q in units(m2):
        for a, b, p in singles:
            x, y = a + 2 * c, b + 2 * e
            d = (x - y) / n
            plain = max((x + y) / n - d * d, 0.0) / n
            house = (a + b - 2 * d * (a - b) + m1 * d * d
                     + 4 * (c + e) - 8 * d * (c - e) + 4 * m2 * d * d) / n ** 2
            if d + w.Z * math.sqrt(max(plain, house) if by_house else plain) < limit:
                total += p * q
    return round(100 * total, 1)


L1_TABLE = {0.06: [99.7, 69.2, 16.8, 5.1, None], 0.10: [96.4, 48.3, 10.6, 3.2, 0.1],
            0.12: [93.1, 41.8, 9.3, 2.9, 0.1], 0.20: [76.8, 27.6, 6.9, 2.7, 0.2],
            0.30: [59.1, 19.5, 5.6, 2.5, 0.4]}


@pytest.mark.parametrize("flip", L1_TABLE)
def test_the_pass_chances_beside_l1(flip):
    assert [chance(flip, r, w.L1_LIMIT, w.NEED) if r <= flip else None
            for r in (0.0, 0.03, 0.05, 0.06, 0.08)] == L1_TABLE[flip]


L3_TABLE = {0.10: [99.8, 95.9, 48.6, 3.5], 0.12: [99.5, 92.6, 42.4, 3.2], 0.20: [94.1, 75.4, 26.9, 2.7]}


@pytest.mark.parametrize("flip", L3_TABLE)
def test_the_pass_chances_beside_l3(flip):
    assert [chance(flip, r, w.L3_LIMIT, 390) for r in (0.0, 0.02, 0.05, 0.08)] == L3_TABLE[flip]


PAIRED = {100: [87.0, 35.6, 8.7, 3.1, 0.2], 200: [80.9, 31.2, 8.2, 3.2, 0.3], 400: [70.4, 25.9, 7.7, 3.4, 0.4]}


@pytest.mark.parametrize("paired", PAIRED)
def test_l1s_pass_chances_when_starts_of_a_house_flip_together(paired):
    assert [chance(0.12, r, w.L1_LIMIT, w.NEED, paired)
            for r in (0.0, 0.03, 0.05, 0.06, 0.08)] == PAIRED[paired]


def test_what_the_section_says_beside_the_tables():
    assert chance(0.12, 0.05, 0.08, 200) == 26.4                    # the draft's bar
    # N1's SE alone, all 400 in pairs, a true 6-point rise
    assert chance(0.12, 0.06, w.L1_LIMIT, w.NEED, 400, by_house=False) == 9.5


def test_the_formula_in_the_table_is_the_formula_in_the_bar():
    """`chance` counts; `upper` reads missions. Alike on random flips."""
    rng = random.Random(1)
    for _ in range(20):
        n, paired = 60, 20
        houses = {i: i // 2 if i < paired else i for i in range(n)}
        flips = {h: rng.choice([0, 0, 0, 1, -1]) for h in houses.values()}
        ups, downs = ({i for i in houses if flips[houses[i]] == s} for s in (1, -1))
        a, b = (sum(i >= paired for i in s) for s in (ups, downs))
        c, e = (sum(i < paired for i in s) // 2 for s in (ups, downs))
        d = (a - b + 2 * (c - e)) / n
        house = (a + b - 2 * d * (a - b) + (n - paired) * d * d
                 + 4 * (c + e) - 8 * d * (c - e) + 2 * paired * d * d) / n ** 2
        plain = ((a + b + 2 * (c + e)) / n - d * d) / n
        assert w.upper(ups, downs, n, houses)["raw"] == pytest.approx(d + w.Z * math.sqrt(max(plain, house)))


# ---------- the phases, on made-up missions ----------

def test_a_whole_run_and_its_verdict(tmp_path, small):
    sim = Sim(tmp_path, small)
    assert sim.all() == [0, 0, 0, 0]
    store = sim.store()
    assert w.missing(sim.keys, store) == {}
    held = w.first_held(sim.keys, store)
    assert held == sim.keys[1:20:2]
    # the fix flew only on held ones, but for the scope's five
    fixes = [i for p, side, i in sim.flown if side == "fix" and p == "pairs"]
    assert all(i % 2 for i in fixes)
    scope = w.scope_pick(sim.keys, store, held)
    assert len(scope) == 5 and not set(scope) & set(held)
    said = w.verdict(sim.keys, store)
    assert said["all_met"] is True
    assert said["L1"]["n"] == said["L3"]["n"] == 10 and said["L2"]["n"] == 15
    assert said["L1"]["d"] == 0 and said["L1"]["met"]
    assert said["beside"]["A0"]["n"] == 10


def test_the_pairs_stop_behind_the_last_one_needed(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    assert sim.go("pairs") == 0
    assert max(i for p, _, i in sim.flown if p == "pairs") == 19


def test_a_list_that_runs_out_has_its_own_code(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: row(held=i < 9))
    sim.go("repeat")
    assert sim.go("pairs") == w.SHORT
    assert "pairs" in w.missing(sim.keys, sim.store())


def test_a_capped_base_is_held_and_judged_in_l1_and_not_in_l3(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: row(
        held=i % 2, capped=i == 1 and side != "fix", wrong=i == 1 and side == "fix"))
    sim.all()
    said = w.verdict(sim.keys, sim.store())
    assert said["L1"]["n"] == 10 and said["L1"]["only_fix"] == [sim.keys[1]] and said["L3"]["n"] == 9
    assert said["beside"]["wrong_lifted_a_base_cap"] == [sim.keys[1]]


def test_a_scope_mission_that_differs_fails_l4(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: row(held=i % 2, sim_s=1.0 + (side == "fix")))
    assert sim.all() == [0, 0, 0, 0]
    said = w.verdict(sim.keys, sim.store())
    assert not said["L4"]["met"] and len(said["L4"]["differ"]) == 5 and not said["all_met"]


def test_a_base_that_does_not_repeat_itself_stops_everything(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: row(held=i % 2, path=side))
    assert sim.go("repeat") == w.NOT_IDENTICAL
    with pytest.raises(SystemExit):
        sim.go("pairs")
    assert "repeat" in w.missing(sim.keys, sim.store())


def test_only_the_wall_time_may_differ(tmp_path, small):
    n = iter(range(10 ** 6))
    sim = Sim(tmp_path, small, lambda arm, side, i: row(held=i % 2, wall_s=next(n)))
    assert sim.go("repeat") == 0


def test_the_phases_wait_for_each_other(tmp_path, small):
    sim = Sim(tmp_path, small)
    for phase in ("pairs", "scope", "a0"):
        with pytest.raises(SystemExit):
            sim.go(phase)
    sim.go("repeat")
    for phase in ("scope", "a0"):
        with pytest.raises(SystemExit):
            sim.go(phase)


def test_an_errored_mission_runs_once_more_alone_and_the_clean_row_stands(tmp_path, small):
    seen = {}

    def says(arm, side, i):
        seen[arm, side, i] = seen.get((arm, side, i), 0) + 1
        return dict(BAD) if (arm, side, i) == ("A2", "fix", 5) and seen[arm, side, i] == 1 else row(held=i % 2)
    sim = Sim(tmp_path, small, says)
    assert sim.all() == [0, 0, 0, 0]
    store = sim.store()
    assert len(store.tries(("A2", "fix"), sim.keys[5], "one")) == 2
    assert not w.pair.errored(w.unit(store, "pairs", sim.keys[5])[1])


def test_errored_twice_counts_against_the_fix_and_is_left_out_on_the_base(tmp_path, small):
    held5 = lambda arm, side, i: (dict(BAD) if arm == "A2" and (side, i) in (("fix", 5), ("base", 7))
                                  else row(held=i % 2, outcome="found"))
    sim = Sim(tmp_path, small, held5)
    # 7 may sit in the repeat's sample; then the base is not readable
    if sim.keys[7] in w.repeat_pick(sim.keys):
        pytest.skip("the seed drew it")
    assert sim.all() == [0, 0, 0, 0]
    said = w.verdict(sim.keys, sim.store())
    assert said["L1"]["only_fix"] == said["L3"]["only_base"] == [sim.keys[5]]
    assert said["L2"]["fix"] == [sim.keys[5]] and not said["L2"]["met"]
    assert sim.keys[7] not in w.first_held(sim.keys, sim.store())
    assert said["beside"]["errored_twice"] == {"base": [sim.keys[7]], "fix": [sim.keys[5]]}


def test_more_than_five_first_errors_stop_the_phase(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: dict(BAD) if side == "fix" else row(held=1))
    sim.go("repeat")
    assert sim.go("pairs") == w.TOO_MANY_ERRORS
    before = len(sim.flown)
    assert sim.go("pairs") == w.TOO_MANY_ERRORS and len(sim.flown) == before
    assert "pairs" in w.missing(sim.keys, sim.store())


def test_a_phase_goes_on_past_five_only_when_allowed_to(tmp_path, small):
    seen = set()

    def once(arm, side, i):                 # the fix errors on its first try everywhere
        first = side == "fix" and i not in seen
        seen.add(i if side == "fix" else None)
        return dict(BAD) if first else row(held=1)
    sim = Sim(tmp_path, small, once)
    sim.go("repeat")
    assert sim.go("pairs") == w.TOO_MANY_ERRORS
    store = sim.store()
    store.allowed = {"pairs": 40}
    assert sim.go("pairs", store) == 0


def test_errors_of_a_container_lost_inside_its_repeat_do_not_count(tmp_path, small):
    sim = Sim(tmp_path, small, lambda arm, side, i: dict(BAD))
    stop, n = threading.Event(), iter(range(99))
    says = sim.says
    sim.says = lambda arm, side, i: says(arm, side, i) if next(n) < 4 else (stop.set(), None)[1]
    sim.go("repeat", stopping=stop)
    seen = set()

    def once(arm, side, i):
        first = (side, i) not in seen and len(seen) < 3
        seen.add((side, i))
        return dict(BAD) if first else row(held=i % 2)
    sim.says, sim.where = once, "two"
    assert sim.go("repeat") == 0


def test_the_workers_may_pick_while_another_adds_a_row(tmp_path, monkeypatch):
    """The race both reviews found: a walk over the rows while one is added."""
    for name, value in (("REPEAT_N", 4), ("REPEAT_FROM", 12)):
        monkeypatch.setattr(w, name, value)
    starts = starts_of(300)
    sim = Sim(tmp_path, (starts, [w.key_of(s) for s in starts]))
    sim.go("repeat")
    was = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)             # else the race shows one time in three
    try:
        assert sim.go("pairs", workers=8) == w.SHORT    # every mission in, short of 400
    finally:
        sys.setswitchinterval(was)
    assert len(sim.store().rows["A2", "base"]) == 300


def test_a_worker_that_fails_while_picking_stops_the_run(tmp_path, small, monkeypatch):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    monkeypatch.setattr(w.Run, "needed", lambda self, key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        sim.go("pairs", workers=4)


def test_only_a_phase_takes_a_cut_line_out_of_the_file(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    path = tmp_path / "A2-again.sealed"
    path.write_text(cut := path.read_text()[:-9])
    sim.store()
    assert path.read_text() == cut
    w.Store(tmp_path, w.repeat_pick(sim.keys), NOW, repair=True)
    assert path.read_text() == cut[:cut.rfind("\n") + 1]


def test_a_run_goes_on_from_its_rows_and_starts_none_after_its_time(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    assert sim.go("pairs", until=time.time() - 1) == w.LEFT
    stop = threading.Event()
    says = sim.says
    sim.says = lambda arm, side, i: (stop.set(), says(arm, side, i))[1] if i >= 6 else says(arm, side, i)
    assert sim.go("pairs", stopping=stop) == w.LEFT
    done = [f for f in sim.flown if f[0] == "pairs"]
    sim.says, sim.flown = says, []
    assert sim.go("pairs") == 0
    assert not set(done) & set(sim.flown)


def test_four_workers_give_what_one_gives(tmp_path, small):
    one, four = Sim(tmp_path / "1", small), Sim(tmp_path / "4", small)
    one.all()
    assert [four.go(p, workers=4) for p in ("repeat", "pairs", "scope", "a0")] == [0, 0, 0, 0]
    assert w.verdict(one.keys, one.store()) == w.verdict(four.keys, four.store())


# ---------- a lost container ----------

def test_a_new_container_repeats_the_base_and_runs_again_only_what_was_not_whole(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    stop, says = threading.Event(), sim.says

    def dies(arm, side, i):                 # after the base of 9, before its fix
        if (side, i) == ("fix", 9):
            stop.set()
            return None
        return says(arm, side, i)
    sim.says = dies
    assert sim.go("pairs", stopping=stop) == w.LEFT
    sim.says, sim.where, sim.flown = says, "two", []
    with pytest.raises(SystemExit):         # no pair before this container's own repeat
        sim.go("pairs")
    assert sim.go("repeat") == 0 and sim.go("pairs") == 0
    ran = [(side, i) for p, side, i in sim.flown if p == "pairs"]
    assert ("base", 9) in ran and ("fix", 9) in ran and min(i for _, i in ran) == 9
    store = sim.store()
    assert store.containers() == ["one", "two"]
    for k in w.first_held(sim.keys, store):
        a, b = w.unit(store, "pairs", k)
        assert a["ran"]["container"] == b["ran"]["container"]
    # the scope's base rows of the first container run again beside their fix
    assert sim.go("scope") == 0
    for k in w.scope_pick(sim.keys, store, w.first_held(sim.keys, store)):
        a, b = w.unit(sim.store(), "scope", k)
        assert a["ran"]["container"] == b["ran"]["container"] == "two"


def test_a_container_lost_inside_its_repeat_is_used_for_nothing(tmp_path, small):
    sim = Sim(tmp_path, small)
    stop, says = threading.Event(), sim.says
    sim.says = lambda arm, side, i: (stop.set(), None)[1] if side == "again" else says(arm, side, i)
    assert sim.go("repeat", stopping=stop) == w.LEFT
    sim.says, sim.where = says, "two"
    assert sim.all() == [0, 0, 0, 0]
    assert sim.store().containers() == ["two"] and w.missing(sim.keys, sim.store()) == {}


@pytest.mark.parametrize("fix_too,truly,met,judged", [
    (False, False, False, False), (True, False, False, False), (False, True, False, True)])
def test_a_scope_mission_whose_own_base_errors_twice_is_no_difference_of_the_fix(
        tmp_path, small, fix_too, truly, met, judged):
    """The pairs ran in one container and the scope in the next, where the base
    of one of the five errors twice."""
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    sim.go("pairs")
    store = sim.store()
    picks = w.scope_pick(sim.keys, store, w.first_held(sim.keys, store))
    bad, other = (sim.keys.index(k) for k in [p for p in picks if p not in store.sample][:2])
    sim.where = "two"
    assert sim.go("repeat") == 0
    says = sim.says

    def later(arm, side, i):
        if i == bad and (side == "base" or fix_too):
            return dict(BAD)
        if i == other and truly and side == "fix":
            return {**says(arm, side, i), "path": "other"}
        return says(arm, side, i)
    sim.says = later
    assert sim.go("scope") == 0 and sim.go("a0") == 0
    said = w.verdict(sim.keys, sim.store())
    assert list(said["L4"]["differ"]) == ([sim.keys[other]] if truly else [])
    assert (said["L4"]["met"], said["L4"]["judged"]) == (met, judged)
    assert said["L4"]["errored_on_base"] == [sim.keys[bad]]
    assert said["L2"]["met"] and not said["all_met"]    # an error on both sides is not the fix's


def test_a_scope_mission_errored_twice_on_the_fix_alone_is_a_difference(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    sim.go("pairs")
    store, says = sim.store(), sim.says
    bad = sim.keys.index(w.scope_pick(sim.keys, store, w.first_held(sim.keys, store))[0])
    sim.says = lambda arm, side, i: dict(BAD) if (side, i) == ("fix", bad) else says(arm, side, i)
    assert sim.go("scope") == 0 and sim.go("a0") == 0
    said = w.verdict(sim.keys, sim.store())
    assert said["L4"]["judged"] and not said["L4"]["met"] and said["L4"]["differ"] == {sim.keys[bad]: ["errored"]}
    assert not said["L2"]["met"]


def test_a_container_stopped_by_errors_in_its_repeat_stops_the_next_ones(tmp_path, small, monkeypatch):
    monkeypatch.setattr(w, "REPEAT_N", 8)
    sim = Sim(tmp_path, small, lambda arm, side, i: dict(BAD))
    assert sim.go("repeat") == w.TOO_MANY_ERRORS
    sim.where, sim.flown = "two", []
    sim.says = lambda arm, side, i: row(held=i % 2)
    assert sim.go("repeat") == w.TOO_MANY_ERRORS and sim.flown == []
    assert "repeat" in w.missing(sim.keys, sim.store())
    store = sim.store()
    store.allowed = {"repeat": 8}               # session management's word
    assert sim.go("repeat", store) == 0


def test_two_containers_whose_bases_differ_are_not_readable(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    sim.where, sim.says = "two", lambda arm, side, i: row(held=i % 2, path="other")
    assert sim.go("repeat") == w.NOT_IDENTICAL
    with pytest.raises(SystemExit):
        sim.go("pairs")


# ---------- nothing is read early ----------

@pytest.mark.parametrize("last", ["repeat", "pairs", "scope"])
def test_judge_reads_nothing_before_every_run_is_in(tmp_path, small, monkeypatch, last):
    sim = Sim(tmp_path, small)
    monkeypatch.setattr(w, "harness", lambda: NOW)
    monkeypatch.setattr(w, "listed", lambda out: sim.starts)
    monkeypatch.setattr(w, "need_yes", lambda *a: {})
    monkeypatch.setattr(w, "verdict", lambda *a: "read")
    order = ["repeat", "pairs", "scope", "a0"]
    for phase in order[:order.index(last) + 1]:
        sim.go(phase)
    with pytest.raises(SystemExit) as e:
        w.judge(tmp_path, lambda p: True)
    assert "nothing is read" in str(e.value)
    for phase in order:
        sim.go(phase)
    with pytest.raises(SystemExit):
        w.judge(tmp_path, lambda p: False)
    assert w.judge(tmp_path, lambda p: True) == "read"


def test_a_running_phase_says_no_outcome_and_the_rows_are_packed(tmp_path, small, capfd):
    sim = Sim(tmp_path, small, lambda arm, side, i: row(held=i % 2, outcome="found", wrong=3))
    sim.all()
    said = capfd.readouterr()
    text = said.out + said.err + "".join(p.read_text() for p in tmp_path.glob("*.sealed"))
    assert "found" not in text and "wrong" not in text and "h1 1.5 1.5 0" in text


def test_no_run_without_a_yes_to_this_harness_and_list(tmp_path):
    now = {"wrong": "a", "list": "b"}
    yes = tmp_path / "yes.json"
    for said in (None, {}, {"message": "M0", "harness": {"wrong": "old", "list": "b"}}, {"harness": now}):
        if said is not None:
            yes.write_text(json.dumps(said))
        with pytest.raises(SystemExit):
            w.need_yes(tmp_path, now, lambda p: True)
    yes.write_text(json.dumps({"message": "M0", "harness": now}))
    w.need_yes(tmp_path, now, lambda p: True)
    with pytest.raises(SystemExit):
        w.need_yes(tmp_path, now, lambda p: p.name != "wrong.py")


def test_the_section_names_this_list_and_the_yes_may_allow_more_errors(tmp_path):
    text = (HERE.parents[1] / "docs/plans/ros-alignment/3.444-held-turn-unused.md").read_text()
    assert w.LIST_SHA in text
    now = {"wrong": "a"}
    (tmp_path / "yes.json").write_text(json.dumps({"message": "M1", "harness": now, "first_errors": {"a0": 9}}))
    assert w.need_yes(tmp_path, now, lambda p: True) == {"a0": 9}


@pytest.fixture
def real(tmp_path, small, monkeypatch):
    """`run_phase` itself, with made-up missions; the harness's own checks of
    git, the yes and the list are answered."""
    sim = Sim(tmp_path, small)
    monkeypatch.setattr(w, "harness", lambda: NOW)
    monkeypatch.setattr(w, "listed", lambda out: sim.starts)
    monkeypatch.setattr(w, "need_yes", lambda *a: {})
    monkeypatch.setattr(w, "commit_at", lambda root: w.FIX if root == "F" else w.BASE)
    monkeypatch.setattr(w, "mission", lambda root, arm, start, running, stopping: {
        "key": w.key_of(start), **row(held=sim.starts.index(start) % 2)})
    return sim, {"base": "B", "fix": "F"}


def test_run_phase_goes_from_the_repeat_to_a0_and_status_knows_the_yes(real, tmp_path, capfd):
    _, roots = real
    assert [w.run_phase(p, roots, out=tmp_path) for p in ("repeat", "pairs", "scope", "a0")] == [0] * 4
    assert w.status(tmp_path) == {} and not (tmp_path / "run.pid").exists()
    (tmp_path / "yes.json").write_text(json.dumps({"first_errors": {"pairs": -1}}))
    assert list(w.status(tmp_path)) == ["pairs"]        # the number is the yes's


def test_a_fault_that_comes_while_stopping_is_not_lost(real, tmp_path, monkeypatch):
    _, roots = real
    w.run_phase("repeat", roots, out=tmp_path)

    def stopped(self):
        self.fault = OSError("disk full")
        raise KeyboardInterrupt
    monkeypatch.setattr(w.Run, "go", stopped)
    with pytest.raises(OSError):
        w.run_phase("pairs", roots, out=tmp_path)
    assert not (tmp_path / "run.pid").exists()


@pytest.mark.parametrize("after", [False, True])
def test_a_stop_while_the_workers_start_is_a_plain_stop(real, tmp_path, monkeypatch, after):
    _, roots = real
    w.run_phase("repeat", roots, out=tmp_path)
    n, start = iter(range(99)), threading.Thread.start

    def third(self):
        last = next(n) == 2
        if last and not after:
            raise KeyboardInterrupt
        start(self)
        if last:
            raise KeyboardInterrupt
    monkeypatch.setattr(w.threading.Thread, "start", third)
    assert w.run_phase("pairs", roots, out=tmp_path) == w.LEFT
    assert not any(t.daemon and "work" in t.name for t in threading.enumerate())
    assert not (tmp_path / "run.pid").exists()


def test_rows_of_another_harness_are_refused(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    with pytest.raises(SystemExit):
        w.Store(tmp_path, w.repeat_pick(sim.keys), {"wrong": "other"})


def test_a_line_cut_short_is_dropped_and_runs_again(tmp_path, small):
    sim = Sim(tmp_path, small)
    sim.go("repeat")
    path = tmp_path / "A2-again.sealed"
    path.write_text(path.read_text()[:-9])
    sim.flown = []
    store = w.Store(tmp_path, w.repeat_pick(sim.keys), NOW, repair=True)
    assert sim.go("repeat", store) == 0 and len(sim.flown) == 1
    assert sim.go("repeat") == 0 and len(sim.flown) == 1


# ---------- a mission's own process ----------

def test_a_mission_that_dies_or_hangs_gives_an_errored_row(tmp_path, monkeypatch):
    start, stop = ["h", 1.5, 1.5, 0], threading.Event()
    fake = tmp_path / "fake.py"
    monkeypatch.setattr(w, "__file__", str(fake))
    fake.write_text("print('noise'); print('{\"outcome\": \"exhausted\"}')")
    assert w.mission(tmp_path, "A2", start, set(), stop) == {"outcome": "exhausted", "key": "h 1.5 1.5 0"}
    fake.write_text("raise SystemExit(2)")
    assert w.pair.errored(w.mission(tmp_path, "A2", start, set(), stop))
    fake.write_text("print('not a row')")
    assert w.pair.errored(w.mission(tmp_path, "A2", start, set(), stop))
    fake.write_text(f"raise SystemExit({w.WRONG_TREE})")
    with pytest.raises(SystemExit):
        w.mission(tmp_path, "A2", start, set(), stop)
    fake.write_text("import time; time.sleep(60)")
    monkeypatch.setattr(w, "LOST_S", 0.5)
    assert "no row in" in w.mission(tmp_path, "A2", start, set(), stop)["error"]
    stop.set()
    assert w.mission(tmp_path, "A2", start, set(), stop) is None


def test_the_shells_sim_variables_reach_no_mission(monkeypatch):
    monkeypatch.setenv("SIM_MAP", "x")
    env = w.env_for("/tmp")
    assert "SIM_MAP" not in env and env["PAIR_ROOT"] == "/tmp"


# ---------- the text of an error ----------

def test_a_process_that_dies_leaves_its_last_words_in_the_row(tmp_path, monkeypatch):
    fake = tmp_path / "fake.py"
    monkeypatch.setattr(w, "__file__", str(fake))
    fake.write_text("raise ValueError('the why')")
    got = w.mission(tmp_path, "A2", ["h", 1.5, 1.5, 0], set(), threading.Event())
    assert w.pair.errored(got) and "ValueError: the why" in got["trace"]


class Swept:
    """`sweep.py` as far as `keep_faults` touches it: `run` catches what `_run`
    raises and keeps its words alone."""

    @staticmethod
    def _run(args):
        raise KeyError("the why")

    @classmethod
    def run(cls, args):
        try:
            return cls._run(args)
        except Exception as e:  # noqa: BLE001 -- as sweep.py's
            return {"error": f"{type(e).__name__}: {e}"}


@pytest.fixture
def faults(monkeypatch):
    """`keep_faults` on stand-ins, all put back after."""
    from control.mission_runner import MissionRunner
    monkeypatch.setattr(MissionRunner, "_finish", lambda self, outcome, note, **kw: None)
    monkeypatch.setattr(w.pair, "job", lambda task: 1 / 0)
    return type("S", (Swept,), {}), MissionRunner, lambda sweep: w.keep_faults(sweep)


def test_a_mission_that_fails_in_a_step_says_why(faults):
    from control.mission_runner import FAILED, FOUND
    sweep, runner, keep = faults
    got = keep(sweep)
    runner._finish(None, FOUND, "seen")
    assert got == []
    try:
        raise KeyError("the why")
    except KeyError as e:
        runner._finish(None, FAILED, f"step failed: {e}")
    said = w.with_why(row(outcome="failed"), got)
    assert said["error"] == "step failed: 'the why'" and "KeyError: 'the why'" in said["trace"]


def test_an_exception_out_of_the_mission_keeps_its_traceback_too(faults):
    sweep, _, keep = faults
    got = keep(sweep)
    said = w.with_why(sweep.run(()), got)           # caught by `sweep.run`
    assert said["error"] == "KeyError: 'the why'" and "in _run" in said["trace"]
    with pytest.raises(ZeroDivisionError):
        w.pair.job(())                              # raised on, for `unused.job` to catch
    assert "ZeroDivisionError" in got[-1][0] and "ZeroDivisionError" in got[-1][1]


def test_the_why_is_added_to_errored_rows_alone():
    late = [("late", "T")]
    clean = row()
    assert w.with_why(clean, late) is clean
    assert w.with_why({**row(), "error": "mine"}, late) == {**row(), "error": "mine", "trace": "T"}
    assert w.with_why({**row(), "path_ticks": 0}, [])["error"] == "outcome exhausted, 0 ticks"


def test_an_errored_first_try_keeps_its_own_text(tmp_path, small):
    tries = iter(["first", "second"])
    sim = Sim(tmp_path, small, lambda arm, side, i: {**BAD, "error": next(tries)}
              if (arm, side, i) == ("A2", "fix", 1) else row(held=i % 2))
    sim.go("repeat")
    sim.go("pairs")
    kept = sim.store().tries(("A2", "fix"), sim.keys[1], "one")
    assert [t["error"] for t in kept] == ["first", "second"]


def test_a_traceback_goes_in_the_sealed_row_and_never_on_the_screen(tmp_path, small, capfd):
    bad = {"outcome": "failed", "path_ticks": 3, "error": "step failed: 'why'", "trace": "Traceback, at x=3.2"}
    sim = Sim(tmp_path, small, lambda arm, side, i: bad if i == 1 and side == "fix" else row(held=i % 2))
    assert sim.all() == [0] * 4
    said = "".join(capfd.readouterr())
    assert "ERRORED: step failed" in said and "Traceback" not in said and "x=3.2" not in said
    assert "Traceback" not in (tmp_path / "A2-fix.sealed").read_text()
    assert [t["trace"] for t in sim.store().tries(("A2", "fix"), sim.keys[1], "one")] == ["Traceback, at x=3.2"] * 2


class Frames:
    def __init__(self):
        self.look_cells, self.rows = [(1, 1)], [{"state": "arrived", "wrong": True, "t": 4.0}]


@pytest.mark.parametrize("extra, why", [
    ({}, None), ({"capped": True, "outcome": "running"}, None), ({"arrived_wrong": 2, "outcome": "found"}, None),
    ({"outcome": "failed"}, "outcome failed, 10 ticks"), ({"path_ticks": 0}, "outcome exhausted, 0 ticks"),
    ({"error": "mine"}, "mine")])
def test_a_clean_row_has_no_new_field_and_an_errored_one_only_its_why(monkeypatch, capsys, extra, why):
    """What a mission's own process prints: the job's row, the two fields the
    harness has always added to a clean one, and nothing else."""
    from control.mission_runner import MissionRunner
    monkeypatch.setattr(MissionRunner, "_finish", MissionRunner._finish)    # put back after
    monkeypatch.setattr(w.pair, "job", w.pair.job)
    sweep = type("S", (Swept,), {"_Frames": type("F", (Frames,), {})})
    monkeypatch.setattr(w.pair, "_sweep", lambda: sweep)
    monkeypatch.setattr(w.pair, "ROOT", HERE.parents[1])
    job_row = {"key": "k", **row(), **extra}
    del job_row["last_arrival_wrong"]

    def job(task):
        sweep._Frames()
        return dict(job_row)
    monkeypatch.setattr(w.unused, "job", job)
    w.child_one("A2", ["h", 1.5, 1.5, 0])
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    if why is None:
        assert got == {**job_row, "last_arrival_wrong": True, "first_wrong_s": 4.0}
    else:
        assert got.pop("error") == why and got.pop("trace", "") == ""
        assert got == {k: v for k, v in job_row.items() if k != "error"}
    assert w.pair.errored(got | ({"error": why} if why else {})) == w.pair.errored(job_row)


@pytest.mark.parametrize("where", ["pairs base", "pairs fix", "scope fix", "a0 base", "a0 fix"])
def test_the_text_of_an_error_changes_nothing_that_is_counted(tmp_path, small, where):
    """The same rows with and without the new text: one verdict, whichever side
    errored, once or twice."""
    phase, bad_side = where.split()

    def verdict(folder, text):
        folder.mkdir()
        tries = {}

        def says(arm, side, i):
            at = {"pairs": ("A2", i in (1, 3)), "scope": ("A2", i in (0, 2, 4, 6, 8)), "a0": ("A0", i in (1, 3))}[phase]
            clean = row(held=i % 2, wrong=i in (5, 7), outcome="found" if i in (9, 11) else "exhausted")
            if side != bad_side or arm != at[0] or not at[1]:
                return clean
            tries[side, i] = tries.get((side, i), 0) + 1
            if i == 3 and tries[side, i] == 2:
                return clean                        # its second try is clean
            return {**row(outcome="failed"), **text}
        sim = Sim(folder, small, says)
        codes = sim.all()
        store = sim.store()
        assert any(w.pair.errored(t) for name in w.FILES for by in store.rows[name].values()
                   for ts in by.values() for t in ts)
        return codes, w.missing(sim.keys, store), w.verdict(sim.keys, store)
    assert verdict(tmp_path / "a", {}) == verdict(tmp_path / "b", {"error": "step failed: x", "trace": "T"})


def test_the_recorded_verdict_is_what_the_rows_give(monkeypatch):
    """The counted runs of 2026-12-28 UTC (simulator, cloud container), judged
    again from the committed rows. By the marks they were written with: a later
    edit of the harness must not fail this unless it changes the verdict."""
    ran = {"wrong": "d16daddff49237ff", "unused": "5b54941b533043be", "pair": "fa849fb80a3f19ec",
           "diagnose": "5da6c9fc6070c6b2", "list": "9c1b68f4ba47a934"}
    monkeypatch.setattr(w, "harness", lambda: ran)
    said = w.judge(is_committed=lambda path: True)
    assert json.loads(json.dumps(said)) == json.loads((w.OUT / "judge.json").read_text())
    l1, l3, beside = said["L1"], said["L3"], said["beside"]
    assert (l1["n"], l1["houses"], l1["base"], l1["fix"]) == (400, 326, 126, 131)
    assert (len(l1["only_fix"]), len(l1["only_base"]), l1["d"], l1["upper"]) == (16, 11, 0.0125, 0.0379)
    assert said["L2"] == {"n": 460, "fix": [], "base": [], "met": True}
    assert (l3["n"], l3["base"], l3["fix"]) == (382, 81, 85)
    assert (len(l3["only_base"]), len(l3["only_fix"]), l3["d"], l3["upper"]) == (22, 26, -0.0105, 0.0251)
    assert said["L4"] == {"n": 60, "differ": {}, "errored_on_base": [], "judged": True, "met": True}
    assert l1["met"] and l3["met"] and said["all_met"]
    assert (beside["base_missions"], beside["held"], beside["wrong_with_no_held_turn"]) == (1073, 400, 113)
    assert (len(beside["capped"]["base"]), beside["capped"]["fix"]) == (18, [])
    assert beside["containers"] == ["1e6bc70329d9"] and beside["errored_twice"] == {"base": [], "fix": []}
    a0 = beside["A0"]
    assert (a0["n"], a0["held"], a0["wrong"]["base"], a0["wrong"]["fix"]) == (400, 378, 14, 11)
    assert (a0["found"]["base"], a0["found"]["fix"], a0["wrong_finds"]) == (11, 9, {"base": [], "fix": []})
