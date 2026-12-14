# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/debrief.py

3.359: the end-of-mission debrief -- the key statistics a person reads after
every find and survey, to see how close the robot came and where its time
and money went.

`DebriefRecorder` is fed by `MissionRunner`:

* `step()` once per completed step, with the step's `StepResult` (its scene
  carries `_perception`, the frame's YOLOE + CLIP readout, and `_tier`, the
  tiered policy's per-frame facts);
* `cloud()` with every cloud answer the runner takes (`_take_cloud_answers`,
  the queue's one consumer, 3.91 A);
* `spend()` once per tick, with what the tick was (driving, turning, ...);
* `vision_wall()` with each vision call's wall clock.

It keeps bounded summaries only: sighting episodes (a run of consecutive
frames with a candidate for the target), the KEEP_EPISODES best by peak with
their frame, a ledger of at most MAX_LEDGER cloud rows (the rest counted),
time buckets and a coverage sample every COVERAGE_EVERY_S.

`build()` turns it, with the end's counters, into the debrief dict:
`headline`, `funnel`, `near_misses`, `escalations`, `time`, `survey`. The
runner calls every method inside a guard: a debrief is never a reason a
mission stops (3.99's rule).

**Simulator honesty (the user, 2026-12-09).** In the simulator the tiered
policy's perception is `FrameReportedPipeline`: geometry, not YOLOE or
CLIP. Such frames say `synthesised`, and the funnel's `source` is then
"sim ground truth" with no model names and no peak score -- a number no
model produced must never read as one.
"""

from __future__ import annotations

import json
import math
import random
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Optional

from control import admin_prices
from world.interface import CELL_FREE

VERSION = 1

# What the debrief may hold, so a long mission cannot grow it (D8).
MAX_LEDGER = 60
KEEP_EPISODES = 4                 # the peak's episode and three near misses
NEAR_MISSES = 3
# The weakest under-gate crop that still counts as a sighting of the target:
# below it, P says only that some object was in frame (the gate is 0.8).
SIGHTING_FLOOR = 0.1
COVERAGE_EVERY_S = 5.0
MAX_COVERAGE = 120
REASON_CHARS = 140
DEBRIEF_MAX_BYTES = 16_000
# A cloud answer is filed with the episode it was asked in; one that lands
# within this many steps of the episode's end still belongs to it (a call
# takes ~3 s, a step ~1 s).
LATE_ANSWER_STEPS = 4
# A dispatch no answer has matched in this many steps is dropped: its answer
# was lost (the policy's queue is bounded) or the call was given up (D8).
PENDING_STEPS = 30
# The recorder's own cost, sampled (D7).
COST_SAMPLES = 2000

# The /navigate route's configured model (config/models.json).
_ROUTES = (admin_prices.MODELS.get("bedrock") or {}).get("routes") or {}
NAVIGATE_MODEL = _ROUTES.get("navigate")
# A survey's room labels go to the room route (3.70 S2): their own model.
ROOM_MODEL = _ROUTES.get("room")

SIM_SOURCE = "sim ground truth"
MODEL_SOURCE = "models"

# Why an episode that did not become the find ended.
BELOW_GATE = "below_gate"         # never passed YOLOE + CLIP's gate
LOCAL_NO = "local_no"             # the local VLM said it is not the target
CLOUD_NO = "cloud_no"             # the cloud said it is not visible
LOST = "lost"                     # passed the gate, then left the view unasked or unanswered
FOUND_HERE = "found"

# Time buckets, in the order the card lists them.
DRIVING, TURNING, NAVIGATING, WAITING, BLOCKED, HELD, COOLDOWN, RETURNING, \
    CHARGING, OTHER = ("driving", "turning", "navigating", "waiting", "blocked",
                       "held_by_person", "cooldown", "returning", "charging", "other")
BUCKETS = (DRIVING, TURNING, NAVIGATING, WAITING, BLOCKED, HELD, COOLDOWN,
           RETURNING, CHARGING, OTHER)


def bucket_for(action: Optional[str], executed: bool, explores: bool) -> str:
    """The time bucket of one step: what the robot did with it."""
    if action == "WAIT":
        # The explore policy waits while nav2 drives it to a goal.
        return NAVIGATING if explores else WAITING
    if not executed:
        return BLOCKED
    if action in ("FORWARD", "REVERSE"):
        return DRIVING
    if action in ("LEFT", "RIGHT"):
        return TURNING
    return OTHER


def _num(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _short(v, n: int = REASON_CHARS) -> Optional[str]:
    if v is None:
        return None
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass
class Episode:
    """One run of consecutive frames with a candidate for the target."""

    start_step: int
    start_s: float
    end_step: int = 0
    frames: int = 0
    detected: int = 0
    peak_p: float = -1.0
    peak_step: int = 0
    peak_s: float = 0.0
    peak_label: Optional[str] = None
    peak_bearing: Optional[float] = None
    peak_box_share: Optional[float] = None
    peak_image: Optional[str] = None       # the frame's base64 JPEG, a reference only
    seq_lo: Optional[int] = None
    seq_hi: Optional[int] = None
    local_yes: int = 0
    local_no: int = 0
    cloud_asked: int = 0
    cloud_yes: int = 0
    cloud_no: int = 0
    found: bool = False

    def why_ended(self) -> str:
        if self.found:
            return FOUND_HERE
        if self.cloud_no:
            return CLOUD_NO
        if self.local_no:
            return LOCAL_NO
        if not self.detected:
            return BELOW_GATE
        return LOST

    def holds_seq(self, seq) -> bool:
        return (isinstance(seq, int) and self.seq_lo is not None
                and self.seq_lo <= seq <= self.seq_hi)


@dataclass
class DebriefRecorder:
    target: Optional[str] = None
    job: Optional[str] = None
    policy: Optional[str] = None
    explores: bool = False

    steps: int = 0
    frames_perceived: int = 0
    frames_candidate: int = 0
    frames_detected: int = 0
    synthesised: int = 0
    models: dict = field(default_factory=dict)
    first_candidate_s: Optional[float] = None
    first_detected_s: Optional[float] = None
    found_s: Optional[float] = None
    refused_moves: int = 0
    local_answers: Counter = field(default_factory=Counter)

    episodes: list = field(default_factory=list)          # the best KEEP_EPISODES, closed
    episodes_total: int = 0
    _open: Optional[Episode] = None
    _last_closed: Optional[Episode] = None

    ledger: list = field(default_factory=list)
    ledger_total: int = 0
    agreement: Counter = field(default_factory=Counter)
    followed: int = 0
    not_followed: int = 0
    _pending: deque = field(default_factory=deque)        # dispatched, unanswered
    _inbox: list = field(default_factory=list)
    said_visible: int = 0
    said_error: int = 0
    by_trigger: Counter = field(default_factory=Counter)
    _past_cap: dict = field(default_factory=lambda: {"rows": 0, "tokens_in": [], "tokens_out": [],
                                                      "models": Counter()})

    buckets: dict = field(default_factory=dict)
    _mark: Optional[float] = None
    vision_wall_s: float = 0.0
    vision_calls: int = 0

    odo_first_m: Optional[float] = None
    odo_last_m: Optional[float] = None

    coverage: list = field(default_factory=list)
    _next_cov: float = 0.0
    _cov_every: float = COVERAGE_EVERY_S

    _cost_ms: list = field(default_factory=list)
    _cost_seen: int = 0
    _rng: random.Random = field(default_factory=lambda: random.Random(0))

    # ---- feeding ----

    def start(self, now: float) -> None:
        self._mark = now

    def spend(self, bucket: str, now: float) -> None:
        """The time since the last mark is `bucket`'s. Called once per tick,
        and once at the end (`OTHER` for the tail), so the buckets add up to
        the mission's elapsed time (D6)."""
        if self._mark is None:
            self._mark = now
            return
        dt = max(0.0, now - self._mark)
        self._mark = now
        self.buckets[bucket] = self.buckets.get(bucket, 0.0) + dt

    def vision_wall(self, seconds: float) -> None:
        self.vision_wall_s += max(0.0, float(seconds))
        self.vision_calls += 1

    def odometry(self, odo) -> None:
        """The wheel odometry the vision frame carried (it rides in every
        frame, `MissionRunner._guarded_vision`): path length, not
        displacement. No extra robot read."""
        if not isinstance(odo, dict) or not odo.get("usable"):
            return
        d = _num(odo.get("distance_m"))
        if d is None:
            return
        if self.odo_first_m is None:
            self.odo_first_m = d
        self.odo_last_m = d

    def distance_m(self) -> Optional[float]:
        if self.odo_first_m is None or self.odo_last_m is None:
            return None
        return max(0.0, self.odo_last_m - self.odo_first_m)

    def own_cost(self, ms: float) -> None:
        """The recorder's own time on the tick thread (D7), a uniform sample."""
        self._cost_seen += 1
        if len(self._cost_ms) < COST_SAMPLES:
            self._cost_ms.append(ms)
        else:
            j = self._rng.randrange(self._cost_seen)
            if j < COST_SAMPLES:
                self._cost_ms[j] = ms

    def step(self, result, at_s: float) -> None:
        """One completed step. `at_s` is mission time (the runner's clock)."""
        self.steps += 1
        step_no = self.steps
        action = getattr(result, "action", None)
        executed = bool(getattr(result, "executed", False))
        if action not in (None, "WAIT") and not executed:
            self.refused_moves += 1
        scene = getattr(result, "scene", None) or {}
        perception = scene.get("_perception") if isinstance(scene, dict) else None
        tier = scene.get("_tier") if isinstance(scene, dict) else None
        tier = tier if isinstance(tier, dict) else {}
        frame = getattr(result, "frame", None)
        frame = frame if isinstance(frame, dict) else {}
        seq = (frame.get("metadata") or {}).get("seq") if isinstance(frame.get("metadata"), dict) else None
        models = tier.get("models")
        if isinstance(models, dict):
            named = {k: v for k, v in models.items() if v}
            if named:
                self.models = named
        local = tier.get("local_landed")
        if isinstance(local, dict) and local.get("answer"):
            self.local_answers[str(local["answer"])] += 1
        p = status = None
        if isinstance(perception, dict):
            self.frames_perceived += 1
            if perception.get("synthesised"):
                self.synthesised += 1
            status = perception.get("status")
            p = _num(perception.get("match_probability"))
            if p is None:
                # Under the gate: the frame keeps its crops but no `best`;
                # the strongest crop's P says how close it came (3.359).
                # Under SIGHTING_FLOOR it is any object's crop, not a sighting.
                p = _num(perception.get("best_probability"))
                if p is not None and p < SIGHTING_FLOOR:
                    p = None
        # A simulated frame's P is no model's (similarity 1.0, no scores):
        # never one in the ledger either.
        asked_p = None if p is None or (isinstance(perception, dict)
                                        and perception.get("synthesised")) else round(p, 3)
        if tier.get("cloud_called"):
            self._pending.append({
                "step": step_no, "at_s": round(at_s, 1), "trigger": tier.get("trigger"),
                "local_p": asked_p,
                "local_status": status,
                "local_vlm": (local or {}).get("answer") if isinstance(local, dict) else None})
        while self._pending and step_no - self._pending[0]["step"] > PENDING_STEPS:
            self._pending.popleft()
        if p is None or status == "unavailable":
            self._close(step_no)
            self._file_answers(action)
            return
        self._sighted(step_no, at_s, p, status, perception, tier, local, frame, seq)
        self._file_answers(action)

    def _sighted(self, step_no, at_s, p, status, perception, tier, local, frame, seq) -> None:
        # A candidate for the target on this frame.
        self.frames_candidate += 1
        if self.first_candidate_s is None:
            self.first_candidate_s = at_s
        if status == "detected":
            self.frames_detected += 1
            if self.first_detected_s is None:
                self.first_detected_s = at_s
        ep = self._open
        if ep is None:
            ep = self._open = Episode(start_step=step_no, start_s=at_s)
        ep.end_step = step_no
        ep.frames += 1
        if status == "detected":
            ep.detected += 1
        if isinstance(seq, int):
            ep.seq_lo = seq if ep.seq_lo is None else min(ep.seq_lo, seq)
            ep.seq_hi = seq if ep.seq_hi is None else max(ep.seq_hi, seq)
        if isinstance(local, dict):
            if local.get("answer") == "yes":
                ep.local_yes += 1
            elif local.get("answer") == "no":
                ep.local_no += 1
        if tier.get("cloud_called"):
            ep.cloud_asked += 1
        if p > ep.peak_p:
            ep.peak_p, ep.peak_step, ep.peak_s = p, step_no, at_s
            ep.peak_label = perception.get("label") or perception.get("best_label")
            ep.peak_bearing = _num(perception.get("bearing_deg"))
            ep.peak_box_share = _num(perception.get("box_share"))
            img = frame.get("image_base64")
            ep.peak_image = img if isinstance(img, str) and img else None

    def found(self, at_s: float) -> None:
        """The mission ended found: the open episode is the find, or one that
        closed within LATE_ANSWER_STEPS (the target too close to frame); an
        older sighting is not."""
        self.found_s = at_s
        ep = self._open
        last = self._last_closed
        if ep is None and last is not None and self.steps - last.end_step <= LATE_ANSWER_STEPS:
            ep = last
        if ep is not None:
            ep.found = True
            if ep is not self._open:
                if ep not in self.episodes:
                    self.episodes.append(ep)
                self._keep(ep)

    def _close(self, step_no: int) -> None:
        ep, self._open = self._open, None
        if ep is None:
            return
        self.episodes_total += 1
        self._last_closed = ep
        self._keep(ep)

    def _keep(self, ep: Episode) -> None:
        if ep not in self.episodes:
            self.episodes.append(ep)
        # The best by peak, and always the found one.
        self.episodes.sort(key=lambda e: (not e.found, -e.peak_p))
        for dropped in self.episodes[KEEP_EPISODES:]:
            dropped.peak_image = None
        del self.episodes[KEEP_EPISODES:]

    def _episode_for(self, asked_seq) -> Optional[Episode]:
        for ep in [self._open, self._last_closed, *self.episodes]:
            if ep is not None and ep.holds_seq(asked_seq):
                return ep
        if self._open is not None:
            return self._open
        last = self._last_closed
        if last is not None and self.steps - last.end_step <= LATE_ANSWER_STEPS:
            return last
        return None

    def cloud(self, answers) -> None:
        """Cloud answers as the tiered policy queued them (3.91 A). Held
        until the next `step()` (or `build()`): the runner takes a tick's
        answers just before it notes the tick's step, and a call asked and
        answered on one frame must find that frame's dispatch first."""
        self._inbox.extend(a for a in (answers or ()) if isinstance(a, dict))

    def _file_answers(self, action: Optional[str] = None) -> None:
        """File the answers held since the last step. `action` is the step's
        own: an answer the runner takes on a tick landed during that tick's
        vision call, and the step it decided already had it."""
        answers, self._inbox = self._inbox, []
        for a in answers:
            trigger = a.get("trigger")
            # The dispatch this answers: the oldest one of its trigger. One
            # with no match (its dispatch frame was never noted) keeps no
            # step and enters no agreement count.
            asked = None
            for i, d in enumerate(self._pending):
                if d.get("trigger") == trigger:
                    asked = d
                    del self._pending[i]
                    break
            matched = asked is not None
            asked = asked or {}
            reply = a.get("reply") if isinstance(a.get("reply"), dict) else {}
            usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
            if a.get("error"):
                said = "error"
            elif reply.get("target_visible") is True:
                said = "visible"
            else:
                said = "not_visible"
            row = {
                "n": self.ledger_total + 1,
                "step": asked.get("step"), "at_s": asked.get("at_s"),
                "trigger": trigger,
                "via_local_tier": bool(a.get("via_local_tier")),
                "local_p": asked.get("local_p"),
                "local_status": asked.get("local_status"),
                "local_vlm": asked.get("local_vlm"),
                "cloud_said": said,
                "direction": a.get("action"),
                "target_direction": reply.get("target_direction"),
                "reasoning": _short(reply.get("reasoning")),
                "model_id": reply.get("model_id"),
                "tokens_in": _num(usage.get("input_tokens")),
                "tokens_out": _num(usage.get("output_tokens")),
                "error": a.get("error"),
                "followed": None,
            }
            self.ledger_total += 1
            if trigger:
                self.by_trigger[str(trigger)] += 1
            if said == "visible":
                self.said_visible += 1
            elif said == "error":
                self.said_error += 1
            if said != "error" and matched:
                local_yes = asked.get("local_status") == "detected"
                key = ("local_yes" if local_yes else "local_no") + "/" + \
                      ("cloud_yes" if said == "visible" else "cloud_no")
                self.agreement[key] += 1
            if said != "error":
                said_dir = row.get("direction")
                if said_dir and action:
                    row["followed"] = said_dir == action
                    if row["followed"]:
                        self.followed += 1
                    else:
                        self.not_followed += 1
            ep = self._episode_for(a.get("asked_seq"))
            if ep is not None and said != "error":
                if said == "visible":
                    ep.cloud_yes += 1
                else:
                    ep.cloud_no += 1
            if len(self.ledger) < MAX_LEDGER:
                self.ledger.append(row)
            else:
                # Past the cap: the row's numbers are kept for cost and
                # agreement above; the row itself is not.
                self._tokens_past_cap(row)

    def _tokens_past_cap(self, row: dict) -> None:
        pc = self._past_cap
        pc["rows"] += 1
        if row["tokens_in"] is not None and row["tokens_out"] is not None:
            pc["tokens_in"].append(row["tokens_in"])
            pc["tokens_out"].append(row["tokens_out"])
        if row["model_id"]:
            pc["models"][row["model_id"]] += 1

    def coverage_from(self, at_s: float, agent) -> None:
        """A coverage sample from the explore agent's own state, no read: the
        floor its camera has seen (`seen`, `seen_res`) and the free floor of
        its last map. Throttled BEFORE the map is counted (D7)."""
        if at_s < self._next_cov:
            return
        seen = getattr(agent, "seen", None)
        res = getattr(agent, "seen_res", None) or 0
        seen_m2 = len(seen) * res * res if seen is not None else None
        m = getattr(agent, "_last_map", None)
        free = None
        if isinstance(m, dict) and m.get("cells") is not None and m.get("resolution_m"):
            cells = m["cells"]
            n = cells.count(CELL_FREE) if hasattr(cells, "count") else \
                sum(1 for c in cells if c == CELL_FREE)
            free = n * float(m["resolution_m"]) ** 2
        self.coverage_sample(at_s, seen_m2, free)

    def coverage_sample(self, at_s: float, seen_m2: Optional[float],
                        free_m2: Optional[float]) -> None:
        if at_s < self._next_cov:
            return
        self._next_cov = at_s + self._cov_every
        self.coverage.append([round(at_s, 1),
                              None if seen_m2 is None else round(seen_m2, 2),
                              None if free_m2 is None else round(free_m2, 2)])
        if len(self.coverage) > MAX_COVERAGE:
            # Halve the resolution rather than drop the start or the end.
            self.coverage = self.coverage[::2]
            self._cov_every *= 2

    # ---- reading ----

    def frames(self) -> list:
        """`[(name, base64 JPEG)]`: the frames the debrief cites."""
        return [(f"debrief/{i}.jpg", ep.peak_image)
                for i, ep in enumerate(self._ranked()) if ep.peak_image]

    def _ranked(self) -> list:
        eps = list(self.episodes)
        if self._open is not None and self._open not in eps:
            eps.append(self._open)
        eps.sort(key=lambda e: (not e.found, -e.peak_p))
        return eps[:KEEP_EPISODES]

    def build(self, *, outcome: Optional[str], end_reason: Optional[str],
              elapsed_s: Optional[float], paused_s: float = 0.0,
              tier_stats: Optional[dict] = None, arrival_verdicts=(),
              report: Optional[dict] = None,
              vision_cloud_calls: Optional[int] = None,
              survey: Optional[dict] = None, explore: Optional[dict] = None,
              inventory: Optional[list] = None, room_label_calls: Optional[int] = None,
              holds: Optional[dict] = None) -> dict:
        stats = tier_stats or {}
        self._file_answers()
        ranked = self._ranked()
        frame_names = {id(ep): f"debrief/{i}.jpg" for i, ep in enumerate(ranked) if ep.peak_image}
        sim = self.frames_perceived > 0 and self.synthesised == self.frames_perceived
        source = (None if self.frames_perceived == 0
                  else SIM_SOURCE if sim else MODEL_SOURCE)

        def ep_dict(ep: Episode) -> dict:
            d = {"steps": [ep.start_step, ep.end_step], "frames": ep.frames,
                 "passed_gate": ep.detected, "at_s": round(ep.peak_s, 1),
                 "step": ep.peak_step, "label": ep.peak_label,
                 "bearing_deg": ep.peak_bearing, "box_share": ep.peak_box_share,
                 "local_vlm": {"yes": ep.local_yes, "no": ep.local_no},
                 "cloud": {"asked": ep.cloud_asked, "yes": ep.cloud_yes, "no": ep.cloud_no},
                 "ended": ep.why_ended(), "frame": frame_names.get(id(ep))}
            if not sim:
                d["peak_p"] = round(ep.peak_p, 3)
            return d

        peak_ep = max(ranked, key=lambda e: e.peak_p) if ranked else None
        found_ep = next((e for e in ranked if e.found), None)
        misses = [e for e in ranked if not e.found][:NEAR_MISSES]

        cloud_calls = stats.get("cloud_calls")
        if cloud_calls is None:
            cloud_calls = vision_cloud_calls
        cloud_calls = int(cloud_calls or 0)
        verdicts = [v for v in (arrival_verdicts or ()) if isinstance(v, dict)]
        # The arrival's identity question is a cloud call that never enters
        # the answer queue: its verdict is the record.
        arrival_cloud = [v for v in verdicts if v.get("cloud_called")]
        answered = self.ledger_total + len(arrival_cloud)

        funnel = None
        if self.frames_perceived:
            funnel = {
                "source": source,
                "gate_p": 0.8,
                "frames": self.frames_perceived,
                "with_candidate": self.frames_candidate,
                "passed_gate": self.frames_detected,
                "local_vlm_asked": int(stats.get("local_frame_calls") or 0)
                + int(stats.get("local_calls") or 0),
                "local_vlm_answers": dict(self.local_answers),
                "cloud_asked": cloud_calls,
                "cloud_said_visible": self.said_visible,
                "arrivals_judged": len(verdicts),
                "confirmed": sum(1 for v in verdicts if v.get("confirmed")),
                "sightings": self.episodes_total + (1 if self._open is not None else 0),
                "first_candidate_s": _r(self.first_candidate_s),
                "first_passed_gate_s": _r(self.first_detected_s),
                "found_s": _r(self.found_s),
                "first_sighting_to_found_s": (_r(self.found_s - self.first_candidate_s)
                                              if self.found_s is not None
                                              and self.first_candidate_s is not None else None),
            }
            if not sim:
                funnel["models"] = dict(self.models)
                funnel["peak"] = ep_dict(peak_ep) if peak_ep is not None else None
            else:
                funnel["peak"] = None

        ledger_rows = list(self.ledger) + [
            {"n": self.ledger_total + i + 1, "step": None, "at_s": None,
             "trigger": "arrival_confirmation", "via_local_tier": False, "local_p": None,
             "local_status": None, "local_vlm": None,
             "cloud_said": "visible" if v.get("confirmed") else "not_visible",
             "direction": None, "target_direction": None, "reasoning": None,
             "model_id": None, "tokens_in": None, "tokens_out": None, "error": None,
             "followed": None, "verdict_s": v.get("verdict_s"), "local_score": v.get("local_score")}
            for i, v in enumerate(arrival_cloud[-5:])]
        escalations = None
        if cloud_calls or answered or stats:
            escalations = {
                "cloud_calls": cloud_calls,
                "answered": answered,
                "unanswered": max(0, cloud_calls - answered),
                "rows_kept": len(ledger_rows),
                "by_trigger": dict(stats.get("triggers") or self.by_trigger),
                "local_to_cloud": {
                    "arrival": int(stats.get("escalations") or 0),
                    "frames": dict(stats.get("frame_escalations") or {})},
                "local_vlm_questions": dict(stats.get("local_triggers") or {}),
                "agreement": dict(self.agreement),
                "followed": self.followed, "not_followed": self.not_followed,
                "errors": self.said_error,
                "errors_logged": int(stats.get("cloud_errors") or 0),
                "rejections": dict(stats.get("rejections") or {}),
                "cloud_ms": stats.get("cloud_ms"),
                "local_ms": stats.get("local_frame_ms") or stats.get("local_ms"),
                "frames_per_call": stats.get("frames_per_call"),
                "arrival_verdicts": verdicts[-5:],
                "ledger": ledger_rows,
            }

        cost = self._cost(cloud_calls, int(room_label_calls or 0))
        elapsed = _num(elapsed_s)
        buckets = {k: round(v, 1) for k, v in sorted(
            self.buckets.items(), key=lambda kv: BUCKETS.index(kv[0]) if kv[0] in BUCKETS else 99)
            if v > 0.05}
        time_block = {
            "elapsed_s": _r(elapsed),
            "paused_s": _r(paused_s),
            "buckets_s": buckets,
            "buckets_sum_s": round(sum(self.buckets.values()), 1),
            "waiting_on_models_s": round(self.vision_wall_s, 1),
            "perception_ms": stats.get("perception_ms"),
            "frames_skipped": stats.get("frames_skipped"),
            "holds": holds,
        }

        rep = report or {}
        headline = {
            "outcome": outcome, "end_reason": _short(end_reason, 200),
            "job": self.job, "target": self.target, "policy": self.policy,
            "elapsed_s": _r(elapsed), "steps": self.steps,
            "distance_m": _r(self.distance_m(), 2),
            "coverage": rep.get("coverage"), "mapped_free_m2": rep.get("mapped_free_m2"),
            "rooms_entered": rep.get("rooms_entered"),
            "cloud_calls": cloud_calls + int(room_label_calls or 0), "cost": cost,
            "refused_moves": self.refused_moves,
        }

        survey_block = None
        if self.explores or self.job == "survey":
            final = self.coverage[-1] if self.coverage else None
            seen_final = final[1] if final else None
            ninety = None
            if seen_final:
                ninety = next((t for t, s, _f in self.coverage
                               if s is not None and s >= 0.9 * seen_final), None)
            survey_block = {
                "coverage_curve": [list(c) for c in self.coverage],
                "curve_fields": ["at_s", "camera_seen_m2", "mapped_free_m2"],
                "ninety_percent_seen_at_s": ninety,
                "rooms_named": (survey or {}).get("rooms_named"),
                "room_label_calls": room_label_calls,
                "goals_sent": (explore or {}).get("goals_sent"),
                "goals_failed": (explore or {}).get("goals_failed"),
                "last_event": _short((explore or {}).get("last_event")),
                "inventory": inventory,
            }

        out = {"version": VERSION, "headline": headline, "funnel": funnel,
               "near_misses": [ep_dict(e) for e in misses],
               "found": ep_dict(found_ep) if found_ep is not None else None,
               "escalations": escalations, "time": time_block, "survey": survey_block,
               "recorder_ms": _pcts(self._cost_ms)}
        return fit(_json_safe(out))

    def _cost(self, cloud_calls: int, room_calls: int = 0) -> dict:
        """D5: the cost of the cloud calls -- real where a reply carried its
        tokens, an estimate at `admin_prices`' default tokens otherwise, and
        no figure at all for a model with no price."""
        measured = [(r["model_id"], r["tokens_in"], r["tokens_out"]) for r in self.ledger
                    if r["tokens_in"] is not None and r["tokens_out"] is not None]
        pc = self._past_cap
        models = Counter(r["model_id"] for r in self.ledger if r["model_id"]) + pc["models"]
        main_model = models.most_common(1)[0][0] if models else None
        # No reply named its model (an old service, a stand-in): priced as
        # the route's configured model, and said so.
        assumed = main_model is None and cloud_calls > 0
        if assumed:
            main_model = NAVIGATE_MODEL
        usd = 0.0
        unpriced = 0
        for model, tin, tout in measured:
            price = admin_prices.price_of(model or main_model)
            if price is None:
                unpriced += 1
                continue
            usd += (tin * price[0] + tout * price[1]) / 1e6
        past = list(zip(pc["tokens_in"], pc["tokens_out"]))
        for tin, tout in past:
            price = admin_prices.price_of(main_model)
            if price is None:
                unpriced += 1
                continue
            usd += (tin * price[0] + tout * price[1]) / 1e6
        n_measured = len(measured) + len(past)
        n_estimated = max(0, cloud_calls - n_measured)
        if n_estimated:
            est = admin_prices.cost_usd(n_estimated, main_model,
                                        {"input": admin_prices.DEFAULT_TOKENS_IN,
                                         "output": admin_prices.DEFAULT_TOKENS_OUT})
            if est is None:
                unpriced += n_estimated
            else:
                usd += est
        if room_calls:
            # No reply of theirs reaches the debrief: an estimate at the
            # default tokens, as the room route's model.
            est = admin_prices.cost_usd(room_calls, ROOM_MODEL,
                                        {"input": admin_prices.DEFAULT_TOKENS_IN,
                                         "output": admin_prices.DEFAULT_TOKENS_OUT})
            n_estimated += room_calls
            if est is None:
                unpriced += room_calls
            else:
                usd += est
        cloud_calls += room_calls
        priced = cloud_calls - unpriced
        return {
            "room_label_calls": room_calls,
            "usd": round(usd, 4) if priced > 0 or cloud_calls == 0 else None,
            "measured_calls": n_measured,
            "estimated_calls": n_estimated,
            "unpriced_calls": unpriced,
            "model_id": main_model,
            "model_assumed": assumed,
            "label": ("none" if cloud_calls == 0
                      else "price unknown" if priced <= 0
                      else "measured" if n_estimated == 0 and unpriced == 0
                      else "estimate"),
        }


def _r(v, nd: int = 1) -> Optional[float]:
    v = _num(v)
    return None if v is None else round(v, nd)


def _pcts(samples) -> Optional[dict]:
    if not samples:
        return None
    s = sorted(samples)

    def at(q):
        return round(s[min(len(s) - 1, int(q * len(s)))], 3)
    return {"p50": at(0.5), "p99": at(0.99), "max": round(s[-1], 3), "n": len(s)}


def size_of(d: dict) -> int:
    return len(json.dumps(d, separators=(",", ":"), allow_nan=False, default=str).encode())


def fit(d: dict, limit: int = DEBRIEF_MAX_BYTES) -> dict:
    """D8: within `limit` bytes as JSON. What goes first: the coverage
    curve's resolution, then ledger reasoning, then the oldest ledger rows
    (the count of rows stays in `answered`), then the inventory."""
    if size_of(d) <= limit:
        return d
    sv = d.get("survey") or {}
    while size_of(d) > limit and len(sv.get("coverage_curve") or []) > 20:
        sv["coverage_curve"] = sv["coverage_curve"][::2]
    esc = d.get("escalations") or {}
    rows = esc.get("ledger") or []
    if size_of(d) > limit:
        for r in rows:
            r["reasoning"] = _short(r.get("reasoning"), 40)
    while size_of(d) > limit and rows:
        rows.pop(0)
        esc["rows_kept"] = len(rows)
    while size_of(d) > limit and sv.get("inventory"):
        sv["inventory"].pop()
    if size_of(d) > limit:
        d["truncated"] = True
        for k in ("near_misses",):
            d[k] = d.get(k, [])[:1]
    # The policy's own counters are not ours to bound: last, they go whole.
    for k in ("arrival_verdicts", "rejections", "by_trigger"):
        if size_of(d) > limit and k in esc:
            esc[k] = [] if k == "arrival_verdicts" else {}
    return d


def _json_safe(v):
    """NaN and infinities (a policy's timing counter) as None, so one bad
    number never costs the whole debrief at `size_of`."""
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def now_ms() -> float:
    return time.perf_counter() * 1000.0
