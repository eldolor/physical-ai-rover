"""
3.444: `evaluations/arrival-3374/unused.py`, the harness that judges 3.374.C's
unchanged fix on unused missions. Made-up rows only; no mission runs here.
"""

import importlib.util
import json
import math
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

def test_the_list_is_salts_then_houses_then_the_pickers_order_without_used_starts():
    def picker(house, salt):
        return [(1.5, 1.5, 0), (2.5, 2.5, 15)] if salt == "a" else [(1.5, 1.5, 0), (3.5, 3.5, 30)]
    used = {("h1", 2.5, 2.5, 15)}
    got = u.build_starts(picker, ["h1", "h2"], used, salts=["a", "b"], n=5)
    assert got == [["h1", 1.5, 1.5, 0], ["h2", 1.5, 1.5, 0], ["h2", 2.5, 2.5, 15],
                   ["h1", 3.5, 3.5, 30], ["h2", 3.5, 3.5, 30]]
    with pytest.raises(SystemExit):
        u.build_starts(picker, ["h1"], used, salts=["a"], n=5)


def test_the_committed_list_is_the_pinned_one_and_holds_no_used_start():
    data = u.listed()
    starts = {(h, float(x), float(y), int(d)) for h, x, y, d in data["finds"]}
    assert len(data["finds"]) == len(starts) == u.CEILING
    used = u.used_starts()
    assert len(used) >= 55 and not starts & used
    houses = [i for i, _ in data["surveys"]]
    assert len(set(houses)) == u.SURVEYS and all(n for _, n in data["surveys"])
    from sim.maps.procthor import usable
    assert set(houses) <= set(usable()[u.SURVEY_FROM:])
    section = (HERE.parents[1] / "docs/plans/ros-alignment/3.444-held-turn-unused.md").read_text()
    assert u.LIST_SHA in section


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


def test_an_errored_row_on_either_side_leaves_n1_unjudged():
    k, base, fix = sides({"k0": ({}, {"outcome": "failed"})})
    assert u.n1(k, base, fix) is None
    k, base, fix = sides({"k0": ({"error": "x"}, {})})
    assert u.n1(k, base, fix) is None
    k, base, fix = sides({})
    del fix["k9"]
    assert u.n1(k, base, fix) is None


def chance(flip, loss):
    """N1's exact pass chance: each of 100 missions is lost with
    (flip + loss) / 2 and gained with (flip - loss) / 2."""
    lost, gained = (flip + loss) / 2, (flip - loss) / 2
    total = 0.0
    for a in range(101):
        for b in range(101 - a):
            d = (a - b) / 100
            if d + 1.96 * math.sqrt(max((a + b) / 100 - d * d, 0) / 100) < u.N1_LIMIT:
                total += (math.comb(100, a) * math.comb(100 - a, b) * lost ** a * gained ** b
                          * (1 - flip) ** (100 - a - b))
    return round(100 * total, 1)


def test_the_pass_chances_beside_n1():
    table = {f: [chance(f, x) for x in (0.0, 0.05, 0.10)] for f in (0.10, 0.12, 0.20)}
    assert table == {0.10: [86.8, 37.6, 5.8], 0.12: [81.3, 32.4, 4.2], 0.20: [62.7, 22.4, 3.2]}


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
    said = n3_of(survey("s0", capped=True, outcome="running", a=0.99),
                 survey("s0", coverage=0.2, a=0.1))
    assert said["met"] and said["judged"] == 0 and said["capped_on_base"][0]["key"] == "s0"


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
    (out / "pick.json").write_text(json.dumps(u.picked(k, rows)))
    write(out, "surveys-base", "surveys",
          [survey(names[0], held=0), survey(names[1], held=4)], u.BASE)
    assert [u.pair.key_of(t) for t in u.plan("surveys-fix", out, lambda p: True)] == names[1:]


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


def test_an_errored_row_stops_the_run_and_it_does_not_go_on(tmp_path, keyed):
    tasks, k = fake_tasks([row(), row(error="boom"), *[row()] * 8])
    with pytest.raises(SystemExit, match="errored"):
        go(tmp_path, tasks, k)
    with pytest.raises(SystemExit, match="errored"):
        go(tmp_path, tasks, k)
    assert len((tmp_path / f"{u.ARM}.jsonl").read_text().splitlines()) == 2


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


def test_the_end_thread_check_compares_every_traced_tick(tmp_path):
    def trace(name, ticks):
        (tmp_path / name).write_text("".join(json.dumps(x) + "\n" for x in [*ticks, {"end": 1}]))
        return tmp_path / name
    a = [{"tick": 1, "pose": [1]}, {"tick": 2, "pose": [2]}]
    assert u.same_before_end(trace("a", a), trace("b", a))
    assert not u.same_before_end(trace("a", a), trace("c", a[:1]))
    assert not u.same_before_end(trace("a", a), trace("d", [a[0], {"tick": 2, "pose": [3]}]))
    assert not u.same_before_end(trace("e", []), trace("f", []))


def test_the_six_of_the_end_thread_check_are_used_missions_three_with_a_held_turn():
    rows = u.rows_in(HERE / "results/pair/base", u.ARM)
    assert [rows[k]["outcome"] for k in u.ENDCHECK] == ["found"] * 6
    assert [rows[k]["held_turns"] > 0 for k in u.ENDCHECK] == [True] * 3 + [False] * 3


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
    write(out, "fix", u.ARM, [{**rows[x], "outcome": "failed"} for x in pick["n2"]], u.FIX)
    assert u.judge(out)["N2"] is None
