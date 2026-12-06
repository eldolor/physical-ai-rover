# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.348.A: the harness against a fake client. No network, no spend.

    .venv/bin/python -m pytest evaluations/gemini-er2-ab-3348/test_ab.py -q
"""

import io
import json
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ab  # noqa: E402

GOOD = json.dumps({"target_visible": True, "target_direction": "center",
                   "target_reached": False, "room_guess": "kitchen",
                   "action": "FORWARD", "reasoning": "seen"})
NOT_SEEN = json.dumps({"target_visible": False, "target_direction": "not_visible",
                       "action": "LEFT", "reasoning": "no"})


@pytest.fixture(autouse=True)
def _no_299_walks(monkeypatch):
    """The fake corpus has none of 3.48's walks; tests that want the set
    name their own."""
    monkeypatch.setattr(ab, "SET_299_WALKS", ())
    monkeypatch.setattr(ab, "PILOT_EACH", 1)


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 90, 60)).save(buf, "JPEG")
    return buf.getvalue()


class Fake:
    """Replies by key order; a reply may be text, an exception, or ('sleep', s)."""

    def __init__(self, replies, model="fake", max_output_tokens=200):
        self.replies, self.model, self.prompts = list(replies), model, []
        self.max_output_tokens = max_output_tokens

    def ask(self, image_bytes, media_type, prompt):
        self.prompts.append(prompt)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, tuple):
            time.sleep(r[1])
            r = GOOD
        return r, {"input_tokens": 1000, "output_tokens": 200}


def _corpus(tmp_path: Path, baseline=ab.RECORDED_MODEL):
    """Two walks: one labelled with adjudicated frames and recorded baseline
    answers, one labelled with no adjudicated frame and another model."""
    root = tmp_path / "rec"
    img = _jpeg()
    for name, adjudicated, model in (("walk-a", ["f0.jpg", "f1.jpg", "f2.jpg"], baseline),
                                     ("walk-b", [], "other-model")):
        d = root / name
        d.mkdir(parents=True)
        labels = {}
        rows = []
        for i in range(4):
            f = f"f{i}.jpg"
            (d / f).write_bytes(img + bytes([i]))
            labels[f] = i % 2 == 0
            rows.append({"seq": i, "file": f, "navigate": {"action": "FORWARD", "model_id": model}})
        (d / "labels.json").write_text(json.dumps({
            "description": "blue bottle", "target_visible_labels": labels,
            "adjudicated": adjudicated}))
        (d / "walk.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return root


def test_pin_takes_only_adjudicated_frames_and_baseline_walks(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    assert {f["frame"] for f in m["identity"]} == {"f0.jpg", "f1.jpg", "f2.jpg"}
    assert all(f["walk"] == "walk-a" for f in m["identity"])
    assert m["counts"] == {"identity_present": 2, "identity_absent": 1,
                           "navigate_walks": 1, "navigate_frames": 4, "identity299": 0}
    assert [w["walk"] for w in m["navigate"]] == ["walk-a"]
    assert ab.size_check(m["counts"]) == {"identity_present": False,
                                          "identity_absent": False, "navigate_frames": False}


def test_check_and_run_refuse_a_frame_changed_after_the_pin(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    assert ab.check(m, root) == []
    (root / "walk-a" / "f1.jpg").write_bytes(_jpeg() + b"changed")
    assert "walk-a/f1.jpg" in ab.check(m, root)
    with pytest.raises(SystemExit):
        ab.run(Fake([GOOD] * 4), m, "identity", root, 3, tmp_path / "o.jsonl")


def test_the_service_prompt_is_asked_not_a_copy():
    fake = Fake([GOOD])
    ab.ask_one(fake, "k", _jpeg(), "image/jpeg", "blue bottle")
    expected = ab.vision_core.NAVIGATE_PROMPT_VARIANTS["default"].format(
        target_object="blue bottle", searched_rooms_note="")
    assert fake.prompts == [expected]


def test_a_reply_that_does_not_parse_is_a_failure_not_a_skip():
    a = ab.ask_one(Fake(["I think it is probably there"]), "k", _jpeg(), "image/jpeg", "x")
    assert a.ok is False and a.error == "unparsed"
    assert a.target_visible is None and a.input_tokens == 1000


def test_a_call_past_the_deadline_is_recorded_at_the_deadline():
    a = ab.ask_one(Fake([("sleep", 0.5)]), "k", _jpeg(), "image/jpeg", "x", deadline_s=0.05)
    assert a.ok is False and a.timed_out is True and a.wall_s == 0.05


def test_a_raising_call_is_recorded():
    a = ab.ask_one(Fake([RuntimeError("503")]), "k", _jpeg(), "image/jpeg", "x")
    assert a.ok is False and "503" in a.error


def _answers(manifest, replies, model, which="identity"):
    out = []
    for (key, *_r, extra), reply in zip(ab.frames_of(manifest, which), replies):
        out.append(ab.ask_one(Fake([reply], model), key, _jpeg(), "image/jpeg", "x",
                              deadline_s=0.05, extra={"set": which, **extra}))
    return out


def test_failures_count_against_recall_and_in_the_verdict(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    # identity order: f0 present, f1 absent, f2 present
    base = _answers(m, [GOOD, NOT_SEEN, GOOD], "base")
    er2 = _answers(m, [GOOD, GOOD, "garbage"], "er2")
    ie = ab.identity_stats(er2, m)
    assert ie["false_confirms"] == 1 and ie["confirmed_present"] == 1 and ie["recall"] == 0.5
    assert ie["unparsed"] == 1
    v = ab.verdict(er2, base, m)
    assert v["criteria"]["2_false_confirms"] is False
    assert v["criteria"]["3_recall"] is False
    assert v["criteria"]["4_deadline"] is None          # fewer than 200 calls: unjudged
    assert v["criteria"]["6_parse"] is False


def test_a_timeout_counts_toward_the_deadline_share(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    er2 = _answers(m, [("sleep", 0.5), NOT_SEEN, GOOD], "er2")
    ie = ab.identity_stats(er2, m)
    assert ie["over_deadline_or_failed"] == 1
    assert ie["confirmed_present"] == 1                 # the timed-out present frame is a miss


def test_navigate_score_uses_walk_eval_and_counts_failures_as_stop(tmp_path):
    """A model failing every call must not outscore one answering: as None
    actions the failures read as non-degenerate in walk_eval (55 against 33
    for a steady FORWARD); as STOP, what the service answers, they do not."""
    m = ab.pin(_corpus(tmp_path))
    steady = _answers(m, [GOOD, GOOD, NOT_SEEN, GOOD], "base", "navigate")
    broken = _answers(m, ["x"] * 4, "er2", "navigate")
    ns, nb = ab.navigate_score(steady, m), ab.navigate_score(broken, m)
    assert set(ns["per_walk"]) == {"walk-a"}
    assert nb["mean"] < ns["mean"]


def test_cost_per_call_from_usage():
    a = ab.Answer("k", "m", 1.0, True, input_tokens=3000, output_tokens=2000)
    assert ab.cost_per_call([a], 2.0, 10.0) == pytest.approx(0.026)


def test_run_refuses_without_spend(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "MANIFEST", tmp_path / "m.json")
    (tmp_path / "m.json").write_text(json.dumps(ab.pin(_corpus(tmp_path))))
    with pytest.raises(SystemExit, match="paid"):
        ab.main(["--root", str(tmp_path / "rec"), "run", "--model", "er2",
                 "--set", "identity", "--limit", "1", "--max-usd", "1",
                 "--out", str(tmp_path / "o")])


def test_the_run_appends_each_answer_as_it_lands(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([GOOD, NOT_SEEN]), m, "identity", root, 2, out)
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    assert [r["key"] for r in rows] == ["walk-a/f0.jpg", "walk-a/f1.jpg"]
    assert rows[1]["target_visible"] is False and rows[0]["extra"]["set"] == "identity"


# --- code review, 2026-12-05 --------------------------------------------------

def test_a_rerun_resumes_and_never_counts_a_frame_twice(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([GOOD]), m, "identity", root, 1, out)
    fake = Fake([NOT_SEEN, GOOD])
    ab.run(fake, m, "identity", root, 3, out)
    assert len(fake.prompts) == 2
    assert [a.key for a in ab.load_answers(out)] == [
        "walk-a/f0.jpg", "walk-a/f1.jpg", "walk-a/f2.jpg"]


def test_a_file_holding_a_key_twice_is_refused(tmp_path):
    out = tmp_path / "o.jsonl"
    row = json.dumps({"key": "k", "model": "m", "wall_s": 1.0, "ok": True})
    out.write_text(row + "\n" + row + "\n")
    with pytest.raises(SystemExit, match="twice"):
        ab.load_answers(out)


def test_a_slow_call_does_not_eat_the_next_calls_deadline(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([("sleep", 0.7), NOT_SEEN, GOOD]), m, "identity", root, 3, out, deadline_s=0.2)
    rows = ab.load_answers(out)
    assert [r.timed_out for r in rows] == [True, False, False]
    assert all(r.wall_s < 0.2 for r in rows[1:])


def test_the_verdict_judges_both_models_on_the_same_frames(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    base = _answers(m, [GOOD, GOOD, GOOD], "base")            # a false confirm on f1
    er2 = _answers(m, [GOOD], "er2")                          # f0 only
    v = ab.verdict(er2, base, m)
    assert v["keys_left_out"] == {"er2_only": 0, "baseline_only": 2}
    assert v["identity"]["baseline"]["calls"] == 1
    assert v["criteria"]["2_false_confirms"] is None          # no absent frame in common


def test_arriving_counts_in_the_navigate_score(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    reached = json.dumps({"target_visible": True, "target_reached": True, "action": "STOP"})
    plain = _answers(m, [GOOD, GOOD, NOT_SEEN, GOOD], "a", "navigate")
    arrives = _answers(m, [GOOD, GOOD, NOT_SEEN, reached], "b", "navigate")
    assert arrives[-1].target_reached is True
    assert ab.navigate_score(arrives, m)["mean"] > ab.navigate_score(plain, m)["mean"]


def test_an_unreadable_frame_is_recorded_not_raised(monkeypatch):
    def reject(*_a):
        raise ab.vision_core.ImageRejected("unreadable")
    monkeypatch.setattr(ab.vision_core, "_prepare_image", reject)
    a = ab.ask_one(Fake([GOOD]), "k", b"not an image", "image/jpeg", "x")
    assert a.ok is False and a.error.startswith("image:")


def test_failed_calls_are_charged_in_the_cost():
    ok = ab.Answer("a", "m", 1.0, True, input_tokens=3000, output_tokens=2000)
    late = ab.Answer("b", "m", 8.0, False, timed_out=True)
    assert ab.cost_per_call([ok, late], 2.0, 10.0) == pytest.approx(0.026)


def test_timeouts_are_not_read_as_parsed(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    base = _answers(m, [GOOD, NOT_SEEN, GOOD], "base")
    er2 = _answers(m, [("sleep", 0.5), NOT_SEEN, "garbage"], "er2")
    v = ab.verdict(er2, base, m)
    assert v["er2_parse_rate"] == 0.5                       # 1 of the 2 replies parsed


def test_a_negative_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "MANIFEST", tmp_path / "m.json")
    (tmp_path / "m.json").write_text(json.dumps(ab.pin(_corpus(tmp_path))))
    with pytest.raises(SystemExit, match="limit"):
        ab.main(["--root", str(tmp_path / "rec"), "run", "--model", "er2", "--set",
                 "identity", "--limit", "-1", "--max-usd", "1", "--out", str(tmp_path / "o"),
                 "--spend"])


# --- the Opus 5.5 baseline, the 299 set, v1beta (2026-12-05) -----------------

def test_a_missing_299_walk_refuses_the_pin(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "SET_299_WALKS", ("walk-b", "walk-gone"))
    with pytest.raises(SystemExit, match="walk-gone"):
        ab.pin(_corpus(tmp_path))


def test_the_299_set_is_never_judged(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "SET_299_WALKS", ("walk-a",))
    m = ab.pin(_corpus(tmp_path))
    base = _answers(m, [GOOD, NOT_SEEN, GOOD], "base") + _answers(m, [GOOD] * 4, "base", "identity299")
    er2 = _answers(m, [GOOD, NOT_SEEN, GOOD], "er2") + _answers(m, ["x"] * 4, "er2", "identity299")
    v = ab.verdict(er2, base, m, (1.0, 1.0))
    assert v["er2_parse_rate"] == 1.0
    assert v["identity299"]["er2"]["unparsed"] == 4


def test_a_cut_reply_is_charged_what_it_was_billed(monkeypatch):
    monkeypatch.setattr(ab.vision_core, "_get_client", lambda m: object())
    monkeypatch.setattr(ab.vision_core, "_converse", _Bedrock("max_tokens"))
    a = ab.ask_one(ab.BedrockBaseline(), "k", _jpeg(), "image/jpeg", "x")
    assert (a.input_tokens, a.output_tokens) == (10, 20)


def test_the_baseline_is_priced_by_its_own_model(tmp_path):
    m = ab.pin(_corpus(tmp_path))
    er2 = _answers(m, [GOOD], "er2")
    old = [ab.Answer(a.key, ab.RECORDED_MODEL, 1.0, True, input_tokens=1000,
                     output_tokens=1000, extra=a.extra) for a in er2]
    v = ab.verdict(er2, old, m)
    assert v["cost_per_call_usd"]["baseline"] == pytest.approx((5.5 + 27.5) / 1000)


def test_the_299_set_takes_every_labelled_frame_of_its_walks(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "SET_299_WALKS", ("walk-b",))
    m = ab.pin(_corpus(tmp_path))
    assert {f["frame"] for f in m["identity299"]} == {"f0.jpg", "f1.jpg", "f2.jpg", "f3.jpg"}
    assert m["counts"]["identity299"] == 4          # adjudicated or not


def test_the_same_frame_in_two_sets_is_asked_in_each(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "SET_299_WALKS", ("walk-a",))
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([GOOD]), m, "identity", root, 1, out)
    fake = Fake([GOOD])
    ab.run(fake, m, "identity299", root, 1, out)
    assert len(fake.prompts) == 1                   # walk-a/f0.jpg again, under its own set
    assert len(ab.load_answers(out)) == 2


def test_the_er2_client_asks_v1beta(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    c = ab.GeminiER2()
    assert c._client._api_client._http_options.api_version == "v1beta"
    assert c._client._api_client._http_options.timeout == int((ab.DEADLINE_S + 4) * 1000)


class _Bedrock:
    def __init__(self, stop):
        self.stop, self.kwargs = stop, None

    def __call__(self, client, **kwargs):
        self.kwargs = kwargs
        return {"stopReason": self.stop, "usage": {"inputTokens": 10, "outputTokens": 20},
                "output": {"message": {"content": [{"text": GOOD}]}}}


def test_the_baseline_runs_opus_55_at_low_effort(monkeypatch):
    fake = _Bedrock("end_turn")
    monkeypatch.setattr(ab.vision_core, "_get_client", lambda m: object())
    monkeypatch.setattr(ab.vision_core, "_converse", fake)
    b = ab.BedrockBaseline()
    text, usage = b.ask(b"x", "image/jpeg", "p")
    assert b.model == "us.anthropic.claude-opus-5-5"
    assert fake.kwargs["additionalModelRequestFields"] == {"output_config": {"effort": "low"}}
    assert fake.kwargs["inferenceConfig"] == {"maxTokens": 1024}
    assert usage == {"input_tokens": 10, "output_tokens": 20}


def test_a_cut_baseline_reply_is_a_failure_not_a_fragment(monkeypatch):
    monkeypatch.setattr(ab.vision_core, "_get_client", lambda m: object())
    monkeypatch.setattr(ab.vision_core, "_converse", _Bedrock("max_tokens"))
    a = ab.ask_one(ab.BedrockBaseline(), "k", _jpeg(), "image/jpeg", "x")
    assert a.ok is False and "max_tokens" in a.error


def test_the_baseline_price_comes_from_models_json():
    assert ab.baseline_price() == (4.4, 22.0)


def test_a_file_from_another_model_is_not_resumed(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([GOOD], model="old-model"), m, "identity", root, 1, out)
    with pytest.raises(SystemExit, match="old-model"):
        ab.run(Fake([GOOD]), m, "identity", root, 2, out)


# --- step B's guards: the seeded pilot and the spend cap (2026-12-05) --------

def _identity(n_walks=4, per=10):
    out = []
    for w in range(n_walks):
        for i in range(per):
            out.append({"walk": f"w{w}", "frame": f"f{i}.jpg", "visible": i % 2 == 0})
    return out


def test_the_pilot_is_seeded_balanced_and_spread():
    ident = _identity()
    keys = ab.pilot_keys(ident, n_each=8, teal=0)
    assert keys == ab.pilot_keys(ident, n_each=8, teal=0)          # same frames every time
    vis = {f"{f['walk']}/{f['frame']}": f["visible"] for f in ident}
    assert sum(vis[k] for k in keys) == 8 and len(keys) == 16 and len(set(keys)) == 16
    assert {k.split("/")[0] for k in keys} == {"w0", "w1", "w2", "w3"}


def test_the_pilot_takes_teal_bin_frames_first(monkeypatch):
    monkeypatch.setattr(ab, "TEAL_WALK", "w2")
    keys = ab.pilot_keys(_identity(), n_each=8, teal=3)
    absent = keys[8:]
    assert [k.split("/")[0] for k in absent[:3]] == ["w2"] * 3


def test_run_asks_only_the_sample_in_its_order(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    fake = Fake([GOOD, GOOD])
    got = ab.run(fake, m, "identity", root, 50, tmp_path / "o.jsonl",
                 only=["walk-a/f2.jpg", "walk-a/f0.jpg"])
    assert [a.key for a in got] == ["walk-a/f2.jpg", "walk-a/f0.jpg"]
    assert all(a.extra["set"] == "identity" for a in got)


def test_the_spend_cap_stops_before_a_call_that_could_pass_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "INPUT_TOKENS_GUESS", 1000)
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    # each Fake call: 1000 in + 200 out (its max) at $10/$50 per 1M = $0.02, worst case too
    got = ab.run(Fake([GOOD] * 3), m, "identity", root, 50, out,
                 max_usd=0.05, prices=(10.0, 50.0))
    assert len(got) == 2                                   # 0.04 spent; a third could reach 0.06
    st = {}
    more = ab.run(Fake([GOOD]), m, "identity", root, 50, out,
                  max_usd=0.05, prices=(10.0, 50.0), status=st)
    assert more == [] and st["capped"] is True             # the file's spend counts on resume


def test_the_cap_reserves_the_most_a_call_can_cost(tmp_path, monkeypatch):
    """A model whose output is unbounded by the dearest call SEEN must still
    be stopped: the reserve is input plus the client's max output."""
    monkeypatch.setattr(ab, "INPUT_TOKENS_GUESS", 1000)
    root = _corpus(tmp_path)
    m = ab.pin(root)
    # max output 2000: worst case 1000*10 + 2000*50 = $0.11 per call; replies bill $0.02
    got = ab.run(Fake([GOOD] * 3, max_output_tokens=2000), m, "identity", root, 50,
                 tmp_path / "o.jsonl", max_usd=0.12, prices=(10.0, 50.0))
    assert len(got) == 1                                   # 0 + 0.11 fits; 0.02 + 0.11 does not


def test_a_call_with_no_usage_is_charged_the_worst_case(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "INPUT_TOKENS_GUESS", 1000)
    root = _corpus(tmp_path)
    m = ab.pin(root)
    got = ab.run(Fake([RuntimeError("503"), GOOD, GOOD]), m, "identity", root, 50,
                 tmp_path / "o.jsonl", max_usd=0.05, prices=(10.0, 50.0))
    assert len(got) == 2                                   # 0.02 charged, then 0.04; a third passes


def test_an_unreadable_frame_costs_nothing():
    a = ab.Answer("k", "m", 0.0, False, error="image: ImageRejected: x")
    assert ab.answer_cost(a, (10.0, 50.0), 1.0) == 0.0


def test_a_cut_gemini_reply_is_a_failure_with_its_usage(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    c = ab.GeminiER2()
    assert c._config.max_output_tokens == ab.ER2_MAX_OUTPUT_TOKENS

    class R:
        text = GOOD
        usage_metadata = type("U", (), {"prompt_token_count": 1500, "candidates_token_count": 10,
                                        "thoughts_token_count": 8182})()
        candidates = [type("C", (), {"finish_reason": type("F", (), {"name": "MAX_TOKENS"})()})()]

    monkeypatch.setattr(c._client.models, "generate_content", lambda **kw: R())
    with pytest.raises(ab.CallFailed) as e:
        c.ask(b"x", "image/jpeg", "p")
    assert e.value.usage == {"input_tokens": 1500, "output_tokens": 8192}


def test_a_pilot_run_on_an_old_manifest_is_refused_before_any_client(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "MANIFEST", tmp_path / "m.json")
    m = ab.pin(_corpus(tmp_path))
    del m["pilot"]
    (tmp_path / "m.json").write_text(json.dumps(m))
    monkeypatch.setattr(ab, "GeminiER2", lambda: pytest.fail("client built"))
    with pytest.raises(SystemExit, match="re-pin"):
        ab.main(["--root", str(tmp_path / "rec"), "run", "--model", "er2", "--set", "identity",
                 "--sample", "pilot", "--limit", "50", "--max-usd", "1", "--out",
                 str(tmp_path / "o"), "--spend"])


def test_a_short_pilot_is_refused():
    with pytest.raises(SystemExit, match="present"):
        ab._full_pilot(_identity(n_walks=1, per=10), n_each=25)


def test_run_refuses_a_cap_without_prices(tmp_path):
    root = _corpus(tmp_path)
    with pytest.raises(ValueError):
        ab.run(Fake([GOOD]), ab.pin(root), "identity", root, 1, tmp_path / "o", max_usd=1.0)


@pytest.mark.parametrize("cap", [float("nan"), float("inf"), 0.0, -1.0])
def test_a_cap_that_is_not_a_real_amount_is_refused(tmp_path, cap):
    root = _corpus(tmp_path)
    with pytest.raises(ValueError):
        ab.run(Fake([GOOD]), ab.pin(root), "identity", root, 1, tmp_path / "o",
               max_usd=cap, prices=(1.0, 1.0))


def test_two_runs_on_one_file_are_refused(tmp_path):
    import fcntl as _f
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    with out.open("a") as held:
        _f.flock(held, _f.LOCK_EX | _f.LOCK_NB)
        with pytest.raises(SystemExit, match="in use"):
            ab.run(Fake([GOOD]), m, "identity", root, 1, out)


class _Refused(Exception):
    """What google-genai raises for a 429: an error carrying `code`."""
    code = 429

    def __str__(self):
        return "429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}"


def test_a_rate_limited_call_is_asked_again_not_scored_or_charged(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    slept, status = [], {}
    fake = Fake([_Refused(), _Refused(), GOOD, GOOD, GOOD])
    got = ab.run(fake, m, "identity", root, 3, out, max_usd=1.0, prices=(1.0, 5.0),
                 status=status, waits=(1, 2, 3), sleep=slept.append)
    assert [a.ok for a in got] == [True, True, True]
    assert slept == [1, 2]
    assert status["refused"] == 2 and status["rate_limited"] is False
    assert status["spent_usd"] == pytest.approx(3 * (1000 * 1.0 + 200 * 5.0) / 1e6)
    rows = out.read_text().splitlines()
    assert len(rows) == 5                       # the refusals stay as the record
    assert len(ab.load_answers(out)) == 3       # but are not answers


def test_the_run_stops_when_the_limit_does_not_lift(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    status = {}
    got = ab.run(Fake([GOOD] + [_Refused()] * 3), m, "identity", root, 3, out,
                 max_usd=1.0, prices=(1.0, 5.0), status=status, waits=(1, 1), sleep=lambda s: None)
    assert len(got) == 1 and status["rate_limited"] is True and status["refused"] == 3
    # A resume asks the refused frame again and pays only for answers.
    got = ab.run(Fake([GOOD, GOOD]), m, "identity", root, 3, out, max_usd=1.0,
                 prices=(1.0, 5.0), status=status, waits=(1,), sleep=lambda s: None)
    assert len(got) == 2 and len(ab.load_answers(out)) == 3
    assert status["spent_usd"] == pytest.approx(3 * (1000 * 1.0 + 200 * 5.0) / 1e6)


def test_the_first_pilots_raw_429_rows_read_as_refusals():
    raw = "ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'quota'"
    assert ab.rate_limited(raw) and ab.rate_limited("rate_limited: X")
    assert not ab.rate_limited("deadline") and not ab.rate_limited(None)
    assert not ab.rate_limited("CallFailed: reply mentions ThrottlingException")
    a = ab.Answer("k", "m", 0.1, ok=False, error=raw)
    assert ab.answer_cost(a, (1.0, 5.0), unknown_usd=9.0) == 0.0
    # Any other failure with no usage is still charged the worst case.
    b = ab.Answer("k", "m", 0.1, ok=False, error="ServerError: 500")
    assert ab.answer_cost(b, (1.0, 5.0), unknown_usd=9.0) == 9.0


def test_a_bedrock_throttle_is_a_refusal_too():
    class Throttled(Exception):
        response = {"Error": {"Code": "ThrottlingException"}}
    a = ab.ask_one(Fake([Throttled("slow down")]), "k", _jpeg(), "image/jpeg", "x")
    assert a.error.startswith("rate_limited: ")


def test_a_billed_failure_is_never_free_whatever_its_text():
    a = ab.Answer("k", "m", 0.1, ok=False, error="rate_limited: odd", input_tokens=1000,
                  output_tokens=200)
    assert ab.answer_cost(a, (1.0, 5.0), unknown_usd=9.0) == pytest.approx(0.002)
    assert not ab.refusal(a)
    err = ab.CallFailed("cut", {"input_tokens": 10, "output_tokens": 5})
    err.code = 429
    assert not ab._refused_for_rate(err)


def test_a_file_of_only_refusals_still_belongs_to_its_model(tmp_path):
    root = _corpus(tmp_path)
    m = ab.pin(root)
    out = tmp_path / "o.jsonl"
    ab.run(Fake([_Refused()] * 2, model="er2"), m, "identity", root, 1, out,
           waits=(1,), sleep=lambda s: None)
    with pytest.raises(SystemExit):
        ab.run(Fake([GOOD], model="base"), m, "identity", root, 1, out)
