# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.308.B: the local VLM client sends an area-preserving 640x480 copy of a
larger frame; `box_frac` stays a fraction of the frame the brain holds; off
by default (yaml, `brain_config.py` and the env together)."""

import base64
import io
import json

import httpx
import pytest
from PIL import Image

from brain.local_vlm import FRAME_AREA, LocalVLMClient, model_size, vlm_copy


def _jpeg(w, h):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (90, 120, 200)).save(out, format="JPEG", quality=90)
    return out.getvalue()


def _frame(w, h):
    return {"image_base64": base64.b64encode(_jpeg(w, h)).decode()}


def _client(sent, box=None, **kw):
    def handler(request):
        body = json.loads(request.content)
        sent.append(Image.open(io.BytesIO(base64.b64decode(body["image_b64"]))).size)
        got = {"status": "answered", "score": 0.9}
        if box is not None:
            got["box"] = box
        return httpx.Response(200, json=got)
    return LocalVLMClient("http://vlm", "bag", client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def test_a_rover_frame_is_sent_at_the_640x480_area_with_its_aspect():
    sent = []
    _client(sent, frame_640=True).ask(_frame(1280, 720))
    (w, h), = sent
    assert w * h <= FRAME_AREA and w * h > 0.97 * FRAME_AREA
    assert abs(w / h - 1280 / 720) < 0.01
    mw, mh = model_size(w, h)
    assert (mw // 28) * (mh // 28) <= 392      # 391 image tokens, not 480


def test_off_by_default_sends_the_frame_whole():
    sent = []
    _client(sent).ask(_frame(1280, 720))
    assert sent == [(1280, 720)]


def test_a_frame_at_or_under_640x480_is_untouched_never_enlarged():
    raw = _jpeg(640, 480)
    assert vlm_copy(raw) is raw
    small = _jpeg(320, 200)
    assert vlm_copy(small) is small


def test_box_frac_stays_a_fraction_of_the_whole_frame():
    # The model answers in the pixels of what it saw (the copy); the
    # fractions must equal what the full frame would give.
    sent = []
    c = _client(sent, box=[0, 0, 1, 1], frame_640=True)
    c.ask(_frame(1280, 720), box=True)
    mw, mh = model_size(*sent[0])
    got = _client([], box=[mw * 0.25, mh * 0.5, mw * 0.5, mh * 0.75], frame_640=True).ask(
        _frame(1280, 720), box=True)
    assert got["box_frac"] == pytest.approx([0.25, 0.5, 0.5, 0.75])


def test_a_frame_that_cannot_be_shrunk_goes_whole():
    assert vlm_copy(b"not a jpeg") == b"not a jpeg"


def test_the_direction_question_gets_the_copy_too():
    sent = []
    _client(sent, frame_640=True).direction(_frame(1280, 720))
    assert sent[0][0] * sent[0][1] <= FRAME_AREA


def test_the_setting_is_off_in_the_yaml_and_overridable_by_env(monkeypatch):
    from control.brain_config import load_brain_config
    monkeypatch.delenv("TIER_LOCAL_FRAME_640", raising=False)
    assert load_brain_config()["tier_local_frame_640"] is False
    monkeypatch.setenv("TIER_LOCAL_FRAME_640", "true")
    assert load_brain_config()["tier_local_frame_640"] is True
    monkeypatch.setenv("TIER_LOCAL_FRAME_640", "maybe")
    with pytest.raises(ValueError):
        load_brain_config()


def test_the_brain_builds_the_client_with_the_setting():
    from control.brain_server import _local_identity_fn
    cfg = {"tier_local_vlm_url": "http://127.0.0.1:1", "tier_local_timeout_s": 3.0}
    assert _local_identity_fn("bag", {**cfg, "tier_local_frame_640": True}, None).frame_640 is True
    assert _local_identity_fn("bag", cfg, None).frame_640 is False
