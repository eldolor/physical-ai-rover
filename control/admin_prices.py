# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""control/admin_prices.py -- what a paid console action is expected to cost
(3.132 Stage 4).

The Lab console asks before it spends: Score, Re-score and Replay each open
a confirm naming the number of paid calls and an estimated cost. This module
is the arithmetic; the call counts come from admin_server.py, which knows
its own rules (how many frames the judge samples, how many collision checks
run).

The prices are THIS ACCOUNT'S billed Bedrock rates, read from Cost Explorer
(docs/evaluations/EVAL-navigate-models-2026-09-22.md section 9), not a
published list: Bedrock bills Claude separately from Anthropic's own API,
and on this account it came to exactly 10% over the first-party list price
on three models. Opus 5.5 is 3.70 S2b's basis, by the same rule. A model not
here gets no dollar figure -- the console says "price unknown" and still
asks -- because a guessed price on a confirm button is worse than none.
"""

import json
import re
from pathlib import Path
from statistics import median
from typing import Optional

# config/models.json (Y17, 3.284), read here and not through brain/: the walks
# Lambda ships control/ and config/ (service/lambda/build.sh), not brain/.
# admin_server.py takes its judge model from MODELS too. A missing or broken
# file raises at import, naming the path: no default in code to drift.
MODELS_PATH = Path(__file__).resolve().parents[1] / "config" / "models.json"


def load_models(path: Path = MODELS_PATH) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise RuntimeError(f"cannot read the model config {path}: {e}") from e


MODELS = load_models()

# Dollars per million tokens, (input, output), keyed by the Bedrock model id
# the vision service's allow-list and the judge use.
PRICES_PER_MTOK = {model_id: tuple(price) for model_id, price
                   in MODELS["bedrock"]["prices_per_mtok"].items()}

# Tokens per call when a walk recorded no usage: one 1280x720 frame plus the
# /navigate prompt on Opus 4.5 (1,691 in, the same evaluation's section 7);
# out, Opus 5.5's median /navigate reply at effort low with its thinking
# (126, 3.382; Opus 4.5 wrote 82-96, 3.80's fresh calls). Both are floors on
# a walk's recorded medians too: a walk recorded under Opus 4.5 or Astra
# would otherwise price a replay under today's default too low.
DEFAULT_TOKENS_IN = 1700
DEFAULT_TOKENS_OUT = 130

# What a judge call and a collision check can reply with at most: the caps
# control/walk_eval.py sends (JUDGE_MAX_TOKENS 600 since 3.382, it was 200;
# COLLISION_MAX_TOKENS 300 since 3.382, it was 150). Priced at the cap, since a judge reply is not a
# /navigate reply. Not imported from walk_eval, which imports this module;
# tests/test_models_parity.py holds the two equal.
JUDGE_OUT_TOKENS = 600
COLLISION_OUT_TOKENS = 300


# 3.373.E: what a mission judge's call reads at most, in tokens: a 1280x720
# frame (1,229 at a token for 750 pixels; 1,199 measured on Opus 5 and Fable
# 5.1, EVAL-navigate-models-2026-09-22.md section 7) and its prompt, counted
# at 3 characters a token (tests/test_mission_judge_3373.py). Always priced at
# this, not at the record's own frames, so the confirm names a ceiling.
MISSION_JUDGE_IN_TOKENS = 2400


def judge_choices() -> list:
    """The models a person may pick to judge a mission: the /navigate choices
    (each confirmed by a real call) that have a price here. One without a
    price is not offered: its cost could not be named before the call."""
    return [{"id": c["id"], "label": re.sub(r"\s*\(.*\)$", "", c["label"])}
            for c in MODELS["bedrock"]["navigate_choices"] if price_of(c["id"])]


def price_of(model_id: Optional[str]) -> Optional[tuple]:
    return PRICES_PER_MTOK.get(model_id or "")


def tokens_per_call(entries: list) -> dict:
    """The walk's median recorded /navigate usage, or the defaults. The same
    pictures go to the judge and to a replay, so the recording's own counts
    are the best basis there is before the calls are made.

    Output never below the default either (3.382): Opus 5.5 bills its
    thinking, so a walk recorded under Opus 4.5 (~89 out) would price a
    replay under today's default at two thirds of what it bills.

    Input never below the default: GPT-6 Astra's Bedrock usage leaves out
    its image tokens (3.80.Q), so a walk recorded under it reports a
    text-only count that would price every other model's call at a fraction
    of what it bills."""
    ins, outs = [], []
    for e in entries:
        usage = (e.get("navigate") or {}).get("usage") or {}
        if isinstance(usage.get("input_tokens"), (int, float)):
            ins.append(usage["input_tokens"])
        if isinstance(usage.get("output_tokens"), (int, float)):
            outs.append(usage["output_tokens"])
    recorded = bool(ins and outs)
    return {
        "input": max(round(median(ins)), DEFAULT_TOKENS_IN) if recorded else DEFAULT_TOKENS_IN,
        "output": max(round(median(outs)), DEFAULT_TOKENS_OUT) if recorded else DEFAULT_TOKENS_OUT,
        "recorded": recorded,
    }


def cost_usd(calls: int, model_id: Optional[str], tokens: dict) -> Optional[float]:
    """Dollars for `calls` calls of `tokens` each, or None when the model has
    no price here. Zero calls cost nothing whatever the model."""
    if calls <= 0:
        return 0.0
    price = price_of(model_id)
    if price is None:
        return None
    per_call = (tokens["input"] * price[0] + tokens["output"] * price[1]) / 1e6
    return round(calls * per_call, 6)
