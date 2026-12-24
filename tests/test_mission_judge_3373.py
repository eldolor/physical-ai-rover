# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_mission_judge_3373.py

3.373.E: a recorded mission judged by several models, each kept apart
(control/mission_judge_routes.py and the 3.373.E half of control/walk_eval.py).
Every model here is a fake: nothing makes a paid call. The card's own tests
are in tests/test_ui_lab.py.
"""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from control import admin_prices, admin_server, mission_judge_routes, walk_eval

OPUS, ASTRA = "us.anthropic.claude-opus-5-5", "us.openai.gpt-6-astra"
MISSION = "20260101T000000.000000Z-red_backpack"
URL = f"/recording/missions/{MISSION}/judges"


class Refused(Exception):
    def __init__(self, code):
        super().__init__(f"{code} for arn:aws:bedrock:us-east-2:123456789012:x")
        self.response = {"Error": {"Code": code}}


class Judge:
    """Says what `says(n)` returns on its n-th call: a bool, a reply text, or
    an exception to raise."""

    def __init__(self, says=lambda n: True):
        self.says, self.calls, self.lock = says, [], threading.Lock()

    def converse(self, modelId, messages, inferenceConfig, **extra):
        with self.lock:
            n = len(self.calls)
            self.calls.append({"model": modelId, "content": messages[0]["content"], "extra": extra,
                               "max": inferenceConfig["maxTokens"]})
        out = self.says(n)
        if isinstance(out, Exception):
            raise out
        text = out if isinstance(out, str) else json.dumps(
            {"sensible": out, "better_action": None, "why": f"call {n}"})
        return {"output": {"message": {"content": [{"text": text}]}}, "stopReason": "end_turn",
                "usage": {"inputTokens": 1000, "outputTokens": 100}}


def _steps(actions):
    return [{"kind": "step", "seq": i + 2, "t": 100.0 + i, "step": i, "action": a, "executed": True,
             "detail": {}, "reasoning": f"why {i}", "frame": f"frame-{i:04d}.jpg"}
            for i, a in enumerate(actions)]


def _record(root, actions=("RIGHT",) * 5 + ("WAIT",) * 20 + ("FORWARD",) * 5, name=MISSION, **meta):
    d = root / name
    (d / "sensors").mkdir(parents=True)
    steps = _steps(actions)
    rows = [{"kind": "start", "seq": 1, "t": 99.0}, *steps,
            {"kind": "end", "seq": len(steps) + 2, "t": 100.0 + len(steps)}]
    (d / "trace.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    for i in range(len(steps)):
        (d / f"frame-{i:04d}.jpg").write_bytes(b"\xff\xd8" + bytes([i]) + b"\xff\xd9")
    (d / "sensors" / "scan.jsonl").write_text("{}\n")
    (d / "meta.json").write_text(json.dumps({
        "source": "mission", "kind": "find", "target_object": "red backpack", "policy": "tiered",
        "body": "sim:scaled_house", "outcome": "found", "steps": len(steps), "unfinished": False, **meta}))
    return d


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """(client, the missions directory, the fake per model)."""
    monkeypatch.setenv("MISSION_RECORD_DIR", str(tmp_path / "missions"))
    monkeypatch.setattr(admin_server, "JUDGE_ENABLED", True)
    monkeypatch.setattr(admin_server, "JUDGE_SAMPLE_FRAMES", 8)
    monkeypatch.setattr(mission_judge_routes, "_pause", lambda s: None)
    fakes = {OPUS: Judge(), ASTRA: Judge()}
    monkeypatch.setattr(mission_judge_routes, "bedrock_client", lambda m: fakes[m])
    config = tmp_path / "robot.yaml"
    config.write_text(f"brain:\n  recording_dir: {tmp_path / 'recordings'}\n")
    return TestClient(admin_server.create_app(config_path=str(config))), tmp_path / "missions", fakes


def _files(d):
    return {p.name: p.read_bytes() for p in d.iterdir() if p.name.startswith("judge-")}


# ---------- which steps, and what a judge is told ----------


def test_the_sample_is_even_over_the_choices_and_leaves_the_waits_out():
    trace = _steps(["LEFT"] + ["WAIT"] * 50 + ["GOAL"] * 9 + ["WAIT"] * 50 + ["STOP"])
    frames = {s["frame"] for s in trace}
    picks = walk_eval.judge_steps(trace, frames, 4)
    assert [p["step"]["action"] for p in picks] == ["LEFT", "GOAL", "GOAL", "STOP"]
    assert picks == walk_eval.judge_steps(trace, frames, 4)
    assert [s["action"] for s in picks[-1]["before"]] == ["WAIT"] * 6       # from the whole mission


def test_a_mission_of_waits_is_sampled_over_them_and_a_missing_frame_is_no_step():
    trace = _steps(["WAIT"] * 10)
    assert len(walk_eval.judge_steps(trace, {s["frame"] for s in trace}, 4)) == 4
    assert [p["file"] for p in walk_eval.judge_steps(trace, {"frame-0003.jpg"}, 4)] == ["frame-0003.jpg"]
    assert walk_eval.judge_steps(trace, set(), 4) == []
    assert walk_eval.judge_steps([], {"frame-0000.jpg"}, 4) == []


def test_the_prompt_has_the_choice_and_not_what_came_of_it():
    trace = _steps(["LEFT", "FORWARD", "FORWARD"])
    for s in trace[1:]:
        s.update(executed=False, detail="Blocked FORWARD: distance=19.4cm")
    pick = walk_eval.judge_steps(trace, {trace[2]["frame"]}, 8)[0]
    meta = {"kind": "find", "target_object": "red backpack", "body": "sim:x", "outcome": "found"}
    text = walk_eval.mission_judge_prompt(meta, pick)
    assert "then chose: FORWARD\n" in text
    assert "oldest first: LEFT, FORWARD (refused)." in text
    assert "red backpack" in text and "simulator" in text and "found" not in text.split("What the")[0]
    survey = walk_eval.mission_judge_prompt({"kind": "survey", "body": "hardware"}, pick)
    assert "surveying a house" in survey and "simulator" not in survey


@pytest.mark.parametrize("step,note,mark", [
    ({"action": "FORWARD", "executed": False, "detail": "Blocked FORWARD: distance=19.4cm"},
     "hall, free space some", "FORWARD (refused)"),
    ({"action": "FORWARD", "executed": False, "detail": "closing in: Blocked FORWARD: distance=19.4cm"},
     "hall, free space some", "FORWARD (refused)"),
    ({"action": "FORWARD", "executed": False, "detail": "FORWARD refused by explore: a known low thing"},
     "hall, free space some", "FORWARD (refused)"),
    ({"action": "FORWARD", "executed": True, "detail": {"action": "drive_forward", "moved_m": 0.1}},
     "hall, free space some", "FORWARD"),
    ({"action": "GOAL", "executed": True, "detail": "goal sent (frontier) to (1.6, 1.5)"},
     "goal sent (frontier) to (1.6, 1.5) -- hall, free space some", "GOAL"),
], ids=["blocked", "closing-in", "hazard", "moved", "goal"])
def test_explores_note_does_not_say_what_came_of_the_move(step, note, mark):
    """Found by the code review: explore's reasoning starts with the reply."""
    step = {**step, "seq": 1, "reasoning": f"{step['detail']} -- hall, free space some"}
    text = walk_eval.mission_judge_prompt({}, {"step": step, "before": [step]})
    assert f'at that step: "{note}")' in text and f"oldest first: {mark}." in text
    assert "Blocked" not in text and "refused by explore" not in text and "moved_m" not in text


def test_the_named_cost_covers_the_longest_prompt_on_a_720p_frame():
    pick = {"step": {"action": "LOOK_CENTER", "reasoning": "x" * 900}, "before": [
        {"action": "LOOK_CENTER", "executed": False, "detail": "Blocked x"}] * walk_eval.HISTORY_WINDOW}
    text = walk_eval.mission_judge_prompt({"target_object": "x" * 100, "body": "sim:x"}, pick)
    assert len(text) / 3 + 1280 * 720 / 750 <= admin_prices.MISSION_JUDGE_IN_TOKENS


# ---------- one model's record ----------


def _of(model, said):
    picks = [{"seq": i, "file": f"frame-{i:04d}.jpg", "step": {"action": "LEFT"}} for i in range(len(said))]
    return walk_eval.mission_judge_record(model, picks, [
        (None, "ReadTimeoutError", None) if s is None else
        ({"sensible": s, "better_action": None, "why": ""}, None, {"input_tokens": 10, "output_tokens": 1})
        for s in said])


def test_a_score_needs_every_step_answered():
    whole = _of(OPUS, [True, True, True, False])
    assert (whole["score"], whole["verdict"], whole["answered"]) == (75, "good", 4)
    assert whole["usage"] == {"input_tokens": 40, "output_tokens": 4}
    part = _of(OPUS, [True, True, True, None])
    assert (part["score"], part["verdict"], part["answered"], part["asked"]) == (None, None, 3, 4)
    assert part["steps"][3] == {"seq": 3, "file": "frame-0003.jpg", "action": "LEFT",
                                "error": "ReadTimeoutError"}
    assert _of(OPUS, [])["score"] is None


def test_agreement_counts_steps_both_answered_and_never_across_samples():
    a, b = _of("a", [True, True, False, False, None]), _of("b", [True, False, False, True, True])
    assert walk_eval.judge_agreement([a, b]) == [
        {"models": ["a", "b"], "share": 0.5, "compared": 4, "agreed": 2, "both_sensible": 1, "both_not": 1}]
    other = walk_eval.judge_agreement([a, _of("c", [True])])[0]
    assert other["share"] is None and "agreed" not in other
    old = {**b, "version": 0}
    assert walk_eval.judge_agreement([a, old])[0]["share"] is None
    nothing = walk_eval.judge_agreement([a, _of("d", [None] * 5)])[0]
    assert (nothing["share"], nothing["compared"]) == (None, 0)
    assert len(walk_eval.judge_agreement([a, b, _of("d", [True] * 5)])) == 3


@pytest.mark.parametrize("reply", [
    '{"better_action": "LEFT", "why": "no verdict"}', '{"sensible": "yes"}', "not json", '{"sensible": tru'])
def test_a_reply_without_a_plain_verdict_is_a_failed_step_and_was_billed(reply):
    pick = {"seq": 1, "file": "f", "step": {"action": "LEFT"}, "before": []}
    opinion, error, usage = walk_eval.judge_step(Judge(lambda n: reply), OPUS, b"x", "jpeg", {}, pick)
    assert opinion is None and error.startswith("unusable reply")
    assert usage == {"input_tokens": 1000, "output_tokens": 100}


def test_naming_the_same_action_is_sensible_as_on_the_walk_card():
    pick = {"seq": 1, "file": "f", "step": {"action": "GOAL"}, "before": []}
    say = Judge(lambda n: '{"sensible": false, "better_action": "GOAL", "why": "x"}')
    assert walk_eval.judge_step(say, OPUS, b"x", "jpeg", {}, pick)[0]["sensible"] is True


# ---------- the models offered ----------


def test_only_priced_confirmed_models_are_offered_each_with_its_own_file():
    ids = [c["id"] for c in admin_prices.judge_choices()]
    assert {OPUS, ASTRA} <= set(ids)
    assert set(ids) == {c["id"] for c in admin_prices.MODELS["bedrock"]["navigate_choices"]
                        if c["id"] in admin_prices.PRICES_PER_MTOK}
    assert len({mission_judge_routes.judge_file(i) for i in ids}) == len(ids)


def test_the_client_goes_to_the_models_region_and_never_retries_by_itself(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    made = []
    monkeypatch.setattr(boto3, "client", lambda name, **kw: made.append(kw))
    mission_judge_routes.bedrock_client("us.anthropic.claude-fable-5-1")
    mission_judge_routes.bedrock_client(OPUS)
    assert [m["region_name"] for m in made] == ["us-east-1", None]
    assert made[0]["config"].retries["total_max_attempts"] == 1


# ---------- the routes ----------


def test_each_model_judges_the_same_steps_and_is_stored_apart(lab):
    c, root, fakes = lab
    d = _record(root)
    before = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
    free = c.get(URL).json()
    assert (free["steps"], free["judges"], free["agreement"]) == (8, [], [])
    fakes[ASTRA].says = lambda n: False
    r = c.post(URL, json={"model_ids": [OPUS, ASTRA], "calls": 16})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(j["model_id"], j["score"], j["verdict"]) for j in body["judges"]] == [
        (OPUS, 100, "good"), (ASTRA, 0, "poor")]
    assert body["agreement"][0]["share"] == 0.0 and body["agreement"][0]["compared"] == 8
    # The no-model score is score_mission()'s own, untouched by either.
    assert body["card"] == free["card"] and body["card"]["basis"] == "no-judge"
    assert body["card"]["score"] is not None
    shown = {m: sorted(x["content"][0]["image"]["source"]["bytes"] for x in fakes[m].calls) for m in fakes}
    assert shown[OPUS] == shown[ASTRA] and len(shown[OPUS]) == 8
    assert fakes[OPUS].calls[0]["extra"] and not fakes[ASTRA].calls[0]["extra"]        # effort, by the list
    assert sorted(_files(d)) == ["judge-us.anthropic.claude-opus-5-5.json", "judge-us.openai.gpt-6-astra.json"]
    assert {k: v for k, v in body.items()} == c.get(URL).json()
    assert {p.name: p.read_bytes() for p in d.iterdir()
            if p.is_file() and not p.name.startswith("judge-")} == before


def test_asking_one_model_again_leaves_the_others_file_alone(lab):
    c, root, fakes = lab
    d = _record(root)
    c.post(URL, json={"model_ids": [OPUS, ASTRA], "calls": 16})
    before = _files(d)
    fakes[ASTRA].says = lambda n: False
    c.post(URL, json={"model_ids": [ASTRA], "calls": 8})
    after = _files(d)
    changed = [n for n in before if before[n] != after[n]]
    assert changed == ["judge-us.openai.gpt-6-astra.json"] and len(fakes[OPUS].calls) == 8


def test_the_estimate_names_each_model_and_makes_no_call(lab):
    c, root, fakes = lab
    _record(root)
    e = c.get(URL + "/estimate", params={"model_id": [OPUS, ASTRA]}).json()
    assert (e["steps"], e["calls"]) == (8, 16)
    assert [(x["judge_model_id"], x["calls"]) for x in e["estimates"]] == [(OPUS, 8), (ASTRA, 8)]
    assert [x["usd"] for x in e["estimates"]] == [
        pytest.approx(8 * (2400 * 4.4 + 600 * 22) / 1e6), pytest.approx(8 * (2400 * 11 + 600 * 55) / 1e6)]
    assert not fakes[OPUS].calls and not fakes[ASTRA].calls


@pytest.mark.parametrize("body,status", [
    ({"model_ids": [OPUS], "calls": 16}, 409),               # another count than confirmed
    ({"model_ids": [], "calls": 0}, 422),
    ({"model_ids": ["amazon.nova-lite-v1:0"], "calls": 8}, 422),      # no price here
    ({"model_ids": ["made-up"], "calls": 8}, 422),
    ({"model_ids": [OPUS]}, 422),
], ids=["count", "none", "unpriced", "unknown", "unconfirmed"])
def test_a_request_the_person_did_not_confirm_spends_nothing(lab, body, status):
    c, root, fakes = lab
    d = _record(root)
    assert c.post(URL, json=body).status_code == status
    assert not fakes[OPUS].calls and not fakes[ASTRA].calls and not _files(d)


def test_with_the_judge_off_nothing_is_asked(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)
    monkeypatch.setattr(admin_server, "JUDGE_ENABLED", False)
    assert c.post(URL, json={"model_ids": [OPUS], "calls": 8}).status_code == 409
    assert c.get(URL + "/estimate", params={"model_id": OPUS}).json()["calls"] == 0
    assert c.get(URL).json()["judge_enabled"] is False and not fakes[OPUS].calls


def test_a_frame_that_cannot_be_read_stops_it_before_any_call(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)
    real = mission_judge_routes.LocalWalkStore.read_bytes

    def read(self, walk, name):
        if name == "frame-0029.jpg":
            raise OSError("disk")
        return real(self, walk, name)
    monkeypatch.setattr(mission_judge_routes.LocalWalkStore, "read_bytes", read)
    r = c.post(URL, json={"model_ids": [OPUS], "calls": 8})
    assert r.status_code == 503 and "No model was asked" in r.json()["detail"] and not fakes[OPUS].calls


def test_a_client_that_cannot_be_built_says_no_model_was_asked(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)

    def no_region(m):
        raise ValueError("You must specify a region.")
    monkeypatch.setattr(mission_judge_routes, "bedrock_client", no_region)
    r = c.post(URL, json={"model_ids": [OPUS], "calls": 8})
    assert r.status_code == 503 and "No model was asked" in r.json()["detail"]


def test_a_store_that_fails_after_the_calls_does_not_lose_the_answers(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)
    store = mission_judge_routes.LocalWalkStore

    def broken(*a, **kw):
        raise OSError("gone")

    def last(n):
        if n == 0:
            for name in ("read_text", "read_bytes", "file_exists", "list_files", "write_bytes"):
                monkeypatch.setattr(store, name, broken)
        return True
    fakes[OPUS].says = last
    r = c.post(URL, json={"model_ids": [OPUS], "calls": 8})
    assert r.status_code == 200
    assert [(j["score"], j["not_stored"]) for j in r.json()["judges"]] == [(100, True)]


def test_a_model_that_misses_steps_has_no_score_and_keeps_an_earlier_one(lab):
    c, root, fakes = lab
    d = _record(root)
    fakes[OPUS].says = lambda n: Refused("ValidationException") if n < 3 else True
    j = c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]
    assert (j["score"], j["answered"], j["asked"]) == (None, 5, 8)
    assert len(fakes[OPUS].calls) == 8                       # not a refusal that is free: asked once
    assert "123456789012" not in json.dumps(j) and "ValidationException" in json.dumps(j)
    fakes[OPUS].says = lambda n: True
    assert c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]["score"] == 100
    fakes[OPUS].says = lambda n: Refused("ReadTimeout")
    j = c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]
    assert j["score"] == 100 and j["last_incomplete"]["answered"] == 0
    assert json.loads((d / mission_judge_routes.judge_file(OPUS)).read_text())["score"] == 100


def test_an_incomplete_answer_keeps_a_complete_one_to_older_steps(lab, monkeypatch):
    """Found by the bug pass: the paid score was replaced by no score."""
    c, root, fakes = lab
    _record(root)
    c.post(URL, json={"model_ids": [OPUS], "calls": 8})
    monkeypatch.setattr(admin_server, "JUDGE_SAMPLE_FRAMES", 4)
    fakes[OPUS].says = lambda n: Refused("ReadTimeout")
    j = c.post(URL, json={"model_ids": [OPUS], "calls": 4}).json()["judges"][0]
    assert (j["score"], j["stale"], j["last_incomplete"]["asked"]) == (100, True, 4)


def test_only_an_unbilled_refusal_is_tried_again(lab):
    c, root, fakes = lab
    _record(root)
    seen = {}

    def busy_twice(n):
        frame = fakes[OPUS].calls[n]["content"][0]["image"]["source"]["bytes"]
        seen[frame] = seen.get(frame, 0) + 1
        return Refused("ThrottlingException") if seen[frame] < 3 else True
    fakes[OPUS].says = busy_twice
    assert c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]["score"] == 100
    assert len(fakes[OPUS].calls) == 24
    fakes[ASTRA].says = lambda n: TimeoutError("may have been billed")
    assert c.post(URL, json={"model_ids": [ASTRA], "calls": 8}).json()["judges"][1]["answered"] == 0
    assert len(fakes[ASTRA].calls) == 8


def test_no_call_starts_after_the_deadline(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)
    monkeypatch.setattr(mission_judge_routes, "DEADLINE_S", 0.0)
    j = c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]
    assert j["answered"] == 0 and "deadline" in j["steps"][0]["error"] and not fakes[OPUS].calls


def test_a_second_request_for_a_mission_being_judged_is_refused(lab):
    c, root, fakes = lab
    _record(root)
    gate = threading.Event()
    fakes[OPUS].says = lambda n: gate.wait(20) or True
    got = []
    t = threading.Thread(target=lambda: got.append(c.post(URL, json={"model_ids": [OPUS], "calls": 8})))
    t.start()
    try:
        until = time.monotonic() + 10
        while not fakes[OPUS].calls and time.monotonic() < until:
            threading.Event().wait(0.01)
        assert c.post(URL, json={"model_ids": [OPUS, ASTRA], "calls": 16}).status_code == 409
        assert not fakes[ASTRA].calls
    finally:
        gate.set()
        t.join(20)
    assert got[0].json()["judges"][0]["score"] == 100
    assert c.post(URL, json={"model_ids": [OPUS], "calls": 8}).status_code == 200     # free again


def test_answers_that_cannot_be_stored_are_still_returned(lab, monkeypatch):
    c, root, _ = lab
    _record(root)

    def no(self, *a):
        raise OSError("disk full")
    monkeypatch.setattr(mission_judge_routes.LocalWalkStore, "write_json", no)
    j = c.post(URL, json={"model_ids": [OPUS], "calls": 8}).json()["judges"][0]
    assert j["score"] == 100 and j["not_stored"] is True


def test_judges_of_other_steps_are_marked_and_not_compared(lab, monkeypatch):
    c, root, _ = lab
    _record(root)
    c.post(URL, json={"model_ids": [OPUS], "calls": 8})
    monkeypatch.setattr(admin_server, "JUDGE_SAMPLE_FRAMES", 4)
    body = c.post(URL, json={"model_ids": [ASTRA], "calls": 4}).json()
    assert [(j["model_id"], j["stale"]) for j in body["judges"]] == [(OPUS, True), (ASTRA, False)]
    assert body["agreement"][0]["share"] is None


@pytest.mark.parametrize("name,status", [("nope", 404), ("a..b", 400), ("walk", 404)])
def test_a_name_that_is_no_mission_is_refused(lab, name, status):
    c, root, _ = lab
    _record(root, name="walk", source="stream")
    assert c.get(f"/recording/missions/{name}/judges").status_code == status
    assert c.post(f"/recording/missions/{name}/judges",
                  json={"model_ids": [OPUS], "calls": 8}).status_code == status


def test_the_judges_are_behind_the_secret(lab, monkeypatch):
    c, root, fakes = lab
    _record(root)
    monkeypatch.setenv("APP_SHARED_SECRET", "s")
    assert c.get(URL).status_code == 401
    assert c.get(URL + "/estimate", params={"model_id": OPUS}).status_code == 401
    assert c.post(URL, json={"model_ids": [OPUS], "calls": 8}).status_code == 401
    assert not fakes[OPUS].calls


def test_in_the_bucket_missions_sit_beside_the_walks():
    from control.walk_store import S3WalkStore
    s = mission_judge_routes.mission_store(S3WalkStore("b", client=object()), {})
    assert s.describe() == "s3://b/missions"
    assert mission_judge_routes._folder(s, MISSION)._key("sensors", "scan.jsonl") == \
        f"missions/{MISSION}/sensors/scan.jsonl"


# ---------- C6 as measured (2026-12-24, the desktop simulator, a paid run) ----------


def test_c6_as_measured():
    """evaluations/mission-record-3373/e.json, recomputed from what each
    model said, not from the scores beside it."""
    from tests.conftest import REPO_ROOT
    d = json.loads((REPO_ROOT / "evaluations" / "mission-record-3373" / "e.json").read_text())
    assert d["models"] == [OPUS, ASTRA] and len(d["missions"]) == 5
    scores, agreed, tokens, named = [], [], {OPUS: [0, 0], ASTRA: [0, 0]}, 0.0
    for r in d["missions"]:
        assert r["done"] and r["record_unchanged"] and len(r["tries"]) == 1      # no repeat was needed
        t = r["tries"][0]
        named += t["named_usd"]
        assert "16 paid calls: 8 to the judge (opus-5-5), 8 to the judge (gpt-6-astra)." in t["confirm"]
        assert "about $0.67" in t["confirm"]
        said = {j["model_id"]: j["said"] for j in t["judges"]}
        a, b = said[OPUS], said[ASTRA]
        assert len(a) == len(b) == 8 and None not in a + b                         # criterion 1
        for j in t["judges"]:
            assert j["score"] == round(100 * sum(j["said"]) / 8) and not j["errors"]
            assert f"{j['score']} {j['verdict']}" in " ".join(r["card_text"])      # criterion 2
            tokens[j["model_id"]][0] += j["usage"]["input_tokens"]
            tokens[j["model_id"]][1] += j["usage"]["output_tokens"]
        same = sum(x == y for x, y in zip(a, b, strict=True))
        assert t["agreement"][0]["agreed"] == same and f"agreed on {same} of 8" in " ".join(r["card_text"])
        assert f"no model {t['no_model']['score']} " in " ".join(r["card_text"])
        scores.append((t["no_model"]["score"], round(100 * sum(a) / 8), round(100 * sum(b) / 8)))
        agreed.append(same)
    assert scores == [(97, 38, 38), (38, 25, 38), (84, 100, 100), (14, 100, 100), (77, 100, 100)]
    assert agreed == [8, 7, 8, 8, 8]
    assert d["missions"][0]["cancel"]["requests_sent"] == 0 == d["missions"][0]["cancel"]["files"]
    opus = (tokens[OPUS][0] * 4.4 + tokens[OPUS][1] * 22) / 1e6                    # criterion 3
    astra = (tokens[ASTRA][0] * 11 + tokens[ASTRA][1] * 55) / 1e6
    assert tokens == {OPUS: [32446, 5110], ASTRA: [22515, 1910]}
    assert (round(opus, 3), round(astra, 3)) == (0.255, 0.353)
    assert opus + astra == pytest.approx(d["reported_usd"], abs=5e-4)
    with_image = astra + 40 * 610 * 11 / 1e6
    assert round(with_image, 3) == 0.621
    assert (d["ledger_usd"], d["cap_usd"]) == (3.3265, 5.0)
    assert named == pytest.approx(d["ledger_usd"], abs=1e-3) and opus + with_image < named
