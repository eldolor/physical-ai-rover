# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.70.S6: who answers a room-label ask (S2 amendment 2): few-shot CLIP,
then the local VLM, then -- after enough unable asks in one space -- the
cloud. The chain is tested with injected tiers; the numbers R1-R3 measured
are pinned from the committed records in `evaluations/survey-370/`."""

import json
from pathlib import Path

import numpy as np
import pytest

from brain.room_labels import (FewShotRooms, RoomLabeller, TieredRoomSource, UNABLE,
                               UNCLEAR)
from tests.test_survey import _pose, _two_rooms

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "survey-370"


def _vec(*v):
    return np.array(v, dtype=float)


# ---------- tier 1 ----------

def test_few_shot_needs_two_rooms_and_a_margin():
    s = FewShotRooms(accept=0.5, margin=0.1)
    assert s.answer(_vec(1, 0)) is None                      # nothing known
    s.add("den", _vec(1, 0))
    assert s.answer(_vec(1, 0)) is None                      # one room has no runner-up
    s.add("kitchen", _vec(0, 1))
    assert s.answer(_vec(1, 0.1)) == "den"
    assert s.answer(_vec(1, 1)) is None                      # a tie is not an answer


def test_few_shot_accept_floor_and_example_cap():
    s = FewShotRooms(accept=0.99, margin=0.0, max_examples=2)
    s.add("den", _vec(1, 0))
    s.add("kitchen", _vec(0, 1))
    assert s.answer(_vec(1, 0.5)) is None                    # best cosine 0.89 < accept
    for k in range(5):
        s.add("den", _vec(1, 0.01 * k))
    assert len(s.examples["den"]) == 2                       # the oldest dropped first
    s.add("unclear", _vec(1, 1))
    s.add("", _vec(1, 1))
    assert set(s.examples) == {"den", "kitchen"}


# ---------- the chain ----------

def _source(cloud_names, local=None):
    asked = []

    def cloud(frame):
        asked.append(frame)
        return cloud_names.pop(0)

    return TieredRoomSource(lambda f: f["v"], cloud, local,
                            store=FewShotRooms(accept=0.5, margin=0.1)), asked


def test_the_cloud_is_asked_only_on_escalate_and_teaches_tier_one():
    src, asked = _source(["den", "kitchen"])
    assert src.ask({"v": _vec(1, 0)}) == (UNABLE, None)
    assert asked == [] and not src.cloud_sent
    assert src.ask({"v": _vec(1, 0)}, escalate=True) == ("den", "cloud")
    assert src.cloud_sent
    assert src.ask({"v": _vec(0, 1)}, escalate=True) == ("kitchen", "cloud")
    # Two rooms known: the next frames are answered without a call.
    assert src.ask({"v": _vec(1, 0.05)}, escalate=True) == ("den", "clip")
    assert not src.cloud_sent and len(asked) == 2
    assert src.tally["clip"] == 1 and src.tally["cloud"] == 2


def test_a_local_answer_counts_only_at_its_threshold_and_teaches():
    src, asked = _source([])
    src.local_fn = lambda f: f["local"]
    assert src.ask({"v": _vec(1, 0), "local": ("den", 0.79)}) == (UNABLE, None)
    assert src.ask({"v": _vec(1, 0), "local": ("den", 0.8)}) == ("den", "local")
    assert src.store.examples["den"]                          # it became an example
    assert src.ask({"v": _vec(1, 0), "local": None}) == (UNABLE, None)   # a down VLM is unable
    assert asked == []


def test_a_clip_answer_teaches_nothing():
    src, _ = _source([])
    src.store.add("den", _vec(1, 0))
    src.store.add("kitchen", _vec(0, 1))
    src.ask({"v": _vec(1, 0.05)})
    assert len(src.store.examples["den"]) == 1


# ---------- in the labeller ----------

def _lab(src, **kw):
    lab = RoomLabeller(src, mode="spacing", spacing_m=0.5, **kw)
    return lab


def test_the_cloud_is_due_on_the_third_ask_in_one_space_and_only_it_is_counted():
    src, asked = _source(["den"], local=lambda f: None)       # a tier 2, down: the wait applies
    lab = _lab(src)
    m = _two_rooms()
    got = [lab.observe(m, _pose(x, 1.6), lambda: {"v": _vec(1, 0)}) for x in (0.6, 1.4, 2.2)]
    assert got == [UNCLEAR, UNCLEAR, "den"]
    assert lab.calls == 1 and lab.asks == 3 and lab.unable_asks == 2
    assert len(asked) == 1
    st = lab.status()
    assert st["label_calls"] == 1 and st["asks"] == 3 and st["unable_asks"] == 2


def test_a_tier_one_answer_is_not_a_paid_call():
    src, asked = _source([])
    src.store.add("den", _vec(1, 0))
    src.store.add("kitchen", _vec(0, 1))
    lab = _lab(src)
    assert lab.observe(_two_rooms(), _pose(0.6, 1.6), lambda: {"v": _vec(1, 0.02)}) == "den"
    assert lab.calls == 0 and lab.asks == 1 and asked == []


def test_unable_asks_in_two_rooms_do_not_add_up():
    src, asked = _source(["den"], local=lambda f: None)
    lab = _lab(src)
    m = _two_rooms()
    for x in (0.6, 1.4):
        lab.observe(m, _pose(x, 1.6), lambda: {"v": _vec(1, 0)})
    lab.observe(m, _pose(4.4, 1.6), lambda: {"v": _vec(1, 0)})     # the other room
    assert asked == [] and lab.calls == 0 and lab._unable_run == 1


def test_a_failed_cloud_call_is_counted_and_backs_off():
    def boom(frame):
        raise RuntimeError("503")

    src = TieredRoomSource(lambda f: f["v"], boom, store=FewShotRooms())
    lab = _lab(src, max_calls=5)
    lab.local_max_unable = 0
    with pytest.raises(RuntimeError):
        lab.observe(_two_rooms(), _pose(0.6, 1.6), lambda: {"v": _vec(1, 0)})
    assert lab.calls == 1                                     # sent: it may be billed
    assert lab.observe(_two_rooms(), _pose(1.4, 1.6), lambda: {"v": _vec(1, 0)}) is None   # backing off


def test_a_tiered_source_needs_spacing_mode_and_min_rooms_is_clamped():
    src, _ = _source([])
    with pytest.raises(ValueError):
        RoomLabeller(src, mode="rooms")
    assert FewShotRooms(min_rooms=0).answer(_vec(1, 0)) is None     # empty store: no IndexError


def test_a_plain_label_fn_is_unchanged():
    lab = RoomLabeller(lambda f: "den", mode="rooms")
    assert lab.observe(_two_rooms(), _pose(1.5, 1.6), dict) == "den"
    assert lab.calls == 1 and lab.asks == 0


# ---------- 3.70.S7: amendment 3 ----------

def _left_room_names(lab, m):
    """The names the layer gives the left room's floor (x 0.1-2.9 m)."""
    layer = lab.layer(m)
    got = set()
    for j in range(1, 31):
        for i in range(1, 30):
            k = layer["cells"][j * m["width"] + i]
            got.add(layer["names"][k] if k >= 0 else None)
    return got


def test_s7_an_unable_ask_is_retried_from_another_viewpoint_and_superseded():
    # Default spacing (2 m): under S6's rule the `unclear` seed at 0.6 m held
    # the room and no second ask came (D1); under S7 the next ask waits only
    # ROOM_RETRY_M (0.5 m), the third pays, and its answer takes the room.
    # (The wait exists only with a tier 2: S7 amendment 1.)
    src, asked = _source(["den"], local=lambda f: None)
    lab = RoomLabeller(src, mode="spacing")
    m = _two_rooms()
    got = [lab.observe(m, _pose(x, 1.6), lambda: {"v": _vec(1, 0)}) for x in (0.6, 0.8, 1.2, 1.8)]
    assert got == [UNCLEAR, None, UNCLEAR, "den"]
    assert lab.calls == 1 and lab.asks == 3 and len(asked) == 1
    assert [s[2] for s in lab.seeds] == ["den"]               # the unable seeds superseded
    assert _left_room_names(lab, m) == {"den"}


def test_s6_rule_is_kept_as_measured():
    src, asked = _source(["den"])                             # no tier 2: S6 waited anyway
    lab = RoomLabeller(src, mode="spacing")
    lab.tier_rule = "s6"
    m = _two_rooms()
    got = [lab.observe(m, _pose(x, 1.6), lambda: {"v": _vec(1, 0)}) for x in (0.6, 1.2, 1.8)]
    assert got == [UNCLEAR, None, None] and asked == []      # the unclear seed holds 2 m


def test_s7_a_local_answer_against_the_space_goes_to_the_cloud():
    src, asked = _source(["den"])
    src.store.add("den", _vec(1, 0))
    src.store.add("kitchen", _vec(0, 1))
    lab = RoomLabeller(src, mode="spacing")
    m = _two_rooms()
    # Tier 1 is wrong first (kitchen in the left room); 2.1 m on, it says den:
    # that disagrees with the space, so the cloud settles it, and the wrong
    # local seed goes.
    assert lab.observe(m, _pose(0.6, 1.6), lambda: {"v": _vec(0, 1)}) == "kitchen"
    assert lab.calls == 0
    assert lab.observe(m, _pose(2.7, 1.6), lambda: {"v": _vec(1, 0)}) == "den"
    assert lab.calls == 1 and len(asked) == 1 and src.tally["conflict"] == 1
    assert [s[2] for s in lab.seeds] == ["den"]
    assert _left_room_names(lab, m) == {"den"}


def test_s7_an_agreeing_answer_is_free_and_a_cloud_seed_is_never_dropped():
    src, asked = _source(["den", "kitchen"])
    lab = RoomLabeller(src, mode="spacing")
    lab.local_max_unable = 0
    m = _two_rooms()
    assert lab.observe(m, _pose(0.6, 1.6), lambda: {"v": _vec(1, 0)}) == "den"      # cloud
    assert lab.observe(m, _pose(4.4, 1.6), lambda: {"v": _vec(0, 1)}) == "kitchen"  # cloud
    # Two rooms known: tier 1 answers den in the den, free.
    assert lab.observe(m, _pose(2.7, 1.6), lambda: {"v": _vec(1, 0.05)}) == "den"
    assert lab.calls == 2 and len(asked) == 2
    assert [s[2] for s in lab.seeds] == ["den", "kitchen", "den"]


def test_s7_without_a_tier_two_the_cloud_is_due_on_the_first_unable_ask():
    src, asked = _source(["den"])
    lab = RoomLabeller(src, mode="spacing")
    assert lab.observe(_two_rooms(), _pose(0.6, 1.6), lambda: {"v": _vec(1, 0)}) == "den"
    assert lab.calls == 1 and lab.asks == 1 and lab.unable_asks == 0


def test_s7_a_settled_conflict_drops_only_the_seed_it_overruled():
    # Two local answers that disagree share a cut room only after a re-cut
    # merged two rooms (the conflict rule stops it otherwise): the state is
    # built by hand. The cloud overrules the nearer one only (A2).
    src, asked = _source(["den"])
    src.store.add("den", _vec(1, 0))
    src.store.add("kitchen", _vec(0, 1))
    lab = RoomLabeller(src, mode="spacing", spacing_m=0.5)
    m = _two_rooms()
    for x, name in ((0.4, "study"), (2.0, "kitchen")):
        lab._local_ids.add(id(lab._add_seed(x, 1.6, name)))
    assert lab.observe(m, _pose(2.7, 1.6), lambda: {"v": _vec(1, 0)}) == "den"       # held kitchen: cloud
    assert lab.calls == 1 and len(asked) == 1 and src.tally["conflict"] == 1
    assert [s[2] for s in lab.seeds] == ["study", "den"]


def test_an_unknown_tier_rule_is_refused():
    src, _ = _source([])
    lab = RoomLabeller(src, mode="spacing")
    lab.tier_rule = "S7"
    with pytest.raises(ValueError):
        lab.observe(_two_rooms(), _pose(0.6, 1.6), lambda: {"v": _vec(1, 0)})


def test_the_source_held_rule_covers_the_local_tier():
    src, asked = _source(["den"])
    src.local_fn = lambda f: ("kitchen", 0.9)
    assert src.ask({"v": _vec(1, 0)}, held="den") == ("den", "cloud")
    assert src.conflicted and src.cloud_sent and len(asked) == 1
    assert "kitchen" not in src.store.examples                # a refused answer teaches nothing
    src.local_fn = lambda f: ("den", 0.9)
    assert src.ask({"v": _vec(1, 0)}, held="den") == ("den", "local")
    assert not src.conflicted


# ---------- the measured numbers (R1-R3), pinned from the records ----------

def test_r1_and_r2_as_measured():
    d = json.loads((EVAL / "s6-r1r2.json").read_text())
    a, b = d["A_cold"]["pooled"], d["B_seeded"]["pooled"]
    assert (a["asks"], b["asks"]) == (189, 189)
    assert round(a["accuracy"], 3) == 0.907 and round(b["accuracy"], 3) == 0.921
    assert d["R1"]["met"] is True
    assert round(a["cloud_share"], 3) == 0.286 and b["cloud_share"] == 0.0
    assert d["R2"]["met"] is False                            # FAILED: 28.6% against <= 20%


def _sweep(name):
    rows = [json.loads(line) for line in (EVAL / name).read_text().splitlines() if line.startswith("{")]
    calls = sorted(r["label_calls"] for r in rows)
    mid = len(calls) // 2
    median = calls[mid] if len(calls) % 2 else (calls[mid - 1] + calls[mid]) / 2
    ok = sum(len(r["per_room"]) - len(r["rooms_below_95"]) for r in rows)
    return len(rows), median, ok, sum(len(r["per_room"]) for r in rows)


def test_r3_as_measured_failed_on_labels():
    # Amendment 1's baselines: 29 / 46 of 90 (houses), 17.5 / 358 of 505 (ProcTHOR).
    n, med, ok, tot = _sweep("sweep-houses_tiers-space.jsonl")
    assert (n, med, ok, tot) == (9, 0, 1, 90)
    n, med, ok, tot = _sweep("sweep-procthor_tiers-space.jsonl")
    assert (n, med, ok, tot) == (100, 1.0, 3, 505)
    # Calls fall past the bar, labels fall far below it: R3 FAILED.
    assert ok < 358
    # The reported variants: the cloud on the first unable ask.
    assert _sweep("sweep-houses_tiers-unable0.jsonl")[1:3] == (15, 37)
    assert _sweep("sweep-procthor_tiers-unable0.jsonl")[1:3] == (7.0, 277)


# ---------- 3.70.S7, pinned from the records ----------

def _sweep_kind(name, kind=None):
    rows = [json.loads(line) for line in (EVAL / name).read_text().splitlines()
            if line.startswith("{")]
    rows = [r for r in rows if r.get("survey") == kind]
    calls = sorted(r["label_calls"] for r in rows)
    mid = len(calls) // 2
    median = calls[mid] if len(calls) % 2 else (calls[mid - 1] + calls[mid]) / 2
    ok = sum(len(r["per_room"]) - len(r["rooms_below_95"]) for r in rows)
    return (len(rows), median, ok, sum(len(r["per_room"]) for r in rows),
            sum(r["wrong_deep"] for r in rows))


def test_s7_run2_as_measured_failed_on_labels():
    # Bars: L1 >= 46 / 358, L2 <= 605 / 2291, C1 <= 17.4 / 10.5, W <= 11.6 / 7.0.
    assert _sweep_kind("sweep-houses_s7a1.jsonl", "cold") == (9, 22, 42, 90, 733)
    assert _sweep_kind("sweep-houses_s7a1.jsonl", "warm") == (9, 10, 42, 90, 773)
    assert _sweep_kind("sweep-procthor_s7a1.jsonl", "cold") == (100, 8.0, 341, 505, 3045)
    assert _sweep_kind("sweep-procthor_s7a1.jsonl", "warm") == (100, 4.0, 328, 505, 4239)


def test_s7_reported_runs_as_measured():
    assert _sweep_kind("sweep-houses_s7-run1.jsonl", "cold")[1:] == (6, 15, 90, 723)
    assert _sweep_kind("sweep-procthor_s7-run1.jsonl", "cold")[1:] == (4.0, 194, 505, 4533)
    assert _sweep_kind("sweep-houses_s7-control-s6.jsonl")[1:] == (0, 1, 90, 96)
    assert _sweep_kind("sweep-procthor_s7-control-s6.jsonl")[1:] == (1.0, 4, 505, 865)
    assert _sweep_kind("sweep-houses_s7a1-pessimistic.jsonl")[1:] == (15, 24, 90, 1932)
    assert _sweep_kind("sweep-procthor_s7a1-pessimistic.jsonl")[1:] == (8.0, 255, 505, 11749)
