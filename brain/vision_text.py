# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/vision_text.py -- the prompt text and reply reading that the brain and
the cloud vision service share (3.440).

The one copy. `brain/` imports it as `brain.vision_text`. The vision service
imports it flat, as `vision_text`: `service/lambda/build.sh` and the service's
Dockerfile copy it in beside `vision_core.py`, and in the repo
`service/vision_analyze/vision_text.py` is a symlink to it. `brain/rooms.py`
travels the same way.

So this file imports the standard library only, and an edit here changes what
a paid route sends or reads at its next deploy
(`tests/test_vision_parity.py` pins the prompts). The model clients are not
here: the brain calls the Anthropic API, the service Bedrock's Converse.
"""

import json
import logging
import re

logger = logging.getLogger("vision")

# ---------------------------------------------------------------- the scene

# One body, two wordings: the brain's describes the robot's own view, the
# service's /analyze a photo a person took. They have differed since the first
# import and stay two: making them one changes what a route sends.
_SCENE_PROMPT = """{opening}
1. obstacles directly ahead
2. approximate free space
3. visible doorways
4. important objects{naming}
5. safest direction of travel

Respond with ONLY a JSON object, no other text, matching this schema:
{
  "obstacles_ahead": [list of strings],
  "free_space": "none" | "some" | "clear",
  "doorway_visible": true | false,
  "important_objects": [list of strings],
  "safest_direction": "FORWARD" | "LEFT" | "RIGHT" | "STOP"
}"""


def _scene_prompt(opening: str, naming: str = "") -> str:
    # replace(), not format(): the schema's braces are literal.
    return _SCENE_PROMPT.replace("{opening}", opening).replace("{naming}", naming)


SCENE_PROMPT_ROBOT = _scene_prompt(
    "You are viewing the world through a small indoor robot.\n"
    "Look at the image and describe:")
SCENE_PROMPT_PHOTO = _scene_prompt(
    "You are viewing a photo of a room, taken by the owner of a small indoor robot "
    "to help it understand the space.\nDescribe:",
    ' (name each one specifically, e.g. "red backpack" not just "bag")')

_EMPTY_SCHEMA = {
    "obstacles_ahead": [],
    "free_space": "unknown",
    "doorway_visible": False,
    "important_objects": [],
    "safest_direction": "STOP",
}

# A fenced block anywhere in the reply: ```json ... ``` (or bare ```).
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _loads_object(text: str) -> dict:
    """The model's JSON object, or ValueError (json.JSONDecodeError is one).

    3.76 H2-1/H2-2 and round 2 (S7). Valid JSON that is not an object (a
    list, null, a number) used to escape as a TypeError from
    {**SCHEMA, **parsed}: app.py answered 502 and the brain read the model's
    own bad answer as the cloud being unreachable. And `strip("`")` only
    trimmed the ends, so prose after the JSON lost a real answer. Tried in
    order: the whole text, the first fenced block, then the first object
    decoded from the first "{" (prose before or after it is ignored; a ```
    inside a JSON string cannot cut it short).
    """
    candidates = [text]
    fenced = _FENCE.search(text)
    if fenced:
        candidates.append(fenced.group(1))
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    start = text.find("{")
    if start >= 0:
        try:
            parsed, _ = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("no JSON object in the reply")


def _parse_scene_json(text: str) -> dict:
    text = text.strip()
    try:
        parsed = _loads_object(text)
        return {**_EMPTY_SCHEMA, **parsed}
    except ValueError:
        logger.warning(f"Failed to parse VLM response as JSON: {text!r}")
        return {**_EMPTY_SCHEMA, "_raw": text}


# ---------------------------------------------------------------- /navigate

# Ordinal, deliberately: vision_core.NAVIGATE_PROMPT_WITH_DISTANCE says why
# there is no centimeter figure. The service drops anything else to "unknown",
# and so does brain/navigate.py, which may be reading an older deployment.
DISTANCE_ESTIMATES = ("within_one_step", "a_few_steps", "far", "unknown")

# The longest target the service takes (app.py refuses more), so the longest
# the brain sends.
MAX_TARGET_CHARS = 200

# A reply that stopped for any other reason was cut or filtered.
CLEAN_STOPS = (None, "end_turn", "stop_sequence")

# ---------------------------------------------------------------- the room prior

# 3.116.C's question, as measured: per room type, the share of such rooms that
# hold the object (brain/room_prior.py has the why).
ROOM_PRIOR_TYPES = ("kitchen", "living room", "bedroom", "bathroom")
ROOM_PRIOR_MAX_TOKENS = 512
ROOM_PRIOR_PROMPT = """A small robot searches a home for an object. It needs a prior over room types.

Object: {target}

For each of these room types -- kitchen, living room, bedroom, bathroom -- estimate the share of such rooms in typical homes that contain at least one {target} somewhere a person could see it (on the floor, furniture or a counter). Each value is a probability between 0 and 1, judged for that room type on its own: the four values need not add up to 1.

Reply with one JSON object and nothing else, with exactly these keys: "kitchen", "living room", "bedroom", "bathroom"."""


def parse_room_prior(text: str):
    """The reply's four rates, or None if it is not exactly the shape asked."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    try:
        obj = json.loads(t[t.find("{"): t.rfind("}") + 1])
    except ValueError:
        return None
    if not isinstance(obj, dict) or set(obj) != set(ROOM_PRIOR_TYPES):
        return None
    out = {}
    for k in ROOM_PRIOR_TYPES:
        v = obj[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
            return None
        out[k] = float(v)
    return out
