# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/forms3383.py

3.383.A: the answer forms a candidate is asked in, and how a reply becomes
a score and a box. Pure; `run.py` feeds it what a runtime returned.

Every form asks for a box or a point, never a yes/no (2026-12-14: the same
Qwen weights asked yes/no boxed 21 of 34 look-alikes, asked for a box 0).

`content` is the chat-completions shape `bench_identity_llama.p_localised`
reads: one entry per generated token, `{"token", "logprob",
"top_logprobs": [{"token", "logprob"}]}`, plus an optional `"special"` flag
on an alternative (an end-of-sequence or other special token), which never
counts as a box.

A reply that does not parse scores 0 with `parsed` False: a NO that the
scorer counts, never a dropped frame.
"""

from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.jetson.bench_identity_llama import (  # noqa: E402
    PROMPT as BOX_PROMPT, decision_reached, p_localised)


@dataclass(frozen=True)
class Form:
    name: str
    prompt: str            # `{target}` is the walk's description
    kind: str              # "json_box" | "first_token"
    chat: bool = True      # False: a raw prompt with no chat template (PaliGemma)
    box_prefixes: tuple = ()   # first_token: alternatives that open a box or point


FORMS = {
    # 3.78's prompt, verbatim: the form VE is judged in.
    "box": Form("box", BOX_PROMPT, "json_box"),
    # Gemma's own grounding order: [y1, x1, y2, x2] on 0-1000.
    "gemma_yx": Form(
        "gemma_yx",
        'Detect the {target}. Output its bounding box as JSON: '
        '[{{"box_2d": [y1, x1, y2, x2]}}] with coordinates from 0 to 1000. '
        'If it is not visible, output []. Output JSON only.', "json_box"),
    # PaliGemma's task prefix. A found object opens with <locNNNN> tokens; an
    # absent one ends at once.
    "detect": Form("detect", "<image>detect {target}\n", "first_token", chat=False,
                   box_prefixes=("<loc",)),
    # Molmo's points: `<point x=".." y="..">` or `<points ...>`, else prose.
    "point": Form("point", "Point to the {target}.", "first_token",
                  box_prefixes=("<point",)),
}

# Where a box's numbers live, per model (`run.py --coords`).
# "none": the box's convention cannot be read back (VE's Qwen2.5-VL under
# llama-server answers in pixels of an image size the server does not report),
# so no steering fraction is recorded; C1 and C2 read only whether a box came.
COORDS = ("qwen25_pixels", "norm1000", "gemma_yx1000", "loc1024_yx", "molmo_point100",
          "molmo_point1000", "none")

_NUM = r"-?\d+(?:\.\d+)?"
# Special-token spellings, for a runtime (llama-server) that does not flag them.
_SPECIAL = re.compile(r"^(<\|.*\|>|</s>|<s>|<eos>|<bos>|<end_of_turn>|<pad>|<unk>)$")


def _is_special(alt: dict) -> bool:
    return bool(alt.get("special")) or bool(_SPECIAL.match(alt["token"].strip()))


def _opens_box(alt: dict, prefixes) -> bool:
    """A box prefix wins over a special flag: PaliGemma's <locNNNN> are
    added tokens, and a tokenizer may mark them special."""
    t = alt["token"].strip()
    return t.startswith(tuple(prefixes)) and not _SPECIAL.match(t)


def p_first_token(content: Sequence[dict], prefixes: Sequence[str]) -> tuple:
    """`(score, parsed, decided_at)` for a form whose first non-whitespace
    token says box or no box: the mass of alternatives at that step that
    open a box (a `prefixes` match, never a special token) over all the
    listed mass. An empty reply is a NO that parsed: ending at once is how
    PaliGemma says "none"."""
    for i, step in enumerate(content):
        if not _is_special(step) and not _opens_box(step, prefixes) and step["token"].strip() == "":
            continue      # whitespace or an empty (byte-fallback) piece: undecided
        alts = step.get("top_logprobs") or [{"token": step["token"],
                                             "logprob": step.get("logprob", 0.0),
                                             "special": step.get("special", False)}]
        box = sum(math.exp(a["logprob"]) for a in alts if _opens_box(a, prefixes))
        total = sum(math.exp(a["logprob"]) for a in alts)
        return (box / total if total > 0 else 0.0), True, i
    return 0.0, True, None


def score_content(form: Form, content: Sequence[dict]) -> tuple:
    """`(score, parsed, decided_at)` from token probabilities."""
    if form.kind == "json_box":
        return p_localised(content)
    return p_first_token(content, form.box_prefixes)


def decided(form: Form, content: Sequence[dict]) -> bool:
    """May generation stop here without changing the score?"""
    if form.kind == "json_box":
        return decision_reached(content)
    return any(_is_special(s) or _opens_box(s, form.box_prefixes) or s["token"].strip()
               for s in content)


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```\s*$", "", t)
    return t.strip()


def parse_reply(form: Form, text: str) -> tuple:
    """`(parsed, box)`: `box` is the four numbers as the model wrote them
    (or `[x, y]` for a point), None for "not visible". `parsed` False when
    the reply is neither a box nor a clear none."""
    t = _strip_fence(text)
    if form.kind == "json_box":
        try:
            v = json.loads(t)
        except ValueError:
            m = re.search(r"\[\s*" + r"\s*,\s*".join([f"({_NUM})"] * 4) + r"\s*\]", t)
            if m:
                return True, [float(g) for g in m.groups()]
            return (True, None) if re.fullmatch(r"\[\s*\]", t) else (False, None)
        if isinstance(v, dict):
            v = [v]
        if v == []:
            return True, None
        if isinstance(v, list) and v and isinstance(v[0], dict):
            for key in ("bbox_2d", "box_2d", "bbox"):
                b = v[0].get(key)
                if isinstance(b, list) and len(b) == 4:
                    return True, [float(x) for x in b]
        if isinstance(v, list) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v):
            return True, [float(x) for x in v]
        return False, None
    if form.name == "detect":
        locs = re.findall(r"<loc(\d{4})>", t)
        if len(locs) >= 4:
            return True, [float(x) for x in locs[:4]]
        return (True, None) if not t or not re.search(r"<loc", t) else (False, None)
    if form.name == "point":
        m = re.search(r'x\d*="(' + _NUM + r')"\s+y\d*="(' + _NUM + r')"', t)
        if m:
            return True, [float(m.group(1)), float(m.group(2))]
        return True, None      # prose with no point: Molmo's "none"
    raise ValueError(f"unknown form {form.name}")


def score_text(form: Form, text: str) -> tuple:
    """`(score, parsed, box)` for a runtime with no token probabilities: a
    box drawn is 1, a clear none 0, an unparsed reply 0 with parsed False."""
    parsed, box = parse_reply(form, text)
    return (1.0 if (parsed and box is not None) else 0.0), parsed, box


def box_frac_x(box: Optional[Sequence[float]], coords: str, model_w: int = None,
               model_h: int = None) -> Optional[float]:
    """The horizontal center of a box (or a point) as a fraction of the
    frame's width, for steering. `model_w` is the width the model saw
    (`qwen25_pixels` only; required there)."""
    if not box or coords == "none":
        return None
    if coords == "qwen25_pixels":
        if not model_w:
            raise ValueError("qwen25_pixels needs the width the model saw")
        x = (box[0] + box[2]) / 2 / model_w
    elif coords == "norm1000":
        x = (box[0] + box[2]) / 2 / 1000
    elif coords == "gemma_yx1000":
        x = (box[1] + box[3]) / 2 / 1000
    elif coords == "loc1024_yx":
        x = (box[1] + box[3]) / 2 / 1024
    elif coords == "molmo_point100":
        x = (box[0] if len(box) == 2 else (box[0] + box[2]) / 2) / 100
    elif coords == "molmo_point1000":
        x = (box[0] if len(box) == 2 else (box[0] + box[2]) / 2) / 1000
    else:
        raise ValueError(f"unknown coords {coords}")
    return min(1.0, max(0.0, x))
