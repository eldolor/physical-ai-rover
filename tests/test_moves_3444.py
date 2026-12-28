# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.444.D's trace, its draw, its rules and its runner
(`evaluations/arrival-3374/moves.py`). No mission runs here."""

import importlib.util
import json
import random
import threading
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "evaluations" / "arrival-3374"
spec = importlib.util.spec_from_file_location("moves3444", HERE / "moves.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
w = m.wrong
SECTION = ROOT / "docs/plans/ros-alignment/3.444-held-turn-unused.md"
FACE = ("FACE", (1.0, 2.0), 90, False, True)
BACKED = ("FACE", (1.0, 2.0), 90, True, True)


# ---------- which move ----------

@pytest.mark.parametrize("part, item, rest, action, cls", [
    ("close-in", None, (), "FORWARD", "close-in: forward"),
    ("close-in", None, (), "LEFT", "close-in: turn"),
    ("pending", FACE, (), "LEFT", "face"),
    ("pending", ("FACE", (1.0, 2.0)), (), "RIGHT", "face"),
    ("pending", ("FACE", (1.0, 2.0), 90, False, "glimpse"), (), "RIGHT", "face"),
    ("pending", "REVERSE", (BACKED, "FORWARD"), "REVERSE", "back-off: reverse"),
    ("pending", "REVERSE", (), "REVERSE", "back-off: reverse"),
    ("pending", BACKED, ("FORWARD",), "LEFT", "back-off: turn"),
    ("pending", "FORWARD", (), "FORWARD", "back-off: forward"),
    ("pending", "REVERSE", (("CREEP",), ("OPEN",)), "REVERSE", "escape"),
    ("pending", "FORWARD", (("CREEP",), ("OPEN",)), "FORWARD", "escape"),
    ("pending", ("CREEP",), (("OPEN",),), "REVERSE", "escape"),
    ("pending", ("OPEN", [("LEFT", 90)], 0), (), "LEFT", "escape"),
    ("pending", "LOOK_LEFT", ("LOOK_RIGHT",), "LOOK_LEFT", "other"),
    (None, None, (), "FORWARD", "other"),
])
def test_each_verb_has_its_kind(part, item, rest, action, cls):
    assert m.kind_of(part, item, rest, action)[0] == cls and cls in m.CLASSES


def test_the_two_back_offs_are_told_apart():
    assert "refused turn" in m.kind_of("pending", "REVERSE", (BACKED, "FORWARD"), "REVERSE")[1]
    assert "giving up" in m.kind_of("pending", "REVERSE", (), "REVERSE")[1]


# ---------- the trace, on a made-up body ----------

class S37:
    """`explore3-3237/sweep.py`'s geometry, a real copy."""
    CONTACT_CM = 1.0

    def __init__(self):
        from tests.footprint_sweep import CELL_CM, chassis, gap, square
        self.CELL_CM, self.chassis, self.gap, self.square = CELL_CM, chassis, gap, square

    @staticmethod
    def _point_square(x, y, c):
        dx, dy = max(c[0] - x, 0.0, x - (c[0] + 1)), max(c[1] - y, 0.0, y - (c[1] + 1))
        return (dx * dx + dy * dy) ** 0.5


class Bench:
    """A body on a line toward a low thing at cell (10, 5): `to(gap_cm)` steps it
    there, and the judge's own rule marks the contact."""

    def __init__(self, low=((10, 5),)):
        self.s37 = S37()
        self.world = SimpleNamespace(x=5.0, y=5.5, theta=0.0, sim_time=0.0,
                                     objects={c: f"thing {c[0]}" for c in low})
        self.judge = SimpleNamespace(world=self.world, low=set(low), touching={}, low_events=0,
                                     _motion=lambda: "forward")
        self.trace = m.Trace()
        self.trace.judge = self.judge

    def to(self, gap_cm, dt=0.05, blocked=False, idle=0.0):
        x = 10 - (gap_cm + 12.65) / 30.0
        moved, self.world.x = (x - self.world.x) * 0.3, x
        self.world.sim_time += idle + dt
        outline = self.s37.chassis(self.world.x, self.world.y, 0.0)
        for c in self.judge.low:
            g, was = self.s37.gap(outline, self.s37.square(*c)) * 30.0, self.judge.touching.get(c, False)
            if not was and g <= 1.0:
                self.judge.touching[c] = True
                self.judge.low_events += 1
            elif was and g >= 3.0:
                self.judge.touching[c] = False
        self.trace.stepped = (dt, blocked, moved, 0.0)
        self.trace.after_step(self.s37, self.judge)


def test_a_contact_names_its_move_and_how_far_the_robot_had_been():
    b = Bench()
    with b.trace.moving("goal: approach", "approach"):
        b.to(50)
        b.to(0.5)
    with b.trace.moving("back-off: reverse", "x"):
        b.to(20)
    with b.trace.moving("back-off: forward", "FORWARD"):
        b.to(0.5)
        b.to(2.0)                       # not 3 cm: still the same contact
        b.to(0.5)
    one, two = b.trace.contacts
    assert (one["cls"], one["same"], one["away_cm"]) == ("goal: approach", False, None)
    assert (two["cls"], two["same"]) == ("back-off: forward", True)
    assert two["away_cm"] == pytest.approx(20, abs=0.02)
    assert two["driven_m"] == pytest.approx(0.39, abs=0.001)
    assert b.judge.low_events == 2


def test_far_away_is_measured_exactly_too():
    b = Bench()
    b.to(0.5)
    b.to(140)
    b.to(30)
    b.to(0.5)
    assert b.trace.contacts[1]["away_cm"] == pytest.approx(140, abs=0.02)
    assert m.encounters(b.trace.contacts) == 2


def test_another_thing_between_is_not_the_same_thing():
    b = Bench(low=((10, 5), (3, 5)))
    b.to(0.5)
    b.world.x = 4 + (0.5 + 12.65) / 30.0        # against the other one's far side
    b.to(10 * 30 - 12.65 - b.world.x * 30.0)
    b.to(0.5)
    assert [c["same"] for c in b.trace.contacts] == [False, False, False]
    assert [c["cell"][0] for c in b.trace.contacts] == [10, 3, 10]


def test_time_near_time_pressing_and_distance_go_to_their_move():
    b = Bench()
    with b.trace.moving("goal: other", "frontier"):
        b.to(30)
        b.to(0.0)
        b.to(0.0, blocked=True)
        b.to(0.0, blocked=True)
    b_idle = 4.0
    with b.trace.moving("back-off: reverse", "x"):
        b.to(20, idle=b_idle, blocked=True)      # away again: neither near nor pressing
    by = b.trace.by
    assert by["goal: other"]["near_s"] == pytest.approx(0.15)
    assert by["goal: other"]["press_s"] == pytest.approx(0.10)
    assert by["other"]["near_s"] == pytest.approx(b_idle)           # stood there between moves
    assert by["back-off: reverse"]["near_s"] == by["back-off: reverse"]["press_s"] == 0
    assert by["back-off: reverse"]["dist_m"] == pytest.approx(0.2)
    assert by["goal: other"]["moves"] == by["back-off: reverse"]["moves"] == 1


def test_a_trace_that_does_not_count_as_the_judge_does_is_refused():
    b = Bench()
    b.to(0.5)
    assert len(b.trace.said({"low_contacts": 1})["contacts"]) == 1
    with pytest.raises(RuntimeError):
        b.trace.said({"low_contacts": 2})
    b.judge.low_events = 2
    with pytest.raises(RuntimeError):
        b.trace.said({"low_contacts": 2})


def test_a_goal_is_one_move_however_many_polls_it_drives():
    b = Bench()

    def poll(n, gap):
        with b.trace.moving("goal: other", "frontier", n=n, goal=[1, 2]):
            b.to(gap)
    for gap in (50, 40, 30):
        poll(1, gap)
    with b.trace.moving("face", "x", action="LEFT"):
        b.to(30)
    poll(1, 20)
    poll(2, 0.5)
    with b.trace.moving("goal: other", "frontier", n=3, goal=[1, 2]):
        pass                                    # sent, and never drove
    assert b.trace.by["goal: other"]["moves"] == 2 and b.trace.by["face"]["moves"] == 1
    assert b.trace.contacts[0]["what"] == {"n": 2, "goal": [1, 2]}


def test_a_move_that_raises_is_closed():
    b = Bench()
    with pytest.raises(ValueError):
        with b.trace.moving("face", "x"):
            raise ValueError
    assert b.trace.movers == []


# ---------- the hooks, on a real mission of this checkout ----------

HOOKED = """
import json, os, sys
sys.path[:0] = [os.environ["PAIR_ROOT"], os.environ["PAIR_ROOT"] + "/evaluations/arrival-3374"]
import moves as m
trace, sent, verbs = m.Trace(True), [], []
sweep = m.pair._sweep()
s37 = sweep._load_3237()
s37.TICK_CAP = 700
trace.install()
from brain.explore import ExploreAgent
event = ExploreAgent._event
def noted(agent, name, pose=None, **f):
    if name == "goal_sent":
        sent.append(f["kind"])
    return event(agent, name, pose, **f)
ExploreAgent._event = noted
row = sweep.run(("A2", "graze", "procthor:val:680", 22.5, 6.5, 225, True))
said = trace.said(row)
drove = {}
for e in said["log"]:
    if e[2].startswith("goal") and e[4]["n"]:
        drove[e[4]["n"]] = e[3]
print(json.dumps({"error": row.get("error"), "sent": sent, "drove": drove, "log": [e[2:5] for e in said["log"]],
                  "other_m": said["by"].get("other", {}).get("dist_m", 0)}))
"""


def test_the_hooks_give_each_goal_and_verb_its_own_kind():
    """Against explore's own record of what it sent. A hook that no longer
    fits would send its moves to "other" with every row still equal."""
    import os
    import subprocess
    import sys
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SIM_")}, "PAIR_ROOT": str(ROOT)}
    out = subprocess.run([sys.executable, "-c", HOOKED], env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    said = json.loads(out.stdout.splitlines()[-1])
    assert said["error"] is None and said["other_m"] == 0
    assert said["drove"] and all(said["sent"][int(n) - 1] == kind for n, kind in said["drove"].items())
    kinds = {}
    for cls, detail, what in said["log"]:
        if "action" in (what or {}):
            kinds.setdefault(cls, set()).add(what["action"])
    assert {"face", "close-in: turn"} <= set(kinds)
    assert all(a.startswith("LOOK") for a in kinds.get("other", ()))
    assert kinds["face"] <= {"LEFT", "RIGHT"} and kinds.get("back-off: reverse", {"REVERSE"}) == {"REVERSE"}


# ---------- the starts ----------

def test_the_committed_starts_are_what_the_sealed_rows_give():
    held, units = m.sealed(lambda path: True)
    plan = m.listed()
    assert {**m.draw(held, units), "held": held} == plan
    assert [len(plan["strata"][s]) for s in ("many", "few")] == [152, 248]
    assert [len(plan["drawn"][s]) for s in ("many", "few")] == [m.DRAW_N] * 2
    assert plan["ten"][0].startswith("procthor:val:387 ")
    assert sum(m.rise(units[k]) for k in plan["ten"]) == 445
    assert sum(m.rise(units[k]) for k in held) == 814
    assert len(m.order(plan, "all")) == 400 == len(set(m.order(plan, "all")))
    assert m.order(plan, "all")[:10] == plan["ten"]
    assert m.order(plan, "draws") == m.order(plan, "all")[:len(m.order(plan, "draws"))]


def test_two_equal_rises_go_by_the_list():
    held = [f"h{i}" for i in range(12)]
    units = {k: ({"low_contacts": 0}, {"low_contacts": 5, "held_turns": i})
             for i, k in enumerate(held)}
    assert m.draw(held, units, 3)["ten"] == held[:10]


# ---------- the rules ----------

def pairs_of(spec):
    """[(kind, contacts, of them returns, pressing rise)] as pairs: the base has none."""
    out = {}
    for i, (kind, n, returns, press) in enumerate(spec):
        contacts = [{"cls": kind, "detail": "d", "away_cm": 5.0 if j < returns else None, "same": False} for j in range(n)]
        zero = {"contacts": 0, "press_s": 0.0}
        out[i] = ({"moves": {"contacts": [], "by": {kind: {**zero, "press_s": max(-press, 0.0)}}}},
                  {"moves": {"contacts": contacts, "by": {kind: {"contacts": n, "press_s": max(press, 0.0)}}}})
    return out


def says(spec):
    import numpy as np
    d = m.numbers(pairs_of(spec))
    n = len(spec)
    return m.decide(d, np.ones(n), m.resamples([0] * n, 300))


def test_mostly_the_count():
    said = says([("face", 6, 5, -1.0)] * 40)
    assert said == {"answer": "mostly the count", "point": "count", "agree": 1.0}


def test_returns_that_press_longer_are_no_count():
    assert says([("face", 6, 5, 1.0)] * 40)["answer"] == "one kind of move: face"


def test_a_few_missions_that_press_far_longer_undo_the_count():
    """The fresh reader's case: most pairs press no longer, the sum rises."""
    said = says([("face", 6, 5, -1.0)] * 30 + [("face", 6, 5, 100.0)] * 10)
    assert said["answer"] == "one kind of move: face"


def test_other_is_no_move_to_change():
    assert says([("other", 6, 0, 1.0)] * 40) == {"answer": "not settled", "point": "other", "agree": 1.0}


def test_how_few_pairs_carry_a_kind():
    units = pairs_of([("face", 10, 0, 1.0)] * 3 + [("face", 1, 0, 1.0)] * 20 + [("escape", 9, 0, 1.0)])
    assert m.carriers(units, "face", dict.fromkeys(units, 1.0))["pairs"] == 3
    assert m.carriers(units, "close-in: turn", dict.fromkeys(units, 1.0))["pairs"] == 0


def test_one_kind_needs_half_and_twice_the_next():
    assert says([("face", 6, 0, 1.0)] * 30 + [("escape", 2, 0, 1.0)] * 30)["point"] == "face"
    assert says([("face", 6, 0, 1.0)] * 30 + [("escape", 4, 0, 1.0)] * 30)["answer"] != "one kind of move: face"


def test_no_single_cause():
    spec = [(c, 5, 0, 1.0) for c in m.CLASSES[:5]] * 12
    assert says(spec) == {"answer": "no single cause", "point": "neither", "agree": 1.0}


def test_one_mission_that_carries_the_answer_is_not_settled():
    spec = [("face", 60, 0, 1.0)] + [(c, 1, 0, 1.0) for c in m.CLASSES[:5]] * 8
    said = says(spec)
    assert said["point"] == "face" and said["answer"] == "not settled"


def test_the_edges_are_met_and_a_fall_has_no_cause():
    nine = [0.0] * len(m.CLASSES)
    assert m.answer(12, 8, 6, 0, nine) == "count"
    kinds = [6, 3, 3] + [0] * 7
    assert m.answer(12, 7.9, 12, 0, kinds) == m.CLASSES[0]
    assert m.answer(12, 12, 5.9, 0, kinds) == m.CLASSES[0]
    assert m.answer(12, 0, 0, 0, [5.9, 2, 2, 2.1] + [0] * 6) is None
    assert m.answer(12, 0, 0, 0, [7, 3.6, 1.4] + [0] * 7) is None
    assert m.answer(0, 0, 0, 0, kinds) == "no rise"


def test_a_resample_draws_within_its_stratum():
    drawn = m.resamples([0] * 3 + [1] * 7, 50)
    assert (drawn[:, :3].sum(1) == 3).all() and (drawn[:, 3:].sum(1) == 7).all()


# ---------- the runner, with made-up missions ----------

NOW = {"moves": "x"}


def row(low, held, key):
    return {"key": key, "low_contacts": low, "held_turns": held, "outcome": "exhausted", "path_ticks": 9,
            "path": "p", "sim_s": 5.0, "capped": False}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """30 held pairs, 4 drawn a stratum; `lab.says(side, key)` makes a row."""
    starts = [["h", i, 1, 0] for i in range(30)]
    keys = [w.key_of(s) for s in starts]
    rng = random.Random(1)
    units = {k: (row(rng.randrange(5), 9, k), row(rng.randrange(9), i % 12, k)) for i, k in enumerate(keys)}
    plan = {**m.draw(keys, units, 4), "held": keys}
    monkeypatch.setattr(m, "harness", lambda: NOW)
    monkeypatch.setattr(m, "sealed", lambda *a: (keys, units))
    monkeypatch.setattr(m, "listed", lambda out=None: plan)
    monkeypatch.setattr(m, "draw", lambda held, units: {k: plan[k] for k in ("ten", "drawn", "strata")})
    monkeypatch.setattr(m, "need_yes", lambda *a: lab.size)
    monkeypatch.setattr(w, "listed", lambda: starts)
    monkeypatch.setattr(w, "commit_at", lambda root: m.COMMITS[root])
    lab = SimpleNamespace(keys=keys, units=units, plan=plan, out=tmp_path, size="all", flown=deque(),
                          lock=threading.Lock())

    def moves(side, key):
        n = units[key][side == "fix"]["low_contacts"]
        return {"contacts": [{"cls": "face", "detail": "d", "away_cm": None, "same": False}] * n, "log": None, "by": {"face": {
            "contacts": n, "moves": 1, "near_s": 1.0, "press_s": 1.0, "dist_m": 2.0, "turn_deg": 0.0}}}
    lab.says = lambda side, key: {**units[key][side == "fix"], "wall_s": 1, "moves": moves(side, key)}

    def one(root, start, running, stopping, *words):
        with lab.lock:
            lab.flown.append((root, w.key_of(start), words[-1]))
        said = lab.says(root, w.key_of(start))
        return said and dict(said)
    lab.go = lambda **kw: m.run({"base": "base", "fix": "fix"}, out=tmp_path, one=one, **kw)
    return lab


def test_a_whole_run_goes_ten_first_and_reads(lab, capfd):
    with pytest.raises(m.Refused):
        m.read(lab.out, lambda p: True)
    assert lab.go() == 0
    assert len(lab.flown) == 60 and {k for _, k, _ in list(lab.flown)[:16]} <= set(lab.plan["ten"])
    assert {k for _, k, log in lab.flown if log == "log"} == set(lab.plan["ten"])
    said = m.read(lab.out, lambda p: True)
    rose = sum(b["low_contacts"] - a["low_contacts"] for a, b in lab.units.values())
    assert said["rise"] == rose and said["kinds"]["face"] == rose and said["left_out"] == {}
    assert said["beside"]["n"] == 30 and list(said["ten"]) == lab.plan["ten"]
    assert said["beside"]["contacts"][1] - said["beside"]["contacts"][0] == rose
    assert said["details"]["face | d"]["contacts"] == said["beside"]["contacts"]
    with pytest.raises(m.Refused):
        m.read(lab.out, lambda p: p.name != "fix.sealed")
    (lab.out / "read.json").write_text("{}")
    with pytest.raises(m.Refused):
        m.read(lab.out, lambda p: True)         # one reading
    with pytest.raises(m.Refused):
        lab.go()
    text = capfd.readouterr().err + "".join(p.read_text() for p in lab.out.glob("*.sealed"))
    assert "contact" not in text


def test_the_draws_alone_are_weighted_to_their_strata(lab):
    lab.size = "draws"
    assert lab.go() == 0
    said = m.read(lab.out, lambda p: True)
    want = sum(len(lab.plan["strata"][s]) / 4 * sum(m.rise(lab.units[k]) for k in lab.plan["drawn"][s])
               for s in ("many", "few"))
    assert said["rise"] == pytest.approx(want, abs=0.01) and said["beside"]["n"] == 8
    assert said["details"]["face | d"]["contacts"] == pytest.approx(said["beside"]["contacts"], abs=0.02)


def test_a_row_that_is_not_its_sealed_one_is_out_and_named(lab, capfd):
    bad, plain = lab.keys[3], lab.says
    lab.says = lambda side, key: {**plain(side, key), **({"path": "q"} if (side, key) == ("fix", bad) else {})}
    assert lab.go() == 0
    assert "NOT ITS SEALED ROW in ['path']" in capfd.readouterr().err
    said = m.read(lab.out, lambda p: True)
    assert said["left_out"] == {bad: "fix: not its sealed row in ['path']"} and said["beside"]["n"] == 29


def test_any_field_but_the_wall_time_counts_not_the_path_alone():
    a = row(3, 1, "k")
    assert m.differs({**a, "wall_s": 9, "moves": {}}, {**a, "wall_s": 2, "ran": {}}) == []
    assert m.differs({**a, "low_contacts": 4}, a) == ["low_contacts"]


def test_too_many_that_differ_stop_it(lab):
    plain = lab.says
    lab.says = lambda side, key: {**plain(side, key), "path": "q"}
    assert lab.go() == m.TOO_MANY_OUT and len(lab.flown) < 30


def test_an_error_runs_once_more_and_keeps_its_text(lab):
    bad, plain, n = lab.keys[7], lab.says, []

    def says_(side, key):
        if (side, key) == ("base", bad):
            n.append(1)
            if len(n) == 1:
                return {"key": key, "outcome": "exception", "error": "ValueError: x", "trace": "T"}
        return plain(side, key)
    lab.says = says_
    assert lab.go() == 0 and len(n) == 2
    first, second = m.Rows(lab.out, NOW).tries["base"][bad]
    assert first["trace"] == "T" and first["ran"]["try"] == 1 and not m.pair.errored(second)
    assert m.read(lab.out, lambda p: True)["left_out"] == {}


def test_errored_twice_is_out_and_too_many_errors_stop_it(lab):
    plain = lab.says
    bad = set(lab.keys[:1])
    lab.says = lambda side, key: ({"key": key, "outcome": "exception", "error": "x"} if key in bad
                                  else plain(side, key))
    assert lab.go() == 0
    assert m.read(lab.out, lambda p: True)["left_out"] == {
        lab.keys[0]: "base: errored twice; fix: errored twice"}
    for p in lab.out.glob("*.sealed"):
        p.unlink()
    bad |= set(lab.keys)
    assert lab.go() == m.TOO_MANY_ERRORS


def test_it_goes_on_from_its_rows_and_drops_a_cut_line(lab):
    assert lab.go(minutes=0) == m.LEFT and not lab.flown
    assert lab.go() == 0
    path = lab.out / "fix.sealed"
    path.write_text(path.read_text()[:-20])
    lab.flown.clear()
    assert lab.go() == 0 and len(lab.flown) == 1


def test_a_stopped_mission_leaves_no_row(lab):
    plain = lab.says
    lab.says = lambda side, key: None if key == lab.keys[5] else plain(side, key)
    assert lab.go() == m.LEFT
    assert m.Rows(lab.out, NOW).row("base", lab.keys[5]) is None


def test_rows_of_another_harness_or_side_are_refused(lab, monkeypatch):
    assert lab.go() == 0
    with pytest.raises(m.Refused):
        m.Rows(lab.out, {"moves": "y"})
    (lab.out / "base.sealed").write_text((lab.out / "fix.sealed").read_text())
    with pytest.raises(m.Refused):
        m.Rows(lab.out, NOW)


def test_code_changed_under_a_mission_costs_its_row(lab, monkeypatch):
    calls = iter(range(99))
    monkeypatch.setattr(m, "harness", lambda: NOW if next(calls) == 0 else {"moves": "edited"})
    with pytest.raises(m.Refused):
        lab.go()
    assert not (lab.out / "base.sealed").exists() and not (lab.out / "run.pid").exists()


# ---------- the yes ----------

@pytest.mark.parametrize("said, good", [
    ({"message": "M1", "harness": NOW, "size": "all"}, True),
    ({"message": "M1", "harness": NOW, "size": "draws"}, True),
    ({"message": "M1", "harness": NOW}, False),
    ({"message": "", "harness": NOW, "size": "all"}, False),
    ({"message": "M1", "harness": {"moves": "old"}, "size": "all"}, False), ({}, False)])
def test_no_run_without_a_yes_to_this_harness(tmp_path, said, good):
    (tmp_path / "yes.json").write_text(json.dumps(said))
    if good:
        assert m.need_yes(tmp_path, NOW, lambda p: True) == said["size"]
    with pytest.raises(m.Refused):
        m.need_yes(tmp_path, NOW, (lambda p: p.name != "yes.json") if good else (lambda p: True))


def test_the_yes_covers_what_it_wraps_and_the_list():
    assert set(m.harness()) == {"moves", "moves_list", "wrong", "unused", "pair", "diagnose", "list"}


def test_the_section_names_the_list_and_the_rules():
    text = SECTION.read_text()
    assert m.LIST_SHA in text
    for seed in (*m.SEEDS.values(), m.TRIAL_SEED):
        assert f"`{seed}`" in text or f'"{seed}"' in text
    assert f"`{m.unused.sha(HERE / 'moves.py')}`" in text
    assert (m.AWAY_CM, m.RETURNS_MIN, m.NOT_PRESSED_MIN, m.ONE_MIN, m.AHEAD, m.AGREE) == (
        60.0, 2 / 3, 0.5, 0.5, 2.0, 0.9)


def test_the_recorded_answer_is_what_the_rows_give():
    """The counted runs of 2026-12-28 UTC (simulator, cloud container), judged
    again from the committed rows. By the marks they were written with: a later
    edit of the harness must not fail this unless it changes the answer."""
    ran = json.loads((m.OUT / "yes.json").read_text())
    assert (ran["message"], ran["size"]) == ("M112", "all")
    plan, rows = json.loads((m.OUT / "starts.json").read_text()), m.Rows(m.OUT, ran["harness"])
    said = json.loads(json.dumps(m.verdict(plan, "all", rows)))
    assert said == json.loads((m.OUT / "read.json").read_text())
    assert [len(rows.tries[s]) for s in m.SIDES] == [400, 400] and rows.first_errors() == 0
    assert (said["answer"], said["agree"], said["left_out"]) == ("no single cause", 0.966, {})
    assert (said["rise"], said["returns"], said["press_s"]) == (814, 742, -245.59)
    assert said["in_missions_that_pressed_no_longer"] == -85
    assert {c: v for c, v in said["kinds"].items() if v} == {
        "goal: approach": 8, "goal: other": 346, "close-in: forward": 2, "close-in: turn": -2,
        "face": 15, "back-off: forward": 6, "escape": 439}
    beside = said["beside"]
    assert (beside["n"], beside["contacts"], beside["held_turns"]) == (400, [2244, 3058], [83840, 3275])
    assert beside["encounters"] == {"10": [1813, 1952], "30": [1394, 1508], "60": [767, 839], "100": [718, 767]}
    assert {s: g["contacts"] for s, g in said["strata"].items()} == {"many": [1054, 1862], "few": [1190, 1196]}
    one = said["ten"]["procthor:val:387 36.5 15.5 270"]
    assert (one["contacts"], one["encounters"]["60"], one["held_turns"]) == ([4, 103], [1, 1], [51, 51])


def test_most_of_the_rise_is_turns_in_place():
    """What the section says was looked at after the read: returns to a thing with
    the body not driven 5 mm since. In no rule."""
    rows = m.Rows(m.OUT, json.loads((m.OUT / "yes.json").read_text())["harness"])
    still = {s: [c["cls"] for tries in rows.tries[s].values() for c in tries[-1]["moves"]["contacts"]
                 if c["driven_m"] is not None and c["driven_m"] < 0.005] for s in m.SIDES}
    assert (len(still["base"]), len(still["fix"])) == (143, 750)
    assert (still["fix"].count("escape"), still["fix"].count("goal: other")) == (389, 345)
