"""
3.444: `evaluations/arrival-3374/unused.py`, the harness that judges 3.374.C's
unchanged fix on unused missions. Made-up rows only; no mission runs here.
"""

import importlib.util
import json
import math
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("unused3444", HERE / "unused.py")
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)


def row(key="m", held=0, capped=False, outcome="exhausted", **more):
    return {"key": key, "held_turns": held, "capped": capped, "outcome": outcome,
            "path_ticks": 10, "path": "p", **more}


def keys(n):
    return [f"k{i}" for i in range(n)]


# ---------- the list ----------

def test_a_round_takes_each_house_its_first_unused_start():
    def picker(house, salt):
        if house == "bad":
            raise RuntimeError("only 2 starts qualify")
        x = 1.5 if salt == "a" else 4.5
        return [(x, x, 0), (x + 1, x + 1, 15)]
    used = {("h1", 1.5, 1.5, 0), ("full", 1.5, 1.5, 0), ("full", 2.5, 2.5, 15)}
    got, passed = u.build_starts(picker, ["h1", "bad", "full", "h2"], used, salts=["a", "b"], n=5)
    assert got == [["h1", 2.5, 2.5, 15], ["h2", 1.5, 1.5, 0],
                   ["h1", 4.5, 4.5, 0], ["full", 4.5, 4.5, 0], ["h2", 4.5, 4.5, 0]]
    assert passed == [["bad", "a", "RuntimeError: only 2 starts qualify"],
                      ["full", "a", "no unused start"],
                      ["bad", "b", "RuntimeError: only 2 starts qualify"]]
    with pytest.raises(SystemExit):
        u.build_starts(picker, ["h1"], used, salts=["a"], n=5)


def test_the_committed_list_is_the_pinned_one_and_holds_no_used_start():
    from sim.maps.procthor import usable
    data = u.listed()
    starts = {(h, float(x), float(y), int(d)) for h, x, y, d in data["finds"]}
    assert len(data["finds"]) == len(starts) == u.CEILING == 900
    used = u.used_starts()
    assert len(used) >= 55 and not starts & used
    order = u.house_order(usable())
    assert len(order) == len(set(order)) == 571 and order != sorted(order)
    got = [s[0] for s in data["finds"]]
    out = {p[0] for p in data["passed_over"]}
    one = [h for h in order if h not in out]
    assert got[:len(one)] == one                        # round 1: a start a house
    assert got[len(one):] == one[:u.CEILING - len(one)]     # round 2
    assert max(got.count(h) for h in set(got)) == 2
    houses = [i for i, _ in data["surveys"]]
    assert len(set(houses)) == u.SURVEYS and all(n for _, n in data["surveys"])
    assert set(houses) <= set(usable()[u.SURVEY_FROM:])
    section = (HERE.parents[1] / "docs/plans/ros-alignment/3.444-held-turn-unused.md").read_text()
    assert u.LIST_SHA in section and u.HOUSE_SEED in section


def test_a_changed_list_is_refused(tmp_path):
    (tmp_path / "starts.json").write_text('{"finds":[],"surveys":[]}\n')
    with pytest.raises(SystemExit, match="pinned"):
        u.listed(tmp_path)


# ---------- the first 100 ----------

def test_the_first_hundred_are_counted_in_list_order_not_finishing_order():
    k = keys(6)
    rows = {x: row(x, held=1) for x in reversed(k)}
    rows["k1"] = row("k1", held=0)
    rows["k2"] = row("k2", held=3, capped=True)
    assert u.first_hundred(k, rows, need=3) == ["k0", "k3", "k4"]


def test_the_first_hundred_wait_for_every_earlier_mission():
    k = keys(5)
    rows = {x: row(x, held=1) for x in k if x != "k1"}
    assert u.first_hundred(k, rows, need=3) is None
    rows["k1"] = row("k1", held=1)
    assert u.first_hundred(k, rows, need=3) == ["k0", "k1", "k2"]


def test_a_list_that_ends_short_is_not_judged():
    k = keys(4)
    assert u.first_hundred(k, {x: row(x, held=1) for x in k}, need=5) is None


def test_the_base_stops_handing_out_only_behind_enough_earlier_missions():
    good = [1, 2, 7, 8, 9]
    assert not u.enough(3, good, need=3)        # a hole below the 100th is filled
    assert u.enough(8, good, need=3)


# ---------- N2's pick ----------

def test_n2_is_picked_by_seed_from_the_clean_missions_before_the_hundredth():
    k = keys(40)
    rows = {x: row(x, held=1 if i % 4 == 0 else 0) for i, x in enumerate(k)}
    rows["k1"] = row("k1", capped=True)
    rows["k2"] = row("k2", error="boom")
    hundred = u.first_hundred(k, rows, need=5)          # k0, k4, ... k16
    pool, two = u.n2_pick(k, rows, hundred, n=6)
    assert pool == [x for i, x in enumerate(k[:17]) if i % 4 and x not in ("k1", "k2")]
    assert len(two) == 6 and set(two) <= set(pool)
    assert two == sorted(two, key=k.index) == u.n2_pick(k, rows, hundred, n=6)[1]
    assert two != u.n2_pick(k, rows, hundred, n=6, seed="other")[1]
    with pytest.raises(SystemExit):
        u.n2_pick(k, rows, hundred, n=55)


# ---------- lost, gained, N1 ----------

def sides(changes, n=100):
    """100 base rows and 100 fix rows alike, then {key: (base, fix)} changes."""
    k = keys(n)
    base = {x: row(x, held=1) for x in k}
    fix = {x: row(x, held=1) for x in k}
    for x, (a, b) in changes.items():
        base[x], fix[x] = {**base[x], **a}, {**fix[x], **b}
    return k, base, fix


def test_lost_is_found_on_the_base_and_anything_else_on_the_fix():
    yes = {"outcome": "found"}
    k, base, fix = sides({
        "k0": (yes, {"outcome": "exhausted"}),
        "k1": (yes, {"outcome": "running", "capped": True}),
        "k2": (yes, {"outcome": "found", "capped": True}),
        "k3": (yes, {"outcome": "arrived_unconfirmed"}),
        "k4": (yes, yes),
        "k5": ({}, {"outcome": "found", "charged_held": 1})})
    said = u.n1(k, base, fix)
    assert said["lost"] == ["k0", "k1", "k2", "k3"] and said["gained"] == ["k5"]
    assert said["by_charge"] == {"charged": {"lost": 0, "gained": 1},
                                 "not_charged": {"lost": 4, "gained": 0}}


@pytest.mark.parametrize("lost,gained,met", [(0, 0, True), (5, 5, True), (6, 6, True),
                                             (5, 1, True), (7, 3, False), (4, 0, True), (6, 0, False)])
def test_n1_is_the_upper_end_under_ten_points(lost, gained, met):
    changes = {f"k{i}": ({"outcome": "found"}, {}) for i in range(lost)}
    changes.update({f"k{i}": ({}, {"outcome": "found"}) for i in range(lost, lost + gained)})
    said = u.n1(*sides(changes))
    d = (lost - gained) / 100
    se = math.sqrt(((lost + gained) / 100 - d * d) / 100)
    assert said["upper"] == round(d + 1.96 * se, 4)
    assert said["met"] is met is (d + 1.96 * se < 0.10)


def test_a_mission_errored_twice_on_the_fix_is_lost_if_the_base_found():
    yes = {"outcome": "found"}
    k, base, fix = sides({"k0": (yes, {"outcome": "failed"}), "k1": (yes, {**yes, "error": "x"}),
                          "k2": ({}, {"outcome": "found", "error": "x"}),
                          "k3": ({}, {"outcome": "failed"})})
    said = u.n1(k, base, fix)
    assert said["lost"] == ["k0", "k1"] and said["gained"] == [] and said["found_fix"] == 0
    del fix["k9"]
    assert u.n1(k, base, fix) is None


def test_beside_n1_the_houses_and_the_fixs_new_caps():
    yes = {"outcome": "found"}
    k, base, fix = sides({"k0": (yes, {}), "k1": ({}, yes),
                          "k2": ({}, {"capped": True, "outcome": "running"}),
                          "k3": (yes, {"capped": True, "outcome": "running"})})
    for i, x in enumerate(k):
        base[x]["house"] = f"h{i // 2}"
    said = u.n1(k, base, fix)
    assert said["houses"] == 50
    assert said["by_house"] == {"h0": {"lost": 1, "gained": 1}, "h1": {"lost": 1, "gained": 0}}
    assert said["fix_capped_base_not_found"] == ["k2"]


def chance(flip, loss, paired=0):
    """N1's exact pass chance: each unit is lost with (flip + loss) / 2 and
    gained with (flip - loss) / 2. `paired` of the 100 missions come in pairs
    that always flip together."""
    lost, gained = (flip + loss) / 2, (flip - loss) / 2

    def units(n, size):
        return {(a * size, b * size): math.comb(n, a) * math.comb(n - a, b) * lost ** a
                * gained ** b * (1 - flip) ** (n - a - b)
                for a in range(n + 1) for b in range(n + 1 - a)}
    total = 0.0
    pairs = units(paired // 2, 2)
    for (a, b), p in units(100 - paired, 1).items():
        for (c, e), q in pairs.items():
            x, y = a + c, b + e
            d = (x - y) / 100
            if d + 1.96 * math.sqrt(max((x + y) / 100 - d * d, 0) / 100) < u.N1_LIMIT:
                total += p * q
    return round(100 * total, 1)


def test_the_pass_chances_beside_n1():
    table = {f: [chance(f, x) for x in (0.0, 0.05, 0.10)] for f in (0.10, 0.12, 0.20)}
    assert table == {0.10: [86.8, 37.6, 5.8], 0.12: [81.3, 32.4, 4.2], 0.20: [62.7, 22.4, 3.2]}


@pytest.mark.parametrize("paired,said", [(10, [80.3, 33.5, 5.0]), (20, [79.5, 34.4, 5.8]),
                                         (100, [75.5, 40.4, 12.4])])
def test_the_pass_chances_with_pairs_that_flip_together(paired, said):
    assert [chance(0.12, x, paired) for x in (0.0, 0.05, 0.10)] == said


# ---------- N2 and N3 ----------

def test_identical_is_every_field_but_wall_s():
    a = {"k0": row("k0", sim_s=1.0, wall_s=1.0)}
    assert u.identical(["k0"], a, {"k0": {**a["k0"], "wall_s": 9.0}}) == {}
    assert u.identical(["k0"], a, {"k0": {**a["k0"], "sim_s": 1.1}}) == {"k0": ["sim_s"]}
    assert u.identical(["k0"], a, {}) == {"k0": ["missing"]}


def survey(key, held=1, capped=False, coverage=1.0, outcome="exhausted", **per_room):
    return row(key, held, capped, outcome, coverage=coverage, per_room=per_room)


def n3_of(a, b):
    return u.n3(["s0"], {"s0": a}, {"s0": b})


def test_n3_bars():
    good = survey("s0", kitchen=0.96, hall=0.5)
    assert n3_of(good, good)["met"]
    assert not n3_of(good, {**good, "outcome": "out_of_budget"})["met"]
    assert n3_of(good, {**good, "coverage": 0.99})["met"]
    assert not n3_of(good, {**good, "coverage": 0.9899})["met"]
    assert not n3_of(good, {**good, "capped": True})["met"]
    one = n3_of(survey("s0", a=0.96, b=0.96), survey("s0", a=0.9, b=0.96))
    assert one["met"] and one["rooms_lost"] == ["s0: a"]
    assert not n3_of(survey("s0", a=0.95, b=0.95), survey("s0", a=0.9, b=0.9))["met"]
    swap = n3_of(survey("s0", a=0.95, b=0.95, c=0.1), survey("s0", a=0.9, b=0.9, c=0.95))
    assert swap["met"] and swap["rooms_gained"] == ["s0: c"]


def test_n3_lists_a_capped_base_survey_and_judges_it_nowhere():
    base = {"s0": survey("s0", capped=True, outcome="running", a=0.99), "s1": survey("s1")}
    said = u.n3(["s0", "s1"], base, {"s0": survey("s0", coverage=0.2, a=0.1), "s1": survey("s1")})
    assert said["met"] and said["judged"] == 1 and said["capped_on_base"][0]["key"] == "s0"


def test_n3_is_not_judged_without_an_uncapped_held_survey():
    said = n3_of(survey("s0", capped=True), survey("s0"))
    assert not said["met"] and "no uncapped" in said["not_judged"]
    said = n3_of(survey("s0", held=0), survey("s0"))
    assert not said["met"] and "no uncapped" in said["not_judged"]


@pytest.mark.parametrize("errored,judged", [(5, True), (6, False), (8, False)])
def test_n3_is_not_judged_with_more_than_five_base_surveys_errored(errored, judged):
    k = keys(8)
    base = {x: {"key": x, "error": "x"} if i < errored else survey(x) for i, x in enumerate(k)}
    fix = {x: survey(x) for x in k[errored:]}
    said = u.n3(k, base, fix)
    assert said["met"] is judged and ("not_judged" not in said) is judged


def test_n3_a_survey_errored_twice():
    bad = {"key": "s0", "outcome": "exception", "error": "x"}
    on_fix = n3_of(survey("s0", a=0.99), bad)
    assert not on_fix["met"] and on_fix["ends_other"] == ["s0"] and not on_fix["rooms_lost"]
    on_base = u.n3(["s0", "s1"], {"s0": bad, "s1": survey("s1")}, {"s1": survey("s1")})
    assert on_base["met"] and on_base["errored_on_base"] == ["s0"] and on_base["held"] == 1


def test_n3_needs_the_fix_only_where_the_base_held_a_turn():
    base = {"s0": survey("s0", held=0), "s1": survey("s1")}
    assert u.n3(["s0", "s1"], base, {"s1": survey("s1")})["met"]
    assert u.n3(["s0", "s1"], base, {}) is None


# ---------- the refusals ----------

@pytest.fixture
def study(tmp_path, monkeypatch):
    """A made-up results folder: 200 listed starts, every other one held."""
    finds = [["h", i + 0.5, 1.5, 0] for i in range(240)]
    data = {"finds": finds, "surveys": [[300, 8], [301, 8]]}
    (tmp_path / "starts.json").write_text(json.dumps(data))
    monkeypatch.setattr(u, "LIST_SHA", u.sha(tmp_path / "starts.json"))
    k = u.all_keys(data)
    rows = {x: row(x, held=i % 2) for i, x in enumerate(k[:230])}
    write(tmp_path, "base", u.ARM, rows.values(), u.BASE)
    return tmp_path, data, k, rows


def write(out, folder, name, rows, commit):
    (out / folder).mkdir(parents=True, exist_ok=True)
    (out / folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / folder / f"{name}.code").write_text(json.dumps({"commit": commit, **u.harness()}))


def test_the_fix_is_refused_until_the_pick_and_the_base_are_committed(study):
    out, data, k, rows = study
    with pytest.raises(SystemExit, match="not committed"):
        u.plan("fix", out, lambda p: False)
    pick = u.picked(k, rows)
    (out / "pick.json").write_text(json.dumps(pick))
    for unsaved in ("pick.json", "A2-graze.jsonl", "A2-graze.code"):
        with pytest.raises(SystemExit, match="not committed"):
            u.plan("fix", out, lambda p: Path(p).name != unsaved)
    with pytest.raises(SystemExit, match="code mark"):          # no repeat yet
        u.plan("fix", out, lambda p: True)
    two = [rows[x] for x in pick["n2"]]
    write(out, "again", u.ARM, [{**two[0], "path": "other"}, *two[1:]], u.BASE)
    with pytest.raises(SystemExit, match="repeat differs"):
        u.plan("fix", out, lambda p: True)
    write(out, "again", u.ARM, two, u.BASE)
    ran = [u.pair.key_of(t) for t in u.plan("fix", out, lambda p: True)]
    assert set(ran) == set(pick["first100"]) | set(pick["n2"]) and len(ran) == 155
    assert ran == sorted(ran, key=k.index)


def test_a_pick_that_the_rows_do_not_give_is_refused(study):
    out, data, k, rows = study
    pick = u.picked(k, rows)
    (out / "pick.json").write_text(json.dumps({**pick, "n2": pick["n2"][::-1]}))
    with pytest.raises(SystemExit, match="not what"):
        u.plan("repeat", out, lambda p: True)


def test_the_base_is_refused_until_the_end_thread_check_passed(study):
    out = study[0]
    with pytest.raises(SystemExit, match="endcheck"):
        u.plan("base", out)
    mark = {"commit": u.BASE, **u.harness()}
    (out / "endcheck.json").write_text(json.dumps({"passed": False, "mark": mark}))
    with pytest.raises(SystemExit, match="endcheck"):
        u.plan("base", out)
    (out / "endcheck.json").write_text(json.dumps({"passed": True, "mark": mark}))
    assert len(u.plan("base", out)) == 240


def test_the_surveys_fix_runs_only_the_held_ones_and_only_after_the_pick(study):
    out, data, k, rows = study
    names = u.survey_keys(data)
    with pytest.raises(SystemExit, match="not committed"):
        u.plan("surveys-fix", out, lambda p: Path(p).exists())
    pick = u.picked(k, rows)
    (out / "pick.json").write_text(json.dumps(pick))
    write(out, "surveys-base", "surveys",
          [survey(names[0], held=0), survey(names[1], held=4)], u.BASE)
    with pytest.raises(SystemExit, match="code mark"):          # no repeat yet
        u.plan("surveys-fix", out, lambda p: True)
    two = [rows[x] for x in pick["n2"]]
    write(out, "again", u.ARM, [{**two[0], "path": "other"}, *two[1:]], u.BASE)
    with pytest.raises(SystemExit, match="repeat differs"):
        u.plan("surveys-fix", out, lambda p: True)
    write(out, "again", u.ARM, two, u.BASE)
    assert [u.pair.key_of(t) for t in u.plan("surveys-fix", out, lambda p: True)] == names[1:]


def test_a_repeat_that_differs_exits_with_its_own_code(study):
    out, data, k, rows = study
    pick = u.picked(k, rows)
    (out / "pick.json").write_text(json.dumps(pick))
    tasks = [u.find_task(s) for s in data["finds"] if u.key_of_start(s) in pick["n2"]]
    again = {x: rows[x] for x in pick["n2"]}
    assert u.finish("repeat", again, tasks, out=out) == 0
    again[pick["n2"][0]] = {**rows[pick["n2"][0]], "path": "other"}
    assert u.finish("repeat", again, tasks, out=out) == u.NOT_IDENTICAL == 5
    del again[pick["n2"][1]]
    assert u.finish("repeat", again, tasks, out=out) == 3
    assert u.finish("base", rows, tasks, keys=k, out=out) == 0
    assert u.finish("base", {}, tasks, keys=k, out=out) == 3
    assert u.finish("base", {x: row(x) for x in k}, tasks, keys=k, out=out) == 4


def test_the_first_rows_of_errored_missions_must_be_committed_too(study):
    out, data, k, rows = study
    (out / "pick.json").write_text(json.dumps(u.picked(k, rows)))
    aside = out / "base" / f"{u.ARM}.errored.jsonl"
    aside.write_text("")
    with pytest.raises(SystemExit, match="errored.jsonl is not committed"):
        u.plan("repeat", out, lambda p: Path(p) != aside)
    assert u.plan("repeat", out, lambda p: True)


def test_committed_means_tracked_unchanged_and_pushed(tmp_path):
    def git(*args, cwd=tmp_path / "w"):
        subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "core.hooksPath=/dev/null", *args], check=True, capture_output=True)
    subprocess.run(["git", "init", "--bare", "-q", str(tmp_path / "o")], check=True)
    subprocess.run(["git", "init", "-q", str(tmp_path / "w")], check=True)
    git("remote", "add", "origin", str(tmp_path / "o"))
    f = tmp_path / "w" / "pick.json"
    f.write_text("1")
    assert not u.committed(f)
    git("add", "pick.json")
    git("commit", "-qm", "x")
    assert not u.committed(f)
    git("push", "-q", "origin", "HEAD:main")
    git("fetch", "-q", "origin")
    assert u.committed(f)
    f.write_text("2")
    assert not u.committed(f)


# ---------- running a set ----------

def fake(task):
    """A mission that runs nothing: the task carries its row."""
    return dict(task[1][-1])


def fake_tasks(rows):
    """Keys as `pair.key_of` gives them for an arm's task."""
    out, k = [], []
    for i, r in enumerate(rows):
        task = (u.ARM, (i, {**r}))
        key = f"m {i}"
        task[1][1]["key"] = key
        out.append(task)
        k.append(key)
    return out, k


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(u.pair, "key_of", lambda t: t[1][-1]["key"])


def go(folder, tasks, k, mark=None, **kw):
    return u.run_set(folder, u.ARM, tasks, mark or {"commit": "c"}, keys=k, mission=fake,
                     **{"workers": 1, **kw})


def test_a_run_stops_behind_the_hundredth_and_goes_on_from_its_rows(tmp_path, keyed, monkeypatch):
    monkeypatch.setattr(u, "enough", lambda i, good, need=3: sum(j < i for j in good) >= need)
    tasks, k = fake_tasks([row(held=1)] * 20)
    ran = go(tmp_path, tasks, k, find_stop=True)
    assert 3 <= len(ran) <= 5 and list(ran)[:3] == k[:3]
    again = go(tmp_path, tasks, k, find_stop=True)
    assert again.keys() == ran.keys()
    lines = (tmp_path / f"{u.ARM}.jsonl").read_text().splitlines()
    assert len(lines) == len(ran)


def test_no_mission_starts_after_the_given_time(tmp_path, keyed):
    tasks, k = fake_tasks([row()] * 3)
    assert go(tmp_path, tasks, k, until=0.0) == {}
    assert len(go(tmp_path, tasks, k)) == 3


def slow(task):
    time.sleep(0.4)
    return fake(task)


def test_a_time_passed_mid_run_starts_nothing_more_and_keeps_the_rows(tmp_path, keyed):
    tasks, k = fake_tasks([row()] * 8)
    u.run_set(tmp_path, u.ARM, tasks, {"commit": "c"}, until=time.time() + 0.6, keys=k,
              mission=slow, workers=1)
    assert 1 <= len(u.rows_in(tmp_path, u.ARM)) <= 3


def test_sigterm_keeps_the_finished_rows(tmp_path):
    code = f"""
import sys, time
sys.path.insert(0, {str(Path(__file__).parent.parent)!r})
from tests import test_unused_missions_3444 as t
t.u.pair.key_of = lambda task: task[1][-1]["key"]
tasks, k = t.fake_tasks([t.row()] * 40)
t.u.pair.listen()
t.u.run_set(t.Path({str(tmp_path)!r}), t.u.ARM, tasks, {{"commit": "c"}}, keys=k,
            mission=t.slow, workers=1)
"""
    proc = subprocess.Popen([sys.executable, "-c", code], stderr=subprocess.DEVNULL)
    path = tmp_path / f"{u.ARM}.jsonl"
    end = time.time() + 60
    while not (path.exists() and path.stat().st_size) and time.time() < end:
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=60) != 0
    kept = u.rows_in(tmp_path, u.ARM)
    assert 1 <= len(kept) < 40 and all(r["outcome"] == "exhausted" for r in kept.values())


def flaky(task):
    """Errors until its marker file exists, then runs clean."""
    r = dict(task[1][-1])
    marker = r.pop("marker", None)
    if marker and not Path(marker).exists():
        Path(marker).write_text("")
        return {**r, "error": "boom"}
    return fake((task[0], (r,)))


def lines_of(path):
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_an_errored_mission_runs_once_more_alone_and_the_clean_row_stands(tmp_path, keyed):
    tasks, k = fake_tasks([row(), row(marker=str(tmp_path / "once")), *[row()] * 3])
    ran = u.run_set(tmp_path, u.ARM, tasks, {"commit": "c"}, keys=k, mission=flaky, workers=2)
    assert not u.pair.errored(ran["m 1"]) and len(ran) == 5
    kept = lines_of(tmp_path / f"{u.ARM}.jsonl")
    assert [r["key"] for r in kept][-1] == "m 1"        # after all the others
    assert [(r["key"], r["error"]) for r in lines_of(tmp_path / f"{u.ARM}.errored.jsonl")] \
        == [("m 1", "boom")]


def test_an_errored_mission_twice_stands_errored_and_the_run_goes_on(tmp_path, keyed):
    tasks, k = fake_tasks([row(), row(error="boom"), *[row()] * 3])
    ran = go(tmp_path, tasks, k)
    assert len(ran) == 5 and u.pair.errored(ran["m 1"])
    assert len(lines_of(tmp_path / f"{u.ARM}.errored.jsonl")) == 1
    assert len(go(tmp_path, tasks, k)) == 5             # not run a third time
    assert len(lines_of(tmp_path / f"{u.ARM}.jsonl")) == 5


def test_a_stopped_run_still_owes_the_second_try(tmp_path, keyed):
    tasks, k = fake_tasks([row(), row()])
    (tmp_path / f"{u.ARM}.code").write_text(json.dumps({"commit": "c"}) + "\n")
    (tmp_path / f"{u.ARM}.errored.jsonl").write_text(json.dumps(row("m 1", error="x")) + "\n")
    ran = go(tmp_path, tasks, k)
    assert not u.pair.errored(ran["m 1"]) and [*ran] == ["m 1", "m 0"]
    assert len(lines_of(tmp_path / f"{u.ARM}.errored.jsonl")) == 1


@pytest.mark.parametrize("raised", [None, SystemExit("the tree has uncommitted changes"),
                                    subprocess.CalledProcessError(128, "git")])
def test_code_that_changed_while_rows_were_written_spoils_the_mark(tmp_path, keyed, raised):
    tasks, k = fake_tasks([row()] * 2)

    def now():
        if raised is not None:
            raise raised
        return {"commit": "d"}
    with pytest.raises(SystemExit, match="changed while"):
        go(tmp_path, tasks, k, still_now=now)
    assert json.loads((tmp_path / f"{u.ARM}.code").read_text()) == {"mixed": {"commit": "c"}}


def test_more_than_five_first_errors_stop_the_phase_and_stay_stopped(tmp_path, keyed):
    tasks, k = fake_tasks([row(), *[row(error="boom")] * 10, row()])
    with pytest.raises(SystemExit) as stopped:
        go(tmp_path, tasks, k)
    assert stopped.value.code == u.TOO_MANY_ERRORS == 6
    rows = lines_of(tmp_path / f"{u.ARM}.jsonl")
    aside = lines_of(tmp_path / f"{u.ARM}.errored.jsonl")
    assert [r["key"] for r in rows] == ["m 0"] and len(aside) == 6    # finished rows stay
    with pytest.raises(SystemExit) as again:
        go(tmp_path, tasks, k)
    assert again.value.code == 6
    assert lines_of(tmp_path / f"{u.ARM}.jsonl") == rows
    assert lines_of(tmp_path / f"{u.ARM}.errored.jsonl") == aside


def test_five_first_errors_do_not_stop_it_and_they_are_counted_over_restarts(tmp_path, keyed):
    tasks, k = fake_tasks([*[row(error="boom")] * 5, row(), row(error="boom")])
    assert len(go(tmp_path, tasks[:6], k)) == 6
    with pytest.raises(SystemExit) as stopped:
        go(tmp_path, tasks, k)                      # the sixth, in a later run
    assert stopped.value.code == 6


def hangs(task):
    """Never returns, or kills its worker, while its marker is absent (or
    always, with no marker)."""
    r = dict(task[1][-1])
    how, marker = r.pop("how", None), r.pop("marker", None)
    if how and not (marker and Path(marker).exists()):
        if marker:
            Path(marker).write_text("")
        if how == "kill":
            os.kill(os.getpid(), signal.SIGKILL)
        time.sleep(600)
    return fake((task[0], (r,)))


@pytest.mark.parametrize("how", ["hang", "kill"])
def test_a_mission_with_no_row_is_errored_and_runs_once_more(tmp_path, keyed, monkeypatch, how):
    monkeypatch.setattr(u, "LOST_S", 6)
    tasks, k = fake_tasks([row(how=how, marker=str(tmp_path / "once")), row(), row()])
    ran = u.run_set(tmp_path, u.ARM, tasks, {"commit": "c"}, keys=k, mission=hangs, workers=1)
    assert len(ran) == 3 and not any(u.pair.errored(r) for r in ran.values())
    (first,) = lines_of(tmp_path / f"{u.ARM}.errored.jsonl")
    assert first == {"key": "m 0", "outcome": "exception", "error": "no row in 0.1 min"}


def test_a_mission_that_hangs_twice_stands_errored_after_two_limits(tmp_path, keyed, monkeypatch):
    monkeypatch.setattr(u, "LOST_S", 6)
    tasks, k = fake_tasks([row(how="hang"), row()])
    start = time.time()
    ran = u.run_set(tmp_path, u.ARM, tasks, {"commit": "c"}, keys=k, mission=hangs, workers=2)
    assert u.pair.errored(ran["m 0"]) and not u.pair.errored(ran["m 1"])
    assert 12 <= time.time() - start < 60


def test_an_exception_out_of_the_job_is_an_errored_row(monkeypatch):
    def boom(task):
        raise ValueError("no")
    monkeypatch.setattr(u.pair, "ROOT", HERE.parents[1])
    monkeypatch.setattr(u.diagnose.Trace, "install", lambda *a: None)
    monkeypatch.setattr(u.pair.Watch, "install", lambda watch: watch)
    monkeypatch.setattr(u.pair, "job", boom)
    said = u.job(u.find_task(["h", 1.5, 1.5, 0]))
    assert said == {"key": "A2 graze h 1.5 1.5 0 False", "outcome": "exception",
                    "error": "ValueError: no"}
    assert u.pair.errored(said)


@pytest.mark.parametrize("method", ["spawn", "forkserver"])     # forkserver: 3.14's default
def test_the_real_job_goes_through_a_real_pool_with_the_harness_as_main(tmp_path, method):
    """`unused.py` as `__main__`, its own `job`, workers that import it afresh.
    The house does not exist, so no world is built and no mission runs: the
    real job returns an errored row, twice."""
    driver = f"""
import importlib.util, multiprocessing, sys
from pathlib import Path
multiprocessing.set_start_method({method!r})
spec = importlib.util.spec_from_file_location("__main__", {str(HERE / "unused.py")!r})
harness = importlib.util.module_from_spec(spec)
sys.modules["__main__"] = harness
try:
    spec.loader.exec_module(harness)        # no argument: it prints its usage and leaves
except SystemExit:
    pass
harness.__spec__ = None                     # as `python unused.py` has it
assert harness.job.__module__ == "__main__"
task = harness.find_task(["procthor:val:999999", 1.5, 1.5, 0])
harness.run_set(Path({str(tmp_path)!r}), harness.ARM, [task], {{"commit": "c"}}, workers=2)
"""
    env = {x: v for x, v in os.environ.items() if not x.startswith("SIM_") and x != "PAIR_ROOT"}
    subprocess.run([sys.executable, "-c", driver], check=True, env=env, timeout=120)
    (stands,) = lines_of(tmp_path / f"{u.ARM}.jsonl")
    (first,) = lines_of(tmp_path / f"{u.ARM}.errored.jsonl")
    for r in (stands, first):
        assert r["key"] == "A2 graze procthor:val:999999 1.5 1.5 0 False"
        assert r["error"] and r["held_turns"] == 0 and r["charged_held"] == 0


def test_rows_of_another_code_are_refused(tmp_path, keyed):
    tasks, k = fake_tasks([row()] * 2)
    go(tmp_path, tasks, k)
    with pytest.raises(SystemExit, match="other code"):
        go(tmp_path, tasks, k, mark={"commit": "d"})


def test_the_hold_is_on_for_every_mission_and_a_charged_held_turn_is_counted(monkeypatch):
    from brain.explore import ExploreAgent
    from brain.frontier import RetryBook
    said = {}
    monkeypatch.setattr(u.pair, "ROOT", HERE.parents[1])
    monkeypatch.setattr(u.diagnose.Trace, "install",
                        lambda self, pair, kind, args, still: said.update(still=still, trace=self))
    monkeypatch.setattr(u.pair.Watch, "install", lambda watch: watch)

    class Agent:
        retry = RetryBook()

    def choose(agent, frame, scene):
        watch.held += scene["held"]
        if scene["charge"]:
            agent.retry.fail(1.0, 1.0, 0.0)
        return "WAIT", True, ""
    monkeypatch.setattr(ExploreAgent, "_choose_tick", choose)

    def mission(task):
        nonlocal watch
        watch = u.pair.Watch().install()
        agent = Agent()
        for held, charge in ((1, False), (0, True), (1, True), (1, True)):
            ExploreAgent._choose_tick(agent, None, {"held": held, "charge": charge})
        return {"held_turns": watch.held}
    watch = None
    monkeypatch.setattr(u.pair, "job", mission)
    assert u.job((u.ARM, ())) == {"held_turns": 3, "charged_held": 2}
    assert said["still"] is True
    assert said["trace"].tick(None, None, None, None) is None      # no per-tick walk of events


def trace_of(folder, name, ticks):
    (folder / name).write_text("".join(json.dumps(x) + "\n" for x in [*ticks, {"end": 1}]))
    return folder / name


def test_the_end_thread_check_compares_every_traced_tick(tmp_path):
    a = [{"tick": 1, "pose": [1]}, {"tick": 2, "pose": [2]}]
    one = trace_of(tmp_path, "a", a)
    assert u.same_before_end(one, trace_of(tmp_path, "b", a))
    assert not u.same_before_end(one, trace_of(tmp_path, "c", a[:1]))
    assert not u.same_before_end(one, trace_of(tmp_path, "d", [a[0], {"tick": 2, "pose": [3]}]))
    assert not u.same_before_end(trace_of(tmp_path, "e", []), trace_of(tmp_path, "f", []))


def event(ms=1.0, goal=2, **more):
    return {"tick": 1, "pose": [1], "verbs": [{"action": "LEFT"}],
            "events": [{"event": "goal", "goal": goal, "choice_ms": ms, **more}]}


def test_the_end_thread_check_leaves_out_choice_ms_in_events_and_nothing_else(tmp_path):
    def same(a, b):
        return u.same_before_end(trace_of(tmp_path, "a", [a]), trace_of(tmp_path, "b", [b]))
    assert same(event(ms=1.0), event(ms=9.9))
    assert not same(event(goal=2), event(goal=3))
    assert not same(event(), event(extra=1))
    assert not same(event(info={"choice_ms": 1}), event(info={"choice_ms": 2}))
    assert not same({**event(), "choice_ms": 1}, {**event(), "choice_ms": 2})
    assert not same({**event(), "verbs": [{"choice_ms": 1}]}, {**event(), "verbs": [{"choice_ms": 2}]})


def test_a_second_end_thread_check_does_not_write_over_the_first(tmp_path):
    (tmp_path / "endcheck.json").write_text('{"passed": false}')
    with pytest.raises(SystemExit, match="never written over"):
        u.endcheck(tmp_path, out=tmp_path)
    assert (tmp_path / "endcheck.json").read_text() == '{"passed": false}'


@pytest.mark.parametrize("fails,spoiled", [(1, False), (2, True)])
def test_a_failing_check_of_the_code_is_tried_once_more(monkeypatch, fails, spoiled):
    waits, calls = [], []
    monkeypatch.setattr(u.time, "sleep", waits.append)

    def now():
        calls.append(1)
        if len(calls) <= fails:
            raise subprocess.CalledProcessError(128, "git")
        return "c"
    assert u.unchanged(now, "c") is not spoiled
    assert len(calls) == 2 and waits == [1]


def test_a_dirty_tree_is_not_tried_again():
    calls = []

    def now():
        calls.append(1)
        raise SystemExit("uncommitted changes")
    assert not u.unchanged(now, "c") and len(calls) == 1


def test_the_end_thread_check_needs_a_thread_that_moved_in_both_sixes():
    def twelve(moved=(4, 9), still=0, same=True, error=None, held=6):
        return [{"same": same, "error": [error, None], "held_turns": int(i < held),
                 "end_thread_steps": [still, 20 if i in moved else 0]} for i in range(12)]
    assert u.endcheck_passed(twelve())
    assert not u.endcheck_passed(twelve(moved=()))
    assert not u.endcheck_passed(twelve(moved=(4,)))
    assert not u.endcheck_passed(twelve(moved=(9,)))
    assert not u.endcheck_passed(twelve(still=1))
    assert not u.endcheck_passed(twelve(same=False))
    assert not u.endcheck_passed(twelve(error="x"))
    assert not u.endcheck_passed(twelve(held=5))
    assert not u.endcheck_passed(twelve()[:11])


def test_the_twelve_of_the_end_thread_check_are_the_named_six_and_the_seeded_six():
    rows = u.rows_in(HERE / "results/pair/base", u.ARM)
    assert len(set(u.ENDCHECK)) == 12
    assert [rows[k]["outcome"] for k in u.ENDCHECK] == ["found"] * 12
    assert not any(rows[k]["capped"] for k in u.ENDCHECK)
    held = [rows[k]["held_turns"] > 0 for k in u.ENDCHECK]
    assert held == [True] * 3 + [False] * 3 + [True] * 3 + [False] * 3
    assert sum(held) == u.ENDCHECK_HELD
    picked = []
    for side in (True, False):
        pool = sorted(k for k, r in rows.items()
                      if r["outcome"] == "found" and not r["capped"] and not u.pair.errored(r)
                      and (r["held_turns"] >= 1) is side and k not in u.ENDCHECK[:6])
        picked += random.Random(u.ENDCHECK_SEED).sample(pool, 3)
    assert u.ENDCHECK[6:] == picked
    section = (HERE.parents[1] / "docs/plans/ros-alignment/3.444-held-turn-unused.md").read_text()
    assert u.ENDCHECK_SEED in section


def test_judge_reads_rows_alone(study):
    out, data, k, rows = study
    pick = u.picked(k, rows)
    write(out, "again", u.ARM, [rows[x] for x in pick["n2"]], u.BASE)
    said = u.judge(out)
    assert said["N1"] is None and said["N2"] is None and said["N3"] is None
    write(out, "fix", u.ARM,
          [rows[x] for x in sorted({*pick["first100"], *pick["n2"]})], u.FIX)
    said = u.judge(out)
    assert said["N1"]["met"] and said["N2"]["met"] and said["past_100th"] == pick["past_100th"]
    ran = sorted({*pick["first100"], *pick["n2"]})
    write(out, "fix", u.ARM,
          [{**rows[x], "outcome": "failed"} if x == pick["n2"][0] else rows[x] for x in ran], u.FIX)
    write(out, "fix", f"{u.ARM}.errored", [row(pick["n2"][0], error="x")], u.FIX)
    said = u.judge(out)
    assert said["N2"]["differ"] == {pick["n2"][0]: ["errored"]} and not said["N2"]["met"]
    assert said["errored_twice"] == {"fix": [pick["n2"][0]]}
    # an errored survey leaves N1 and N2 judged
    write(out, "surveys-base", "surveys",
          [{"key": x, "error": "x"} for x in u.survey_keys(data)], u.BASE)
    said = u.judge(out)
    assert said["N1"] is not None and said["N3"]["errored_on_base"] == u.survey_keys(data)


def test_the_recorded_verdict_is_what_the_rows_give(monkeypatch):
    """The counted runs of 2026-12-27 (desktop simulator), judged again from
    the committed rows. By the marks they were written with: a later edit of
    the harness must not fail this unless it changes the verdict."""
    ran = {"pair": "fa849fb80a3f19ec", "diagnose": "5da6c9fc6070c6b2",
           "unused": "5b54941b533043be", "list": u.LIST_SHA}
    monkeypatch.setattr(u, "harness", lambda: ran)
    said = u.judge()
    assert json.loads(json.dumps(said)) == json.loads((u.OUT / "judge.json").read_text())
    n1, n2, n3 = said["N1"], said["N2"], said["N3"]
    assert (n1["n"], n1["houses"], n1["found_base"], n1["found_fix"]) == (100, 100, 31, 29)
    assert (len(n1["lost"]), len(n1["gained"]), n1["d"], n1["upper"]) == (7, 5, 0.02, 0.0878)
    assert n1["met"] and n2 == {"n": 55, "differ": {}, "met": True}
    assert (n3["surveys"], n3["held"], n3["judged"]) == (100, 32, 18)
    assert not (n3["ends_other"] or n3["coverage_lost"] or n3["rooms_lost"] or n3["fix_capped"])
    assert n3["met"] and len(n3["capped_on_base"]) == 14
    assert {c["fix"]["outcome"] for c in n3["capped_on_base"]} == {"exhausted"}
    assert not (said["errored_once"] or said["errored_twice"] or said["errored_base"])
