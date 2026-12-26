"""3.175.A's recorded sweep, pinned: the scorer over the committed rows gives
the numbers and verdicts the plan file records (CLAUDE.md 7.3). The sweep
itself takes ~15 min on four workers and is not re-run here."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "memory_moved_3175", ROOT / "evaluations/memory-moved-3175/sweep.py")
sweep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sweep)


def test_recorded_sweep_scores_as_the_plan_records():
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (24, 23, True)
    assert round(s["A2"]["p90_s"], 1) == 506.9 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (30, False)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (27, 717.9, 762.0, True)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["met"]) == (47, 23, 0, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["met"]) == (0, 0, True)


def test_b_dev_scores_as_the_plan_records():
    """3.175.B B-dev: `dev` as it is, the map carried (amendment B0)."""
    assert sweep.trials_hash() == "fe61b6cf72157245"
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-b-dev.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (21, 23, False)
    assert round(s["A2"]["p90_s"], 1) == 574.0 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (41, False)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (20, 640.6, 762.0, False)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"], s["A5"]["met"]) == (28, 23, 19, 908.8, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["capped"], s["A7"]["met"]) == (0, 0, 0, True)


def test_b_fix_scores_as_the_plan_records():
    """3.175.B B-fix: stale at one empty look, recalls newest first (B1)."""
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-b-fix.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (21, 23, False)
    assert round(s["A2"]["p90_s"], 1) == 573.5 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (23, False)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (19, 640.6, 762.0, False)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"], s["A5"]["met"]) == (28, 23, 19, 908.8, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["capped"], s["A7"]["met"]) == (0, 0, 0, True)


def test_e_scores_as_the_plan_records():
    """3.175.E: an aborted recall goes again once, from another point."""
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-e.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (17, 23, False)
    assert round(s["A2"]["p90_s"], 1) == 574.2 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (30, False)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (14, 640.6, 762.0, False)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"], s["A5"]["met"]) == (28, 23, 19, 908.8, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["capped"], s["A7"]["met"]) == (0, 0, 0, True)


def test_f_scores_as_the_plan_records():
    """3.175.F: an aborted recall counts as a miss for the stale rule."""
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-f.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (20, 23, False)
    assert round(s["A2"]["p90_s"], 1) == 550.1 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (0, True)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (17, 683.8, 762.0, False)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"], s["A5"]["met"]) == (28, 23, 19, 908.8, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["capped"], s["A7"]["met"]) == (0, 0, 0, True)
    rows = [json.loads(line) for line in open(ROOT / "evaluations/memory-moved-3175/rows-f.jsonl")]
    by = {}
    for r in rows:
        by.setdefault(r["trial"], {})[r["mission"]] = r
    seed_found = [v for v in by.values() if v["seed"]["outcome"] == "found"]
    risk = [v for v in seed_found if v["fresh"]["abort_misses"] and not v["fresh"]["p0_reported"]]
    assert (len(seed_found), sum(v["fresh"]["outcome"] == "found" for v in seed_found), len(risk)) == (23, 12, 11)


def test_i_scores_as_the_plan_records():
    """3.175.I: a history per place; a recall that does not arrive is a cost
    on the recall order, not a miss. I1 and I4 FAILED, as recorded."""
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-i.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"], s["A1"]["met"]) == (23, 35, False)
    assert round(s["A2"]["p90_s"], 1) == 1025.9 and not s["A2"]["met"]
    assert (s["A3"]["recalled_old_again"], s["A3"]["met"]) == (15, False)
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"], s["A4"]["cold_median_s"],
            s["A4"]["met"]) == (26, 1088.45, 779.75, False)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"], s["A5"]["met"]) == (43, 48, 36, 891.0, False)
    assert s["A6"]["found_when_gone"] == 0 and s["A6"]["met"]
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"], s["A7"]["capped"], s["A7"]["met"]) == (0, 0, 0, True)
    rows = [json.loads(line) for line in open(ROOT / "evaluations/memory-moved-3175/rows-i.jsonl")]
    by = {}
    for r in rows:
        by.setdefault(r["trial"], {})[r["mission"]] = r
    seed_found = [v for v in by.values() if v["seed"]["outcome"] == "found"]
    risk = [v for v in seed_found if v["fresh"]["not_reached"] and not v["fresh"]["p0_recallable"]]
    marked = [v for v in seed_found if v["fresh"]["not_reached"]]
    assert (len(seed_found), sum(v["fresh"]["outcome"] == "found" for v in seed_found),
            len(marked), len(risk)) == (48, 36, 28, 0)


def test_i_control_scores_as_the_plan_records():
    """3.175.I's same-base control: the sweep on dev 15ebf960e, nothing of
    3.175.I in it. The base had moved since B-fix (seed found 48, cold 35)."""
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-i-dev.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"]) == (25, 35)
    assert round(s["A2"]["p90_s"], 1) == 966.8
    assert s["A3"]["recalled_old_again"] == 22
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"]) == (26, 832.6)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"]) == (43, 48, 36)
    assert s["A6"]["found_when_gone"] == 0
    assert (s["A7"]["wrong_found"], s["A7"]["contacts"]) == (0, 0)
    i = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-i.jsonl")
    assert set(i["A3"]["trials"]) < set(s["A3"]["trials"])


def _j_rows(name):
    by = {}
    for r in (json.loads(line) for line in open(ROOT / f"evaluations/memory-moved-3175/{name}")):
        by.setdefault(r["trial"], {})[r["mission"]] = r
    return by


def test_j_control_scores_as_the_plan_records():
    """3.175.J's control C: dev 4f0a4a6bc with the sweep's time between
    missions (dev ignores it); the same 75 trials and their gaps."""
    assert sweep.trials_hash() == "fe61b6cf72157245"
    assert sweep.gaps_hash() == "fdfbf0287e76f22f"
    s = sweep.score(ROOT / "evaluations/memory-moved-3175/rows-j-c.jsonl")
    assert (s["trials"], s["moved"], s["gone"]) == (75, 56, 19)
    assert (s["A1"]["stale_found"], s["A1"]["cold_found"]) == (25, 35)
    assert round(s["A2"]["p90_s"], 1) == 966.8
    assert s["A3"]["recalled_old_again"] == 22
    assert (s["A4"]["after_found"], s["A4"]["after_median_s"]) == (26, 832.6)
    assert (s["A5"]["fresh_found"], s["A5"]["seed_found"], s["A5"]["first_recall"],
            s["A5"]["fresh_median_s"]) == (43, 48, 36, 890.7)
    assert (s["A6"]["found_when_gone"], s["A7"]["wrong_found"], s["A7"]["contacts"]) == (0, 0, 0)
    assert {r["fade"] for v in _j_rows("rows-j-c.jsonl").values() for r in v.values()} == {False}


def test_j_scores_as_the_plan_records():
    """3.175.J: the fade with the simulator's placeholders. J1 and J5 met;
    J2, J3 and J4 FAILED, as recorded; the fade not shipped."""
    j = sweep.score_j(ROOT / "evaluations/memory-moved-3175/rows-j.jsonl",
                      ROOT / "evaluations/memory-moved-3175/rows-j-c.jsonl")
    assert (j["J1"]["rows"], j["J1"]["bad"], j["J1"]["context_later_recall"]) == (114, [], [])
    assert (j["J2"]["A3"], j["J2"]["met"]) == (9, False)
    assert (j["J3"]["fresh_found"], j["J3"]["fresh_median_s"], j["J3"]["met"]) == (38, 1016.9, False)
    assert (j["J4"]["stale_found"], j["J4"]["after_found"], round(j["J4"]["p90_s"], 1),
            j["J4"]["met"]) == (25, 25, 895.3, False)
    assert j["J5"]["met"] and "I3" not in j


def test_ji_scores_as_the_plan_records():
    """3.175.J's JI: the fade plus 3.175.I's rule. J1, J5 and I3 met; J2,
    J3 and J4 FAILED; I's rule not shipped."""
    j = sweep.score_j(ROOT / "evaluations/memory-moved-3175/rows-j-ji.jsonl",
                      ROOT / "evaluations/memory-moved-3175/rows-j-c.jsonl")
    assert (j["J1"]["rows"], j["J1"]["bad"]) == (114, [])
    assert (j["J2"]["A3"], j["J2"]["met"]) == (6, False)
    assert (j["J3"]["fresh_found"], j["J3"]["fresh_median_s"], j["J3"]["met"]) == (38, 1016.9, False)
    assert (j["J4"]["stale_found"], j["J4"]["after_found"], round(j["J4"]["p90_s"], 1),
            j["J4"]["met"]) == (24, 28, 925.0, False)
    assert j["J5"]["met"] and (j["I3"]["risk"], j["I3"]["of"]) == (0, 48)
    c, a, ji = _j_rows("rows-j-c.jsonl"), _j_rows("rows-j.jsonl"), _j_rows("rows-j-ji.jsonl")
    old = lambda by: {k for k, v in by.items() if v["after"]["recalled_old"]}  # noqa: E731
    assert old(ji) < old(a) < old(c)
