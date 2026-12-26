# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436: no line from 240 to 600 s for the boxed-in rule came out of the design missions, so it stays off."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "evaluations/boxed-in-longer-line-3436"


@pytest.fixture(scope="module")
def scored():
    was, had = list(sys.path), set(sys.modules)
    sys.path.insert(0, str(HERE))
    try:
        spec = importlib.util.spec_from_file_location("bars3436", HERE / "bars3436.py")
        bars = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bars)
        yield bars, bars.m.load("design"), bars.m.load("design-slow-map")
    finally:
        sys.path[:] = was
        for name in ("missions3436", "missions", "bars3436"):
            if name not in had:
                sys.modules.pop(name, None)


def test_every_design_mission_is_there_once(scored):
    bars, design, _ = scored
    starts = json.loads((HERE / "starts.json").read_text())["design"]
    assert sorted((r["i"], r["speed"], r["cm"]) for r in design) == [
        (i, v, cm) for i in range(60) for v in (0.5, 1.2, 2.5) for cm in (5, 20)]
    assert all(r["house"] == starts[r["i"]]["house"] and r["mode"] == "off" and r["set"] == "design" for r in design)


def test_the_design_rows_give_no_line(scored):
    bars, design, _ = scored
    got = bars.choose(design)
    assert got["missions"] == 360 and got["line"] is None and got["M"] == 1070.2
    assert [x[0] for x in got["ten_longest"][:4]] == [1070.2, 268.3, 229.8, 107.7]
    assert len(got["cut_off_by_the_clock"]) == 81
    kept = json.loads((HERE / "choice.json").read_text())
    assert json.loads(json.dumps(got)) == {k: kept[k] for k in got}


def test_every_candidate_would_have_ended_a_mission_that_later_gained(scored):
    bars, design, _ = scored
    assert [len(bars.would_have(design, c)["wrong_ends"]) for c in bars.CANDIDATES] == [2, 1, 1, 1, 1]
    assert sum(r["contacts"] for r in design) == 0


def test_the_choice_takes_the_shortest_line_a_third_over_the_longest(scored):
    bars, *_ = scored

    def row(s):
        return {"house": "h", "i": 0, "speed": 1.2, "cm": 5, "still": [{"s": s, "refused": 10, "at_s": 0.0, "later": True}]}
    assert [bars.choose([row(s)])["line"] for s in (20.0, 180.0, 181.0, 268.3, 450.0, 451.0)] == [240, 240, 300, 360, 600, None]


def test_the_map_shortcut_changed_no_row(scored):
    bars, design, slow = scored
    pairs = bars.twins(design, slow, "slow_map")
    assert len(pairs) == 12
    assert not any(bars.differ(a, b) or a["still"] != b["still"] for a, b in pairs)
