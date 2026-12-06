# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
ab.py -- 3.348: Gemini Robotics-ER 2 against Claude Opus 5.5 (the baseline,
amendment 12: not /navigate's deployed model or settings), on pinned
recorded frames. Offline: no mission, no motion, nothing in robot/,
brain/, control/ or service/ changes.

    python evaluations/gemini-er2-ab-3348/ab.py pin                 # writes manifest.json (free)
    python evaluations/gemini-er2-ab-3348/ab.py check               # re-hashes every pinned frame (free)
    python evaluations/gemini-er2-ab-3348/ab.py run --model er2 --set identity \
        --limit 50 --out pilot-er2.jsonl --spend                     # PAID: the user's go first
    python evaluations/gemini-er2-ab-3348/ab.py score pilot-er2.jsonl pilot-base.jsonl

**One question, both uses.** The arrival's identity check is the /navigate
call itself: `TieredVision.confirm_cloud` confirms only on the reply's
`target_visible is True`. So both models are asked exactly the service's
navigate prompt (`vision_core.NAVIGATE_PROMPT_VARIANTS`, imported, never
copied -- CLAUDE.md section 6), on exactly the pixels the service would send
(`vision_core._prepare_image`), and parsed by the service's own parser
(`vision_core._parse_navigate_json`). Identity reads `target_visible`;
navigate reads `action`.

**The truth is the adjudicated frames only.** labels.json says frames not
listed in `adjudicated` were labelled where "VLM and CLIP agreed": partly
the baseline model's own opinion, which cannot judge it. `pin` therefore
takes only frames a person opened and judged.

**Failures count.** A reply that does not parse, a call that raises, and a
call past the deadline are each recorded as not-ok and never dropped: on a
target-present frame a not-ok reply is a miss, and in navigate it is STOP --
what the service's empty schema answers, so what the robot would do. (Not
None: walk_eval skips a None action, so a model failing every call would
score 55 on a walk where one answering FORWARD throughout scores 33. The
test that found it pins it.) `run` refuses without `--spend` and an explicit `--limit`,
so nothing paid starts by accident.
"""

from __future__ import annotations

import argparse
import fcntl
import concurrent.futures as cf
import hashlib
import json
import math
import random
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "service" / "vision_analyze"))

import vision_core  # noqa: E402  -- the service's prompt, image prep and parser
from control.perception_eval import load_corpus  # noqa: E402
from control.walk_eval import compute_metrics, decided_entries, score_walk  # noqa: E402

DEFAULT_ROOT = Path.home() / "vision-picar-data" / "recordings"
MANIFEST = HERE / "manifest.json"
DEADLINE_S = 8.0                     # 3.56's arrival_confirm_timeout_s
# The baseline is Opus 5.5 (the user, 2026-12-05). The navigate walks were
# RECORDED under Opus 4.5; their recorded answers are history only, and both
# models are re-asked.
BASELINE_MODEL = "us.anthropic.claude-opus-5-5"
RECORDED_MODEL = "us.anthropic.claude-opus-4-5-20251101-v1:0"
# Opus 5.5 always thinks and its thinking counts against maxTokens; at
# /navigate's 300 a reply can be cut (3.70 S2b's /room failure). So the
# baseline runs /room's confirmed effort field, low, with room to answer.
BASELINE_EFFORT = "low"
BASELINE_MAX_TOKENS = 1024
# 3.48's identity set: four whole walks of 2026-09-07, every labelled frame.
# Reported beside Qwen2.5-VL-3B's 97.2% and Opus 4.5's 67.9%; never judged
# (most of its labels are "VLM and CLIP agreed", see amendment 2).
SET_299_WALKS = ("blue-bottle-20260907-142454", "blue-bottle-20260907-185007",
                 "blue-shoes-20260907-152528", "red-backpack-20260907-144856")
SETS = ("identity", "identity299", "navigate")
JUDGED_SETS = ("identity", "navigate")      # criteria 2-7; identity299 is reported only
ER2_MODEL = "gemini-robotics-er-2-preview"
ER2_THINKING = "medium"              # the robotics overview's advice
# A hard bound on one call's cost, so the spend cap is a guarantee: thinking
# plus answer. The smoke test's replies used 392-643; a reply cut by the cap
# is a failure (CallFailed), never parsed from a fragment.
ER2_MAX_OUTPUT_TOKENS = 8192
# Before any call has reported usage, a frame's input is reserved at this
# (the smoke test measured 1,535 for ER 2); after, the largest seen.
INPUT_TOKENS_GUESS = 4000
PROMPT_VARIANT = "default"           # the deployed one (no override in serverless.yaml)

# Criterion 1's sizes, written in the plan before any call.
MIN_PRESENT, MIN_ABSENT, MIN_NAVIGATE = 100, 100, 200

# Per 1M tokens, robotics overview page read 2026-12-05. Output includes
# thinking. The baseline's Bedrock price is not here on purpose: it is
# looked up and written into the plan at step B, then passed to `score`.
ER2_PRICES = {"2026": (1.00, 5.00), "2027": (2.00, 10.00)}
# A call the provider refuses for the account's rate (HTTP 429, Bedrock's
# throttling) is not an answer: the model never saw the frame. Step B's
# pilot met ER 2's per-minute limit after 7 calls (amendment 16). Such a
# frame is asked again after each of these waits, outside any timing; past
# the last, the run stops.
RATE_LIMIT_WAITS_S = (15.0, 30.0, 60.0)


# ---------------------------------------------------------------------------
# Pinning. Pure filesystem.
# ---------------------------------------------------------------------------

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _media_type(path: Path) -> str:
    return "image/" + path.suffix.lstrip(".").lower().replace("jpg", "jpeg")


def pin(root: Path, recorded_model: str = RECORDED_MODEL) -> dict:
    """The two frame sets, chosen before any call.

    identity: every adjudicated frame of every labelled walk.
    navigate: every decided row, in seq order, of each walk whose recorded
    answers all came from `recorded_model` (so the recorded run is a reference
    for the replay), walks with labels.json only (the target string)."""
    identity, identity299 = [], []
    targets = {}
    for walk in load_corpus(root):
        if walk.name in SET_299_WALKS:
            for path, visible, _adj in walk.frames:
                identity299.append({"walk": walk.name, "frame": path.name,
                                    "target": walk.target, "visible": visible,
                                    "media_type": _media_type(path), "sha256": _sha(path)})
        targets[walk.name] = walk.target
        for path, visible, adjudicated in walk.frames:
            if adjudicated:
                identity.append({"walk": walk.name, "frame": path.name,
                                 "target": walk.target, "visible": visible,
                                 "media_type": _media_type(path), "sha256": _sha(path)})
    missing = set(SET_299_WALKS) - set(targets)
    if missing:
        raise SystemExit(f"3.48's walks missing from the corpus: {sorted(missing)}; "
                         "identity299 would not be 3.48's set")
    navigate = []
    for name in sorted(targets):
        jl = root / name / "walk.jsonl"
        if not jl.is_file():
            continue
        rows = [json.loads(x) for x in jl.read_text().splitlines() if x.strip()]
        rows = decided_entries(rows)
        # Every decided row, so the recorded run is wholly the baseline's.
        if not rows or not all((r.get("navigate") or {}).get("model_id") == recorded_model
                               for r in rows):
            continue
        frames = []
        for r in sorted(rows, key=lambda r: r.get("seq", 0)):
            f = r.get("file")
            if not f or not (root / name / f).is_file():
                continue
            frames.append({"frame": f, "seq": r.get("seq"),
                           "recorded_action": (r.get("navigate") or {}).get("action"),
                           "media_type": _media_type(root / name / f),
                           "sha256": _sha(root / name / f)})
        if frames:
            navigate.append({"walk": name, "target": targets[name], "frames": frames})
    return {"section": "3.348", "recorded_model": recorded_model,
            "prompt_variant": PROMPT_VARIANT,
            "identity": identity, "identity299": identity299, "navigate": navigate,
            "pilot": _full_pilot(identity),
            "counts": {**counts(identity, navigate), "identity299": len(identity299)}}


PILOT_SEED = 3348
PILOT_EACH = 25
TEAL_WALK = "blue-bottle-20260907-185007"     # the 34 teal-bin frames are its absent ones


def pilot_keys(identity: list, n_each: int = 25, teal: int = 5, seed: int = PILOT_SEED) -> list:
    """Step B's frames (the user, 2026-12-05: a seeded mix): `n_each`
    target-present and `n_each` target-absent identity frames, spread across
    walks round-robin in a seeded order, the absent half starting with `teal`
    teal-bin frames. Deterministic, so both models get the same frames, and
    asked under set "identity", so step C resumes rather than re-asking them."""
    rng = random.Random(seed)
    picked = []
    for visible in (True, False):
        by_walk = {}
        for f in identity:
            if f["visible"] == visible:
                by_walk.setdefault(f["walk"], []).append(f"{f['walk']}/{f['frame']}")
        for keys in by_walk.values():
            rng.shuffle(keys)
        chosen = []
        if not visible and TEAL_WALK in by_walk:
            chosen += by_walk[TEAL_WALK][:teal]
            by_walk[TEAL_WALK] = by_walk[TEAL_WALK][teal:]
        walks = sorted(by_walk)
        rng.shuffle(walks)
        while len(chosen) < n_each and any(by_walk[w] for w in walks):
            for w in walks:
                if by_walk[w] and len(chosen) < n_each:
                    chosen.append(by_walk[w].pop(0))
        picked += chosen
    return picked


def _full_pilot(identity: list, n_each: Optional[int] = None) -> list:
    n_each = PILOT_EACH if n_each is None else n_each
    keys = pilot_keys(identity, n_each)
    vis = {f"{f['walk']}/{f['frame']}": f["visible"] for f in identity}
    present = sum(vis[k] for k in keys)
    if (present, len(keys) - present) != (n_each, n_each):
        raise SystemExit(f"the pilot came out {present} present + {len(keys) - present} absent, "
                         f"not {n_each} + {n_each}")
    return keys


def counts(identity: list, navigate: list) -> dict:
    present = sum(1 for f in identity if f["visible"])
    return {"identity_present": present, "identity_absent": len(identity) - present,
            "navigate_walks": len(navigate),
            "navigate_frames": sum(len(w["frames"]) for w in navigate)}


def size_check(c: dict) -> dict:
    """Criterion 1: met per set, never lowered."""
    return {"identity_present": c["identity_present"] >= MIN_PRESENT,
            "identity_absent": c["identity_absent"] >= MIN_ABSENT,
            "navigate_frames": c["navigate_frames"] >= MIN_NAVIGATE}


def frames_of(manifest: dict, which: str) -> list:
    """Flat list of (key, walk, frame, target, media_type, sha256, extra)."""
    if which in ("identity", "identity299"):
        return [(f"{f['walk']}/{f['frame']}", f["walk"], f["frame"], f["target"],
                 f["media_type"], f["sha256"], {"visible": f["visible"]})
                for f in manifest[which]]
    out = []
    for w in manifest["navigate"]:
        for f in w["frames"]:
            out.append((f"{w['walk']}/{f['frame']}", w["walk"], f["frame"], w["target"],
                        f["media_type"], f["sha256"], {"seq": f["seq"]}))
    return out


def check(manifest: dict, root: Path) -> list:
    """Keys whose bytes on disk no longer match the pin."""
    bad = []
    for which in SETS:
        for key, walk, frame, *_rest in frames_of(manifest, which):
            sha = _rest[2]
            p = root / walk / frame
            if not p.is_file() or _sha(p) != sha:
                bad.append(key)
    return bad


# ---------------------------------------------------------------------------
# Asking. The client is injected; the real ones are at the bottom.
# ---------------------------------------------------------------------------

class CallFailed(RuntimeError):
    """A reply that came back but cannot be used (cut on max_tokens), with
    the usage it was billed for, so the failure is charged what it cost."""

    def __init__(self, message: str, usage: dict):
        super().__init__(message)
        self.usage = usage


class Client(Protocol):
    model: str

    def ask(self, image_bytes: bytes, media_type: str, prompt: str) -> tuple:
        """-> (reply text, {"input_tokens": int|None, "output_tokens": int|None})"""


@dataclass
class Answer:
    key: str
    model: str
    wall_s: float
    ok: bool                       # parsed, in time, no error
    timed_out: bool = False
    error: Optional[str] = None
    target_visible: Optional[bool] = None
    action: Optional[str] = None
    target_direction: Optional[str] = None
    target_reached: Optional[bool] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    extra: dict = field(default_factory=dict)


def rate_limited(error: Optional[str]) -> bool:
    """An answer's error says the provider refused the call for the
    account's rate, before the model ran. Matches the rows step B's first
    pilot wrote (the raw ClientError text) as well as new ones."""
    if not error:
        return False
    return error.startswith(("rate_limited: ", "ClientError: 429 RESOURCE_EXHAUSTED"))


def _refused_for_rate(exc: BaseException) -> bool:
    """google-genai's 429 (`code`), or botocore's ThrottlingException, and
    only when the call carries no usage (nothing was billed)."""
    if getattr(exc, "usage", None):
        return False
    if getattr(exc, "code", None) == 429:
        return True
    resp = getattr(exc, "response", None)
    return isinstance(resp, dict) and resp.get("Error", {}).get("Code") == "ThrottlingException"


def prompt_for(target: str, variant: str = PROMPT_VARIANT) -> str:
    return vision_core.NAVIGATE_PROMPT_VARIANTS[variant].format(
        target_object=target, searched_rooms_note="")


def ask_one(client: Client, key: str, image_bytes: bytes, media_type: str,
            target: str, deadline_s: float = DEADLINE_S,
            pool: Optional[cf.ThreadPoolExecutor] = None,
            clock: Callable[[], float] = time.perf_counter, extra: dict | None = None) -> Answer:
    """One call, timed from send to parsed. A call past `deadline_s` is
    recorded as timed out at the deadline and its late reply is discarded,
    as the brain's runner would. Then it is WAITED for (the clients carry an
    HTTP timeout a little above the deadline), so the next call never queues
    behind it: no stacking, and no queue wait inside anyone's 8 s."""
    extra = extra or {}
    try:
        prepared, fmt = vision_core._prepare_image(image_bytes, media_type)
    except Exception as exc:  # noqa: BLE001 -- an unreadable frame is a result too
        return Answer(key, client.model, 0.0, ok=False,
                      error=f"image: {type(exc).__name__}: {exc}"[:300], extra=extra)
    mt = "image/" + fmt
    prompt = prompt_for(target)
    own = pool is None
    pool = pool or cf.ThreadPoolExecutor(max_workers=1)
    started = clock()
    fut = pool.submit(client.ask, prepared, mt, prompt)
    try:
        text, usage = fut.result(timeout=deadline_s)
    except cf.TimeoutError:
        try:
            fut.result()               # bounded by the client's own timeout
        except Exception:  # noqa: BLE001 -- the late outcome is discarded
            pass
        return Answer(key, client.model, deadline_s, ok=False, timed_out=True,
                      error="deadline", extra=extra)
    except Exception as exc:  # noqa: BLE001 -- a failed call is a result here
        usage = getattr(exc, "usage", None) or {}
        tag = "rate_limited: " if _refused_for_rate(exc) else ""
        return Answer(key, client.model, clock() - started, ok=False,
                      error=f"{tag}{type(exc).__name__}: {exc}"[:300],
                      input_tokens=usage.get("input_tokens"),
                      output_tokens=usage.get("output_tokens"), extra=extra)
    finally:
        if own:
            pool.shutdown(wait=False, cancel_futures=True)
    parsed = vision_core._parse_navigate_json(text or "")
    wall = clock() - started
    usage = usage or {}
    if "_raw" in parsed:
        return Answer(key, client.model, wall, ok=False, error="unparsed",
                      input_tokens=usage.get("input_tokens"),
                      output_tokens=usage.get("output_tokens"), extra=extra)
    return Answer(key, client.model, wall, ok=True,
                  target_visible=parsed.get("target_visible") is True,
                  action=parsed.get("action"),
                  target_direction=parsed.get("target_direction"),
                  target_reached=parsed.get("target_reached") is True,
                  input_tokens=usage.get("input_tokens"),
                  output_tokens=usage.get("output_tokens"), extra=extra)


def answer_cost(a: "Answer", prices: tuple, unknown_usd: float) -> float:
    """What one call was billed, from its usage. A frame that failed before
    any request (an unreadable image) cost nothing; any other call with no
    usage (a timeout, a raised call) is charged `unknown_usd`, the most a
    call can cost. A call refused for the account's rate is not billed: it
    returns an error and no usage before the model runs."""
    no_usage = a.input_tokens is None and a.output_tokens is None
    if a.error and (a.error.startswith("image:") or (rate_limited(a.error) and no_usage)):
        return 0.0
    if a.input_tokens is None or a.output_tokens is None:
        return unknown_usd
    return (a.input_tokens * prices[0] + a.output_tokens * prices[1]) / 1e6


def run(client: Client, manifest: dict, which: str, root: Path, limit: int,
        out: Path, deadline_s: float = DEADLINE_S, only: Optional[list] = None,
        max_usd: Optional[float] = None, prices: Optional[tuple] = None,
        status: Optional[dict] = None, waits: tuple = RATE_LIMIT_WAITS_S,
        sleep: Callable[[float], None] = time.sleep) -> list:
    """Ask up to `limit` pinned frames, one at a time (never stacked), in
    manifest order, appending each answer to `out` as it lands. A re-run on
    the same `out` resumes: keys already there are not asked again, so a
    stopped run never counts a frame twice. A frame whose bytes no longer
    match the pin is refused, not asked.

    `only` restricts the frames to those keys, in that order (the pilot).
    `max_usd` is the total for the FILE `out`, earlier rows included: a
    call is made only if the spend so far plus the most that call can cost
    stays within it. The most a call can cost is the largest input seen
    (`INPUT_TOKENS_GUESS` before any) plus the client's `max_output_tokens`,
    at `prices`, so the cap holds whatever the model thinks. `status`, if
    given, gets {"capped": bool, "spent_usd": float, "rate_limited": bool,
    "refused": int}.

    A call refused for the account's rate is written to `out` (the record)
    but is not an answer and costs nothing: the same frame is asked again
    after each of `waits`, and past the last the run stops, so a limit
    never turns into a run of failures scored against the model."""
    if max_usd is not None and prices is None:
        raise ValueError("max_usd needs prices")
    if max_usd is not None and not (math.isfinite(max_usd) and max_usd > 0):
        raise ValueError(f"max_usd must be a finite amount above 0, not {max_usd}")
    answers = []
    prior = load_answers(out) if out.is_file() else []
    others = {a.model for a in (load_rows(out) if out.is_file() else [])} - {client.model}
    if others:
        raise SystemExit(f"{out} holds answers from {sorted(others)}, not {client.model}; "
                         "use a new --out")
    done = {(a.extra.get("set"), a.key) for a in prior}
    frames = frames_of(manifest, which)
    if only is not None:
        by_key = {f[0]: f for f in frames}
        missing = [k for k in only if k not in by_key]
        if missing:
            raise SystemExit(f"{len(missing)} sample key(s) not in set {which}: {missing[:3]}")
        frames = [by_key[k] for k in only]
    max_out = getattr(client, "max_output_tokens", None)
    if max_usd is not None and not max_out:
        raise ValueError("a spend cap needs a client with max_output_tokens")
    biggest_in = max([a.input_tokens for a in prior if a.input_tokens] + [INPUT_TOKENS_GUESS])

    def worst() -> float:
        return (biggest_in * prices[0] + max_out * prices[1]) / 1e6 if max_usd is not None else 0.0

    spent = sum(answer_cost(a, prices, worst()) for a in prior) if max_usd is not None else 0.0
    self_stopped = rate_stopped = False
    refused = 0
    pool = cf.ThreadPoolExecutor(max_workers=1)
    try:
        with out.open("a") as fh:
            # One run per file: a second would read the same rows, ask the
            # same frames and pay for them twice.
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(f"{out} is in use by another run") from None
            for key, walk, frame, target, mt, sha, extra in frames[:limit]:
                if (which, key) in done:
                    continue
                if max_usd is not None and spent + worst() > max_usd:
                    self_stopped = True
                    break
                data = (root / walk / frame).read_bytes()
                if hashlib.sha256(data).hexdigest() != sha:
                    raise SystemExit(f"{key}: bytes differ from the pin; re-pin before measuring")
                for wait in (*waits, None):
                    a = ask_one(client, key, data, mt, target, deadline_s, pool,
                                extra={"set": which, **extra})
                    fh.write(json.dumps(asdict(a)) + "\n")
                    fh.flush()
                    if not refusal(a):
                        break
                    refused += 1
                    if wait is None:
                        rate_stopped = True
                        break
                    sleep(wait)        # outside every timing: the model never ran
                if rate_stopped:
                    break
                answers.append(a)
                if max_usd is not None:
                    spent += answer_cost(a, prices, worst())
                    if a.input_tokens:
                        biggest_in = max(biggest_in, a.input_tokens)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if self_stopped:
        print(f"STOPPED at the spend cap: ${spent:.4f} spent of ${max_usd:.2f} for {out}")
    if rate_stopped:
        print(f"STOPPED: the provider refused {len(waits) + 1} calls in a row for the "
              f"account's rate; {out} resumes from here")
    if status is not None:
        status.update(capped=self_stopped, spent_usd=spent, rate_limited=rate_stopped,
                      refused=refused)
    return answers


# ---------------------------------------------------------------------------
# Scoring: criteria 2-7, from answers alone.
# ---------------------------------------------------------------------------

def p95(values: list) -> Optional[float]:
    """Nearest-rank."""
    if not values:
        return None
    v = sorted(values)
    return v[max(0, math.ceil(0.95 * len(v)) - 1)]


def identity_stats(answers: list, manifest: dict, which: str = "identity") -> dict:
    truth = {f"{f['walk']}/{f['frame']}": f["visible"] for f in manifest.get(which, [])}
    rows = [a for a in answers if a.key in truth and a.extra.get("set") == which]
    present = [a for a in rows if truth[a.key]]
    absent = [a for a in rows if not truth[a.key]]
    walls = [a.wall_s for a in rows]
    return {
        "calls": len(rows),
        "present": len(present), "absent": len(absent),
        # A not-ok reply never confirms, so on a present frame it is a miss.
        "confirmed_present": sum(1 for a in present if a.ok and a.target_visible),
        "false_confirms": sum(1 for a in absent if a.ok and a.target_visible),
        "unanswered_absent": sum(1 for a in absent if not a.ok),
        "recall": (sum(1 for a in present if a.ok and a.target_visible) / len(present)) if present else None,
        "p50_s": sorted(walls)[len(walls) // 2] if walls else None,
        "p95_s": p95(walls),
        "over_deadline_or_failed": sum(1 for a in rows if a.timed_out or a.error not in (None, "unparsed")
                                       or a.wall_s > DEADLINE_S),
        "unparsed": sum(1 for a in rows if a.error == "unparsed"),
    }


def navigate_score(answers: list, manifest: dict) -> dict:
    """walk_eval's metrics-only score (no paid judge) on each walk's replayed
    action sequence; the mean over walks. A not-ok answer is STOP (see the
    module docstring: as None it would score better than a real answer)."""
    by_key = {a.key: a for a in answers if a.extra.get("set") == "navigate"}
    per_walk = {}
    for w in manifest["navigate"]:
        entries = []
        for f in w["frames"]:
            a = by_key.get(f"{w['walk']}/{f['frame']}")
            if a is None:
                continue
            entries.append({"seq": f["seq"], "navigate": {
                "action": a.action if a.ok else "STOP",
                "target_visible": bool(a.ok and a.target_visible),
                "target_reached": bool(a.ok and a.target_reached)}})
        if entries:
            per_walk[w["walk"]] = score_walk(compute_metrics(entries), None)["score"]
    mean = (sum(per_walk.values()) / len(per_walk)) if per_walk else None
    return {"per_walk": per_walk, "mean": mean}


def cost_per_call(answers: list, price_in: float, price_out: float) -> Optional[float]:
    """Mean over ALL calls. A timed-out or raised call was still billed but
    carries no usage, so it is charged the median input and output tokens
    of the calls that do (leaving it out would make a model that times out
    often look cheap)."""
    used = [a for a in answers if a.input_tokens is not None and a.output_tokens is not None]
    if not used:
        return None
    med_in = sorted(a.input_tokens for a in used)[len(used) // 2]
    med_out = sorted(a.output_tokens for a in used)[len(used) // 2]
    tot = sum(a.input_tokens * price_in + a.output_tokens * price_out for a in used)
    tot += (len(answers) - len(used)) * (med_in * price_in + med_out * price_out)
    return tot / 1e6 / len(answers)


def verdict(er2: list, base: list, manifest: dict, base_price: Optional[tuple] = None) -> dict:
    """Criteria 2-7 as written in 3.348, met or not; None where not judgeable.
    Both models are judged on the keys BOTH answered; the rest are counted."""
    def ids(xs):
        return {(a.extra.get("set"), a.key) for a in xs}
    common = ids(er2) & ids(base)
    left_out = {"er2_only": len(ids(er2) - common), "baseline_only": len(ids(base) - common)}
    er2 = [a for a in er2 if (a.extra.get("set"), a.key) in common]
    base = [a for a in base if (a.extra.get("set"), a.key) in common]
    ie, ib = identity_stats(er2, manifest), identity_stats(base, manifest)
    ne, nb = navigate_score(er2, manifest), navigate_score(base, manifest)
    # Of the replies that came back (timeouts and raised calls are criterion
    # 4's), the share that parsed.
    judged_e = [a for a in er2 if a.extra.get("set") in JUDGED_SETS]
    judged_b = [a for a in base if a.extra.get("set") in JUDGED_SETS]
    replied = [a for a in judged_e if not a.timed_out and (a.ok or a.error == "unparsed")]
    parse_rate = (sum(1 for a in replied if a.ok) / len(replied)) if replied else None
    c = {}
    c["2_false_confirms"] = (ie["false_confirms"] <= ib["false_confirms"]) if ie["absent"] and ib["absent"] else None
    c["3_recall"] = (ie["recall"] >= ib["recall"] - 0.05) if ie["recall"] is not None and ib["recall"] is not None else None
    c["4_deadline"] = ((ie["p95_s"] <= DEADLINE_S and ie["over_deadline_or_failed"] <= 0.01 * ie["calls"])
                       if ie["calls"] >= 200 else None)
    c["5_navigate"] = (ne["mean"] >= nb["mean"] - 5) if ne["mean"] is not None and nb["mean"] is not None else None
    c["6_parse"] = (parse_rate >= 0.99) if parse_rate is not None else None
    ce = cost_per_call(judged_e, *ER2_PRICES["2027"]) if judged_e else None
    models = {a.model for a in base}
    if len(models) > 1:
        raise SystemExit(f"the baseline file mixes models: {sorted(models)}")
    base_price = base_price or (baseline_price(models.pop()) if models else None)
    cb = cost_per_call(judged_b, *base_price) if base_price and judged_b else None
    c["7_cost"] = (ce <= cb) if ce is not None and cb is not None else None
    # 3.48's set, reported, never judged.
    i299 = {"er2": identity_stats(er2, manifest, "identity299"),
            "baseline": identity_stats(base, manifest, "identity299")}
    return {"criteria": c, "identity": {"er2": ie, "baseline": ib}, "identity299": i299,
            "navigate": {"er2": ne, "baseline": nb},
            "cost_per_call_usd": {"er2_2027": ce, "baseline": cb},
            "er2_parse_rate": parse_rate, "keys_left_out": left_out}


def baseline_price(model: str = BASELINE_MODEL) -> Optional[tuple]:
    """USD per 1M input and output tokens from config/models.json, where the
    project keeps them (Opus 5.5: 4.4 / 22.0)."""
    prices = json.loads((REPO / "config" / "models.json").read_text())["bedrock"].get(
        "prices_per_mtok", {})
    return tuple(prices[model]) if model in prices else None


def load_rows(path: Path) -> list:
    """Every row in an answers file, refusals included."""
    return [Answer(**json.loads(x)) for x in path.read_text().splitlines() if x.strip()]


def refusal(a: "Answer") -> bool:
    """A row recording a call refused for the rate: no usage, so not billed."""
    return rate_limited(a.error) and a.input_tokens is None and a.output_tokens is None


def load_answers(path: Path) -> list:
    """The answers in a file, leaving out calls refused for the account's
    rate (their rows stay in the file as the record; the frame is asked
    again). Refuses a key answered twice: it would be counted twice."""
    rows = load_rows(path)
    answers = [a for a in rows if not refusal(a)]
    keys = [(a.extra.get("set"), a.key) for a in answers]
    if len(set(keys)) != len(keys):
        raise SystemExit(f"{path}: a key appears more than once; it would be counted twice")
    return answers


# ---------------------------------------------------------------------------
# The real clients. Untested against the network until step B.
# ---------------------------------------------------------------------------

class GeminiER2:
    """Robotics-ER 2 on the Gemini API. The key comes from GEMINI_API_KEY,
    which the operator exports from ~/.vision-picar-local-secrets."""

    def __init__(self, model: str = ER2_MODEL, thinking_level: str = ER2_THINKING):
        from google import genai           # lazy: evaluations/.../requirements.txt
        from google.genai import types
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit("GEMINI_API_KEY is not set")
        self.model, self._types = model, types
        # HTTP timeout in ms, a little above the deadline, so a late call
        # ends and `ask_one` can wait it out (checked against the SDK at B).
        # v1beta: google-genai 3.7.0 defaults to v1, where ER 2 is not listed
        # and every call is a 404 (the cloud smoke test, 2026-12-05).
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(
            api_version="v1beta", timeout=int((DEADLINE_S + 4) * 1000)))
        self.max_output_tokens = ER2_MAX_OUTPUT_TOKENS
        self._config = types.GenerateContentConfig(
            max_output_tokens=ER2_MAX_OUTPUT_TOKENS,
            thinking_config=types.ThinkingConfig(thinking_level=thinking_level))

    def ask(self, image_bytes: bytes, media_type: str, prompt: str) -> tuple:
        t = self._types
        r = self._client.models.generate_content(
            model=self.model,
            contents=[t.Part.from_bytes(data=image_bytes, mime_type=media_type), prompt],
            config=self._config)
        u = r.usage_metadata
        out = (u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", 0) or 0)
        usage = {"input_tokens": u.prompt_token_count, "output_tokens": out}
        finish = getattr(r.candidates[0], "finish_reason", None) if r.candidates else None
        if finish is not None and str(getattr(finish, "name", finish)) not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
            raise CallFailed(f"reply did not end cleanly: {getattr(finish, 'name', finish)}", usage)
        return r.text, usage


class BedrockBaseline:
    """Opus 5.5 through the service's converse call and prompt. Not /navigate's
    settings as deployed: Opus 5.5 always thinks, so it runs /room's confirmed
    effort field (low) and a 1,024-token cap; a reply that does not end
    cleanly (cut on max_tokens) raises, so it is recorded as a failure, never
    parsed from a fragment. Latency is Bedrock from this machine, no Lambda."""

    def __init__(self, model: str = BASELINE_MODEL):
        if model not in vision_core.ROOM_EFFORT_MODELS:
            raise SystemExit(f"{model} has no confirmed effort field (config/models.json "
                             "room_effort_models); confirm one with a real call first")
        self.model = model
        self.max_output_tokens = BASELINE_MAX_TOKENS
        self._client = vision_core._get_client(model)

    def ask(self, image_bytes: bytes, media_type: str, prompt: str) -> tuple:
        r = vision_core._converse(
            self._client, modelId=self.model,
            messages=[{"role": "user", "content": [
                {"image": {"format": media_type.split("/")[1], "source": {"bytes": image_bytes}}},
                {"text": prompt}]}],
            inferenceConfig={"maxTokens": BASELINE_MAX_TOKENS},
            additionalModelRequestFields={"output_config": {"effort": BASELINE_EFFORT}})
        u = r.get("usage") or {}
        usage = {"input_tokens": u.get("inputTokens"), "output_tokens": u.get("outputTokens")}
        stop = r.get("stopReason")
        if stop not in vision_core._CLEAN_STOPS:
            raise CallFailed(f"reply did not end cleanly: {stop}", usage)
        text = "".join(b["text"] for b in r["output"]["message"]["content"] if "text" in b)
        return text, usage


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pin")
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("--model", choices=("er2", "baseline"), required=True)
    r.add_argument("--set", choices=SETS, required=True)
    r.add_argument("--limit", type=int, required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--sample", choices=("pilot",),
                   help="ask only the manifest's seeded pilot keys (step B)")
    r.add_argument("--max-usd", type=float, required=True,
                   help="the spend cap for the whole --out file, earlier rows included; "
                        "no call is made that could take it past this")
    r.add_argument("--spend", action="store_true",
                   help="required: this makes paid calls (the user's go first)")
    s = sub.add_parser("score")
    s.add_argument("er2", type=Path)
    s.add_argument("baseline", type=Path)
    s.add_argument("--baseline-price", type=float, nargs=2, metavar=("IN", "OUT"),
                   help="baseline USD per 1M input and output tokens (default: config/models.json)")
    args = ap.parse_args(argv)

    if args.cmd == "pin":
        m = pin(args.root)
        if m["counts"]["identity299"] != 299:
            raise SystemExit(f"identity299 has {m['counts']['identity299']} frames, not "
                             "3.48's 299; manifest not written")
        MANIFEST.write_text(json.dumps(m, indent=1) + "\n")
        print(json.dumps({"counts": m["counts"], "criterion_1": size_check(m["counts"])}))
        return 0
    manifest = json.loads(MANIFEST.read_text())
    if args.cmd == "check":
        bad = check(manifest, args.root)
        print(f"{len(bad)} pinned frame(s) differ" + (": " + ", ".join(bad[:10]) if bad else ""))
        return 1 if bad else 0
    if args.cmd == "run":
        if not (math.isfinite(args.max_usd) and args.max_usd > 0):
            raise SystemExit("refused: --max-usd must be a finite amount above 0")
        if args.limit < 1:
            raise SystemExit("refused: --limit must be at least 1")
        if not args.spend:
            raise SystemExit("refused: `run` makes paid calls; pass --spend after the user's go")
        only = None
        if args.sample == "pilot":
            if "pilot" not in manifest:
                raise SystemExit("this manifest has no pilot sample: re-pin first")
            if args.set != "identity":
                raise SystemExit("the pilot sample is identity frames: use --set identity")
            only = manifest["pilot"]
        client = GeminiER2() if args.model == "er2" else BedrockBaseline()
        prices = ER2_PRICES["2026"] if args.model == "er2" else baseline_price(client.model)
        if prices is None:
            raise SystemExit(f"no price for {client.model} in config/models.json")
        status = {}
        answers = run(client, manifest, args.set, args.root, args.limit, args.out,
                      only=only, max_usd=args.max_usd, prices=prices, status=status)
        print(f"{len(answers)} answers -> {args.out}; ${status['spent_usd']:.4f} spent in this "
              f"file; {status['refused']} call(s) refused for the rate (each asked again unless "
              "the run stopped on it)")
        return 3 if status["capped"] else 4 if status["rate_limited"] else 0
    for path in (args.er2, args.baseline):
        n = sum(refusal(a) for a in load_rows(path))
        if n:
            print(f"{path}: {n} row(s) refused for the rate, left out (amendment 16)",
                  file=sys.stderr)
    v = verdict(load_answers(args.er2), load_answers(args.baseline), manifest,
                tuple(args.baseline_price) if args.baseline_price else None)
    print(json.dumps(v, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
