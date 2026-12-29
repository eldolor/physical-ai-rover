# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_thread_pool_3453.py

`PLAN-ros-alignment.md` 3.453: one twin and one brain do not use up the robot server's thread
pool while the ROS bridge hangs. Pins the count's numbers (`evaluations/thread-pool-3453/rows.jsonl`,
simulator, stub bridge, cloud container) as its judge reads them, the missed bar 1 included, and the
pool's size, which every one of them rests on.
"""

import importlib.util
import json
import math
from pathlib import Path

import anyio
import anyio.to_thread
import pytest

HERE = Path(__file__).resolve().parents[1] / "evaluations/thread-pool-3453"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_3453_test", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pool():
    return _load("pool")


@pytest.fixture(scope="module")
def rows():
    return [json.loads(line) for line in (HERE / "rows.jsonl").read_text().splitlines()]


@pytest.fixture(scope="module")
def judged(pool, rows):
    return pool.judge(rows)


def test_the_judge_still_catches_its_made_up_bad_rows():
    assert _load("judge_check").main() is False


def test_the_pool_is_still_the_size_the_count_ran_with(judged):
    """Nothing in the repo sets it, so an anyio upgrade could: then the section's margin is stale."""
    async def size():
        return anyio.to_thread.current_default_thread_limiter().total_tokens
    assert anyio.run(size) == judged[1]["size"] == 40


def test_bar_1_is_missed_and_the_others_pass(judged, rows):
    miss, _ = judged
    assert [n for n, m in miss.items() if m] == [1]
    assert len(rows) == 173 and sum(not r["voided"] for r in rows) == 145
    assert {r["voided"] for r in rows} == {None, "nothing drove at the tap"}


def test_a_hung_bridge_leaves_most_of_the_pool_free(judged, rows):
    _, found = judged
    assert (found["fills"], found["most in use, one twin and one brain"], found["with a tapping person"]) == ("no", 7, 10)
    hung = [r for r in rows if r["cell"] in ("hang", "hang-place", "hang-goal", "slow", "hang@ros", "hang-long")]
    assert len(hung) == 52
    assert max(r["used_max"] for r in hung) == 7
    assert max(r["answer_ms"] for r in hung) == 35.2
    assert max(r["wheels_ms"] for r in hung) == 21.4


def test_a_trickling_bridge_fills_it_and_the_stop_gets_no_answer(judged):
    _, found = judged
    assert found["drip fills at s"] == [121.6, 121.5]
    assert found["drip-long"]["answer_ms"] == [math.inf, math.inf]
    assert found["STOP with no answer (inf below)"] == ["drip-long 0: no answer", "drip-long 1: no answer"]


@pytest.mark.parametrize("cell, browser, wheels", [
    ("hang-taps", 727.9, 2476.1), ("hang-taps@ros", 2419.7, 3047.8), ("hang-tap1", 11.1, 1072.7), ("hang-tap1@ros", 4.4, 1085.1)])
def test_a_tap_before_the_stop_moves_the_robot_after_it(judged, cell, browser, wheels):
    """What the code did on December 29, 2026. The fix has a row of its own; these are the rows it starts from."""
    _, found = judged
    assert found[cell]["in the browser, tap to server, ms"][1] == browser
    assert found[cell]["wheels_ms"][1] == wheels
    assert sum(x.startswith(cell + " ") for x in found["calls for a fix row"]) == 10


def test_the_refuse_cell_never_refused(rows):
    """Its bars pass, and its rows are healthy ones: the page read the pose from the bridge as often and
    as fast. Never quote them for a bridge that refuses."""
    def pose(cell):
        got = [r["routes"]["page GET /world/pose"] for r in rows if r["cell"] == cell and not r["voided"]]
        return min(rate for rate, _held in got), max(held for _rate, held in got)
    for cell in ("refuse", "healthy"):
        rate, held = pose(cell)
        assert rate >= 1.4 and held < 0.1
    assert pose("hang")[1] > 2.0
