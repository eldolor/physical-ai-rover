# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448's judge, evaluations/stop-resend-3448/bars.py: a made-up set that meets every
bar, and what each bar says of the same set with one thing wrong. Then the counted rows."""
import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "evaluations/stop-resend-3448"
ROWS = sorted(HERE.glob("counted-*.jsonl"))
SECOND = sorted(HERE.glob("counted2-*.jsonl"))          # bar 5's second count (M125)


def _module(name):
    spec = importlib.util.spec_from_file_location(f"{name}_3448", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = path                  # run.py puts its own folders first
    return module


bars = _module("bars")
HEARD = {"code": 200, "stopped": True, "robot_answered": True}
UNHEARD = {**HEARD, "robot_answered": False}
NEXT = {"next": 200, "next_moved": True}
POLLS = {"/health": 0.02, "/mission/status": 0.03}


def _row(arm, cell, mode, back):
    """One run as it should be: `slow` answers in 2 s, the others not in time."""
    heard = mode == "slow"
    ask = [0.005, 2.01, 200, "mission-stop"] if heard else [0.005, 10.0, "failed", "mission-stop"]
    if cell == "relatch":
        put_back = heard
        return {"lifted": True, "latch": "twin-dpad" if arm == "branch" or put_back else None, "latch_s": 0.5,
                "start_s": 2.01 if put_back else min(back, 10.02), "back_at": back,
                "relatch_asks": [ask], "voids": [[], []] if put_back else [[back + 0.01], []],
                "unmarked_start": 409, **NEXT}
    if cell == "idle":
        return {"stop": HEARD if heard else {"code": 503, "stopped": None, "robot_answered": False},
                "stop_s": 2.02 if heard else 2.51, "stop_asks": [ask], **NEXT}
    if cell in ("running", "zones"):
        return {"stop": HEARD if heard else UNHEARD, "stop_s": 4.02 if heard else 2.51, "stop_asks": [ask],
                "worst": dict(POLLS), "bad_polls": [], "again": 200, "again_sent": 0 if heard else 1, **NEXT,
                **({"zones_in": ["z1"], "zones_back_s": 2.1} if cell == "zones" else {})}
    if cell == "before":
        return {"first": HEARD, "stop": {**HEARD, "robot_answered": None}, "stop_s": 0.01, "stop_asks": [], **NEXT}
    if cell == "moment":
        return {"arrived_s": 0.006, "late_moves": [0.01]}
    if cell == "board":
        return {"watched_s": 10.0, "turning_at_stop": True, "moved_after": False, "after": [],
                "still_at": 0.14 if mode == "frozen" else 1.2}
    if cell == "term-putback":
        return {"exit_s": 2.6, "latch": "twin-dpad"}
    if cell == "term-stop":
        return {"exit_s": 6.2, "latch": None, "stop": UNHEARD}
    newer = {"lifted": True, "counts": True, "void_first": False, "void_said": [{"undone": True, "latched": False}]}
    return {**newer, **{
        "newer-stop": {"latch": "twin-dpad", "same_mark": True, **NEXT},
        "newer-dpad": {"void_said": [{"undone": True, "latched": True}], "distance_m": 0.59, "full_m": 0.594,
                       "verb": {"executed": True, "result": {"requested": 2.0, "moved": 2.0004}}},
        "newer-start": {"newer": 200, "latch": None, "moved_after": True, "newer_running": True}}[cell]}


def _set():
    codes, rows = bars.CODE, []
    for (arm, cell), want in bars.WANT.items():
        for (mode, back), n in want.items():
            rows += [{"arm": arm, "cell": cell, "mode": mode, "back_s": back, "i": i,
                      "seed": 3448001 + i, "code": codes[arm], **copy.deepcopy(_row(arm, cell, mode, back))}
                     for i in range(n)]
    ms = {k: {"dev": [10.0] * 100, "branch": [10.5] * 100} for k in bars.TIME_MS}
    rows.append({"arm": "branch", "cell": "time", "i": 0, "code": codes["branch"], "dev_code": codes["dev"],
                 "pairs": 100, **ms})
    return rows + [{"arm": "branch", "cell": "red", "code": codes["branch"], "name": n, "part": p, "red": True}
                   for n, p in bars.BREAKS.items()]


def _one(rows, cell, mode=None, arm="branch"):
    return next(r for r in rows if (r["arm"], r["cell"]) == (arm, cell) and mode in (None, r.get("mode")))


def _put(cell, mode=None, arm="branch", **new):
    return lambda rows: _one(rows, cell, mode, arm).update(new)


def _all(cell, arm="branch", **new):
    return lambda rows: [r.update(new) for r in rows if (r["arm"], r["cell"]) == (arm, cell)]


def _drop(cell, arm="branch"):
    return lambda rows: rows.remove(_one(rows, cell, arm=arm))


def _twice(cell):
    return lambda rows: rows.append(dict(_one(rows, cell)))


def _slower(name, by):
    return lambda rows: _one(rows, "time")[name].update(branch=[10.0 + by] * 100)


CUT = {"executed": True, "result": {"requested": 2.0, "moved": 0.6}}
OVER = [{"undone": True, "latched": True}]
LOST = [0.005, 10.0, "failed", "mission-stop"]
ONCE_MORE = [LOST, [11.0, 11.1, 200, "x"]]
WRONG = [
    (0, "edited code", lambda rows: [r.update(code="b+") for r in rows if r["arm"] == "branch" and "code" in r]),
    (0, "older code on the branch", lambda rows: [
        r.update(code="861f866b2aaa") for r in rows if r["arm"] == "branch"]),
    (0, "another dev", lambda rows: [r.update(code="123456789abc") for r in rows if r["arm"] == "dev"]),
    (0, "an uncounted run of older code", lambda rows: rows.append(
        {**_one(rows, "board"), "cell": "board-uncounted", "code": "861f866b2aaa"})),
    (0, "two codes", _put("idle", code="cccccccccccc")),
    (0, "one code on both arms", lambda rows: [r.update(code="same") for r in rows if "code" in r]),
    (1, "the latch lost", _put("relatch", "drop", latch=None)),
    (1, "the latch late, after a start that answered late", _put("relatch", "drop", start_s=15.0, back_at=6.0)),
    (1, "a row not whole", lambda rows: _one(rows, "relatch").pop("unmarked_start")),
    (1, "the latch late", _put("relatch", "drop", latch_s=5.2)),
    (1, "the latch never seen", _put("relatch", "drop", latch_s=None)),
    (1, "nothing lifted", _put("relatch", lifted=False)),
    (1, "an unmarked start accepted", _put("relatch", unmarked_start=200)),
    (1, "the next start refused", _put("relatch", next=409)),
    (1, "the next start does not move", _put("relatch", next_moved=False)),
    (1, "the put-back hardly held", _all("relatch", voids=[[], []])),
    (1, "dev keeps it too", _put("relatch", "drop", "dev", latch="twin-dpad")),
    (1, "a run gone", _drop("relatch")), (1, "a run twice", _twice("relatch")),
    (1, "a dev run gone", _drop("relatch", "dev")), (1, "a run broke", _put("relatch", error="x")),
    (2, "the void before it", _put("newer-stop", counts=False)),
    (2, "the newer Stop's latch gone", _put("newer-stop", latch=None)),
    (2, "the void latched over the Stop", _put("newer-stop", void_said=OVER)),
    (2, "no void was answered", _put("newer-stop", void_said=[])),
    (2, "the count changed", _put("newer-stop", same_mark=False)),
    (2, "the verb cut", _put("newer-dpad", verb=CUT)),
    (2, "the verb refused", _put("newer-dpad", verb={"executed": False})),
    (2, "the way short", _put("newer-dpad", distance_m=0.2)),
    (2, "no way at all", _put("newer-dpad", distance_m=0.0, full_m=0.0)),
    (2, "the second brain refused", _put("newer-start", newer=409)),
    (2, "the second brain ended", _put("newer-start", newer_running=False)),
    (2, "the second brain latched out", _put("newer-start", latch="twin-dpad")),
    (2, "the second brain still", _put("newer-start", moved_after=False)),
    (2, "a run gone", _drop("newer-dpad")), (2, "a short silence", _put("newer-stop", back_s=0.1)),
    (3, "dev's 500", _put("idle", "drop", stop={"code": 500, "stopped": None, "robot_answered": None})),
    (3, "said heard, and was not", _put("idle", "drop", stop=HEARD)),
    (3, "said unheard, and was heard", _put("idle", "slow", stop={"code": 503, "robot_answered": False})),
    (3, "said heard at 2.6 s", _put("idle", "frozen", stop=HEARD, stop_asks=[[0.005, 2.6, 200, "x"]])),
    (3, "nothing is ever heard", lambda rows: [
        r.update(stop={"code": 503, "stopped": None, "robot_answered": False}, stop_asks=[[0.005, 1.0, "failed", "x"]])
        for r in rows if (r["arm"], r["cell"]) == ("branch", "idle")]),
    (3, "a run of another length", _put("idle", "drop", back_s=3.0)),
    (3, "a development seed", _put("idle", seed=1)),
    (3, "answered late", _put("idle", stop_s=2.9)),
    (3, "left late", _put("idle", "drop", stop_asks=[[0.3, 10.0, "failed", "x"]])),
    (3, "never left", _put("idle", "drop", stop_asks=[])),
    (3, "sent again by itself", _put("idle", "drop", stop_asks=ONCE_MORE)),
    (3, "the next start does not move", _put("idle", next_moved=False)),
    (3, "a run gone", _drop("idle")),
    (4, "the brain held", _put("running", worst={"/health": 9.9, "/mission/status": 0.02})),
    (4, "the status held", _put("running", worst={"/health": 0.02, "/mission/status": 0.3})),
    (4, "never polled", _put("running", worst={})),
    (4, "polled, and answered a 500", _put("running", bad_polls=[["/mission/status", 500]])),
    (4, "the /stop never left", _put("running", "drop", stop_asks=[])),
    (4, "the zones' /stop never left", _put("zones", stop_asks=[])),
    (4, "the /stop left after the answer", _put("running", "drop", stop_asks=[[3.0, 13.0, "failed", "x"]])),
    (4, "sent again by itself", _put("running", "drop", stop_asks=ONCE_MORE)),
    (4, "nothing is ever heard", lambda rows: [
        r.update(stop=UNHEARD, stop_s=2.5, stop_asks=[[0.005, 1.0, "failed", "x"]], again_sent=1)
        for r in rows if (r["arm"], r["cell"]) == ("branch", "running")]),
    (4, "a short silence", _put("zones", back_s=0.1)), (4, "a short null", _put("before", back_s=0.1)),
    (4, "another moment on dev", _put("running", arm="dev", seed=3448500)),
    (4, "answered after 5 s", _put("running", "slow", stop_s=5.1)),
    (4, "unanswered, and late", _put("running", "drop", stop_s=2.9)),
    (4, "said heard, and was not", _put("running", "drop", stop=HEARD)),
    (4, "said unheard, and was heard", _put("running", "slow", stop=UNHEARD)),
    (4, "not stopped", _put("running", "drop", stop={**UNHEARD, "stopped": False})),
    (4, "a 503", _put("running", "drop", stop={**UNHEARD, "code": 503})),
    (4, "the second Stop sends nothing", _put("running", "drop", again_sent=0)),
    (4, "the second Stop sends one too many", _put("running", "slow", again_sent=1)),
    (4, "the next start does not move", _put("running", next_moved=False)),
    (4, "the zones late", _put("zones", zones_back_s=10.5)),
    (4, "the zones never back", _put("zones", zones_back_s=None)),
    (4, "the restore had no work", _put("zones", zones_in=["z1", "z2"])),
    (4, "the zones' run held the brain", _put("zones", worst={"/health": 1.0, "/mission/status": 0.02})),
    (4, "an old answer said again", _put("before", stop=HEARD)),
    (4, "an answered one sent again", _put("before", stop_asks=[LOST])),
    (4, "a slow null", _put("before", stop_s=0.6)),
    (4, "the first was not heard", _put("before", first=UNHEARD)),
    (4, "a run gone", _drop("zones")),
    (5, "the /stop late", _put("moment", arrived_s=0.2)), (5, "no /stop", _put("moment", arrived_s=None)),
    (5, "a move after it", _put("moment", late_moves=[0.02, 0.4])), (5, "a run gone", _drop("moment")),
    (5, "a dev run gone", _drop("moment", "dev")),
    (6, "the wheels later", _put("board", "frozen", still_at=0.31)),
    (6, "a last motion at the return", _put("board", "drop", still_at=18.0)),
    (6, "the wheels never stood", _put("board", still_at=None)),
    (6, "the wheels stood already", _put("board", turning_at_stop=False, still_at=0.0)),
    (6, "stood at the Stop, and moved later", _put("board", turning_at_stop=False, moved_after=True, still_at=4.0)),
    (6, "dev's wheels stood already", _put("board", arm="dev", turning_at_stop=False, still_at=0.0)),
    (6, "watched too short", _put("board", watched_s=3.0)),
    (6, "dev watched too short", _put("board", arm="dev", watched_s=3.0)), (6, "a run gone", _drop("board")),
    (7, "a slower /stop", _slower("stop_arrives_ms", 5.1)), (7, "a slower answer", _slower("stop_ms", 10.1)),
    (7, "a slower start", _slower("start_ms", 3.1)), (7, "too few pairs", _put("time", pairs=99)),
    (7, "a timing that broke", _put("time", error="x")),
    (7, "a timing not whole", lambda rows: _one(rows, "time").pop("pairs")),
    (2, "made again three times", lambda rows: rows.extend(
        [{**_one(rows, "newer-stop"), "cell": "newer-stop-uncounted"}] * 3)),
    (6, "made again three times", lambda rows: rows.extend(
        [{**_one(rows, "board", arm="dev"), "cell": "board-uncounted"}] * 3)),
    (7, "pairs missing", lambda rows: _one(rows, "time")["stop_ms"]["branch"].pop()),
    (7, "another dev", _put("time", dev_code="cccccccccccc")), (7, "no timing", _drop("time")),
    (8, "a slow exit", _put("term-putback", exit_s=7.6)), (8, "a slow exit, a Stop out", _put("term-stop", exit_s=7.6)),
    (8, "the latch lost", _put("term-putback", latch=None)),
    (8, "the Stop was heard", _put("term-stop", stop=HEARD)), (8, "a run gone", _drop("term-stop")),
    (0, "the breaks were of other code", _put("red", code="cccccccccccc")),
    (0, "the breaks name no code", lambda rows: _one(rows, "red").pop("code")),
    (9, "a break no test sees", _put("red", red=False)),
    (9, "a break not made", lambda rows: rows.pop()), (9, "a break twice", lambda rows: rows.append(dict(rows[-1]))),
    (9, "a break of another list", _put("red", name="x")),
    *[(9, f"nothing for {p}", lambda rows, p=p: [rows.remove(r) for r in rows[:] if r.get("part") == p])
      for p in bars.RED],
]


def test_the_made_up_set_meets_every_bar():
    assert bars.judge(_set()) == []


@pytest.mark.parametrize("bar, what, wrong", WRONG, ids=[f"{b}-{w}" for b, w, _ in WRONG])
def test_a_set_with_one_thing_wrong_fails_its_bar(bar, what, wrong):
    rows = _set()
    wrong(rows)
    found = bars.judge(rows)
    assert found and {b for b, _ in found} == {bar}, found


def test_every_break_is_of_the_code_as_it_is():
    """A break whose text has gone tests nothing, and costs the count a miss."""
    red = _module("red_first")
    for name, part, file, code, broken, test, _k in red.BREAKS:
        assert (red.REPO / file).read_text().count(code) == 1, name
        assert code != broken and (red.REPO / test).exists() and part in ("", "M117 1", "M117 2", *bars.RED), name
    assert len(bars.BREAKS) == len(red.BREAKS)


def test_a_run_made_again_is_not_counted():
    rows = _set()
    rows.append({**_one(rows, "newer-stop"), "cell": "newer-stop-uncounted", "counts": False})
    rows.append({**_one(rows, "board"), "cell": "board-uncounted", "turning_at_stop": False})
    assert bars.judge(rows) == []
    many, shown = bars.uncounted(rows)
    assert many == {("branch", "newer-stop", "drop"): 1, ("branch", "board", "drop"): 1} and shown == []


@pytest.mark.parametrize("cell, wrong", [
    ("newer-stop", {"latch": None}), ("newer-stop", {"same_mark": False}), ("newer-dpad", {"verb": CUT}),
    ("newer-dpad", {"distance_m": 0.2}), ("newer-start", {"newer_running": False}),
    ("board", {"moved_after": True, "still_at": 4.0}), ("board", {"after": [[1.0, 0.2, 0.2, "T:1"]]}),
    ("idle", {})])
def test_what_an_uncounted_run_shows_is_said(cell, wrong):
    """M121: it is not dropped as one that tests nothing."""
    row = {**_one(_set(), cell), "cell": f"{cell}-uncounted", "counts": False, "turning_at_stop": False}
    assert bars.uncounted([row])[1] == ([] if cell != "idle" else ["branch idle drop 6.0 0 "
                                                                  "a run of idle is never made again"])
    assert len(bars.uncounted([{**row, **wrong}])[1]) == 1


def test_a_start_refused_by_a_stop_put_back_before_it_lost_nothing():
    row = {**_one(_set(), "newer-start"), "cell": "newer-start-uncounted", "counts": False, "void_first": True,
           "newer": 409, "latch": "twin-dpad", "moved_after": False, "newer_running": False}
    assert bars.uncounted([row])[1] == []
    for wrong in ({"void_first": False}, {"latch": None}, {"newer": 200}):
        assert bars.uncounted([{**row, **wrong}])[1]


def test_a_move_after_the_stop_makes_a_board_run_count():
    """M121: standing at the Stop, moving at 1.0 s, still at 4.0. It was thrown away and made again."""
    wheels = _module("run").wheels
    first = [[-2.0, 0.2, 0.2, "T:1"], [-0.5, 0.0, 0.0, "T:1"]]
    got = wheels([*first, [1.0, 0.2, 0.2, "T:1"], [4.0, 0.0, 0.0, "heartbeat"]])
    assert (got["counts"], got["turning_at_stop"], got["moved_after"], got["still_at"]) == (True, False, True, 4.0)
    assert wheels([*first, [1.0, 0.2, 0.2, "T:1"]])["still_at"] is None             # it never stood
    still = wheels([*first, [3.0, 0.0, 0.0, "T:1"]])
    assert (still["counts"], still["still_at"]) == (False, 0.0)
    moving = wheels([first[0], [1.2, 0.0, 0.0, "T:1"]])
    assert (moving["counts"], moving["still_at"]) == (True, 1.2)


def _broken(*_a, **_k):
    raise RuntimeError("it never ended")


@pytest.fixture
def harness(monkeypatch, tmp_path):
    """run.py's `main()` with its runs made up: the rows of its file after each call."""
    run, out = _module("run"), tmp_path / "rows.jsonl"
    # No server ever starts from here, whatever `main()` is asked: a real run would be a counted one.
    for name in ("Stack", "BoardStack", "time_run"):
        monkeypatch.setattr(run, name, _broken)
    monkeypatch.setattr(run, "leftovers", lambda: [])       # those of a count that runs beside the tests
    code = {"now": "a3d1dbf35a27"}
    monkeypatch.setattr(run.reads, "code_of", lambda _tree: code["now"])

    def main(*args):
        monkeypatch.setattr(sys, "argv", ["run.py", str(out), "--lanes", "1", "--dev", "x", *args])
        run.main()
        return bars.read(out) if out.exists() else []
    return run, main, code


def test_a_timing_that_breaks_is_a_row_and_is_not_made_again(harness, monkeypatch):
    run, main, _code = harness
    assert [(r["cell"], r["error"]) for r in main("--cells", "time")] == [("time", "RuntimeError('it never ended')")]
    monkeypatch.setattr(run, "time_run", lambda *_a: {"pairs": 1})
    assert len(main("--cells", "time")) == 1


def test_a_timing_of_the_wrong_trees_leaves_no_row(harness, monkeypatch):
    """A mistake in the line would have been bar 7's miss for good."""
    run, main, code = harness
    assert run.TIME_PAIRS == bars.TIME_PAIRS
    with pytest.raises(AssertionError, match="timed on"):
        main("--cells", "time", "--n", "100")               # the branch's code on both arms
    with pytest.raises(AssertionError, match="needs --dev"):
        main("--cells", "time", "--dev", "")
    monkeypatch.setattr(run.reads, "code_of", lambda tree: bars.CODE["dev" if tree == "x" else "branch"])
    rows = main("--cells", "time", "--n", "100")
    assert [(r["cell"], "error" in r) for r in rows] == [("time", True)]        # only now, and the run's own


def test_servers_that_do_not_come_up_are_rows_too(harness):
    _run, main, _code = harness
    rows = main("--cells", "moment", "--n", "3")
    assert [(r["i"], "error" in r) for r in rows] == [(0, True), (1, True), (2, True)]
    assert len(main("--cells", "moment", "--n", "3")) == 3


def test_a_run_is_made_again_twice_at_most_over_every_call(harness, monkeypatch):
    run, main, _code = harness
    made = []

    def nothing(*_a):
        made.append(1)
        if len(made) == 2:
            raise KeyboardInterrupt                 # stopped in its second try
        return {"counts": False}
    monkeypatch.setitem(run.CELLS, "newer-stop", nothing)
    with pytest.raises(KeyboardInterrupt):
        main("--cells", "newer-stop")
    rows = main("--cells", "newer-stop")
    assert [r["cell"] for r in rows] == ["newer-stop-uncounted"] * 2 + ["newer-stop"]
    assert len(made) == 4 and len(main("--cells", "newer-stop")) == 3


def test_a_row_of_older_code_stands_in_for_no_run(harness, monkeypatch):
    run, main, code = harness
    monkeypatch.setitem(run.CELLS, "idle", lambda *_a: {})
    line = ("--cells", "idle", "--modes", "drop", "--back", "3")
    code["now"] = "861f866b2aaa"
    assert len(main(*line)) == 1
    code["now"] = "a3d1dbf35a27"
    assert len(main(*line)) == 2 and len(main(*line)) == 2


def test_run_py_finds_its_own_judge_in_a_process_of_its_own(tmp_path):
    """Its helpers put their folders ahead on sys.path, and 3.434 has a bars.py too. The line
    is refused for its trees, so nothing starts."""
    out = tmp_path / "rows.jsonl"
    r = subprocess.run([sys.executable, str(HERE / "run.py"), str(out), "--cells", "time", "--n", "100",
                        "--dev", str(HERE.parent.parent)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "AssertionError: timed on" in r.stderr and not out.exists(), r.stderr


def test_a_dry_run_makes_nothing(harness, capsys):
    _run, main, _code = harness
    assert main("--set", "after", "--dry-run") == []
    assert "would make 180 runs" in capsys.readouterr().out


def test_the_count_is_made_on_the_counted_code_only(harness):
    _run, main, code = harness
    code["now"] = "861f866b2aaa"
    with pytest.raises(AssertionError, match="a3d1dbf35a27"):
        main("--set", "after")


def test_the_harness_makes_the_set_the_bars_count():
    run = _module("run")
    made = {}
    for arm, sets in (("dev", ("after", "alone")), ("branch", ("after", "branch-only", "alone"))):
        for s in sets:
            for cell, mode, back, _i, seed in run.jobs_of(run.SETS[s], run.COUNTED["modes"], run.COUNTED["back"],
                                                          run.COUNTED["seed"]):
                assert seed in bars.SEEDS
                runs = made.setdefault((arm, cell), {})
                runs[mode, back] = runs.get((mode, back), 0) + 1
    assert made == bars.WANT


def test_the_first_count_stands_as_it_was_eight_bars_met_and_bar_5_failed():
    rows = bars.read(*ROWS)
    never = [(5, f"branch moment None {i} error: AssertionError('it never moved')") for i in (16, 27, 36, 48)]
    assert bars.judge(rows) == [*never, (5, "branch moment None None has 56 runs, not 60")]
    assert bars.uncounted(rows) == ({}, [])


TURNED = {"from": [0.75, 2.25, 270.0], "start": 200, "first_turn_s": 1.0, "watched_s": 9.0, "ended": True,
          "outcome": "found"}
STOPPED = {"arrived_s": 0.006, "late_moves": [], "stop": {"code": 200, "outcome": "cancelled"}}
NOTHING_SENT = {"arrived_s": None, "late_moves": None,
                "stop": {"code": 200, "outcome": "found", "robot_answered": None}}
STOOD = {**TURNED, "first_turn_s": None, "watched_s": 15.0, "ended": False, "outcome": "running"}


def _second(extra=TURNED, dev=None, arm="branch", stop=STOPPED, **new):
    """The made-up second count; `new` goes into the branch's run 5. `extra` is what `arm`'s run 5 has
    of its extra start (None: no row), `stop` of that mission's Stop, and `dev` of dev's brain's start."""
    rows = [{"arm": a, "cell": "moment2", "mode": None, "back_s": None, "i": i, "seed": 3449001 + i,
             "code": bars.CODE[a], **copy.deepcopy(_row(a, "moment", None, None))}
            for a in ("dev", "branch") for i in range(60)]
    for r in rows[:]:
        at5 = (r["arm"], r["i"]) == (arm, 5)
        for cell, got in (("moment2-began", {}), ("moment2-extra", extra if at5 else TURNED),
                          ("moment2-extra-stop", stop if at5 else STOPPED), ("moment2-dev", dev if at5 else None)):
            if got is not None:
                rows.append({**{k: r[k] for k in ("arm", "mode", "back_s", "i", "seed", "code")}, "cell": cell, **got})
    rows[65].update(new)
    return rows


def test_the_second_count_is_met_by_a_whole_set():
    assert bars.judge_second(_second()) == []


@pytest.mark.parametrize("new", [{"seed": 3448006}, {"seed": 3449007}, {"i": 60, "seed": 3449061}, {"i": 6},
                                 {"arrived_s": 0.2}, {"late_moves": [0.4]}, {"error": "it never moved"},
                                 {"code": "8604c45138ab"}, {"cell": "moment"}, {"arrived_s": "x"}], ids=str)
def test_a_second_count_with_one_thing_wrong_is_missed(new):
    assert bars.judge_second(_second(**new))


def test_a_run_missing_from_the_second_count_is_missed():
    rows = _second()[1:]                                    # its extra start stands in for none
    assert bars.judge_second(rows) == ["dev 0 began, no row"]
    assert bars.judge_second([r for r in rows if (r["arm"], r["i"]) != ("dev", 0)]) == ["dev 0 is there 0 times"]


@pytest.mark.parametrize("extra, dev", [(STOOD, None), ({"broke": "x"}, None), (STOOD, TURNED), (None, None)], ids=str)
def test_an_extra_start_is_a_record_and_never_a_miss(extra, dev):
    assert bars.judge_second(_second(extra, dev)) == []


def test_an_extra_start_that_stands_is_said_and_one_where_dev_moved_is_for_session_management():
    def of(*got, **more):
        said, tell = bars.extras(_second(*got, **more))
        assert set(tell) <= set(said)
        return next(line for line in said if " 5: " in line), len(tell)
    said, tell = bars.extras(_second())
    assert tell == [] and len(said) == 2
    line, told = of(STOOD, STOOD)
    assert "stood there too" in line and not told
    line, told = of(STOOD, TURNED)
    assert "moved from there" in line and told
    for dev in (None, {**TURNED, "from": [1.0, 1.0, 0.0]}, {**TURNED, "start": 409}, {**TURNED, "start": None},
                {"broke": "never came up"}):
        line, told = of(STOOD, dev)
        assert "was not tried from there" in line and told
    line, told = of({**STOOD, "start": None, "error": "ReadTimeout"}, TURNED)          # a start that hangs
    assert "ReadTimeout" in line and told
    line, told = of(STOOD, TURNED, arm="dev")
    assert "moved from there" in line and not told          # dev against dev: said, and not the branch's
    assert of({"broke": "no pose"}) == ("branch 5: NO RECORD of its extra start: ['no pose']", 1)
    assert of(None) == ("branch 5: NO RECORD of its extra start: no row", 1)
    assert of(None, arm="dev") == ("dev 5: NO RECORD of its extra start: no row", 0)


@pytest.mark.parametrize("stop, says", [
    ({**STOPPED, "arrived_s": 0.2}, "the /stop came: 0.2"),
    ({**STOPPED, "arrived_s": None, "late_moves": None}, "the /stop came: None"),
    ({**NOTHING_SENT, "stop": {**NOTHING_SENT["stop"], "code": 503}}, "the /stop came: None"),
    ({**NOTHING_SENT, "stop": {**NOTHING_SENT["stop"], "robot_answered": False}}, "the /stop came: None"),
    ({**NOTHING_SENT, "stop": {**NOTHING_SENT["stop"], "robot_answered": True}}, "the /stop came: None"),
    ({**STOPPED, "late_moves": [0.4]}, "moves after it: [0.4]"), ({"broke": "hung"}, "['hung']"),
    (None, "no row")], ids=str)
def test_the_extra_missions_stop_is_no_bar_and_a_late_one_is_for_session_management(stop, says):
    assert bars.judge_second(_second(stop=stop)) == []
    tell = bars.extras(_second(stop=stop))[1]
    assert len(tell) == 1 and tell[0].startswith("branch 5: ") and says in tell[0]
    said, tell = bars.extras(_second(stop=stop, arm="dev"))
    assert tell == [] and any(says in line for line in said)


def test_a_stop_after_the_extra_missions_own_end_sends_nothing_and_is_only_said():
    said, tell = bars.extras(_second({**TURNED, "ended": True}, stop=NOTHING_SENT))
    assert tell == [] and "branch 5: the extra mission had ended before its Stop, which sent no /stop" in said


def test_a_count_with_no_extra_start_on_record_is_not_passed_over(tmp_path):
    out = tmp_path / "counted2-x.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in _second() if r["cell"] == "moment2"))
    code, said, err = _judge_says(out)
    assert code == 1 and not err and "THE SECOND COUNT:\n  met\n" in said
    assert said.count("for session management") == 120


def test_a_trials_extra_start_hides_none_of_the_counts():
    trial = {**_second()[-1], "i": 5, "seed": 506}
    said, tell = bars.extras([*_second(STOOD, TURNED), trial])
    assert len(tell) == 1 and "branch: 1 rows are not the count's, and left out here" in said


def _judge_says(*files):
    r = subprocess.run([sys.executable, str(HERE / "bars.py"), *map(str, files)], capture_output=True, text=True,
                       timeout=60)
    return r.returncode, r.stdout, r.stderr


def test_the_judge_gives_both_counts_and_mixes_neither(tmp_path):
    second = tmp_path / "counted2-x.jsonl"
    second.write_text("".join(json.dumps(r) + "\n" for r in _second()))
    code, both, err = _judge_says(*ROWS, second)
    assert code == 1 and not err and "THE SECOND COUNT:\n  met\n" in both and "5 misses" in both, both + err
    assert both.split("all nine bars:\n")[1] == _judge_says(*ROWS)[1]
    assert _judge_says(second)[0] == 0
    second.write_text("".join(json.dumps(r) + "\n" for r in _second(STOOD, TURNED)))
    code, out, _err = _judge_says(second)
    assert code == 1 and "OF THE BRANCH'S EXTRA STARTS, for session management: branch 5" in out
    second.write_text(json.dumps({"arm": "dev", "cell": "moment2", "seed": 1}) + "\n")       # a row without a number
    code, out, err = _judge_says(second)
    assert code == 1 and not err and "dev -1 is there 1 times" in out
    assert bars.judge(_set() + _second(error="x")) == [(5, "rows of the second count are among the first's")]


def test_the_second_count_is_made_with_its_own_seeds_code_and_file(harness, monkeypatch, capsys):
    run, main, _code = harness
    jobs = run.jobs_of(run.SETS["moment2"], (), (), run.SECOND_SEED)
    assert [j[4] for j in jobs] == list(bars.SECOND_SEEDS) and [j[3] for j in jobs] == list(range(60))
    with pytest.raises(AssertionError, match="needs --dev"):
        main("--set", "moment2")                            # the branch's code as dev's
    monkeypatch.setattr(run.reads, "code_of", lambda tree: bars.CODE["dev" if tree == "x" else "branch"])
    with pytest.raises(AssertionError, match="--lanes 1"):
        main("--set", "moment2", "--lanes", "2")
    with pytest.raises(AssertionError, match="the count's"):
        main("--cells", "moment2", "--seed", "3449060")
    assert main("--set", "moment2", "--dry-run") == [] and "would make 60 runs" in capsys.readouterr().out
    rows = main("--set", "moment2")                         # no server comes up: each is a miss
    assert [(r["cell"], r["seed"], "error" in r) for r in rows] == [
        row for s in bars.SECOND_SEEDS for row in (("moment2-began", s, False), ("moment2", s, True))]
    assert len(main("--set", "moment2")) == 120             # a miss is not made again
    with pytest.raises(AssertionError, match="files of its own"):
        main("--cells", "moment2", "--seed", "501")         # nor do trials go among them


def test_a_trial_stands_in_for_no_counted_run(harness, monkeypatch):
    run, main, _code = harness
    monkeypatch.setattr(run.reads, "code_of", lambda tree: bars.CODE["dev" if tree == "x" else "branch"])
    assert len(main("--cells", "moment2", "--seed", "501")) == 2
    with pytest.raises(AssertionError, match="files of its own"):
        main("--set", "moment2")


def test_a_run_that_was_killed_is_a_miss_and_not_made_again(harness, monkeypatch):
    run, main, _code = harness
    monkeypatch.setattr(run.reads, "code_of", lambda tree: bars.CODE["dev" if tree == "x" else "branch"])
    made = []

    def killed(*_a):
        made.append(1)
        if len(made) == 3:
            raise KeyboardInterrupt
        raise RuntimeError("no server")
    monkeypatch.setattr(run, "Stack", killed)
    with pytest.raises(KeyboardInterrupt):
        main("--set", "moment2")
    rows = main("--set", "moment2")
    assert len(made) == 60 and [r["i"] for r in rows if r["cell"] == "moment2"] == [0, 1, *range(3, 60)]
    assert "branch 2 began, no row" in bars.judge_second(rows)


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="`leftovers()` reads /proc")
def test_a_counted_part_does_not_start_beside_servers_left_over(harness, monkeypatch, tmp_path):
    run, main, _code = harness
    find = _module("run").leftovers
    (tmp_path / "uvicorn").write_text("import time\nprint('up', flush=True)\ntime.sleep(60)\n")
    left = subprocess.Popen([sys.executable, "uvicorn", "stamped_brain:app"], cwd=tmp_path, stdout=subprocess.PIPE)
    try:
        assert left.stdout.readline() == b"up\n" and left.pid in find()
        monkeypatch.setattr(run, "leftovers", lambda: [left.pid])
        for line in (("--set", "after"), ("--set", "moment2")):
            monkeypatch.setattr(run.reads, "code_of", lambda tree: bars.CODE["dev" if tree == "x" else "branch"])
            with pytest.raises(AssertionError, match=f"still run, pids .{left.pid}"):
                main(*line)
    finally:
        left.kill()
        left.wait()
    assert left.pid not in find()


NO_ANSWER = {"broke": "IndexError('pop from empty list')"}


class MadeStack:
    """A stack with no server: its brain does not answer a Stop."""
    robot, root = "http://127.0.0.1:9", Path("/nonexistent")

    def __init__(self, *_a):
        self.brains, self.news = ["http://127.0.0.1:9"], []

    def new_brain(self, tree):
        self.news.append(tree)
        return self.brains[0]

    def close(self):
        pass


EXTRA, STOP, DEV = "moment2-extra", ("moment2-extra-stop", {"arrived_s": 0.02}), "moment2-dev"


@pytest.mark.parametrize("starts, want", [
    ([TURNED], [(EXTRA, TURNED), STOP]), ([], [(EXTRA, NO_ANSWER)]),
    ([STOOD, TURNED], [(EXTRA, STOOD), STOP, (DEV, TURNED)]), ([STOOD], [(EXTRA, STOOD), STOP, (DEV, NO_ANSWER)]),
    ([STOOD, TURNED, "hangs"], [(EXTRA, STOOD), (STOP[0], {"broke": "RuntimeError('hung')"}), (DEV, TURNED)])],
    ids=("moves", "breaks", "stands", "dev breaks", "its Stop hangs"))
def test_each_part_of_a_run_is_written_before_the_next_and_left_alone_by_it(monkeypatch, starts, want):
    run, starts, noted = _module("run"), list(starts), []
    began, judged = ("moment2-began", {}), ("moment2", {"delay_s": 0.1, **_row("branch", "moment", None, None)})
    hangs = "hangs" in starts

    def started(*_a):
        assert noted == [began, judged, *want[:len(noted) - 2]] and len(noted) > 1      # a kill now loses no miss
        return dict(starts.pop(0))

    def stopped(*_a):
        if len(noted) == 1:
            return _row("branch", "moment", None, None)
        if hangs:
            raise RuntimeError("hung")
        return dict(STOP[1])

    def up(*_a):
        assert noted == [began]
        return MadeStack()
    monkeypatch.setattr(run, "Stack", up)
    monkeypatch.setattr(run, "moving_mission", lambda *_a: 0.1)
    monkeypatch.setattr(run, "moment_stop", stopped)
    monkeypatch.setattr(run, "watched_start", started)
    monkeypatch.setattr(run.gap, "QUIET_S", 0)
    run.moment2_run("a tree", "dev's tree", 1, lambda *row: noted.append(row))
    assert noted == [began, judged, *want]


class Said:
    def __init__(self, code=200, **said):
        self.status_code = code
        self.said = {"x_m": 1.0, "y_m": 2.0, "heading_deg": 90.0, "running": True, "outcome": "running", **said}

    def json(self):
        return self.said


class NoBody(Said):
    def json(self):
        raise ValueError("no JSON")


@pytest.fixture
def watched(monkeypatch):
    """`watched_start()` with its answers made up: one of `polls` for each status asked, the last one again."""
    run = _module("run")
    monkeypatch.setattr(run.httpx, "get", lambda *_a, **_k: Said())
    monkeypatch.setattr(run.gap, "MOVES_S", 0.4)

    def go(start, *polls, turn_s=None):
        stack, polls, t = MadeStack(), list(polls), run.time.time()

        def say(what):
            if isinstance(what, Exception):
                raise what
            return what
        stack.start = lambda _c: say(start)
        c = type("C", (), {"get": lambda *_a, **_k: say(polls.pop(0) if len(polls) > 1 else polls[0])})()
        monkeypatch.setattr(run.gap.old, "json_rows", lambda _p: [
            {"t": t + turn_s, "moving": True}] if turn_s and run.time.time() >= t + turn_s else [])
        return run.watched_start(stack, c)
    return run, go


def test_a_start_with_no_answer_is_a_start_that_stood(watched):
    run, go = watched
    got = go(run.httpx.ReadTimeout("no answer"), Said())
    assert got["first_turn_s"] is None and got["start"] is None and "no answer" in got["error"]


def test_a_refused_start_has_not_ended(watched):
    got = watched[1](Said(409), Said(running=False, outcome="cancelled"))          # of the mission before
    assert (got["start"], got["ended"], got["outcome"], got["first_turn_s"]) == (409, None, None, None)


@pytest.mark.timing
@pytest.mark.parametrize("bad", ["lost", "no body"])
def test_one_status_that_fails_does_not_end_the_watch(watched, bad):
    run, go = watched
    got = go(Said(), run.httpx.RemoteProtocolError("cut") if bad == "lost" else NoBody(), Said(),
             turn_s=0.2)
    assert got["first_turn_s"] == pytest.approx(0.2, abs=0.05) and got["watched_s"] >= 0.4
    assert got["ended"] is False and got["last_turn_s"] == got["watched_s"]


@pytest.mark.timing
def test_a_watch_ends_with_its_mission(watched):
    got = watched[1](Said(), Said(), Said(running=False, outcome="found"))
    assert (got["ended"], got["outcome"]) == (True, "found") and got["watched_s"] < 0.4


@pytest.mark.skipif(not SECOND, reason="bar 5's second count is not made yet")
def test_the_second_count_meets_bar_5():
    rows = bars.read(*SECOND)
    assert bars.judge_second(rows) == [] and bars.extras(rows)[1] == []
