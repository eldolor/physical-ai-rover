# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B's judge, evaluations/stop-resend-3448/dead_brain_bars.py: a made-up set that
meets every bar, and what each bar says of the same set with one thing wrong. Then the
counted rows, and the results that the section states of them."""
import copy
import importlib.util
import json
import statistics
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations/stop-resend-3448"
ROWS = sorted(HERE.glob("dead-brain-counted-*.jsonl"))


def _module(name):
    spec = importlib.util.spec_from_file_location(f"{name}_3448", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bars = _module("dead_brain_bars")
NAMES = _module("red_first_dead_brain").NAMES


def _case(arm, cell):
    """One run as it should be."""
    bar, kind = bars.BAR[cell], cell.split("-")[0]
    if cell == "stop-pair":
        return {"dev_code": bars.CODE["dev"], "dev_ms": 2.0, "branch_ms": 2.1, "stands": True, "file": True, "gone": True}
    if cell == "stop-stuck":
        return {"ms": 2.0, "stands": True, "stuck": True, "owed": True}
    runs = bar == 5 or (arm == "dev" and bar in (1, 2))
    row = {"owed_first": False if arm == "branch" else None, "file_first": arm == "branch",
           "lifted": True, "resumes": [[-1.0, True]], "asked": {"/autonomy/void": 0 if kind == "resume" else 1},
           "latch_before": "twin-dpad", "waited_on": "person_stop_latched",
           "stop": 200 if kind == "window" else "no answer", "killed_ms": 50.2, "file_before": True,
           "unmarked": "no_mark" if bar == 4 else 200, "unmarked_turned": bar != 4, "old_mark": "restarted" if bar == 1 else 200,
           "person": 200, "person_turned": True, "stop_file": "ok"}
    row |= ({"schedule": "fired", "schedule_why": None, "schedule_turned": True, "schedule_turn_s": 1.0} if runs else
            {"schedule": "held" if bar == 4 else "skipped", "schedule_why": "person_stop_latched",
             "schedule_turned": False})
    if cell == "file-folder":
        row |= {"stop_file": "failed", "next": "skipped", "next_why": "person_stop_latched", "next_turned": False}
    elif bar == 7:
        row |= {"next": "fired", "next_turned": True}
    return row


GOOD = [{"counted": True, "arm": arm, "cell": cell, "i": i, "code": bars.CODE[arm], "harness": "h",
         "lanes": bars.LANES[bars.PART[cell]], **_case(arm, cell)}
        for (arm, cell), n in bars.WANT.items() for i in range(n)]
GOOD += [{"cell": "red", "name": name, "robot": bars.CODE["branch"]["robot"], "whole": True, "red": True}
         for name in NAMES]


def _of(rows, cell, arm="branch"):
    return [r for r in rows if r["cell"] == cell and r.get("arm", arm) == arm]


def _judged(change):
    rows = copy.deepcopy(GOOD)
    rows = change(rows) or rows
    return bars.judge(rows, NAMES)


def test_a_good_set_meets_every_bar_and_its_size_is_the_sections():
    assert bars.judge(GOOD, NAMES) == []
    runs = [r for r in GOOD if r["cell"] not in ("red", "stop-pair", "stop-stuck")]
    assert len(runs) == 398 and sum(r["arm"] == "dev" for r in runs) == 175
    assert len(_of(GOOD, "stop-pair")) == 400 and len(_of(GOOD, "stop-stuck")) == 20
    assert set(bars.BARS) == {1, 2, 3, 4, 5, 7, 8, 9}


def one(cell, arm="branch", n=1, **change):
    def do(rows):
        for r in _of(rows, cell, arm)[:n]:
            r.update(change)
    return do


FIRED = {"schedule": "fired", "schedule_turned": True, "schedule_why": None}
HELD = {"schedule": "skipped", "schedule_turned": False, "schedule_why": "person_stop_latched"}


def shown_less(bar, n):
    """`dev` that held in `n` runs of the bar."""
    def do(rows):
        for r in [r for r in rows if r.get("arm") == "dev" and bars.BAR[r["cell"]] == bar][:n]:
            r.update(HELD)
    return do


BAD = [
    (1, "fired on the branch", one("both-kill", **FIRED)),
    (1, "a wheel turned", one("robot-term", schedule_turned=True)),
    (1, "held for another reason", one("robot-kill", schedule_why="not_docked")),
    (1, "no Stop was latched before", one("robot-kill", latch_before=None)),
    (1, "dev shows too little", shown_less(1, 5)),
    (1, "never noticed a Stop: owed from the start", one("both-term", owed_first=True)),
    (1, "no file before the cell", one("both-term", file_first=False)),
    (2, "fired on the branch", one("build-kill", **FIRED)),
    (2, "the start lifted nothing", one("build-kill", lifted=False)),
    (2, "no resume was handled", one("void-kill/lost", resumes=[[0.1, False]])),
    (2, "no void was sent", one("void-term/lost", asked={"/autonomy/void": 0})),
    (2, "a void was sent before the kill", one("resume-kill/frozen", asked={"/autonomy/void": 1})),
    (2, "dev shows too little", shown_less(2, 7)),
    (3, "fired", one("putback-both-kill/drop", **FIRED)),
    (4, "fired on dev", one("hang-on", "dev", **FIRED)),
    (4, "fired on the branch", one("brain-kill", **FIRED)),
    (4, "a start with no mark went through", one("brain-term", unmarked=200)),
    (4, "a refused start turned the wheels", one("brain-term", unmarked_turned=True)),
    (4, "the robot server was not frozen", one("hang-on", stop="answered")),
    (5, "held on the branch", one("nostop-both-term", **HELD)),
    (5, "held on dev", one("mission-brain-kill", "dev", **HELD)),
    (5, "too late", one("mission-both-kill", schedule_turn_s=bars.RUNS_WITHIN_S + 0.01)),
    (5, "no turn on record", one("mission-both-kill", schedule_turn_s=None)),
    (6, "a person's Start refused", one("void-kill/frozen", person="stopped_since")),
    (6, "a person's Start that turned nothing", one("both-kill", "dev", person_turned=False)),
    (6, "no mark is refused where dev takes it", one("both-kill", unmarked="no_mark")),
    (6, "an old mark is taken where dev refuses it", one("robot-kill", n=10, old_mark=200)),
    (7, "fired", one("file-cut", **FIRED)),
    (7, "a person's Start refused", one("file-other", person="restarted")),
    (7, "the next one held", one("file-missing", next="skipped")),
    (7, "a folder read as good news", one("file-folder", next="fired", next_turned=True)),
    (7, "a folder not said", one("file-folder", stop_file="ok")),
    (7, "the file was not there to be made wrong", one("file-empty", file_before=False)),
    (8, "fired", one("window-kill", **FIRED)),
    (8, "the Stop had no answer", one("window-kill", stop=None)),
    (8, "killed late", one("window-kill", killed_ms=140.0)),
    (8, "no kill on record", one("window-kill", killed_ms=None)),
    (8, "not alone", one("window-kill", lanes=4)),
    (9, "a slower median", one("stop-pair", n=201, branch_ms=2.6)),
    (9, "slow ends", one("stop-pair", n=5, branch_ms=12.1)),
    (9, "the wheels turned on", one("stop-pair", stands=False)),
    (9, "no file to remove", one("stop-pair", file=False)),
    (9, "the file stayed", one("stop-pair", gone=False)),
    (9, "dev's server of another code", one("stop-pair", dev_code={})),
    (9, "a Stop waited for the disk", one("stop-stuck", ms=50.1)),
    (9, "the thread was not stuck", one("stop-stuck", stuck=False)),
    (9, "the Stop was not kept", one("stop-stuck", owed=False)),
    (10, "a test that did not fail", one("red", red=False)),
    (10, "tests that fail as it is", one("red", whole=False)),
    (10, "of other code", one("red", robot="another")),
    (10, "an error", one("red", error="hung")),
    (10, "one missing", lambda rows: [r for r in rows if r.get("name") != NAMES[0]]),
    (10, "one unknown", lambda rows: rows + [{"cell": "red", "name": "what?"}]),
]


@pytest.mark.parametrize("bar, what, change", BAD, ids=[f"{b}: {w}" for b, w, _ in BAD])
def test_one_thing_wrong_is_a_miss_of_its_bar_alone(bar, what, change):
    assert {b for b, _ in _judged(change)} == {bar}


def test_every_bar_has_a_bad_set():
    assert {b for b, _, _ in BAD} == set(range(1, 11))


def test_just_inside_the_limits_is_no_miss():
    assert not _judged(shown_less(1, 4)) and not _judged(shown_less(2, 6))
    assert not _judged(one("stop-pair", n=4, branch_ms=90.0))
    assert not _judged(one("stop-stuck", ms=50.0)) and not _judged(one("window-kill", killed_ms=99.0))
    assert not _judged(one("both-term", schedule="held"))


@pytest.mark.parametrize("cell", sorted({c for _, c in bars.WANT}))
def test_a_row_missing_twice_too_many_of_other_code_or_broken_is_a_miss(cell):
    first = _of(GOOD, cell)[0]
    assert _judged(lambda rows: [r for r in rows if r != first])
    assert _judged(lambda rows: rows + [first])
    assert _judged(lambda rows: rows + [{**first, "i": 1000}])
    assert _judged(one(cell, code={**bars.CODE["branch"], "robot": "another"}))
    assert _judged(one(cell, counted=False))
    assert _judged(one(cell, error="RuntimeError()"))
    assert _judged(one(cell, harness="another"))


def test_a_count_is_refused_on_other_code():
    with pytest.raises(AssertionError):
        bars.check_code("branch", {**bars.CODE["branch"], "robot": bars.CODE["dev"]["robot"]})
    bars.check_code("dev", bars.CODE["dev"])


def _counted():
    return [json.loads(ln) for path in ROWS for ln in path.read_text().splitlines()]


def test_the_counted_rows_meet_every_bar():
    assert [path.name for path in ROWS] == [f"dead-brain-counted-{x}.jsonl" for x in ("branch", "dev", "red")]
    assert bars.judge(_counted(), NAMES) == []


def test_the_results_the_section_states_are_the_rows():
    """December 31, 2026, the simulator in a cloud container, at 93aae36df (M190)."""
    rows = [r for r in _counted() if r["cell"] != "red"]
    of = lambda bar, arm: [r for r in rows if r["arm"] == arm and bars.BAR[r["cell"]] == bar]  # noqa: E731
    ran = {(bar, arm): sum(not bars.fired(r) for r in of(bar, arm)) for bar in (1, 2, 4, 5) for arm in ("dev", "branch")}
    assert ran == {(1, "dev"): 40, (1, "branch"): 0, (2, "dev"): 60, (2, "branch"): 0,
                   (4, "dev"): 0, (4, "branch"): 0, (5, "dev"): 40, (5, "branch"): 40}
    assert [max(r["schedule_turn_s"] for r in of(5, arm)) for arm in ("dev", "branch")] == [2.02, 1.97]
    assert sum(bars.BAR[r["cell"]] <= 5 and r["person_turned"] for r in rows) == 360
    pairs = [r for r in rows if r["cell"] == "stop-pair"]
    dev, ours = [r["dev_ms"] for r in pairs], [r["branch_ms"] for r in pairs]
    assert [round(statistics.median(x), 2) for x in (dev, ours)] == [2.66, 2.68]
    assert round(statistics.median(b - a for a, b in zip(dev, ours)), 2) == 0.03
    assert [bars.p99(dev), bars.p99(ours)] == [4.635, 4.547]
    assert max(r["ms"] for r in rows if r["cell"] == "stop-stuck") == 3.572
    late = {(cell, arm): sum(r["schedule_fire_s"] > 0.5 for r in of(5, arm) if r["cell"] == cell)
            for cell in ("nostop-both-kill", "mission-both-kill", "mission-brain-kill") for arm in ("dev", "branch")}
    assert list(late.values()) == [3, 2, 2, 1, 0, 0]
