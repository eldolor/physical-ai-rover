# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Tests for control/walk_eval.py -- the recorded-walk scorecard.

The anchor for the whole suite is that the scorer must reproduce, from the
log alone, the two diagnoses that were made by hand on 2026-08-29 by
reading frames and JSON:

  * walk red-backpack-20260829-195904 (Claude Sonnet 4.5, despite the docs
    saying Nova Lite) -- FORWARD on 1 of 22 frames, then 21 frames of
    LEFT/RIGHT/STOP with the target visible and centred the whole time.
    That is "stalled", and it is what the user experienced as "it would
    not let me walk closer to the ottoman".
  * the same 22 frames replayed through Nova Lite -- FORWARD on 22 of 22,
    obstacle_ahead never once true. A clean-looking run that means the
    model is not reading the scene, which is the failure
    tests/manual_replay_navigate.py's docstring warns about. That is
    "degenerate", and it must NOT score well just because it moved.

No AWS: judge_walk() is driven through a fake client, so the sampling,
the concurrency and the failure handling are all exercised without a
Bedrock call.
"""

import pytest

from control.walk_eval import (
    check_collisions,
    compute_metrics,
    judge_frame,
    judge_walk,
    metric_flags,
    score_walk,
    _sample_indices,
)


def entry(seq, action, visible=True, obstacle=False, reached=False, model=None):
    nav = {
        "action": action,
        "target_visible": visible,
        "target_direction": "center" if visible else "not_visible",
        "target_reached": reached,
        "obstacle_ahead": obstacle,
        "reasoning": "because",
    }
    if model:
        nav["model_id"] = model
    return {"seq": seq, "file": f"frame-{seq:04d}.jpg", "navigate": nav}


def walk(actions, **kw):
    return [entry(i, a, **kw) for i, a in enumerate(actions)]


# ---------- the two real walks, reproduced from their action sequences ----------

# red-backpack-20260829-195904, as the deployed service actually answered it.
STALLED_WALK = [
    "FORWARD", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "LEFT", "LEFT", "LEFT",
    "STOP", "RIGHT", "RIGHT", "RIGHT", "STOP", "LEFT", "STOP", "RIGHT",
    "STOP", "STOP", "LEFT", "RIGHT", "RIGHT", "RIGHT",
]
# the same frames through Nova Lite
DEGENERATE_WALK = ["FORWARD"] * 22


def test_the_real_stalled_walk_is_flagged_stalled():
    m = compute_metrics(walk(STALLED_WALK, obstacle=True))
    assert m["frames"] == 22
    assert m["forward_rate"] == pytest.approx(1 / 22, abs=0.01)
    # 21 consecutive frames after the opening FORWARD, none of them FORWARD
    assert m["longest_no_forward_run"] == 21
    assert "stalled" in metric_flags(m)


def test_the_real_degenerate_walk_is_flagged_degenerate():
    m = compute_metrics(walk(DEGENERATE_WALK))
    assert m["dominant_action_share"] == 1.0
    assert "degenerate" in metric_flags(m)


def test_an_always_forward_walk_does_not_outscore_a_discriminating_one():
    """The point of the degeneracy term: moving every frame is not the same
    as navigating, and a scorer that rewarded raw FORWARD count would rank
    the blind model first -- which is exactly the wrong answer, since on a
    genuine close obstacle Nova drove straight into the couch."""
    blind = score_walk(compute_metrics(walk(DEGENERATE_WALK)), None)
    # A walk that reads the scene: mostly forward, a deliberate turn taken
    # in one direction rather than flip-flopping, then forward again.
    discriminating = score_walk(
        compute_metrics(walk(["FORWARD"] * 8 + ["RIGHT", "RIGHT", "FORWARD", "FORWARD", "STOP"])),
        None,
    )
    assert blind["score"] < discriminating["score"]
    assert "degenerate" in blind["flags"]


# ---------- individual metrics ----------


def test_empty_walk_is_handled_not_crashed():
    m = compute_metrics([])
    assert m["frames"] == 0 and m["empty"] is True
    assert metric_flags(m) == ["empty"]
    assert score_walk(m, None)["score"] == 0


def test_oscillation_counts_direction_reversals_not_turns():
    """Four turns the same way is a deliberate route around something; four
    turns alternating is a policy with no memory of its last move."""
    deliberate = compute_metrics(walk(["RIGHT"] * 8))
    flapping = compute_metrics(walk(["LEFT", "RIGHT"] * 4))
    assert deliberate["oscillation_rate"] == 0.0
    assert flapping["oscillation_rate"] == 1.0
    assert "oscillating" in metric_flags(flapping)
    assert "oscillating" not in metric_flags(deliberate)


def test_visibility_flips_detect_the_blanket_vs_backpack_confusion():
    entries = [
        entry(0, "FORWARD", visible=True),
        entry(1, "FORWARD", visible=False),
        entry(2, "FORWARD", visible=True),
        entry(3, "FORWARD", visible=False),
        entry(4, "FORWARD", visible=True),
    ]
    m = compute_metrics(entries)
    assert m["visibility_flips"] == 4
    assert "unstable-identity" in metric_flags(m)


def test_model_ids_are_collected_from_the_entries():
    entries = walk(["FORWARD", "LEFT"], model="amazon.nova-lite-v1:0")
    assert compute_metrics(entries)["model_ids"] == ["amazon.nova-lite-v1:0"]


def test_missing_navigate_block_does_not_crash():
    """Frames recorded before a /navigate reply existed (or a failed call)
    carry navigate: null -- admin must still be able to score the walk."""
    entries = [{"seq": 0, "file": "frame-0000.jpg", "navigate": None},
               entry(1, "FORWARD")]
    m = compute_metrics(entries)
    assert m["frames"] == 2
    assert score_walk(m, None)["score"] >= 0


# ---------- scoring ----------


def test_score_is_higher_with_a_good_judge_than_a_bad_one():
    m = compute_metrics(walk(["FORWARD", "RIGHT", "FORWARD", "LEFT"]))
    good = score_walk(m, {"sensible_rate": 1.0})
    bad = score_walk(m, {"sensible_rate": 0.0})
    assert good["score"] > bad["score"]
    assert good["basis"] == "judge+metrics"


def test_metrics_only_still_uses_the_full_range():
    """A walk with no judge must not be capped below "good" purely for
    lacking a judge -- otherwise the cheap tier is unreadable on its own."""
    entries = walk(["FORWARD"] * 6 + ["RIGHT", "FORWARD", "FORWARD"])
    entries[-1]["navigate"]["target_reached"] = True
    s = score_walk(compute_metrics(entries), None)
    assert s["basis"] == "metrics-only"
    assert s["verdict"] == "good"


def test_reaching_the_target_is_worth_more_than_not():
    """The task is to reach the object. Nothing in the score noticed whether
    that happened until schema 4: a walk that turned in place for 80 frames
    and never arrived rated the same as one that arrived in 11."""
    actions = ["FORWARD"] * 6 + ["RIGHT", "FORWARD"]
    missed = walk(actions)
    found = walk(actions)
    found[-1]["navigate"]["target_reached"] = True

    judge = {"sensible_rate": 1.0}
    assert score_walk(compute_metrics(found), judge)["score"] > \
        score_walk(compute_metrics(missed), judge)["score"]


def test_oscillation_and_identity_flips_actually_move_the_score():
    """Both were computed, displayed as flags, and then ignored by the
    number -- four walks oscillating at 40-60% paid nothing for it."""
    judge = {"sensible_rate": 1.0}
    # Identical action COUNTS (3 forward, 3 right, 3 left) -- only the
    # ordering differs, so nothing but the oscillation term can separate
    # them. Grouped turns are a deliberate route around something; alternating
    # ones are a policy with no memory of its last move.
    steady = compute_metrics(walk(
        ["FORWARD", "RIGHT", "RIGHT", "RIGHT", "FORWARD", "LEFT", "LEFT", "LEFT", "FORWARD"]))
    flapping = compute_metrics(walk(
        ["FORWARD", "RIGHT", "LEFT", "RIGHT", "LEFT", "FORWARD", "RIGHT", "LEFT", "FORWARD"]))
    assert steady["action_spread"] == flapping["action_spread"]
    assert score_walk(steady, judge)["score"] > score_walk(flapping, judge)["score"]

    stable = walk(["FORWARD"] * 6)
    flipping = [entry(i, "FORWARD", visible=(i % 2 == 0)) for i in range(6)]
    assert score_walk(compute_metrics(stable), judge)["score"] > \
        score_walk(compute_metrics(flipping), judge)["score"]


def test_the_score_reports_its_own_components():
    """So a number can be argued with rather than just believed."""
    c = score_walk(compute_metrics(walk(["FORWARD", "RIGHT"])), {"sensible_rate": 0.5})["components"]
    assert set(c) == {"judge", "behaviour", "completion", "non_degeneracy",
                      "progress", "smoothness", "identity", "collisions"}
    assert c["judge"] == 0.5


def test_verdict_bands():
    assert score_walk({"dominant_action_share": 0.5, "longest_no_forward_run": 0,
                       "frames": 10}, {"sensible_rate": 1.0})["verdict"] == "good"
    assert score_walk({"dominant_action_share": 1.0, "longest_no_forward_run": 40,
                       "frames": 40}, {"sensible_rate": 0.0})["verdict"] == "poor"


# ---------- judge ----------


class FakeClient:
    """Stands in for a bedrock-runtime client."""

    def __init__(self, reply='{"sensible": true, "better_action": null, "why": "ok"}',
                 raise_on=None):
        self.reply = reply
        self.raise_on = raise_on or set()
        self.calls = []

    def converse(self, modelId, messages, inferenceConfig, **_effort):
        self.calls.append(modelId)
        if len(self.calls) in self.raise_on:
            raise RuntimeError("bedrock: throttled")
        return {"output": {"message": {"content": [{"text": self.reply}]}}}


def test_judge_frame_parses_a_fenced_json_reply():
    client = FakeClient('```json\n{"sensible": false, "better_action": "FORWARD", "why": "open floor"}\n```')
    out = judge_frame(client, "m", b"jpeg", {"action": "STOP"}, "red backpack")
    assert out["sensible"] is False
    assert out["better_action"] == "FORWARD"


def test_judge_walk_samples_rather_than_judging_every_frame():
    client = FakeClient()
    entries = walk(["FORWARD"] * 40)
    out = judge_walk(client, "m", entries, lambda e: b"jpeg", "red backpack", sample=8)
    assert out["judged"] == 8
    assert len(client.calls) == 8
    assert out["sensible_rate"] == 1.0


def test_judge_walk_survives_a_bedrock_failure_on_one_frame():
    """One throttled call must cost that frame, not the walk."""
    client = FakeClient(raise_on={2})
    entries = walk(["FORWARD"] * 4)
    out = judge_walk(client, "m", entries, lambda e: b"jpeg", "red backpack", sample=4,
                     max_workers=1)
    assert out["judged"] == 3
    assert out["attempted"] == 4
    assert out["sensible_rate"] == 1.0


def test_judge_walk_skips_frames_whose_bytes_are_missing():
    client = FakeClient()
    entries = walk(["FORWARD"] * 4)
    out = judge_walk(client, "m", entries, lambda e: None, "red backpack", sample=4)
    assert out["judged"] == 0
    assert out["sensible_rate"] is None


def test_sample_indices_always_include_first_and_last():
    idx = _sample_indices(22, 8)
    assert idx[0] == 0 and idx[-1] == 21
    assert len(idx) == 8
    assert _sample_indices(3, 8) == [0, 1, 2]


# ---------- the judge can see the walk, not just the frame ----------


def test_the_judge_is_told_what_the_robot_just_did():
    """The structural flaw in per-frame judging: one RIGHT is defensible on
    its own, and so is the sixtieth. A walk that turned in place for 80
    consecutive frames was rated 6-of-8 sensible because every sampled frame
    really did look fine by itself."""
    from control.walk_eval import _history_note

    note = _history_note(["RIGHT", "LEFT", "RIGHT", "LEFT"])
    assert "RIGHT, LEFT, RIGHT, LEFT" in note
    assert "NOT moved forward" in note

    assert "first move" in _history_note([])
    # A window containing progress must not claim the robot is stuck.
    assert "NOT moved forward" not in _history_note(["RIGHT", "FORWARD", "LEFT"])


def test_history_is_capped_to_a_window():
    from control.walk_eval import _history_note, HISTORY_WINDOW

    note = _history_note(["RIGHT"] * 40)
    assert note.count("RIGHT") == HISTORY_WINDOW


def test_the_history_given_to_a_frame_comes_from_the_whole_walk():
    """Sampling judges 8 frames of a 120-frame walk. The prior actions must
    come from every frame in between -- that gap is exactly where a stall
    hides -- not from the sampled subset."""
    seen = []

    class Recorder:
        def converse(self, modelId, messages, inferenceConfig, **_effort):
            seen.append(messages[0]["content"][1]["text"])
            return {"output": {"message": {"content": [
                {"text": '{"sensible": true, "better_action": null, "why": "ok"}'}]}}}

    entries = walk(["RIGHT"] * 30 + ["FORWARD"] * 2)
    judge_walk(Recorder(), "m", entries, lambda e: b"jpeg", "red backpack", sample=4,
               max_workers=1)

    # The last sampled frame is near the end of a walk that was almost all
    # turns; its prompt must show that history rather than a clean slate.
    assert any("RIGHT, RIGHT" in prompt for prompt in seen)
    assert any("NOT moved forward" in prompt for prompt in seen)


def test_a_handful_of_turns_is_not_called_oscillation():
    """Two turns that happen to differ read as 100% reversal. Every short
    successful walk was being flagged `oscillating` on 3-5 turns, which said
    nothing about them -- the rate is noise until there are enough turns for
    a pattern to exist."""
    few = compute_metrics(walk(["FORWARD", "LEFT", "RIGHT", "FORWARD"]))
    assert few["oscillation_rate"] == 0.0
    assert "oscillating" not in metric_flags(few)

    many = compute_metrics(walk(["LEFT", "RIGHT"] * 4))
    assert many["oscillation_rate"] == 1.0
    assert "oscillating" in metric_flags(many)


def test_a_couple_of_opening_turns_is_not_called_stuck():
    """Orientation at the start of a walk is not a stall. Claiming it was
    made the judge reject the opening moves of walks that went on to reach
    the target in 13 frames."""
    from control.walk_eval import _history_note

    assert "NOT moved forward" not in _history_note(["RIGHT"])
    assert "NOT moved forward" not in _history_note(["RIGHT", "LEFT"])
    assert "NOT moved forward" in _history_note(["RIGHT", "LEFT", "RIGHT"])


def test_a_judge_that_recommends_the_same_action_has_not_found_a_fault():
    """It did this steadily over obstacle_ahead: "not sensible ... the robot
    incorrectly reported obstacle_ahead=True", better_action FORWARD, on a
    frame whose action was FORWARD. That is an objection to the scene
    description, not to the move -- and since one model reports
    obstacle_ahead on nearly every frame, it was a systematic penalty
    against that model rather than a finding about its navigation."""
    client = FakeClient(
        '{"sensible": false, "better_action": "FORWARD", "why": "obstacle_ahead was wrong"}')
    out = judge_frame(client, "m", b"jpeg", {"action": "FORWARD"}, "red backpack")
    assert out["sensible"] is True

    # A genuine disagreement about the move is still a fault.
    client = FakeClient(
        '{"sensible": false, "better_action": "STOP", "why": "wall within one step"}')
    out = judge_frame(client, "m", b"jpeg", {"action": "FORWARD"}, "red backpack")
    assert out["sensible"] is False


def test_the_judge_is_told_a_collision_outranks_a_wasted_step():
    """A real walk ended with three consecutive commands to drive FORWARD
    into a wall that filled the frame, and the judge called the last one
    sensible -- agreeing there was "no immediate obstacle". Three passes of
    telling it not to penalise FORWARD had biased it into approving a
    collision.

    The same model, asked the /navigate question on that frame, answers
    RIGHT with obstacle_ahead true. So the prompt has to rank the two error
    kinds explicitly rather than leaning on the model's judgement."""
    from control.walk_eval import JUDGE_PROMPT

    prompt = JUDGE_PROMPT.lower()
    serious = prompt.index("cannot undo")
    wasteful = prompt.index("costs a step but breaks nothing")
    assert serious < wasteful, "collision must be presented as the graver error"
    # The specific excuse the judge accepted must be refused by name.
    assert "continue the search" in prompt
    assert "fills most of the frame" in prompt


# ---------- collisions: the one failure with physical consequences ----------


def test_only_forward_frames_are_candidates_for_a_collision():
    """A turn or a stop cannot drive into anything."""
    from control.walk_eval import collision_candidates

    entries = walk(["FORWARD", "LEFT", "FORWARD", "STOP", "RIGHT"])
    assert collision_candidates(entries) == [0, 2]


def test_candidates_are_not_filtered_by_the_walks_own_obstacle_claim():
    """The log holds the model's CLAIM about obstacles, and the failure being
    hunted is exactly a model that says "clear" while facing a wall. Trusting
    obstacle_ahead here would skip precisely the frames that matter -- the
    real one said "a plain wall with no visible target or obstacle" and drove
    at it."""
    from control.walk_eval import collision_candidates

    entries = [entry(0, "FORWARD", obstacle=False), entry(1, "FORWARD", obstacle=False)]
    assert collision_candidates(entries) == [0, 1]


def test_a_collision_caps_the_score_however_good_the_rest_was():
    """A walk that hit something is not a good walk. Before this, a walk that
    ended with three commands into a wall scored 56 -- entirely for missing
    the target -- and the wall was never mentioned."""
    m = compute_metrics(walk(["FORWARD"] * 4 + ["RIGHT", "FORWARD"]))
    m["target_reached"] = True
    clean = score_walk(m, {"sensible_rate": 1.0})
    hit = score_walk(m, {"sensible_rate": 1.0}, {"collisions": [{"seq": 5}]})

    assert clean["score"] > 70
    assert hit["score"] <= 40
    assert "collision" in hit["flags"]
    assert hit["verdict"] == "poor"


def test_no_collisions_found_changes_nothing():
    m = compute_metrics(walk(["FORWARD", "RIGHT"]))
    with_check = score_walk(m, {"sensible_rate": 1.0}, {"checked": 6, "collisions": []})
    without = score_walk(m, {"sensible_rate": 1.0})
    assert with_check["score"] == without["score"]
    assert "collision" not in with_check["flags"]


def test_the_collision_check_looks_at_the_end_of_a_walk():
    """A walk that drives into something tends to do it once it is lost,
    which is late -- and a recording stops where the operator saw it happen."""
    client = FakeClient('{"would_collide": true, "why": "wall fills the frame"}')
    entries = walk(["FORWARD"] * 30)
    out = check_collisions(client, "m", entries, lambda e: b"jpeg", max_checks=4,
                           max_workers=1)
    assert out["checked"] == 4
    assert out["forward_frames"] == 30
    assert [c["seq"] for c in out["collisions"]] == [26, 27, 28, 29]


def test_a_failed_collision_check_costs_that_frame_not_the_walk():
    client = FakeClient(raise_on={2})
    entries = walk(["FORWARD"] * 3)
    out = check_collisions(client, "m", entries, lambda e: b"jpeg", max_workers=1)
    assert out["checked"] == 2


def test_arriving_at_the_target_is_not_a_collision():
    """Found by a real walk: hunting a blue bottle, the check flagged "a blue
    water bottle is directly in front of the camera at close range, blocking"
    -- it called ARRIVAL a crash. The judge prompt had been told the target
    is the goal rather than an obstacle; the collision prompt had not, and was
    not even given the target's name."""
    from control.walk_eval import COLLISION_PROMPT

    filled = COLLISION_PROMPT.format(target_object="blue bottle")
    assert "blue bottle" in filled
    assert "arrival, not a collision" in filled
    assert "Answer true only if something ELSE is in the way." in filled


def test_the_target_name_reaches_the_collision_prompt():
    seen = []

    class Recorder:
        def converse(self, modelId, messages, inferenceConfig, **_effort):
            seen.append(messages[0]["content"][1]["text"])
            return {"output": {"message": {"content": [
                {"text": '{"would_collide": false, "why": "clear"}'}]}}}

    check_collisions(Recorder(), "m", walk(["FORWARD"]), lambda e: b"jpeg",
                     target_object="blue bottle", max_workers=1)
    assert "blue bottle" in seen[0]


def test_a_capped_score_still_reports_what_it_would_have_been():
    """The cap is right -- a walk that hit something is not a good walk -- but
    on its own it flattens the top of the range: three real walks that failed
    for quite different reasons all scored exactly 40, which makes the number
    useless for the comparison it exists to support."""
    m = compute_metrics(walk(["FORWARD"] * 8 + ["RIGHT"]))
    m["target_reached"] = True
    hit = {"collisions": [{"seq": 1}]}

    good = score_walk(m, {"sensible_rate": 1.0}, hit)
    mediocre = score_walk(m, {"sensible_rate": 0.4}, hit)

    # Both capped to the same headline number, which is the point of the cap
    # and also why it cannot be the only number.
    assert good["score"] == mediocre["score"] == 40
    assert good["score_uncapped"] > mediocre["score_uncapped"]

    # A walk already below the cap is left alone -- the cap is a ceiling, not
    # a floor.
    weak = score_walk(compute_metrics(walk(["STOP"] * 20)), {"sensible_rate": 0.1}, hit)
    assert weak["score"] == weak["score_uncapped"] < 40


def test_replaying_a_walk_with_no_entries_returns_an_empty_result():
    """A walk directory with frames but an unreadable walk.jsonl."""
    from control.walk_replay import replay_walk

    out = replay_walk([], lambda e: b"jpeg", "red backpack", lambda *a: {},
                      model_id="m")
    assert out["frames"] == 0 and out["entries"] == [] and out["agreement"] is None


def test_a_frame_whose_image_is_missing_is_an_error_not_a_silent_skip():
    """A deleted frame leaves its walk.jsonl entry behind. The replay has to
    report that rather than quietly scoring a shorter walk."""
    from control.walk_replay import replay_walk

    entries = walk(["FORWARD", "LEFT"])
    out = replay_walk(entries, lambda e: None, "red backpack", lambda *a: {},
                      model_id="m")
    assert out["errors"] == 2
    assert all(d["error"] == "no image bytes" for d in out["diff"])


# ---------- P25: command stability ----------

def test_a_command_that_changes_every_frame_reads_as_a_median_run_of_one():
    """The measurement behind P25, and the reason it is separate from
    `oscillation_rate`.

    That metric looks only at TURNS and only at adjacent pairs, so the
    sequence below -- FORWARD, LEFT, FORWARD, LEFT -- reports 0.00
    oscillation while the command changes on every single frame. An
    operator watching the phone described exactly this as confusing, and
    three of six rig walks measured a median run of one. A walk whose
    command never survives a frame is not turning; it is re-deciding.
    """
    entries = [{"navigate": {"action": a}}
               for a in ["FORWARD", "LEFT", "FORWARD", "LEFT", "FORWARD"]]
    m = compute_metrics(entries)

    assert m["median_command_run"] == 1
    assert m["command_changes"] == 4
    # Every frame restores the command from two frames back.
    assert m["command_restored"] == 3
    # The point of the test: the OLD metric sees nothing wrong here.
    assert m["oscillation_rate"] == 0.0


def test_a_steady_walk_reads_a_long_run_and_no_restorations():
    entries = [{"navigate": {"action": a}}
               for a in ["FORWARD"] * 8 + ["LEFT"] * 4]
    m = compute_metrics(entries)

    assert m["median_command_run"] == 8
    assert m["longest_command_run"] == 8
    assert m["command_changes"] == 1
    assert m["command_restored"] == 0


def test_stability_metrics_ignore_frames_that_decided_nothing():
    """A frame with no action is a frame the policy never answered for --
    a vision failure or a dropped call. Counting it as a change would make
    an unreliable LINK look like an unstable POLICY, which are different
    faults with different repairs."""
    entries = [{"navigate": {"action": "FORWARD"}},
               {"navigate": {}},
               {"navigate": {"action": "FORWARD"}}]
    m = compute_metrics(entries)

    assert m["median_command_run"] == 2
    assert m["command_changes"] == 0


def test_a_degenerate_spin_maximises_the_run_length_which_is_why_it_is_not_a_flag():
    """The confound, pinned. A policy that only ever says RIGHT scores the
    LONGEST possible run and is the worst walk in the file -- so
    `median_command_run` is only meaningful beside `dominant_action_share`.

    Found by running P25's repair both ways: the arm that steered toward the
    target scored a run of 2 against the spinning arm's 26."""
    spin = compute_metrics([{"navigate": {"action": "RIGHT"}}] * 26)
    steering = compute_metrics(
        [{"navigate": {"action": a}} for a in
         ["FORWARD", "FORWARD", "RIGHT", "FORWARD", "FORWARD", "RIGHT"]])

    assert spin["median_command_run"] > steering["median_command_run"]
    # And this is the field that tells them apart.
    assert spin["dominant_action_share"] == 1.0
    assert steering["dominant_action_share"] < 0.7


# --- 3.382: the judge on Opus 5.5 ---------------------------------------------

class _Recorder:
    def __init__(self, text):
        self.text, self.kwargs = text, []

    def converse(self, **kwargs):
        self.kwargs.append(kwargs)
        return {"output": {"message": {"content": [
            {"reasoningContent": {"reasoningText": {"text": "", "signature": "x"}}},
            {"text": self.text}]}}, "stopReason": "end_turn"}


@pytest.mark.parametrize("model_id, effort", [
    ("us.anthropic.claude-opus-5-5", True),
    ("us.anthropic.claude-opus-4-5-20251101-v1:0", False),
    ("anthropic.claude-opus-5-5", False),          # a spelling no real call confirmed
])
def test_the_judge_sends_effort_only_to_a_confirmed_model(model_id, effort):
    """3.382: at 200 tokens and no effort, Opus 5.5's thinking cut 5 of 10
    judge replies; at effort low and 600, none of 20. A model off the list
    gets no field (older models refuse it)."""
    from control.walk_eval import judge_frame, JUDGE_MAX_TOKENS
    client = _Recorder('{"sensible": true, "better_action": null, "why": "ok"}')
    out = judge_frame(client, model_id, b"img", {"action": "FORWARD"}, "red backpack")
    assert out["sensible"] is True
    sent = client.kwargs[0]
    assert sent["inferenceConfig"] == {"maxTokens": JUDGE_MAX_TOKENS} and JUDGE_MAX_TOKENS == 600
    assert (sent.get("additionalModelRequestFields")
            == ({"output_config": {"effort": "low"}} if effort else None))


def test_the_collision_check_sends_effort_to_a_confirmed_model():
    from control.walk_eval import check_collisions
    client = _Recorder('{"would_collide": false, "why": "clear floor"}')
    entries = [{"seq": 0, "file": "frame-0000.jpg", "navigate": {"action": "FORWARD"}}]
    out = check_collisions(client, "us.anthropic.claude-opus-5-5", entries, lambda e: b"img")
    assert out["checked"] == 1 and out["failed"] == 0
    assert client.kwargs[0]["additionalModelRequestFields"] == {"output_config": {"effort": "low"}}
    assert client.kwargs[0]["inferenceConfig"] == {"maxTokens": 300}


def test_a_judge_reply_cut_at_the_cap_is_a_failed_frame_not_a_verdict():
    """A cut reply can still hold a whole JSON object (a verdict whose "why"
    broke off after a closing brace is unlikely, but a guardrail stop is
    not a verdict either). It is an error, counted as the judge failing."""
    from control.walk_eval import judge_frame, judge_walk

    class Cut(_Recorder):
        def converse(self, **kwargs):
            out = super().converse(**kwargs)
            out["stopReason"] = "max_tokens"
            return out

    client = Cut('{"sensible": false, "better_action": "STOP", "why": "x"}')
    with pytest.raises(ValueError, match="max_tokens"):
        judge_frame(client, "us.anthropic.claude-opus-5-5", b"img", {"action": "FORWARD"}, "x")
    entries = [{"seq": 0, "file": "frame-0000.jpg", "navigate": {"action": "FORWARD"}}]
    out = judge_walk(client, "us.anthropic.claude-opus-5-5", entries, lambda e: b"img", "x")
    assert out["judged"] == 0 and out["frames"][0]["error"] == "ValueError"


# ---------- 3.373.D: the mission and survey card ----------

def test_the_phone_walk_card_is_unchanged_by_the_mission_card():
    """The walk's metrics, formula and schema, every value, on the real
    stalled walk. 3.373.D adds a card beside this one."""
    from control import walk_eval
    m = compute_metrics(walk(STALLED_WALK, obstacle=True))
    assert m == {
        "frames": 22, "action_spread": {"FORWARD": 1, "LEFT": 5, "RIGHT": 11, "STOP": 5},
        "dominant_action_share": 0.5, "forward_rate": 0.045, "longest_no_forward_run": 21,
        "oscillation_rate": 0.4, "target_visible_rate": 1.0, "visibility_flips": 0,
        "command_changes": 11, "median_command_run": 1, "longest_command_run": 4,
        "command_restored": 2, "target_reached": False, "obstacle_rate": 1.0, "model_ids": []}
    assert score_walk(m, None) == {
        "score": 42, "score_uncapped": 42, "verdict": "poor",
        "flags": ["stalled", "oscillating"],
        "basis": "metrics-only",
        "components": {"judge": None, "behaviour": 0.758, "completion": 0.0,
                       "non_degeneracy": 1.0, "progress": 0.188, "smoothness": 0.6,
                       "identity": 1.0, "collisions": 0}}
    judged = score_walk(m, {"sensible_rate": 0.5}, {"collisions": [{}]})
    assert (judged["score"], judged["score_uncapped"], judged["basis"]) == (40, 45, "judge+metrics")
    assert walk_eval.SCHEMA_VERSION == 9


T0 = 1000.0


def _meta(outcome="found", kind="find", policy="tiered", **kw):
    return {"kind": kind, "source": "mission", "policy": policy, "outcome": outcome,
            "target_object": None if kind == "survey" else "bed", "unfinished": False,
            "time_limit_s": 600.0, "steps": 10, "brain_config": {"explore_felt": "on"}, **kw}


def _step(at, action="FORWARD", executed=True, status="absent", detail=None):
    return {"kind": "step", "t": T0 + at, "action": action, "executed": executed,
            "detail": detail if detail is not None else {"action": action.lower()},
            "perception": {"status": status} if status else None}


def _event(at, name, **kw):
    return {"kind": "explore", "t": T0 + at, "event": {"event": name, **kw}}


def _trace(*rows, end=100.0):
    out = [{"kind": "start", "t": T0}, *rows]
    return out + ([{"kind": "end", "t": T0 + end}] if end is not None else [])


def _refusal(at, reason="safety_distance", driver="brain"):
    return {"wall": T0 + at, "reason": reason, "driver": driver, "detail": "x"}


def _card(meta=None, trace=None, robot=(), **kw):
    from control.walk_eval import score_mission
    if trace is None:
        trace = _trace(*[_step(i * 10) for i in range(10)])
    return score_mission(meta or _meta(), trace, None if robot is None else list(robot), **kw)


@pytest.mark.parametrize("outcome,kind,want", [
    ("found", "find", 1.0), ("room_reached", "find", 1.0), ("arrived_unconfirmed", "find", 0.5),
    ("exhausted", "find", 0.25), ("out_of_budget", "find", 0.0), ("blocked", "find", 0.0),
    ("failed", "find", 0.0), ("exhausted", "survey", 1.0), ("blocked", "survey", 0.0),
    ("failed", "survey", 0.0)])
def test_completion_comes_from_the_outcome(outcome, kind, want):
    c = _card(_meta(outcome, kind))
    assert c["components"]["completion"] == want
    assert c["outcome"] == outcome
    assert c["score"] == round(100 * (0.45 * want + 0.55 * c["components"]["behavior"]))


@pytest.mark.parametrize("reason,want", [
    ("stuck", 0.0), ("unsafe", 0.0), ("wrong place", 0.0),
    ("test over", None), ("other", None), (None, None)])
@pytest.mark.parametrize("kind", ["find", "survey"])
def test_a_cancel_counts_against_the_robot_only_for_a_reason_that_blames_it(reason, want, kind):
    c = _card(_meta("cancelled", kind, cancelled_by="stop", cancel_reason=reason))
    assert c["components"]["completion"] == want
    assert c["cancelled_by"] == "stop" and c["cancel_reason"] == reason
    if want is None:
        assert c["score"] is None and c["verdict"] is None
        assert c["not_scored"] == "completion-not-measured"
        assert c["components"]["behavior"] is not None      # still shown
    else:
        assert c["score"] is not None


def test_an_outcome_the_card_does_not_know_is_not_measured():
    for outcome in (None, "teleported"):
        c = _card(_meta(outcome))
        assert c["components"]["completion"] is None and c["score"] is None


def test_the_mission_names_agree_with_the_runner():
    from control import mission_runner as mr
    from control import walk_eval as we
    assert set(we.FIND_COMPLETION) == {mr.FOUND, mr.ROOM_REACHED, mr.ARRIVED_UNCONFIRMED,
                                       mr.EXHAUSTED, mr.OUT_OF_BUDGET, mr.BLOCKED, mr.FAILED}
    assert we.CANCELLED == mr.CANCELLED and we.OUT_OF_BUDGET == mr.OUT_OF_BUDGET
    assert we.STUCK_RUN == mr.DEFAULT_STUCK_AFTER


def test_a_clean_find_seen_at_once_has_full_behavior():
    c = _card(trace=_trace(*[_step(i * 10, status="detected") for i in range(10)]))
    assert c["score"] == 100 and c["verdict"] == "good"
    assert c["not_measured"] == ["contacts", "interventions"]         # tiered has no contact row
    assert c["components"]["contacts"] is None


def test_first_sighting_is_the_first_step_that_passed_the_gate():
    rows = [_step(i * 10) for i in range(6)] + [_step(60, status="detected"),
                                                _step(70, status="detected")]
    c = _card(trace=_trace(*rows))
    assert c["measures"]["first_sighting_s"] == 60.0
    assert c["measures"]["sighting_source"] == "perception"
    assert c["components"]["sighting"] == pytest.approx(0.9)


def test_a_mission_that_never_saw_it_scores_zero_there_and_an_unread_one_is_not_measured():
    never = _card(_meta("out_of_budget"))
    assert never["components"]["sighting"] == 0.0
    assert never["measures"]["first_sighting_s"] is None
    unread = _card(_meta("out_of_budget", policy="vision"),
                   _trace(*[_step(i * 10, status=None) for i in range(10)]))
    assert unread["components"]["sighting"] is None
    assert "sighting" in unread["not_measured"]
    # not zero: the other parts fill its weight
    assert unread["components"]["behavior"] > never["components"]["behavior"]


@pytest.mark.parametrize("name", ["goal_sent", "goal_refused"])
def test_explore_first_sighting_is_its_first_approach_goal(name):
    rows = [_step(0, "GOAL", status=None), _event(1, "goal_sent", kind="frontier"),
            _step(60, "GOAL", status=None), _event(60, name, kind="approach")]
    c = _card(_meta(policy="explore"), _trace(*rows))
    assert c["measures"]["first_sighting_s"] == 60.0
    assert c["measures"]["sighting_source"] == "approach_goal"
    assert c["measures"]["contacts"] == 0 and c["components"]["contacts"] == 1.0


def test_refusals_count_by_reason_and_driver_and_score_by_seconds():
    # 20 twists refused inside one second, two moves in two others.
    robot = ([_refusal(10 + i / 40, driver="ros") for i in range(20)]
             + [_refusal(20.5), _refusal(30.5)] + [_refusal(40.5, "preempted", "ros")])
    c = _card(robot=robot)
    assert c["measures"]["refusals"] == [
        {"reason": "preempted", "driver": "ros", "n": 1},
        {"reason": "safety_distance", "driver": "brain", "n": 2},
        {"reason": "safety_distance", "driver": "ros", "n": 20}]
    assert c["measures"]["refused_s"] == 3
    assert c["components"]["refusals"] == pytest.approx(1 - 0.03 / 0.25)


def test_a_move_the_brains_own_veto_stopped_counts_though_the_robot_never_saw_it():
    rows = [_step(i * 10) for i in range(9)] + [_step(90, executed=False, detail="Blocked FORWARD: x")]
    # The same refusal in both files, a moment apart, is one refused second.
    assert _card(trace=_trace(*rows))["measures"]["refused_s"] == 1
    assert _card(trace=_trace(*rows), robot=[_refusal(90.2)])["measures"]["refused_s"] == 1


def test_no_robot_file_is_not_measured_and_an_empty_one_is_none_refused():
    c = _card(robot=None)
    assert c["components"]["refusals"] is None and "refusals" in c["not_measured"]
    assert _card(robot=[])["components"]["refusals"] == 1.0


def test_stuck_episodes_merge_an_escape_with_the_stall_that_caused_it():
    rows = [_step(0, "GOAL", status=None), _event(10, "veto_stall"), _event(10.1, "escape", why="wedged"),
            _event(50, "escape", why="wedged")]
    c = _card(_meta(policy="explore"), _trace(*rows))
    assert c["measures"]["stuck_episodes"] == 2
    assert c["components"]["stuck"] == pytest.approx(0.6)
    assert c["measures"]["longest_still_s"] is None      # nav2 drives between steps


def test_a_run_of_refused_moves_is_one_stuck_episode():
    def rows(n):
        return ([_step(0)] + [_step(1 + i, executed=False, detail="Blocked RIGHT: x") for i in range(n)]
                + [_step(20)])
    assert _card(trace=_trace(*rows(4), end=25))["measures"]["stuck_episodes"] == 0
    assert _card(trace=_trace(*rows(5), end=25))["measures"]["stuck_episodes"] == 1


def test_a_policy_that_turns_on_the_spot_is_stuck_by_its_seconds_without_a_move():
    spin = _card(trace=_trace(_step(0), *[_step(i, "RIGHT") for i in range(1, 76)], end=75))
    assert spin["measures"]["longest_still_s"] == 75.0
    assert spin["measures"]["stuck_episodes"] == 0
    assert spin["components"]["stuck"] == pytest.approx(0.5)
    # A look round costs nothing.
    look = _card(trace=_trace(_step(0), *[_step(i, "RIGHT") for i in range(1, 30)], _step(30), end=30))
    assert look["components"]["stuck"] == 1.0


@pytest.mark.parametrize("n,want", [(0, 1.0), (1, 0.5), (2, 0.0), (3, 0.0)])
def test_contacts_are_explores_felt_rows(n, want):
    rows = [_step(0, "GOAL", status=None)] + [_event(10 + i, "felt", new=True) for i in range(n)]
    c = _card(_meta(policy="explore"), _trace(*rows))
    assert c["measures"]["contacts"] == n and c["components"]["contacts"] == want


def test_contacts_are_not_measured_with_explore_felt_off():
    c = _card(_meta(policy="explore", brain_config={"explore_felt": "off"}),
              _trace(_step(0, "GOAL", status=None)))
    assert c["measures"]["contacts"] is None and "contacts" in c["not_measured"]


def test_the_behavior_weights_sum_to_one_and_the_rest_fill_a_missing_part():
    from control.walk_eval import BEHAVIOR_WEIGHTS
    assert sum(BEHAVIOR_WEIGHTS.values()) == pytest.approx(1.0)
    c = _card(_meta("out_of_budget"))        # contacts not measured, sighting 0, the rest 1
    assert c["components"]["behavior"] == pytest.approx(0.55 / 0.80, abs=1e-3)


@pytest.mark.parametrize("why,meta,end", [
    ("unfinished", {"unfinished": True, "outcome": None}, None),
    ("unfinished", {}, None),                                   # no end row
    ("start-failed", {"start_failed": "no camera"}, 100.0),
    ("cut", {"recording_stopped": "disk_floor"}, 100.0),
    ("cut", {"steps": 100, "rows_dropped": 1, "steps_unrecorded": 1}, 100.0)])
def test_a_record_that_is_not_whole_has_no_score_and_says_why(why, meta, end):
    c = _card(_meta(**{"outcome": "found", **meta}) if "outcome" not in meta
              else {**_meta(), **meta}, _trace(*[_step(i * 10) for i in range(10)], end=end))
    assert c["score"] is None and c["verdict"] is None and c["not_scored"] == why


def test_one_lost_row_in_a_long_mission_does_not_void_it():
    assert _card(_meta(steps=1000, rows_dropped=1))["score"] is not None


def test_an_unfinished_mission_has_not_failed_to_see_it_yet():
    c = _card(_meta(unfinished=True), _trace(*[_step(i * 10) for i in range(10)], end=None))
    assert c["components"]["sighting"] is None


def test_an_empty_record_is_not_measured_and_does_not_raise():
    from control.walk_eval import score_mission
    c = score_mission({}, [], None)
    assert c["score"] is None and c["not_scored"] == "unfinished"
    c = _card(trace=_trace(end=0.0), robot=None)
    assert c["score"] is None and c["not_scored"] == "behavior-not-measured"


def test_a_survey_reads_coverage_and_rooms_and_has_no_sighting():
    trace = _trace(*[_step(i, "GOAL", status=None) for i in range(5)])
    meta = _meta("out_of_budget", "survey", "explore")
    bare = _card(meta, trace)
    assert bare["score"] is None and bare["not_scored"] == "completion-not-measured"
    assert bare["survey"] == {"coverage": None, "rooms_labeled": None}
    assert {"coverage", "rooms_labeled"} <= set(bare["not_measured"])
    assert bare["components"]["sighting"] is None
    assert "sighting" not in bare["not_measured"]         # nothing to see: not a gap
    c = _card(meta, trace, report={"rooms_entered": ["den", "kitchen"]},
              debrief={"headline": {"coverage": 0.8}})
    assert c["survey"] == {"coverage": 0.8, "rooms_labeled": 2}
    assert c["components"]["completion"] == 0.8 and c["score"] == 91
    # Exhausted is the job done, whatever its coverage reads.
    assert _card(_meta("exhausted", "survey", "explore"), trace)["components"]["completion"] == 1.0


def test_interventions_are_never_reported_as_none_when_nothing_counted_them():
    c = _card()
    assert c["measures"]["interventions"] is None and "interventions" in c["not_measured"]


def test_a_phone_walk_is_not_a_mission():
    from control.walk_eval import is_mission
    assert is_mission(_meta()) and is_mission(_meta("exhausted", "survey"))
    for meta in ({}, None, {"target_object": "red backpack", "source": "robot-view"},
                 {"source": "brain-stream"}):
        assert not is_mission(meta)


def _c5():
    import importlib.util
    import json
    from pathlib import Path
    here = Path(__file__).resolve().parents[1] / "evaluations" / "mission-record-3373"
    spec = importlib.util.spec_from_file_location("c5_3373", here / "c5.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c1 = [json.loads(x) for x in (here / "c1.jsonl").read_text().splitlines()]
    return mod, json.loads((here / "c5.json").read_text()), c1


def test_c5_the_stored_cards_are_todays_formula_over_c1s_missions():
    """A changed weight or completion fails here until C5 is run again."""
    from control.walk_eval import BEHAVIOR_WEIGHTS, COMPLETION_WEIGHT, FIND_COMPLETION
    mod, stored, c1 = _c5()
    assert ({c["record"]: c["outcome"] for c in stored["cards"]}
            == {r["record"]: r["outcome"] for r in c1}) and len(c1) == 25
    for c in stored["cards"]:
        parts = c["components"]
        b = mod.behavior(parts, BEHAVIOR_WEIGHTS)
        assert parts["behavior"] == pytest.approx(b)
        if c["kind"] == "find":
            assert parts["completion"] == FIND_COMPLETION[c["outcome"]]
            assert c["score"] == round(100 * (COMPLETION_WEIGHT * parts["completion"]
                                              + (1 - COMPLETION_WEIGHT) * b))


def test_c5_every_found_is_above_every_mission_that_timed_out_unseen():
    mod, stored, _ = _c5()
    c5 = mod.verdict(stored["cards"])
    assert c5 == stored["c5"]
    assert c5["met"] and c5["inversions"] == [] and c5["smallest_gap"] == 36
    assert (c5["found"], c5["lower"], c5["out_of_time_with_a_sighting"]) == (11, 8, 1)
    # Completion removed, the order does not hold everywhere: 4 pairs of 88.
    assert c5["behavior_alone"] == {"pairs": 88, "in_order": 84, "share": 0.955}
    assert c5["behavior_without_sighting"] == {"pairs": 88, "in_order": 79, "share": 0.898}
    assert c5["by_policy"]["explore"]["behavior_alone"]["in_order"] == 15       # of 18
    assert c5["by_policy"]["tiered"]["behavior_alone"]["in_order"] == 25        # of 25


def test_c5_fails_on_an_inversion_a_tie_or_a_mission_with_no_score():
    import copy
    mod, stored, _ = _c5()
    upper, lower, _ = mod.groups(stored["cards"])
    for score in (0, max(c["score"] for c in lower), None):
        cards = copy.deepcopy(stored["cards"])
        next(c for c in cards if c["record"] == upper[0]["record"])["score"] = score
        assert mod.verdict(cards)["met"] is False


# ---------- 3.373.D review ----------

def test_one_refusal_on_both_sides_of_a_second_is_one_refused_second():
    rows = [_step(i * 10) for i in range(9)] + [_step(91.05, executed=False, detail="Blocked FORWARD: x")]
    assert _card(trace=_trace(*rows), robot=[_refusal(90.95)])["measures"]["refused_s"] == 1
    # One the robot server never saw still counts beside an older refusal.
    assert _card(trace=_trace(*rows), robot=[_refusal(80.95)])["measures"]["refused_s"] == 2


def test_five_moves_that_fell_short_are_a_stuck_episode_and_no_refusal():
    rows = [_step(0)] + [_step(1 + i, executed=False, detail="FORWARD fell short (stalled): x")
                         for i in range(5)] + [_step(20)]
    c = _card(trace=_trace(*rows, end=25))
    assert c["measures"]["stuck_episodes"] == 1 and c["measures"]["refused_s"] == 0


def test_time_on_hold_is_not_time_stuck_nor_time_searching():
    rows = [_step(0), _step(10), _step(300, status="detected"), _step(310)]
    c = _card(_meta(paused_s=250.0), _trace(*rows, end=350), robot=[_refusal(5)])
    assert c["measures"]["longest_still_s"] is None and c["components"]["stuck"] == 1.0
    assert c["measures"]["first_sighting_s"] == 300.0 and c["components"]["sighting"] is None
    # Whose refusal it was, the mission's or the person's, is not known.
    assert c["components"]["refusals"] is None and c["measures"]["refused_s"] == 1
    # Never seeing it needs no clock.
    assert _card(_meta("out_of_budget", paused_s=50.0))["components"]["sighting"] == 0.0


def test_the_c5_script_reads_a_killed_missions_record(tmp_path, capsys, monkeypatch):
    import json
    mod, _, _ = _c5()
    d = tmp_path / "records" / "20261222T000000.000000Z-bed"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({**_meta(None), "unfinished": True, "body": "sim:x"}))
    (d / "trace.jsonl").write_text("\n".join(map(json.dumps, _trace(_step(1), end=None))) + '\n{"kind": "st')
    out = tmp_path / "c5.json"
    monkeypatch.setattr("sys.argv", ["c5.py", str(d.parent), "--out", str(out)])
    mod.main()
    got = json.loads(out.read_text())
    assert got["cards"][0]["not_scored"] == "unfinished" and got["c5"]["met"] is False


# ---------- 3.373.I: `halted`, the floor, interventions ----------

def test_a_twist_the_vet_only_slowed_is_not_a_refused_second():
    slowed = [{**_refusal(5 + i, driver="ros"), "halted": False} for i in range(30)]
    stopped = [{**_refusal(50, driver="ros"), "halted": True}]
    c = _card(robot=slowed + stopped)
    assert c["measures"]["refused_s"] == 1
    assert c["measures"]["refusals"] == [
        {"reason": "safety_distance", "driver": "ros", "n": 31, "slowed": 30}]
    # A record from before the flag counts every row, as it did.
    old = _card(robot=[_refusal(5 + i, driver="ros") for i in range(30)])
    assert old["measures"]["refused_s"] == 30
    assert "slowed" not in old["measures"]["refusals"][0]


def test_a_slowed_twist_does_not_hide_the_step_the_veto_stopped():
    rows = [_step(0), _step(50, executed=False, detail="Blocked FORWARD: x")]
    c = _card(trace=_trace(*rows), robot=[{**_refusal(50.1), "halted": False}])
    assert c["measures"]["refused_s"] == 1


def test_the_floor_is_the_runners_stuck_over_the_share_that_zeroes():
    from control import walk_eval as we
    assert we.REFUSED_FLOOR_S == we.STUCK_RUN / we.REFUSED_SHARE_ZERO == 20.0


@pytest.mark.parametrize("end,refused,want", [
    (3.7, 1, 0.8), (3.7, 3, 0.4),           # one refusal costs a short mission a fifth
    (6.0, 5, 0.0),                          # five is stuck, however short
    (20.0, 1, 0.8), (100.0, 1, 0.96)])      # from 20 s on, D's formula
def test_a_short_mission_shares_its_refusals_over_the_floor(end, refused, want):
    c = _card(trace=_trace(_step(0), end=end), robot=[_refusal(i + 0.1) for i in range(refused)])
    assert c["measures"]["refused_s"] == refused
    assert c["components"]["refusals"] == pytest.approx(want)


def test_interventions_are_reported_and_never_scored():
    counts = {"tilt_clear": 0, "dpad": 2, "stop": 0, "cancel": 1}
    plain = _card(_meta(elapsed_s=1800.0))
    c = _card(_meta(elapsed_s=1800.0, interventions=counts, via="brain_stop"))
    assert c["measures"]["interventions"] == counts and c["via"] == "brain_stop"
    assert c["measures"]["interventions_per_hour"] == 6.0
    assert "interventions" not in c["not_measured"]
    assert c["score"] == plain["score"] and c["components"] == plain["components"]
    # The rate is over the mission's own time: a hold's seconds leave it.
    held = _card(_meta(elapsed_s=1800.0, paused_s=600.0, interventions=counts))
    assert held["measures"]["interventions_per_hour"] == 9.0


def test_a_count_nobody_kept_leaves_the_rate_unknown():
    c = _card(_meta(elapsed_s=60.0, interventions={"tilt_clear": None, "dpad": 1,
                                                   "stop": 0, "cancel": 0}))
    assert c["measures"]["interventions"]["dpad"] == 1
    assert c["measures"]["interventions_per_hour"] is None and "tilt_clears" in c["not_measured"]
    none = {"tilt_clear": 0, "dpad": 0, "stop": 0, "cancel": 0}
    assert _card(_meta(interventions=none))["measures"]["interventions_per_hour"] is None
    assert _card(_meta(elapsed_s=0.0, interventions=none))["measures"]["interventions_per_hour"] is None


def test_a_tilt_clear_row_is_no_refusal():
    c = _card(robot=[{"wall": T0 + 5, "kind": "tilt_clear", "driver": "twin-dpad", "held_s": 2.0}])
    assert c["measures"]["refusals"] == [] and c["measures"]["refused_s"] == 0


def test_c5_again_with_the_floor_moves_only_the_sofa_find():
    import json
    import pathlib
    mod, before, _ = _c5()
    after = json.loads((pathlib.Path(mod.__file__).with_name("c5-i.json")).read_text())
    assert after["c5"] == mod.verdict(after["cards"])
    assert after["c5"]["met"] and after["c5"]["smallest_gap"] == 36
    assert after["c5"]["behavior_alone"]["in_order"] == 85              # of 88; D had 84
    assert after["c5"]["behavior_without_sighting"]["in_order"] == 81   # D had 79
    was = {c["record"]: c for c in before["cards"]}
    moved = [c for c in after["cards"] if (c["score"], c["components"]) !=
             (was[c["record"]]["score"], was[c["record"]]["components"])]
    assert [(c["record"].split("Z-")[1], was[c["record"]]["score"], c["score"])
            for c in moved] == [("sofa", 83, 97)]
    assert moved[0]["measures"]["seconds"] < 20 and moved[0]["components"]["refusals"] == 0.8


def test_c5_with_an_unscored_sighted_mission_has_a_verdict():
    import copy
    mod, stored, _ = _c5()
    cards = copy.deepcopy(stored["cards"])
    _, _, [sighted] = mod.groups(cards)
    sighted["score"] = None
    got = mod.verdict(cards)
    assert got["met"] is True and got["met_with_sighted_in_the_lower_group"] is False
