# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.383.A: the harness for nine local VLMs against VE.

The step names two bugs to re-introduce and watch counted: a reply that does
not parse (scored 0, a NO, never a dropped frame) and a label flip from the
blind check (applied to every model alike). The rest pins the rules written
before any run: the gate and form on D, C1, the paired C2 with whole-walk
resampling at seed 3383 and 99%, and C3's local order. No frame and no model
is needed: frame sets are built in tmp_path, and VE's records are the repo's.
"""

import importlib
import json
import math
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "evaluations" / "local-vlm-3383"
sys.path.insert(0, str(HERE))
H = importlib.import_module("harness3383")
F = importlib.import_module("forms3383")
L = importlib.import_module("label_check")


def fr(walk, i, visible, target="blue bottle", truth=None):
    return H.Frame(f"{walk}/frame-{i:04d}.jpg", walk, Path("/nonexistent"), target,
                   visible, False, truth)


def ans(score, parsed=True):
    return {"score": score, "parsed": parsed}


def step(token, alts):
    return {"token": token, "logprob": math.log(dict(alts).get(token, 1e-9)),
            "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in alts]}


# ---------------------------------------------------------------------------
# A parse failure is scored 0 and counted
# ---------------------------------------------------------------------------

def test_reply_that_does_not_parse_scores_zero():
    assert F.score_text(F.FORMS["box"], "I can see a blue bottle near the door.") == (0.0, False, None)
    assert F.score_text(F.FORMS["box"], "[]") == (0.0, True, None)
    s, ok, box = F.score_text(F.FORMS["box"], '```json\n[{"bbox_2d": [1, 2, 30, 40]}]\n```')
    assert (s, ok, box) == (1.0, True, [1.0, 2.0, 30.0, 40.0])
    # Token probabilities: a reply that never opens a list is unparsed and 0.
    content = [step("The", [("The", 0.9), ("[", 0.1)]), step(" bottle", [(" bottle", 1.0)])]
    assert F.score_content(F.FORMS["box"], content)[:2] == (0.0, False)


def test_unparsed_row_is_a_no_and_is_counted():
    """Re-introduce the bug (trust a stored score whatever `parsed` says)
    and the false yes and the miss below disappear from the count."""
    frames = [fr("w", 0, False), fr("w", 1, True), fr("w", 2, True)]
    answers = {frames[0].key: ans(0.9, parsed=False),     # would be a false yes
               frames[1].key: ans(0.9, parsed=False),     # would be a hit
               frames[2].key: ans(0.9)}
    c = H.confusion(frames, answers, 0.5)
    assert (c["tp"], c["fp"], c["fn"], c["noparse"]) == (1, 0, 1, 2)
    assert c["frames"] == 3


def test_unparsed_candidate_row_counts_against_its_recall_on_T():
    frames = [fr("w1", 0, True), fr("w1", 1, False), fr("w2", 0, True)]
    ve = {f.key: ans(0.9) for f in frames}
    cand = {frames[0].key: ans(0.0, parsed=False), frames[1].key: ans(0.0),
            frames[2].key: ans(0.9)}
    c = H.compare(frames, ve, cand, 0.5, n=200)
    assert c["noparse_c"] == 1
    assert c["recall_c"] == 0.5 and c["recall_ve"] == 1.0
    assert c["fy_ve"] == 1 and c["fy_c"] == 0


def test_a_frame_with_no_answer_is_an_error_not_a_no():
    frames = [fr("w", 0, False), fr("w", 1, True)]
    ve = {f.key: ans(0.0) for f in frames}
    with pytest.raises(KeyError):
        H.compare(frames, ve, {frames[0].key: ans(0.0)}, 0.5, n=10)
    with pytest.raises(KeyError):
        H.confusion(frames, {frames[0].key: ans(0.0)}, 0.5)


# ---------------------------------------------------------------------------
# A label flip applies to every model
# ---------------------------------------------------------------------------

def test_label_flip_moves_ve_and_the_candidate_alike(tmp_path):
    """Re-introduce the bug (apply the user's call to one model's frames
    only) and VE keeps a false yes the candidate lost."""
    frames = [fr("w", 0, False), fr("w", 1, False), fr("w", 2, True)]
    ve = {f.key: ans(0.9) for f in frames}
    cand = {f.key: ans(0.9) for f in frames}
    log = tmp_path / "label-check.jsonl"
    log.write_text(json.dumps({"key": frames[0].key, "answer": H.YES}) + "\n"
                   + json.dumps({"key": frames[2].key, "answer": H.UNSURE}) + "\n")
    over = H.load_overrides(log)
    assert over == {frames[0].key: True}
    relabelled, flips = H.apply_overrides(frames, over)
    assert flips == [frames[0].key]
    before = H.compare(frames, ve, cand, 0.5, n=50)
    after = H.compare(relabelled, ve, cand, 0.5, n=50)
    assert (before["fy_ve"], before["fy_c"]) == (2, 2)
    assert (after["fy_ve"], after["fy_c"]) == (1, 1)
    assert after["visible"] == 2 and after["recall_ve"] == after["recall_c"] == 1.0


def test_last_answer_wins_and_unsure_withdraws(tmp_path):
    log = tmp_path / "l.jsonl"
    rows = [{"key": "a", "answer": H.YES}, {"key": "a", "answer": H.NO},
            {"key": "b", "answer": H.NO}, {"key": "b", "answer": H.UNSURE}]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert H.load_overrides(log) == {"a": False}


def test_disagreements_use_each_frozen_gate():
    frames = [fr("w", i, False) for i in range(3)]
    ve = {frames[0].key: ans(0.6), frames[1].key: ans(0.1), frames[2].key: ans(0.1)}
    c = {frames[0].key: ans(0.6), frames[1].key: ans(0.7), frames[2].key: ans(0.1)}
    assert H.disagreements(frames, ve, [(c, 0.65)]) == [frames[0].key, frames[1].key]
    assert H.disagreements(frames, ve, [(c, 0.5)]) == [frames[1].key]


# ---------------------------------------------------------------------------
# The walk bootstrap
# ---------------------------------------------------------------------------

def _table(n_walks, extra_fy_walk=None, extra=10):
    frames, ve, cand = [], {}, {}
    for w in range(n_walks):
        for i in range(20):
            f = fr(f"w{w:02d}", i, i < 5)
            frames.append(f)
            ve[f.key] = ans(0.9 if i < 4 else 0.0)
            yes = (i < 4) or (w == extra_fy_walk and 5 <= i < 5 + extra)
            cand[f.key] = ans(0.9 if yes else 0.0)
    return frames, ve, cand


def test_bootstrap_resamples_whole_walks():
    """Ten extra false yeses, all in one of ten walks: a frame bootstrap
    would call that certain; resampling walks leaves the walk out of a third
    of resamples, so the 99% interval reaches 0."""
    frames, ve, cand = _table(10, extra_fy_walk=3)
    c = H.compare(frames, ve, cand, 0.5)
    assert c["fy_c"] - c["fy_ve"] == 10
    lo, hi = c["ci"]["fy_diff"]
    assert lo == 0 and hi > 10
    assert c["ci"]["seed"] == 3383 and c["ci"]["level"] == 0.99
    assert c["ci"]["resamples"] == 10_000


def test_bootstrap_is_reproducible_and_seeded():
    frames, ve, cand = _table(6, extra_fy_walk=1, extra=3)
    a = H.compare(frames, ve, cand, 0.5)["ci"]
    b = H.compare(frames, ve, cand, 0.5)["ci"]
    assert a == b
    c = H.compare(frames, ve, cand, 0.5, seed=1)["ci"]
    assert c["seed"] == 1


def test_identical_answers_give_a_zero_interval():
    frames, ve, _ = _table(5)
    c = H.compare(frames, ve, ve, 0.5, n=500)
    assert c["ci"]["fy_diff"] == [0.0, 0.0] and c["ci"]["recall_diff"] == [0.0, 0.0]


# ---------------------------------------------------------------------------
# C2's rule
# ---------------------------------------------------------------------------

def cmp_(fy_ve, fy_c, r_ve, r_c, fy_ci, r_ci, objects=None):
    return {"fy_ve": fy_ve, "fy_c": fy_c, "recall_ve": r_ve, "recall_c": r_c,
            "ci": {"fy_diff": fy_ci, "recall_diff": r_ci},
            "objects": objects or {"x": {"fy_ve": fy_ve, "fy_c": fy_c}}}


def test_c2a_safer():
    assert H.c2(cmp_(24, 19, 0.894, 0.880, [-9, -1], [-0.04, 0.01]))["met"]
    # 20 > 80% of 24
    assert not H.c2(cmp_(24, 20, 0.894, 0.894, [-9, -1], [-0.01, 0.01]))["2a_safer"]
    # the interval touches 0
    assert not H.c2(cmp_(24, 10, 0.894, 0.894, [-20, 0], [-0.01, 0.01]))["2a_safer"]
    # recall down more than 2 points
    assert not H.c2(cmp_(24, 10, 0.894, 0.870, [-20, -2], [-0.04, 0.0]))["2a_safer"]
    # the recall interval's low end below -5 points
    assert not H.c2(cmp_(24, 10, 0.894, 0.894, [-20, -2], [-0.051, 0.03]))["2a_safer"]


def test_c2b_finds_more():
    assert H.c2(cmp_(24, 26, 0.80, 0.86, [-2, 3], [0.01, 0.10]))["2b_finds_more"]
    assert not H.c2(cmp_(24, 26, 0.80, 0.849, [-2, 3], [0.01, 0.10]))["2b_finds_more"]
    assert not H.c2(cmp_(24, 26, 0.80, 0.86, [-2, 4], [0.01, 0.10]))["2b_finds_more"]
    assert not H.c2(cmp_(24, 26, 0.80, 0.86, [-2, 3], [0.0, 0.10]))["2b_finds_more"]


def test_c2_no_object_more_than_three_false_yeses_over_ve():
    objects = {"basket": {"fy_ve": 0, "fy_c": 4}, "cable": {"fy_ve": 12, "fy_c": 2}}
    v = H.c2(cmp_(24, 10, 0.894, 0.894, [-20, -2], [-0.01, 0.01], objects))
    assert v["2a_safer"] and not v["met"] and v["objects_over"] == {"basket": 4}
    objects["basket"]["fy_c"] = 3
    assert H.c2(cmp_(24, 10, 0.894, 0.894, [-20, -2], [-0.01, 0.01], objects))["met"]


# ---------------------------------------------------------------------------
# D: gate, form, C1
# ---------------------------------------------------------------------------

def _d(scores_vis, scores_abs):
    frames, answers = [], {}
    for i, s in enumerate(scores_vis):
        f = fr("d", i, True)
        frames.append(f)
        answers[f.key] = ans(s)
    for j, s in enumerate(scores_abs):
        f = fr("d", 100 + j, False)
        frames.append(f)
        answers[f.key] = ans(s)
    return frames, answers


def test_gate_is_the_lowest_reaching_95_percent():
    frames, a = _d([0.9] * 19 + [0.3], [0.95, 0.3, 0.3] + [0.0] * 10)
    ch = H.choose_gate(frames, a)
    # gate 0.3: 20 TP, 3 FP; gate 0.9: 19 TP 1 FP = 95.0%
    assert ch["reached"] and ch["gate"] == 0.9 and ch["tp"] == 19 and ch["fp"] == 1


def test_gate_falls_back_to_best_precision_when_95_is_never_reached():
    """Amendment 1: no gate reaches 95%; the best precision wins, the lower
    gate on a tie."""
    frames, a = _d([0.9, 0.6], [0.95, 0.6, 0.6])      # 0.6: 2/5, 0.9: 1/2
    ch = H.choose_gate(frames, a)
    assert not ch["reached"] and ch["gate"] == 0.9
    frames, a = _d([0.9, 0.6, 0.6, 0.6], [0.95, 0.95, 0.6])   # 0.6: 4/7, 0.9: 1/3
    assert H.choose_gate(frames, a)["gate"] == 0.6
    frames, a = _d([0.9, 0.6], [0.95, 0.6])          # 0.6: 2/4, 0.9: 1/2
    assert H.choose_gate(frames, a)["gate"] == 0.6


def test_unscored_runtime_has_no_gate_to_choose():
    frames, a = _d([1.0, 0.0], [1.0, 0.0])
    ch = H.choose_gate(frames, a, scored=False)
    assert ch["gate"] == 0.5 and ch["precision"] == 0.5


def test_form_order_breaks_ties_and_reaching_95_wins():
    c = {"box": {"reached": True, "recall": 0.8, "precision": 0.96},
         "detect": {"reached": True, "recall": 0.8, "precision": 0.96}}
    assert H.choose_form(c, ["box", "detect"]) == "box"
    c["detect"]["recall"] = 0.81
    assert H.choose_form(c, ["box", "detect"]) == "detect"
    c["detect"].update(reached=False, recall=0.99)
    assert H.choose_form(c, ["box", "detect"]) == "box"


def test_c1_cuts_clear_failures_only():
    assert H.c1({"precision": 0.90, "recall": 0.75})["met"]
    assert not H.c1({"precision": 0.899, "recall": 0.9})["met"]
    assert not H.c1({"precision": 0.97, "recall": 0.74})["met"]
    assert not H.c1({"precision": None, "recall": 0.0})["met"]


def test_choice_is_frozen_once(tmp_path):
    H.freeze_choice("m", {"form": "box", "gate": 0.5}, root=tmp_path)
    with pytest.raises(FileExistsError):
        H.freeze_choice("m", {"form": "box", "gate": 0.4}, root=tmp_path)
    assert H.load_choice("m", root=tmp_path)["gate"] == 0.5


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------

def test_first_token_form_never_counts_a_special_token_as_a_box():
    content = [{"token": "<eos>", "logprob": math.log(0.7), "special": True,
                "top_logprobs": [{"token": "<eos>", "logprob": math.log(0.7), "special": True},
                                 {"token": "<loc0123>", "logprob": math.log(0.3)}]}]
    s, parsed, at = F.score_content(F.FORMS["detect"], content)
    assert parsed and at == 0 and abs(s - 0.3) < 1e-9


def test_detect_and_point_parse():
    assert F.parse_reply(F.FORMS["detect"], "<loc0100><loc0200><loc0300><loc0400> bottle") == \
        (True, [100.0, 200.0, 300.0, 400.0])
    assert F.parse_reply(F.FORMS["detect"], "") == (True, None)
    assert F.parse_reply(F.FORMS["detect"], "<loc0100> bottle") == (False, None)
    assert F.parse_reply(F.FORMS["point"], '<point x="61.5" y="40.6" alt="x">x</point>') == \
        (True, [61.5, 40.6])
    assert F.parse_reply(F.FORMS["point"], "There are none.") == (True, None)


def test_box_centre_per_coordinate_convention():
    assert F.box_frac_x([0, 0, 100, 10], "qwen25_pixels", 840, 476) == pytest.approx(50 / 840)
    assert F.box_frac_x([100, 600, 200, 1000], "gemma_yx1000") == pytest.approx(0.8)
    assert F.box_frac_x([0, 0, 512, 1024], "loc1024_yx") == pytest.approx(0.5)
    assert F.box_frac_x([90.0, 10.0], "molmo_point100") == pytest.approx(0.9)
    assert F.box_frac_x(None, "norm1000") is None


# ---------------------------------------------------------------------------
# S1 and VE's records
# ---------------------------------------------------------------------------

def test_ve_local_order_on_s1_is_51_of_60():
    frames = H.s1_frames(root=Path("/nonexistent"))
    res = H.local_order(frames, H.s1_perception(), H.s1_ve_box())
    assert (res["right"], res["answered"], res["box_right"]) == (51, 55, 42)
    assert res["met"]


def test_box_thirds_only_where_the_row_says_yes():
    rows = {"a": {"score": 0.9, "box_frac_x": 0.1}, "b": {"score": 0.2, "box_frac_x": 0.9},
            "c": {"score": 0.9, "parsed": False, "box_frac_x": 0.5}}
    assert H.box_thirds(rows, 0.5) == {"a": "LEFT", "b": None, "c": None}


def test_ve_records_cover_the_pinned_sets():
    pins = json.loads(H.PINS.read_text())
    assert (pins["D"]["frames"], pins["D"]["visible"]) == (299, 74)
    assert (pins["T"]["frames"], pins["T"]["visible"], pins["T"]["walks"]) == (1962, 461, 17)
    assert pins["S1"]["frames"] == 60
    assert set(pins["D"]["per_frame"]) <= set(H.load_ve_d())
    assert set(pins["T"]["per_frame"]) <= set(H.load_ve_t())
    assert not {k.split("/")[0] for k in pins["T"]["per_frame"]} & set(H.D_WALKS)


# ---------------------------------------------------------------------------
# Pins
# ---------------------------------------------------------------------------

def _recordings(root):
    for walk, vis in ((H.D_WALKS[0], {"frame-0000.jpg": True, "frame-0001.jpg": False}),
                      ("grey-backpack-x", {"frame-0000.jpg": False})):
        d = root / walk
        d.mkdir(parents=True)
        for f in vis:
            (d / f).write_bytes(f"{walk}{f}".encode())
        (d / "labels.json").write_text(json.dumps(
            {"walk": walk, "description": "Grey backpack", "target_visible_labels": vis}))


def test_pin_catches_a_changed_frame_and_a_changed_label(tmp_path, monkeypatch):
    _recordings(tmp_path)
    monkeypatch.setattr(H, "D_WALKS", (H.D_WALKS[0],))
    sets = H.frame_sets(tmp_path)
    assert [len(sets["D"]), len(sets["T"])] == [2, 1]
    pins = {k: H.pin(v) for k, v in sets.items()}
    assert H.verify(sets, pins) == []
    (tmp_path / H.D_WALKS[0] / "frame-0001.jpg").write_bytes(b"edited")
    assert any("JPEG changed" in p for p in H.verify(H.frame_sets(tmp_path), pins))
    (tmp_path / H.D_WALKS[0] / "frame-0001.jpg").write_bytes(f"{H.D_WALKS[0]}frame-0001.jpg".encode())
    lab = tmp_path / "grey-backpack-x" / "labels.json"
    doc = json.loads(lab.read_text())
    doc["target_visible_labels"]["frame-0000.jpg"] = True
    lab.write_text(json.dumps(doc))
    assert any("label False -> True" in p for p in H.verify(H.frame_sets(tmp_path), pins))


def test_a_key_answered_twice_is_refused(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text(json.dumps({"key": "k", "score": 0}) + "\n" + json.dumps({"key": "k", "score": 1}) + "\n")
    with pytest.raises(ValueError):
        H.load_answers(p)


# ---------------------------------------------------------------------------
# The blind label check
# ---------------------------------------------------------------------------

def test_queue_extension_keeps_order_and_never_repeats():
    q1 = L.extend_queue([], ["c", "a", "b"])
    assert sorted(q1) == ["a", "b", "c"] and q1 == L.extend_queue([], ["b", "a", "c"])
    q2 = L.extend_queue(q1, ["a", "d", "e"])
    assert q2[:3] == q1 and sorted(q2[3:]) == ["d", "e"]


def test_page_is_blind_and_answers_are_recorded(tmp_path):
    jpg = tmp_path / "f.jpg"
    jpg.write_bytes(b"\xff\xd8jpeg")
    f = H.Frame("w/frame-0000.jpg", "w", jpg, "woven laundry basket", False)
    out = tmp_path / "label-check.jsonl"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler([f.key], {f.key: f}, out, token="tok"))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        body = urllib.request.urlopen(base + "/").read().decode()
        assert "woven laundry basket" in body
        low = body.lower()
        for word in ("qwen", "ve", "score", "false", "true", "gemma", "label:"):
            assert f" {word} " not in f" {low} ".replace("<", " ").replace(">", " ")
        assert urllib.request.urlopen(base + "/frame/0").read() == b"\xff\xd8jpeg"
        req = urllib.request.Request(base + "/answer", data=f"i=0&a={H.NO}&t=tok".encode(),
                                     method="POST")
        urllib.request.urlopen(req).read()
        assert [json.loads(l)["answer"] for l in out.read_text().splitlines()] == [H.NO]
        assert "All 1 answered" in urllib.request.urlopen(base + "/").read().decode()
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# Review findings (code review and Thermos bug pass, 2026-12-15)
# ---------------------------------------------------------------------------

def test_a_forged_post_cannot_flip_a_label(tmp_path):
    jpg = tmp_path / "f.jpg"
    jpg.write_bytes(b"\xff\xd8")
    f = H.Frame("w/frame-0000.jpg", "w", jpg, "grey backpack", False)
    out = tmp_path / "label-check.jsonl"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler([f.key], {f.key: f}, out, token="tok"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for body, hdr in ((f"i=0&a={H.YES}", {}),
                          (f"i=0&a={H.YES}&t=tok", {"Origin": "http://evil.example"})):
            req = urllib.request.Request(base + "/answer", data=body.encode(), method="POST",
                                         headers=hdr)
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req)
            assert e.value.code == 403
        assert not out.exists()
    finally:
        srv.shutdown()


def test_a_transport_error_is_asked_again_not_stored_as_a_no(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text(json.dumps({"key": "k", "error": "HTTP 503", "ms": 5}) + "\n")
    assert H.load_answers(p) == {}
    p.write_text(p.read_text() + json.dumps({"key": "k", "score": 0.7, "parsed": True}) + "\n")
    assert H.load_answers(p)["k"]["score"] == 0.7


def test_an_unflagged_end_token_is_never_a_point():
    content = [{"token": "<|endoftext|>", "logprob": math.log(0.9),
                "top_logprobs": [{"token": "<|endoftext|>", "logprob": math.log(0.9)},
                                 {"token": "<point", "logprob": math.log(0.1)}]}]
    s, parsed, at = F.score_content(F.FORMS["point"], content)
    assert parsed and at == 0 and abs(s - 0.1) < 1e-9


def test_an_empty_piece_does_not_decide_and_loc_wins_over_a_special_flag():
    content = [{"token": "", "logprob": 0.0, "top_logprobs": [{"token": "", "logprob": 0.0}]},
               {"token": "<loc0123>", "logprob": math.log(0.8), "special": True,
                "top_logprobs": [{"token": "<loc0123>", "logprob": math.log(0.8), "special": True},
                                 {"token": "<eos>", "logprob": math.log(0.2), "special": True}]}]
    assert not F.decided(F.FORMS["detect"], content[:1])
    s, parsed, at = F.score_content(F.FORMS["detect"], content)
    assert at == 1 and abs(s - 0.8) < 1e-9


def test_qwen_pixels_without_the_model_width_is_refused():
    with pytest.raises(ValueError):
        F.box_frac_x([0, 0, 10, 10], "qwen25_pixels", None)


def test_a_subset_with_nothing_in_view_has_no_recall_interval():
    frames = [fr("w1", 0, False), fr("w2", 0, False)]
    ve = {f.key: ans(0.9) for f in frames}
    c = H.compare(frames, ve, ve, 0.5, n=100)
    assert c["ci"]["recall_diff"] is None and c["recall_ve"] is None
    with pytest.raises(ValueError):
        H.c2(c)


def test_t_waits_on_the_label_check():
    frames = [fr("w", 0, False), fr("w", 1, True), fr("w", 2, False)]
    ve = {f.key: ans(0.0) for f in frames}
    cand = {frames[0].key: ans(0.9), frames[1].key: ans(0.9), frames[2].key: ans(0.0)}
    assert H.unchecked(frames, ve, cand, 0.5, {}) == [frames[0].key, frames[1].key]
    assert H.unchecked(frames, ve, cand, 0.5, {frames[0].key: H.NO,
                                               frames[1].key: H.UNSURE}) == []


def test_verify_names_every_set_that_differs(tmp_path, monkeypatch):
    _recordings(tmp_path)
    monkeypatch.setattr(H, "D_WALKS", (H.D_WALKS[0],))
    sets = H.frame_sets(tmp_path)
    pins = {k: H.pin(v) for k, v in sets.items()}
    pins["T"]["sha256"] = "0" * 64
    (tmp_path / H.D_WALKS[0] / "frame-0000.jpg").write_bytes(b"edited")
    probs = H.verify(H.frame_sets(tmp_path), pins)
    assert any(p.startswith("D:") for p in probs) and "T: aggregate sha256 differs" in probs


def test_coords_none_records_no_steering_fraction():
    # VE's Qwen2.5-VL under llama-server answers in pixels of an unreported
    # image size: "none" keeps the box but writes no fraction, never a wrong one.
    assert F.box_frac_x([10, 20, 30, 40], "none") is None
    assert F.box_frac_x(None, "none") is None
    with pytest.raises(ValueError):
        F.box_frac_x([10, 20, 30, 40], "qwen25_pixels")


def test_ve_gate_is_used_when_ve_is_a_harness_row():
    # Amendment 4: VE's model under llama.cpp has its own frozen gate; a VE
    # score of 0.9 is a NO at a 0.95 gate and a YES at the deployed 0.5.
    frames = [fr("w", 0, True)]
    ve = {frames[0].key: {"key": frames[0].key, "score": 0.9, "parsed": True}}
    cand = {frames[0].key: {"key": frames[0].key, "score": 0.0, "parsed": True}}
    assert H.disagreements(frames, ve, [(cand, 0.5)]) == [frames[0].key]
    assert H.disagreements(frames, ve, [(cand, 0.5)], 0.95) == []
    assert H.unchecked(frames, ve, cand, 0.5, {}, 0.95) == []
    assert H.compare(frames, ve, cand, 0.5, 0.95)["recall_ve"] == 0.0


def test_scaled_jpeg_keeps_aspect_and_leaves_small_frames(tmp_path):
    from PIL import Image
    import importlib.util
    spec = importlib.util.spec_from_file_location("run3383", Path(H.__file__).with_name("run.py"))
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    big, small = tmp_path / "big.jpg", tmp_path / "small.jpg"
    Image.new("RGB", (1280, 720), (90, 120, 30)).save(big)
    Image.new("RGB", (640, 480), (90, 120, 30)).save(small)
    import io
    assert Image.open(io.BytesIO(R.scaled_jpeg(big, 640))).size == (640, 360)
    assert R.scaled_jpeg(small, 640) == small.read_bytes()


def _script(name):
    """This folder's `name`.py under its own module name: other evaluations
    have a `run` and a `score` too, and the suite may have loaded one."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"{name}_3383", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_stream_cut_before_its_decision_is_not_an_answer():
    # llama-server stopped mid-reply: an early end read as score 0, a NO that
    # a resume never asked again.
    R, form = _script("run"), F.FORMS["box"]
    tok = {"token": "```", "logprob": 0.0, "top_logprobs": [{"token": "```", "logprob": 0.0}]}
    line = b"data: " + json.dumps({"choices": [{"logprobs": {"content": [tok]}}]}).encode()
    assert R.read_stream([line], form, True) == ([tok], False)
    assert R.read_stream([], form, True) == ([], False)
    assert R.read_stream([line, b"data: [DONE]\n"], form, True) == ([tok], True)


def test_the_scorer_checks_ve_as_it_checks_the_candidate(tmp_path, monkeypatch):
    S = _script("score")
    monkeypatch.setattr(S, "ANSWERS", tmp_path)
    d = tmp_path / "ref.box.D.jsonl"
    d.write_text("{}\n")
    ch = {"form": "box", "gate": 0.1, "d_sha256": H.file_sha256(d)}
    monkeypatch.setattr(H, "load_choice", lambda name: ch if name == "ref" else None)
    assert S.frozen_for_t("ref", "ref") == (ch, None)
    (tmp_path / "ref.t640.box.T.config.json").write_text(json.dumps({"choice": "ref"}))
    assert S.frozen_for_t("ref.t640", "ref") == (ch, None)
    (tmp_path / "ref.box.T.config.json").write_text(json.dumps({"choice": "other"}))
    assert "asked at other's gate" in S.frozen_for_t("ref", "ref")[1]
    d.write_text("changed\n")
    assert "D's answers changed" in S.frozen_for_t("ref", "ref")[1]
    assert "no frozen D choice" in S.frozen_for_t("gone", "gone")[1]
