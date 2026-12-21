# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.377.A: the split of a local VLM round trip into queue wait and own time
(`evaluations/ve-p90-3377/split.py`), and its reading of 3.136.B's windows."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "evaluations/ve-p90-3377"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ve3377_{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sp = _load("split")


def test_wait_is_the_rest_of_the_call_already_out():
    # Out before us and ended inside our call: we waited for it.
    assert sp.split([(10.0, 11.7)], [(9.8, 10.5)]) == [(pytest.approx(0.5), pytest.approx(1.2))]
    # Started after us, or ended before us, or outlived us: no wait.
    for other in ((10.2, 11.0), (9.0, 9.9), (9.8, 12.0)):
        assert sp.split([(10.0, 11.0)], [other])[0][0] == 0.0


def test_lay_back_recovers_a_planted_queue():
    """Bench calls of 1.0 s own time, every other one behind a mission call;
    the bench's own stamps are lost, only its durations and the end kept."""
    t, ms, others = 100.0, [], []
    for i in range(40):
        w = 0.4 if i % 2 else 0.0
        if w:
            others.append((t - 0.1, t + w))
        ms.append(1000 * (w + 1.0))
        t += w + 1.0 + sp.GAP_S
    _, gap, iv = sp.lay_back(ms, t - sp.GAP_S + 0.2, others)
    got = sp.summary(sp.split(iv, others))
    assert gap == pytest.approx(0.2)
    assert got["waited"] == 20
    assert got["wait_p90"] == pytest.approx(0.4, abs=0.01)
    assert got["own_p90"] == pytest.approx(1.0, abs=0.01)


def test_telemetry_skips_failed_reads_and_keeps_the_lowest_cap():
    rows = [{"t": 1, "gpu_hz": [None, None], "temps": None, "mem_mb": None},
            {"t": 2, "gpu_hz": [612e6, 612e6], "temps": {"tj-thermal": 60000}, "mem_mb": 700},
            {"t": 3, "gpu_hz": [510e6, 510e6], "temps": {"tj-thermal": None}, "mem_mb": 650},
            {"t": 9, "gpu_hz": [306e6, 306e6], "temps": {"tj-thermal": 90000}, "mem_mb": 1}]
    assert sp.telemetry(rows, [(0, 5)]) == {
        "tele_n": 3, "gpu_n": 2, "gpu_below_cap": 0, "gpu_cap_mhz": 510.0,
        "tj_max_c": 60.0, "mem_min_mb": 650}


def test_a_window_the_guard_voided_is_never_scored(tmp_path, capsys):
    run = _load("run")
    (tmp_path / "board").mkdir()
    (tmp_path / "board/guard.log").write_text("1 min 55 MB\n2 VOID: 50 MB, killing\n3 min 40 MB\n")
    rec = {"cmd_exit": 0, "left_as_found": True}
    assert run.finish("steady", tmp_path, rec) == 1
    got = json.loads((tmp_path / "summary.json").read_text())
    assert got["void"] and "P8" not in got
    # A command that failed, or files that are missing: a summary, not a traceback.
    (tmp_path / "board/guard.log").unlink()
    assert run.finish("arms", tmp_path, rec | {"cmd_exit": 2}) == 1
    assert run.finish("arms", tmp_path, rec) == 1
    assert json.loads((tmp_path / "summary.json").read_text())["void"]


def test_pct_is_nearest_rank_and_survives_nothing():
    assert sp.pct(range(1, 11), 90) == 9
    assert sp.pct([], 90) != sp.pct([], 90)


def test_the_recorded_windows_say_queue_first():
    """What 3.377.A reads off 3.136.B on JetPack 6.2.1: every window's own
    time is under P8's 1.5 s and its round trip is over it."""
    rec = json.loads((HERE / "records-621.json").read_text())
    assert {"run6-20261125-0810", "run9-20261212-0901"} <= set(rec)
    for r in rec.values():
        assert r["n"] == 299 and r["gpu_below_cap"] == 0
        assert r["round_p90"] > 1.9 and r["own_p90"] < 1.5


def test_the_arms_turn_and_cover_every_frame():
    src = (HERE / "arms.py").read_text()
    # arms.py imports the service; its two pure helpers are read alone.
    ns: dict = {}
    for name in ("blocks", "order"):
        body = re.search(rf"^def {name}\(.*?(?=^\S)", src, re.S | re.M).group(0)
        exec("BLOCKS = 3\nARMS = ('quiet', 'perc', 'queue', 'both')\n" + body, ns)  # noqa: S102
    assert [i for b in ns["blocks"](299) for i in b] == list(range(299))
    assert len({tuple(ns["order"](b)) for b in range(3)}) == 3


def test_the_board_arms_records_give_the_recorded_numbers():
    """3.377.A's result (Jetson, 15 W, 2026-12-21), scored again from its
    records: the queue and perception's share of the GPU, and the bars they
    were judged by."""
    got = _load("run").score_arms(HERE / "board/arms-20261221-1022/board")
    arms = got["arms"]
    assert {a: arms[a]["round_p90"] for a in arms} == {
        "quiet": 0.956, "perc": 1.2, "queue": 1.436, "both": 1.783}
    assert all(a["n"] == 299 and not a["flips"] and not a["unanswered"] and not a["gpu_below_cap"]
               for a in arms.values())
    # H1 and H2 hold; H5 does not.
    assert arms["queue"]["round_p90"] - arms["quiet"]["round_p90"] >= 0.30
    assert arms["queue"]["wait_p50"] >= 0.8 * (arms["queue"]["round_p50"] - arms["quiet"]["round_p50"])
    assert arms["perc"]["own_p90"] >= 1.15 * arms["quiet"]["own_p90"]
    assert got["phases"]["quiet 640x480"]["encoder_share_p50"] < 0.5
