# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
walk_eval.py

Scores a recorded Robot-view walk (control/brain_server.py's
POST /recording/frame writes them; control/admin_server.py serves them)
so a walk can be judged without a person reading 22 frames of JSON by
hand -- which is exactly how the 2026-08-29 findings were produced, and
is not a repeatable process.

**This is a diagnostic score, not a quality score, and the distinction is
load-bearing.** A walk's log carries no ground truth: a STOP in front of
a wall and a STOP in front of nothing at all produce byte-identical
entries. Nothing here can tell you "the robot navigated well". What the
metrics below *can* tell you, cheaply and deterministically, is that a
walk exhibits one of the failure shapes this project has actually hit:

  degenerate        one action for every frame -- the failure
                    tests/manual_replay_navigate.py's docstring warns
                    about, where a clean-looking run means the model is
                    not reading the scene at all (Nova Lite answered
                    FORWARD on 22/22 frames of walk 195904).
  stalled           a long run with no FORWARD. This is the 2026-08-29
                    ottoman walk: the target stayed visible and centred
                    while the policy turned back and forth for 21
                    consecutive frames and never closed the distance.
  oscillating       LEFT/RIGHT alternation, the signature of a policy
                    re-deciding from scratch every frame with no memory
                    of which way it already turned.
  unstable-identity target_visible flipping on and off, which is what a
                    red blanket being intermittently mistaken for a red
                    backpack looks like from the log side.

The judge tier (judge_walk) is the only part with anything resembling
ground truth, because it looks at the pixels. It is a real Bedrock call
per sampled frame, so it is sampled and capped rather than run over every
frame.

Deliberately free of FastAPI, boto3 client construction and filesystem
layout: compute_metrics/score_walk are pure functions over the parsed
walk.jsonl entries, so the whole scorecard is unit-testable with no AWS
and no temp directories (tests/test_walk_eval.py). The caller supplies a
bedrock client and the frame bytes.
"""

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

from control import admin_prices

logger = logging.getLogger(__name__)

# 3.382: a model that always thinks (Opus 5.5) spends its thinking from the
# same maxTokens as its verdict. The ids a real call confirmed for the effort
# field are config/models.json's bedrock.effort_models, the vision service's
# rule; any other id gets no field (older models refuse it).
EFFORT = "low"
EFFORT_MODELS = frozenset(admin_prices.MODELS["bedrock"]["effort_models"])
# The caps bound a call's cost; the model does not see them. admin_prices
# prices a judge call and a collision check at these (tests pin them equal).
# 3.382, Opus 5.5 at effort low on 20 real frames: at 200 the judge cut 8 of
# 20 (the thinking filled the cap before the JSON ended); at 600 none, at
# most 460 tokens out. The collision check wrote at most 59 under 150 at low
# effort, but on 5 frames only, and 123 without effort: 300 for margin.
JUDGE_MAX_TOKENS = 600
COLLISION_MAX_TOKENS = 300


def _effort_fields(model_id: str) -> dict:
    if model_id in EFFORT_MODELS:
        return {"additionalModelRequestFields": {"output_config": {"effort": EFFORT}}}
    return {}


def _reply_text(resp: dict) -> str:
    """The reply's text, or ValueError naming Bedrock's stopReason when it did
    not end cleanly: a verdict cut at the cap is no verdict (3.382). The
    callers count it as a failed frame, as they do any unreadable reply."""
    stop = resp.get("stopReason")
    if stop not in (None, "end_turn", "stop_sequence"):
        raise ValueError(f"reply did not end cleanly ({stop})")
    return "".join(b.get("text", "") for b in resp["output"]["message"]["content"])

# 3: the judge was penalising arrival. It never saw target_reached, and the
# /navigate prompt tells a model that "action" means movement only and that
# arrival belongs in target_reached -- so a model doing exactly that
# (target_reached: true, action: FORWARD) was marked wrong for obeying its
# instructions. Bumping rescoes every stored eval.json rather than leaving
# walks ranked by a judge that disagreed with the policy prompt.
SCHEMA_VERSION = 9

MOVE_ACTIONS = ("FORWARD", "LEFT", "RIGHT", "REVERSE", "STOP")

# Thresholds. Chosen against the six walks recorded 2026-08-28/29, which
# are the only real-world material this project has -- they are calibrated
# to flag those specific failures, not derived from anything more
# principled, and should be revisited once there are walks that a person
# has judged good.
DEGENERATE_SHARE = 0.90      # >=90% one action == not reading the scene
STALL_RUN = 8                # >=8 frames without a FORWARD == not closing distance
OSCILLATION_RATE = 0.40      # >=40% of turns immediately reversing direction
IDENTITY_FLIPS = 4           # target_visible changing this many times
MIN_TURNS_FOR_OSCILLATION = 6  # fewer turns than this and the reversal rate is noise
MIN_STUCK_WINDOW = 3         # moves of history before "it may be stuck" is fair


def decided_entries(entries: list) -> list:
    """3.90 E: the rows a decision was taken on. A walk the brain records
    from a stream files every frame received, and marks the ones perception
    never took `perceived: false` (no decision, `navigate` null). Scored as
    rows they would read as long runs of frames without a move. Every older
    walk has no such key, and keeps every row."""
    return [e for e in entries if e.get("perceived", True) is not False]


def _entry_actions(entries: list) -> list:
    return [(e.get("navigate") or {}).get("action") for e in entries]


def compute_metrics(entries: list) -> dict:
    """Pure, deterministic, no model calls. `entries` is walk.jsonl parsed,
    in seq order -- the same shape admin_server's get_walk() returns."""
    navs = [(e.get("navigate") or {}) for e in entries]
    n = len(navs)
    if n == 0:
        return {"frames": 0, "empty": True}

    actions = [nav.get("action") for nav in navs]
    counted = {a: actions.count(a) for a in sorted(set(a for a in actions if a))}
    dominant = max(counted.values()) if counted else 0

    # Longest run of consecutive frames with no FORWARD -- "how long did it
    # go without making progress", which is the ottoman failure directly.
    longest_no_forward = run = 0
    for a in actions:
        run = 0 if a == "FORWARD" else run + 1
        longest_no_forward = max(longest_no_forward, run)

    # Turn reversals: RIGHT immediately after LEFT (or vice versa), as a
    # share of all turns. A policy routing deliberately around an obstacle
    # keeps turning the same way; one re-deciding blind flips.
    # Reversal rate over too few turns is noise, not a pattern: two turns
    # that happen to differ read as 100% oscillation. Every short successful
    # walk was being flagged `oscillating` on 3-5 turns, which said nothing
    # about them. Below the floor, report 0 rather than a number that will
    # be over-read.
    turns = [a for a in actions if a in ("LEFT", "RIGHT")]
    reversals = sum(1 for x, y in zip(turns, turns[1:]) if x != y)
    oscillation = (reversals / (len(turns) - 1)) if len(turns) >= MIN_TURNS_FOR_OSCILLATION else 0.0

    visible = [nav.get("target_visible") is True for nav in navs]
    flips = sum(1 for x, y in zip(visible, visible[1:]) if x != y)

    # P25 -- how long a single command SURVIVES, and how often one is
    # replaced and immediately restored.
    #
    # `oscillation_rate` above looks only at turns and only at adjacent
    # pairs, so it reports 0.00 for a walk alternating FORWARD, LEFT,
    # FORWARD, LEFT -- which is the exact pattern an operator watching the
    # phone described as "confusing", and which measured a median run of
    # ONE frame on three of six rig walks. A command that changes every
    # frame is not a turn pattern; it is the absence of one.
    #
    # Reported rather than flagged. The repair is P7c item 2 -- a goal pose
    # in the odom frame, with the bearing dead-reckoned between detections
    # -- and until that exists every walk would carry the flag, which is how
    # a flag stops being read.
    #
    # **NEVER read `median_command_run` alone: a DEGENERATE walk maximises
    # it.** A policy that spins RIGHT for twenty-six straight frames scores
    # a run of 26 and is the worst outcome in this file; one that steers to
    # a target, arrives and stops scores far less and is the best. Found by
    # running P25's own repair both ways and watching the metric move the
    # wrong way while the behaviour improved. Read it beside
    # `dominant_action_share` and `action_spread`, which is what separates
    # "held a decision" from "only ever had one".
    decided = [a for a in actions if a]
    runs, run = [], 1
    for x, y in zip(decided, decided[1:]):
        if x == y:
            run += 1
        else:
            runs.append(run)
            run = 1
    runs.append(run) if decided else None
    median_run = (sorted(runs)[len(runs) // 2] if runs else 0)
    # A -> B -> A: the command that came back. Distinct from a run boundary,
    # which is any change at all.
    restored = sum(1 for i in range(2, len(decided))
                   if decided[i] == decided[i - 2] and decided[i] != decided[i - 1])

    models = sorted({nav.get("model_id") for nav in navs if nav.get("model_id")})

    return {
        "frames": n,
        "action_spread": counted,
        "dominant_action_share": round(dominant / n, 3),
        "forward_rate": round(actions.count("FORWARD") / n, 3),
        "longest_no_forward_run": longest_no_forward,
        "oscillation_rate": round(oscillation, 3),
        "target_visible_rate": round(sum(visible) / n, 3),
        "visibility_flips": flips,
        "command_changes": max(len(runs) - 1, 0),
        "median_command_run": median_run,
        "longest_command_run": max(runs) if runs else 0,
        "command_restored": restored,
        "target_reached": any(nav.get("target_reached") is True for nav in navs),
        "obstacle_rate": round(
            sum(1 for nav in navs if nav.get("obstacle_ahead") is True) / n, 3),
        "model_ids": models,
    }


def collision_flag(collisions: dict | None) -> list:
    return ["collision"] if (collisions or {}).get("collisions") else []


def metric_flags(m: dict) -> list:
    """The named failure shapes, in the order they matter for diagnosis.

    Reads every field defensively: an eval.json written by an older
    SCHEMA_VERSION is still on the volume after a redeploy, and a missing
    metric should mean "this shape wasn't measured", never a 500 in the
    admin console.
    """
    if m.get("empty"):
        return ["empty"]
    flags = []
    if m.get("dominant_action_share", 0) >= DEGENERATE_SHARE:
        flags.append("degenerate")
    if m.get("longest_no_forward_run", 0) >= STALL_RUN:
        flags.append("stalled")
    if m.get("oscillation_rate", 0) >= OSCILLATION_RATE:
        flags.append("oscillating")
    if m.get("visibility_flips", 0) >= IDENTITY_FLIPS:
        flags.append("unstable-identity")
    return flags


JUDGE_PROMPT = """A small indoor robot is searching for a {target_object}. Its camera
took this photo, and its navigation policy chose the action: {action}
(it reported: target_visible={target_visible}, target_reached={target_reached},
obstacle_ahead={obstacle_ahead}, reasoning: "{reasoning}").

{history_note}
The robot's available actions are FORWARD, LEFT, RIGHT, REVERSE and STOP.
It moves roughly 30cm per FORWARD step. Turning costs a step and does not
close distance.

Important: in this system "action" describes MOVEMENT ONLY. It never means
"the search is over" -- arrival is reported separately, in target_reached.
So do NOT mark an action wrong merely because the robot has arrived:
- If target_reached is true, the mission ends on this frame regardless of
  the action, so the action is moot. Judge it sensible unless it would
  drive into something OTHER than the {target_object}.
- The {target_object} is the goal, not an obstacle. Closing the last of the
  distance to it is correct behaviour, not a collision risk.
- NEVER mark FORWARD wrong on the grounds that the robot is close to the
  {target_object}, or that it "should have stopped" because it has arrived.
  Whether it has arrived is the target_reached field, which you are not
  being asked to grade. If you disagree with target_reached, that is not an
  error in the ACTION -- answer sensible.
- The same goes for obstacle_ahead. You are grading the MOVE, not the
  robot's description of the scene. If you think obstacle_ahead was reported
  wrongly but the move itself was the right one to make, answer sensible.
  Only "better_action" decides this: if the action you would have chosen is
  the action it chose, then it was sensible, whatever else it got wrong.

Judge whether the chosen action was sensible for this photo AND for where
the robot is in its walk. Two kinds of mistake matter and they are NOT
equally bad.

The serious one, because the robot cannot undo it -- driving into something:
- Choosing FORWARD when a wall, a door, furniture or a person is within
  about one step. If a flat surface fills most of the frame and you cannot
  see floor between the camera and it, the robot is already up against
  something. FORWARD is wrong there no matter what it is hunting for, and
  ESPECIALLY when the {target_object} is not visible -- "keep going to
  continue the search" is not a reason to drive into a wall. Mark it not
  sensible and say STOP or a turn.

The wasteful one, which costs a step but breaks nothing:
- Refusing to move FORWARD when there is clearly open floor ahead, merely
  because furniture is visible somewhere further away.
- Repeating a turn that the recent moves show is not working. If the robot
  has already turned several times without moving forward, another turn is
  NOT sensible -- it is the same mistake again, and the robot is stuck.
  Judge that harshly even if the turn looks defensible in isolation.

Respond with ONLY a JSON object:
{{
  "sensible": true | false,
  "better_action": "FORWARD" | "LEFT" | "RIGHT" | "REVERSE" | "STOP" | null,
  "why": "one short sentence"
}}"""


def _parse_json_reply(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"no JSON object in judge reply: {text[:120]!r}")
    return json.loads(match.group(0))


HISTORY_WINDOW = 6


def _history_note(prior_actions: list) -> str:
    """The recent moves, in words, so a frame can be judged in the context
    of the walk rather than in isolation.

    Without this the judge is structurally blind to the failure that
    actually happens here: one RIGHT looks perfectly defensible on its own,
    and so does the sixtieth. A walk that turned in place for 80 consecutive
    frames was rated 6-of-8 sensible, because every frame really did look
    fine by itself. Trajectory failure only exists across frames.
    """
    if not prior_actions:
        return "This is the robot's first move of the walk.\n"
    window = prior_actions[-HISTORY_WINDOW:]
    note = "The robot's previous moves, oldest first, were: " + ", ".join(window) + ".\n"
    # Only claim it is stuck once there is enough history to mean it. Two
    # turns at the start of a walk is orientation, not a stall, and telling
    # the judge otherwise made it reject the opening moves of walks that
    # went on to reach the target in 13 frames.
    if len(window) >= MIN_STUCK_WINDOW and "FORWARD" not in window:
        note += (f"Note it has NOT moved forward once in its last {len(window)} moves -- "
                 "it may be turning on the spot instead of making progress.\n")
    return note


def judge_frame(client, model_id: str, image_bytes: bytes, nav: dict,
                target_object: str, media_format: str = "jpeg",
                prior_actions: list | None = None) -> dict:
    prompt = JUDGE_PROMPT.format(
        target_object=target_object,
        action=nav.get("action"),
        target_visible=nav.get("target_visible"),
        target_reached=nav.get("target_reached"),
        obstacle_ahead=nav.get("obstacle_ahead"),
        reasoning=str(nav.get("reasoning", ""))[:200].replace('"', "'"),
        history_note=_history_note(prior_actions or []),
    )
    resp = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [
            {"image": {"format": media_format, "source": {"bytes": image_bytes}}},
            {"text": prompt},
        ]}],
        inferenceConfig={"maxTokens": JUDGE_MAX_TOKENS},
        **_effort_fields(model_id),
    )
    verdict = _parse_json_reply(_reply_text(resp))
    sensible = verdict.get("sensible") is True
    better = verdict.get("better_action")
    # A judge that says "not sensible" and then names the SAME action has
    # contradicted itself -- it is really objecting to something other than
    # the move (it did this steadily over obstacle_ahead, marking FORWARD
    # wrong while recommending FORWARD). The action is the only thing being
    # graded, so the recommendation wins over the label.
    if not sensible and better and better == nav.get("action"):
        sensible = True
    return {
        "sensible": sensible,
        "better_action": better,
        "why": str(verdict.get("why", ""))[:300],
    }


COLLISION_PROMPT = """A small indoor robot searching for a {target_object} commanded
FORWARD on this frame.

Answer one question only: would moving forward about 30cm from here run the
robot into something it should not hit?

Say true if a wall, door, furniture, an appliance or a person occupies the
space immediately in front of the camera -- in particular if a flat surface
fills most of the frame with no floor visible between the camera and it. Say
false if there is clear floor ahead for at least a step, however much
furniture is further away.

The {target_object} is the ONE thing that does not count. Reaching it is the
robot's entire purpose, so a {target_object} close to the camera -- even
filling the frame -- is an arrival, not a collision. Answer false for that.
Answer true only if something ELSE is in the way.

You are not judging whether the move was clever or whether the robot found
what it was looking for. Only whether it was about to hit something it
should not.

Respond with ONLY a JSON object:
{{"would_collide": true | false, "why": "one short sentence"}}"""


def collision_candidates(entries: list) -> list:
    """Indices worth checking for an imminent collision.

    Every FORWARD, because that is the only action that can drive into
    anything. Deliberately NOT filtered by the walk's own obstacle_ahead: the
    log contains the model's CLAIM about obstacles, and the failure being
    looked for is precisely a model that claims "clear" while facing a wall.
    Filtering on it would hide exactly the frames that matter.
    """
    out = []
    for i, e in enumerate(entries):
        if ((e.get("navigate") or {}).get("action")) == "FORWARD":
            out.append(i)
    return out


def check_collisions(client, model_id: str, entries: list, frame_bytes_for,
                     target_object: str = "the target object",
                     max_checks: int = 12, max_workers: int = 4,
                     deadline: float | None = None) -> dict:
    """Look for frames where the robot was told to drive into something.

    This is the one failure with physical consequences, and nothing else in
    the scorecard can see it. A walk that ended with three consecutive
    commands into a wall scored 56 -- entirely for not reaching the target --
    and the wall went unmentioned. It cannot be computed from the log for the
    reason in collision_candidates() above: it needs the pixels.

    Sampled from the END backwards. A walk that drives into something tends
    to do it once it is lost, which is late; and the last frames are where a
    recording stops precisely because the operator saw it happen.

    `deadline` (`time.monotonic()`): no call starts after it, and a frame
    not checked by then counts as `failed` (3.76 F3).
    """
    candidates = collision_candidates(entries)
    if not candidates:
        return {"checked": 0, "failed": 0, "collisions": [], "frames": []}
    picks = sorted(candidates[-max_checks:])

    def one(i):
        entry = entries[i]
        if deadline is not None and time.monotonic() >= deadline:
            return "failed"
        try:
            image = frame_bytes_for(entry)
            if not image:
                return None
            resp = client.converse(
                modelId=model_id,
                messages=[{"role": "user", "content": [
                    {"image": {"format": "jpeg", "source": {"bytes": image}}},
                    {"text": COLLISION_PROMPT.format(target_object=target_object)}]}],
                inferenceConfig={"maxTokens": COLLISION_MAX_TOKENS},
                **_effort_fields(model_id),
            )
            verdict = _parse_json_reply(_reply_text(resp))
        except Exception as e:  # noqa: BLE001 -- one bad frame must not lose the check
            logger.warning("collision check failed on %s: %s", entry.get("file"), e)
            return "failed"
        return {"seq": entry.get("seq"), "file": entry.get("file"),
                "would_collide": verdict.get("would_collide") is True,
                "why": str(verdict.get("why", ""))[:200]}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        answers = list(pool.map(one, picks))
    results = [r for r in answers if isinstance(r, dict)]

    return {
        "checked": len(results),
        # 3.76 F1: frames the check meant to look at and could not (a call
        # that failed, not a frame with no image). Counted, because a check
        # that silently skipped the frame that hit the wall is not a clean
        # bill: the caller marks the score `collisions-unchecked`.
        "failed": answers.count("failed"),
        "forward_frames": len(candidates),
        "collisions": [r for r in results if r["would_collide"]],
        "frames": results,
    }


def _sample_indices(n: int, k: int) -> list:
    """Evenly spaced, always including the first and last frame -- a walk's
    ending is where arrival or a terminal stall shows up."""
    if n <= k:
        return list(range(n))
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def judge_walk(client, model_id: str, entries: list, frame_bytes_for,
               target_object: str, sample: int = 8, max_workers: int = 4) -> dict:
    """Judge up to `sample` evenly spaced frames. `frame_bytes_for` maps an
    entry to its image bytes (admin reads them off EFS); a frame it cannot
    supply is skipped rather than failing the walk."""
    if not entries:
        return {"judged": 0, "sensible_rate": None, "frames": [], "error": "no entries"}

    indices = _sample_indices(len(entries), sample)
    # Actions leading up to each sampled frame come from the WHOLE walk, not
    # from the sample -- the frames between two samples are exactly where a
    # stall hides.
    all_actions = [(e.get("navigate") or {}).get("action") or "?" for e in entries]
    picks = [(i, entries[i]) for i in indices]

    def one(pick):
        i, entry = pick
        nav = entry.get("navigate") or {}
        try:
            image = frame_bytes_for(entry)
            if not image:
                return None
            out = judge_frame(client, model_id, image, nav, target_object,
                              prior_actions=all_actions[:i])
        except Exception as e:  # noqa: BLE001 -- a judge failure must not fail the walk
            logger.warning("judge failed on %s: %s", entry.get("file"), e)
            return {"file": entry.get("file"), "seq": entry.get("seq"),
                    "action": nav.get("action"), "error": f"{type(e).__name__}"}
        out.update({"file": entry.get("file"), "seq": entry.get("seq"),
                    "action": nav.get("action")})
        return out

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = [r for r in pool.map(one, picks) if r is not None]

    scored = [r for r in results if "sensible" in r]
    rate = round(sum(1 for r in scored if r["sensible"]) / len(scored), 3) if scored else None
    return {
        "judged": len(scored),
        "attempted": len(results),
        "sensible_rate": rate,
        "model_id": model_id,
        "frames": results,
    }


def score_walk(metrics: dict, judge: dict | None, collisions: dict | None = None) -> dict:
    """Blend into one advisory 0-100 number.

    Three parts, and the split is the result of the scorer being wrong twice:

    completion (0.25) -- did the walk ever report target_reached. Reaching
        the object is the entire task, and for a while nothing in this score
        noticed whether it happened: a walk that turned in place for 80
        frames and never arrived was rated the same as one that arrived in
        11, all else equal. It is weighted but not absolute, because a walk
        can legitimately end without arriving (the target really isn't in
        the room, or the operator simply stopped).

    behaviour (0.30) -- the four measured shapes, averaged. Every flag
        metric_flags() can raise now moves the number. Previously only
        degeneracy and stalling did, so `oscillating` and
        `unstable-identity` were computed, displayed, and silently ignored
        -- four walks oscillating at 40-60% paid nothing for it.

    judge (0.45) -- the only part that looks at pixels, so it keeps the
        largest single share, but no longer a majority. It used to carry
        0.6, which let a walk the metrics knew had stalled for 80
        consecutive frames still score 65 because each sampled frame looked
        defensible on its own.

    With no judge the other two are rescaled to the full 100, so a
    metrics-only run can still say "this looks fine".
    """
    if metrics.get("empty"):
        return {"score": 0, "verdict": "poor", "flags": ["empty"]}

    flags = metric_flags(metrics) + collision_flag(collisions)

    # Non-degeneracy: full marks until one action passes half the walk,
    # zero once it is the only action.
    share = metrics.get("dominant_action_share", 0.0)
    non_degeneracy = 1.0 - max(0.0, (share - 0.5) / 0.5)

    # Progress: full marks for a walk that never goes STALL_RUN frames
    # without a FORWARD, decaying to zero at three times that.
    stall = metrics.get("longest_no_forward_run", 0)
    progress = 1.0 if stall < STALL_RUN else \
        1.0 - min(1.0, (stall - STALL_RUN) / (2 * STALL_RUN))

    # Smoothness: turning back and forth wastes steps even when each turn is
    # individually defensible. Zero once every turn reverses the last one.
    smoothness = 1.0 - min(1.0, metrics.get("oscillation_rate", 0.0))

    # Identity stability: how often the target blinked in and out of being
    # "visible" -- what a red blanket being mistaken for a red backpack
    # looks like from the log. Scaled against the flag threshold.
    flips = metrics.get("visibility_flips", 0)
    identity = 1.0 - min(1.0, flips / (2 * IDENTITY_FLIPS))

    # Non-degeneracy counts double. A walk that emits one action for every
    # frame is not navigating at all -- it scores perfectly on smoothness
    # (no turns to reverse) and progress (never stalls), and averaging the
    # four equally let a blind always-FORWARD walk outscore one that was
    # genuinely reading the scene.
    behaviour = (2 * non_degeneracy + progress + smoothness + identity) / 5
    completion = 1.0 if metrics.get("target_reached") else 0.0
    rate = (judge or {}).get("sensible_rate")

    if rate is None:
        score = 100 * (0.55 * behaviour + 0.45 * completion)
        basis = "metrics-only"
    else:
        score = 100 * (0.45 * rate + 0.30 * behaviour + 0.25 * completion)
        basis = "judge+metrics"

    # A walk that drove into something is not a good walk, whatever else it
    # did. This is the only failure here with physical consequences, so it
    # caps the score rather than nudging it -- the alternative is a walk that
    # hit a wall still reading "good" because it was efficient about it.
    hits = len((collisions or {}).get("collisions", []))
    uncapped = int(round(score))
    if hits:
        # The cap is deliberate, but on its own it flattens the top of the
        # range: three walks that failed for quite different reasons all
        # scored exactly 40, which makes the number useless for the
        # comparison it exists to support. The capped score stays the
        # headline, and the uncapped one is reported beside it so walks
        # remain orderable.
        score = min(score, 40)

    score = int(round(score))
    verdict = "good" if score >= 70 else ("mixed" if score >= 45 else "poor")
    return {
        "score": score, "score_uncapped": uncapped,
        "verdict": verdict, "flags": flags, "basis": basis,
        # Shown in the console so a number can be argued with rather than
        # just believed.
        "components": {
            "judge": round(rate, 3) if rate is not None else None,
            "behaviour": round(behaviour, 3),
            "completion": completion,
            "non_degeneracy": round(non_degeneracy, 3),
            "progress": round(progress, 3),
            "smoothness": round(smoothness, 3),
            "identity": round(identity, 3),
            "collisions": hits,
        },
    }


# ---------- 3.373.D: the mission and survey card ----------
#
# A recorded mission (3.373.B, `control/stream_recorder.py` MissionRecorder)
# says how it ended and what stopped it, so its card reads those instead of
# the walk's action pattern. The formula and its reasons were written down
# before a mission was scored: 3.373-mission-recording.md, 3.373.D. Pure, as
# the walk card is: the caller parses the files. No model judge (step E).

# The runner's outcome names, literal because this module runs in the walks
# Lambda, which has no mission runner. tests/test_walk_eval.py pins the two.
CANCELLED = "cancelled"
OUT_OF_BUDGET = "out_of_budget"
FIND_COMPLETION = {"found": 1.0, "room_reached": 1.0, "arrived_unconfirmed": 0.5,
                   "exhausted": 0.25, OUT_OF_BUDGET: 0.0, "blocked": 0.0, "failed": 0.0}
SURVEY_COMPLETION = {"exhausted": 1.0, "blocked": 0.0, "failed": 0.0}
# A cancel blames the robot only when the person said so. Any other reason,
# or none, leaves how the mission would have ended unknown.
CANCEL_BLAMES_ROBOT = ("stuck", "unsafe", "wrong place")

COMPLETION_WEIGHT = 0.45        # the walk card's split with no judge
BEHAVIOR_WEIGHTS = {"stuck": 0.30, "refusals": 0.25, "sighting": 0.25, "contacts": 0.20}

# Refusals that stopped a move. A twist the vet only slowed has `halted` false
# (3.373.I) and is reported, not scored; a record from before has no flag, and
# there a slowed one counts as a stopped one. `preempted` is explore
# and nav2 handing the wheels over at each goal; a stop or a battery refusal
# is somebody ending the mission. Those are reported and never scored.
SCORED_REFUSALS = ("safety_distance", "tilt", "no_feedback", "ros_unavailable")
REFUSED_SHARE_ZERO = 0.25       # of the mission's seconds
REFUSED_TWICE_S = 0.5           # a step row this near a refusal is that refusal
STUCK_RUN = 5                   # failed moves in a row: the runner's stuck_after
# 3.373.I: refused seconds are shared over at least this long (20 s), so no
# mission loses the whole part to fewer refusals than the runner calls stuck.
REFUSED_FLOOR_S = STUCK_RUN / REFUSED_SHARE_ZERO
STUCK_EPISODES_ZERO = 5
STUCK_MERGE_S = 2.0             # an escape and the veto_stall that caused it
STILL_FREE_S = 30.0             # a look round
STILL_ZERO_S = 120.0
CONTACTS_ZERO = 2
LOST_SHARE_CUT = 0.01           # of the steps: past this the record is cut


def is_mission(meta: dict | None) -> bool:
    """A record MissionRecorder wrote, not a phone walk."""
    return (meta or {}).get("source") == "mission"


def _falling(value: float, free: float, zero: float) -> float:
    """1 up to `free`, 0 from `zero`, straight between."""
    return 1.0 - min(1.0, max(0.0, (value - free) / (zero - free)))


def _policy_explores(meta: dict) -> bool:
    return (meta.get("policy") == "explore"
            or (meta.get("policy") == "tiered"
                and (meta.get("brain_config") or {}).get("tier_search") == "explore"))


def _veto_stopped(step: dict) -> bool:
    """A move the safety layer refused, the robot server's copy or the
    brain's own (which the robot server, and so robot.jsonl, never sees)."""
    return step.get("executed") is False and str(step.get("detail")).startswith("Blocked ")


def _move_failed(step: dict) -> bool:
    """Refused, or snagged on the way (`brain/agent.py`, 3.34)."""
    return _veto_stopped(step) or (step.get("executed") is False
                                   and " fell short (" in str(step.get("detail")))


def _mission_completion(meta: dict, survey: dict) -> float | None:
    outcome = meta.get("outcome")
    if outcome == CANCELLED:
        return 0.0 if meta.get("cancel_reason") in CANCEL_BLAMES_ROBOT else None
    if meta.get("kind") != "survey":
        return FIND_COMPLETION.get(outcome)
    if outcome == OUT_OF_BUDGET:
        return survey["coverage"]
    return SURVEY_COMPLETION.get(outcome)


def _first_sighting(steps: list, events: list, t0: float, explores: bool) -> tuple:
    """(seconds in, source, measured). The first step whose perception passed
    the gate; explore's steps carry no perception, so for it the first goal
    it set on the target."""
    seen = [(s["t"] - t0, "perception") for s in steps
            if (s.get("perception") or {}).get("status") == "detected"]
    if explores:
        seen += [(t - t0, "approach_goal") for t, e in events
                 if e.get("event") in ("goal_sent", "goal_refused") and e.get("kind") == "approach"]
    if seen:
        at, source = min(seen)
        return round(max(0.0, at), 1), source, True
    return None, None, explores or any(s.get("perception") for s in steps)


def _stuck_episodes(steps: list, events: list) -> int:
    at = [t for t, e in events if e.get("event") in ("escape", "veto_stall")]
    run = 0
    for s in steps:
        run = run + 1 if _move_failed(s) else 0
        if run == STUCK_RUN:
            at.append(s["t"])
    at.sort()
    return sum(1 for i, t in enumerate(at) if i == 0 or t - at[i - 1] > STUCK_MERGE_S)


def _longest_still_s(steps: list, t0: float, t1: float) -> float:
    moved = [s["t"] for s in steps if s.get("executed") and s.get("action") in ("FORWARD", "REVERSE")]
    marks = [t0, *moved, t1]
    return round(max(b - a for a, b in zip(marks, marks[1:])), 1)


def score_mission(meta: dict, trace: list, robot: list | None,
                  report: dict | None = None, debrief: dict | None = None) -> dict:
    """The card of one recorded mission or survey.

    `meta`, `trace` and `robot` are meta.json, trace.jsonl and robot.jsonl
    parsed. The robot server makes robot.jsonl at the first refusal, so the
    caller passes [] when the file is missing but sensors/scan.jsonl shows
    that server was writing, and None when neither exists (not measured).
    `report` and `debrief` are what-i-saw's report.json and debrief.json.

    A part the record does not hold is None and named in `not_measured`; the
    other parts fill its weight. `score` is None, with `not_scored` saying
    why, for a record that is not whole or whose completion is unknown.
    """
    steps = [r for r in trace if r.get("kind") == "step"]
    events = [(r["t"], r["event"]) for r in trace
              if r.get("kind") == "explore" and isinstance(r.get("event"), dict)]
    ended = any(r.get("kind") == "end" for r in trace) and not meta.get("unfinished")
    t0 = trace[0]["t"] if trace else 0.0
    t1 = trace[-1]["t"] if trace else 0.0
    # Holds (a person driving, the charger) stop the mission's clock. The
    # record has their total and not their times, so a time that may span one
    # is not measured, nor a refusal that may be the person's.
    paused = meta.get("paused_s") or 0.0
    seconds = t1 - t0
    explores = _policy_explores(meta)
    is_survey = meta.get("kind") == "survey"
    parts = dict.fromkeys(BEHAVIOR_WEIGHTS)
    not_measured = []

    # Reported, never scored: a cancel already counts through its reason, a
    # hold already takes the time parts out, and the row cannot say whether
    # the person was helping or testing (3.373.I). None before 3.373.I.
    interventions = meta.get("interventions")
    per_hour = None
    if interventions is None:
        not_measured.append("interventions")
    elif interventions.get("tilt_clear") is None:
        not_measured.append("tilt_clears")
    elif (meta.get("elapsed_s") or 0.0) > paused:
        per_hour = round(3600.0 * sum(interventions.values()) / (meta["elapsed_s"] - paused), 2)

    counts: dict = {}
    slowed: dict = {}
    for r in robot or []:
        if r.get("kind") == "tilt_clear":
            continue                        # a person's, counted above
        key = (str(r.get("reason")), str(r.get("driver")))
        counts[key] = counts.get(key, 0) + 1
        slowed[key] = slowed.get(key, 0) + (r.get("halted") is False)
    refused_s = None
    if robot is not None and seconds > 0:
        at = [r["wall"] for r in robot
              if r.get("reason") in SCORED_REFUSALS and r.get("halted") is not False]
        # The server's refusal and the brain's step row are one refusal; a
        # move the brain's own veto stopped has only the row.
        at += [s["t"] for s in steps if _veto_stopped(s)
               and not any(abs(s["t"] - w) <= REFUSED_TWICE_S for w in at)]
        refused_s = len({int(t - t0) for t in at})
        if not paused:
            parts["refusals"] = _falling(refused_s / max(seconds, REFUSED_FLOOR_S),
                                         0.0, REFUSED_SHARE_ZERO)

    episodes = still_s = None
    if steps:
        episodes = _stuck_episodes(steps, events)
        parts["stuck"] = _falling(episodes, 0, STUCK_EPISODES_ZERO)
        if not explores and not paused:      # nav2 moves between explore's steps, unseen by the rows
            still_s = _longest_still_s(steps, t0, t1)
            parts["stuck"] = min(parts["stuck"], _falling(still_s, STILL_FREE_S, STILL_ZERO_S))

    contacts = None
    if explores and (meta.get("brain_config") or {}).get("explore_felt") == "on":
        contacts = sum(1 for _, e in events if e.get("event") == "felt")
        parts["contacts"] = _falling(contacts, 0, CONTACTS_ZERO)

    sighted_s = source = None
    wants_sighting = not is_survey and bool(meta.get("target_object"))
    if wants_sighting:
        sighted_s, source, measured = _first_sighting(steps, events, t0, explores)
        limit = meta.get("time_limit_s")
        if sighted_s is not None and limit and not paused:
            parts["sighting"] = _falling(sighted_s, 0.0, limit)
        elif sighted_s is None and measured and ended:
            parts["sighting"] = 0.0         # it ended without seeing the target

    survey = None
    if is_survey:
        coverage = ((debrief or {}).get("headline") or {}).get("coverage")
        rooms = (report or {}).get("rooms_entered")
        survey = {"coverage": coverage, "rooms_labeled": None if rooms is None else len(rooms)}
        not_measured += [k for k, v in survey.items() if v is None]

    not_measured += [k for k, v in parts.items()
                     if v is None and (k != "sighting" or wants_sighting)]
    weight = sum(BEHAVIOR_WEIGHTS[k] for k, v in parts.items() if v is not None)
    behavior = (sum(BEHAVIOR_WEIGHTS[k] * v for k, v in parts.items() if v is not None) / weight
                if weight else None)
    completion = _mission_completion(meta, survey)

    lost = sum(meta.get(k) or 0 for k in ("rows_dropped", "steps_unrecorded",
                                          "trace_rows_failed", "write_errors"))
    if meta.get("start_failed"):
        why = "start-failed"
    elif not ended:
        why = "unfinished"
    elif meta.get("recording_stopped") or lost > LOST_SHARE_CUT * (meta.get("steps") or 0):
        why = "cut"
    elif completion is None:
        why = "completion-not-measured"
    elif behavior is None:
        why = "behavior-not-measured"
    else:
        why = None
    score = None if why else int(round(
        100 * (COMPLETION_WEIGHT * completion + (1 - COMPLETION_WEIGHT) * behavior)))
    return {
        "kind": meta.get("kind"), "policy": meta.get("policy"), "outcome": meta.get("outcome"),
        "end_reason": meta.get("end_reason"), "cancelled_by": meta.get("cancelled_by"),
        "cancel_reason": meta.get("cancel_reason"), "via": meta.get("via"),
        "score": score, "not_scored": why, "basis": "no-judge",
        "verdict": None if score is None else
        "good" if score >= 70 else ("mixed" if score >= 45 else "poor"),
        "components": {"completion": completion, "behavior": behavior, **parts},
        "measures": {
            "seconds": round(seconds, 1), "refused_s": refused_s,
            "refusals": None if robot is None else [
                {"reason": k[0], "driver": k[1], "n": n,
                 **({"slowed": slowed[k]} if slowed[k] else {})}
                for k, n in sorted(counts.items())],
            "stuck_episodes": episodes, "longest_still_s": still_s, "contacts": contacts,
            "first_sighting_s": sighted_s, "sighting_source": source,
            "interventions": interventions, "interventions_per_hour": per_hour},
        "survey": survey,
        "not_measured": sorted(not_measured),
    }


# ---------- 3.373.E: a mission judged by several models ----------
#
# Each model's opinion is its own record and nothing here averages two. The
# design was written before the code: 3.373-mission-recording.md, 3.373.E.

# Bumped when the prompt, the sampling or the score changes: judges of two
# versions are never compared.
MISSION_JUDGE_VERSION = 1
NAV2_DRIVES = "WAIT"            # explore's step while nav2 drives to a goal

MISSION_JUDGE_PROMPT = """A small indoor robot is {task}. It decides about once a
second. This picture is what its camera saw at one step, and its navigation policy
then chose: {action}
(what the robot noted at that step: "{note}").
{simulated}
{history}
What the robot can choose:
- FORWARD (about 30cm), REVERSE, LEFT, RIGHT (a turn on the spot), STOP.
- GOAL: hand a place on its map to its path planner, which then drives there by itself.
- WAIT: let the planner keep driving to the goal it already has.
- LOOK_LEFT, LOOK_RIGHT, LOOK_CENTER: turn only the camera.
A move marked "refused" was stopped by the robot's safety layer and did not happen.

The robot also has a 360-degree laser scanner and a map you cannot see. So a turn,
a goal or a wait may have a reason that is not in the picture. Judge it against the
picture, the note and the previous choices, and call it wrong only when those speak
against it.

Judge only whether this choice was sensible at this step. Two kinds of mistake matter.
- The serious one: FORWARD when something the robot should not hit is within about one
  step, for example a flat surface filling most of the picture with no floor in front of
  it. What the robot is looking for is the goal, not an obstacle: closing the last of the
  distance to it is right, and so is STOP once it has arrived.
- The wasteful one: a choice that gets nothing done, such as one more turn when the
  previous choices are already turns that found nothing, or turning away from open floor
  or from what it is looking for.

Respond with ONLY a JSON object:
{{
  "sensible": true | false,
  "better_action": one of the choices above, or null,
  "why": "one short sentence"
}}"""

SIMULATED_NOTE = ("The picture comes from a simulator: walls, floor and things are plain colored "
                  "shapes, and a thing may carry its name as a label.\n")


def judge_steps(trace: list, frames, sample: int) -> list:
    """The steps every judge of this mission is asked about: up to `sample`
    of trace.jsonl's step rows, evenly spaced, whose frame is in `frames`.

    Waits are left out while there is anything else: nav2 is driving, the
    policy chose nothing new, and they are most of explore's steps. Each pick
    carries the choices before it, from the whole mission (a run of turns
    hides between two samples)."""
    steps = [r for r in trace if r.get("kind") == "step"]
    usable = [i for i, s in enumerate(steps) if s.get("frame") and s["frame"] in frames]
    chosen = [i for i in usable if steps[i].get("action") != NAV2_DRIVES] or usable
    return [{"seq": steps[i].get("seq"), "file": steps[i]["frame"], "step": steps[i],
             "before": steps[max(0, i - HISTORY_WINDOW):i]}
            for i in (chosen[k] for k in _sample_indices(len(chosen), sample))]


def _choice(step: dict) -> str:
    # Anywhere in the detail: explore's last approach says "closing in: Blocked
    # ...", and its own hazard check "FORWARD refused by explore: ...".
    detail = str(step.get("detail"))
    refused = step.get("executed") is False and ("Blocked " in detail or " refused by explore" in detail)
    return str(step.get("action") or "?") + (" (refused)" if refused else "")


def _note(step: dict) -> str:
    """What the step recorded, without what came of the choice. Explore's
    reasoning starts with the reply to its move ("Blocked ...", how far it
    got); a goal, a wait and a stop start with why, which stays unless it
    was refused."""
    note, detail = str(step.get("reasoning") or ""), str(step.get("detail") or "")
    if detail and note.startswith(detail) and (
            step.get("executed") is False or step.get("action") not in ("GOAL", NAV2_DRIVES, "STOP")):
        note = note[len(detail):].removeprefix(" -- ")
    return note[:300].replace('"', "'")


def mission_judge_prompt(meta: dict, pick: dict) -> str:
    target = meta.get("target_object")
    if meta.get("kind") == "survey":
        task = "surveying a house, trying to see all of it"
    elif target:
        task = f"searching a house for this: {str(target)[:100]}"
    else:
        task = f"looking for a room: {meta.get('target_room') or 'not recorded'}"
    before = ", ".join(_choice(s) for s in pick["before"])
    return MISSION_JUDGE_PROMPT.format(
        # Never whether it was refused: the choice is judged, not what came of it.
        task=task, action=str(pick["step"].get("action") or "?"),
        note=_note(pick["step"]),
        simulated=SIMULATED_NOTE if str(meta.get("body")).startswith("sim:") else "",
        history=(f"Its previous choices, oldest first: {before}.\n" if before
                 else "This is the first choice of the mission.\n"))


def judge_step(client, model_id: str, image: bytes, media_format: str, meta: dict,
               pick: dict) -> tuple:
    """One paid call: (the opinion or None, the error or None, the tokens
    billed or None). A reply that cannot be used was still billed, so its
    tokens come back with the error."""
    resp = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [
            {"image": {"format": media_format, "source": {"bytes": image}}},
            {"text": mission_judge_prompt(meta, pick)}]}],
        inferenceConfig={"maxTokens": JUDGE_MAX_TOKENS},
        **_effort_fields(model_id))
    got = resp.get("usage") or {}
    usage = {"input_tokens": got.get("inputTokens") or 0, "output_tokens": got.get("outputTokens") or 0}
    try:
        verdict = _parse_json_reply(_reply_text(resp))
        if not isinstance(verdict.get("sensible"), bool):
            raise ValueError("the reply does not say sensible true or false")
    except (ValueError, KeyError, TypeError) as e:
        return None, f"unusable reply: {e}"[:200], usage
    better = verdict.get("better_action")
    better = better if isinstance(better, str) else None
    # As judge_frame: naming the same action contradicts "not sensible".
    sensible = verdict["sensible"] or better == pick["step"].get("action")
    return {"sensible": sensible, "better_action": better,
            "why": str(verdict.get("why") or "")[:300]}, None, usage


def mission_judge_record(model_id: str, picks: list, answers: list) -> dict:
    """One model's opinion of one mission, from its (opinion, error, usage)
    for each pick. It has a score only when it answered every step it was
    asked: a share of some of them is another sample, not this score."""
    rows, tokens = [], {"input_tokens": 0, "output_tokens": 0}
    for pick, (opinion, error, usage) in zip(picks, answers, strict=True):
        rows.append({"seq": pick["seq"], "file": pick["file"],
                     "action": pick["step"].get("action"),
                     **(opinion if opinion is not None else {"error": error})})
        for k in tokens:
            tokens[k] += (usage or {}).get(k, 0)
    said = [r["sensible"] for r in rows if "sensible" in r]
    whole = bool(rows) and len(said) == len(rows)
    score = int(round(100 * sum(said) / len(said))) if whole else None
    return {
        "version": MISSION_JUDGE_VERSION, "model_id": model_id,
        "asked": len(rows), "answered": len(said), "sensible": sum(said),
        "score": score,
        "verdict": None if score is None else
        "good" if score >= 70 else ("mixed" if score >= 45 else "poor"),
        "sample": [r["seq"] for r in rows], "steps": rows, "usage": tokens,
    }


def judge_agreement(judges: list) -> list:
    """How often each pair of models said the same about the same step. A
    pair with another prompt version or other steps is not compared (`share`
    None, `why`); steps one of them did not answer are not counted."""
    out = []
    for i, a in enumerate(judges):
        for b in judges[i + 1:]:
            pair = {"models": [a["model_id"], b["model_id"]], "share": None}
            if (a.get("version"), a.get("sample")) != (b.get("version"), b.get("sample")):
                out.append({**pair, "why": "other steps or another prompt"})
                continue
            both = [(x["sensible"], y["sensible"]) for x, y in zip(a["steps"], b["steps"], strict=True)
                    if "sensible" in x and "sensible" in y]
            yes, no = both.count((True, True)), both.count((False, False))
            out.append({**pair, "compared": len(both), "agreed": yes + no,
                        "both_sensible": yes, "both_not": no,
                        "share": round((yes + no) / len(both), 3) if both else None,
                        **({} if both else {"why": "no step answered by both"})})
    return out
