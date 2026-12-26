# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.440 B1-B3: everything the two sides send, read back and answer, as one file.

    python -I capture.py <tree> <out.json>

Run it against `dev`'s tree and the branch's, then compare the two files byte
for byte. Every client is a fake: nothing here can reach a model. The text of
each request is kept whole (in `texts`, by sha256), so a difference can be read.
"""

import base64
import hashlib
import io
import itertools
import json
import logging
import os
import random
import sys
from pathlib import Path

TREE = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2])
for key in [k for k in os.environ if k.startswith(("BEDROCK_", "NAVIGATE_", "AWS_", "APP_", "ANTHROPIC_"))]:
    del os.environ[key]
os.environ.update(AWS_DEFAULT_REGION="us-east-2", AWS_ACCESS_KEY_ID="none",
                  AWS_SECRET_ACCESS_KEY="none", ANTHROPIC_API_KEY="none")
sys.path[:0] = [str(TREE), str(TREE / "service" / "vision_analyze")]

import app as service_app                                       # noqa: E402
import vision_core as vc                                        # noqa: E402
from fastapi.testclient import TestClient                       # noqa: E402
from PIL import Image                                           # noqa: E402

from brain import navigate, room_prior, rooms, vision           # noqa: E402

for mod in (vc, service_app, vision):
    assert Path(mod.__file__).is_relative_to(TREE), mod.__file__

TEXTS: dict = {}


def sha(data) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def plain(x):
    """JSON-ready: bytes become their sha256, long text its sha256 in TEXTS."""
    if isinstance(x, bytes):
        return {"bytes_sha256": sha(x), "len": len(x)}
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if isinstance(x, str) and len(x) > 200:
        TEXTS[sha(x)] = x
        return {"text_sha256": sha(x)}
    return x


class Logs(logging.Handler):
    """Level and text only: the logger's name is not part of the bar."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.got = []

    def emit(self, record):
        self.got.append([record.levelname, record.getMessage()])

    def take(self):
        got, self.got = self.got, []
        return got


LOGS = Logs()
logging.getLogger().addHandler(LOGS)

SENT: list = []
REPLY = {"text": "{}", "stop": "end_turn"}


class FakeBedrock:
    def __init__(self, model_id):
        self.region = vc.MODEL_REGIONS.get(model_id, "ambient")

    def converse(self, **kw):
        SENT.append({"region": self.region, "request": plain(kw)})
        return {"output": {"message": {"content": [{"text": REPLY["text"]}]}},
                "stopReason": REPLY["stop"], "usage": {"inputTokens": 1, "outputTokens": 2}}


class FakeAnthropic:
    class messages:                                             # noqa: N801
        @staticmethod
        def create(**kw):
            SENT.append({"request": plain(kw)})
            block = type("B", (), {"type": "text", "text": REPLY["text"]})
            return type("R", (), {"content": [block]})


vc._get_client = lambda model_id=None: FakeBedrock(model_id or vc.MODEL_ID)
vision._get_client = lambda: FakeAnthropic


def picture(fmt):
    im = Image.new("RGB", (64, 48))
    im.putdata([((x * 4) % 256, (y * 5) % 256, (x * y) % 256) for y in range(48) for x in range(64)])
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


JPEG, PNG, WEBP = (picture(f) for f in ("JPEG", "PNG", "WEBP"))
MODELS = list(vc.NAVIGATE_MODEL_CHOICES) + ["global.anthropic.claude-fable-5-1"]
TARGETS = ["red backpack", 'the "{odd}" café mug\'s {lid}']
SEARCHED = [None, ["kitchen", "living room"]]


def sent(fn, *a, **kw):
    SENT.clear()
    fn(*a, **kw)
    return list(SENT)


# --- B1: what is sent
b1 = {}
for model, variant, target, rooms_done in itertools.product(
        MODELS, vc.NAVIGATE_PROMPT_VARIANTS, TARGETS, SEARCHED):
    b1[f"navigate|{model}|{variant}|{target}|{rooms_done}"] = sent(
        vc.describe_image_bytes_navigate, JPEG, target, "image/jpeg", rooms_done, model, variant)
for model in MODELS:
    vc.ANALYZE_MODEL_ID = vc.MODEL_ID = vc.GUIDANCE_MODEL_ID = vc.ROOM_MODEL_ID = model
    for name, img, mt in (("jpeg", JPEG, "image/jpeg"), ("png", PNG, "image/png")):
        b1[f"analyze|{model}|{name}"] = sent(vc.describe_image_bytes, img, mt)
        b1[f"describe|{model}|{name}"] = sent(vc.describe_image_bytes_person, img, mt)
        b1[f"room|{model}|{name}"] = sent(vc.describe_image_bytes_room, img, mt)
        for target in TARGETS:
            b1[f"guidance|{model}|{name}|{target}"] = sent(
                vc.describe_image_bytes_guidance, img, target, mt)
    for target in TARGETS:
        b1[f"room-prior|{model}|{target}"] = sent(vc.describe_room_prior, target)
for name, img, mt in (("jpeg", JPEG, "image/jpeg"), ("png", PNG, "image/png"), ("webp", WEBP, "image/webp")):
    b1[f"brain|{name}"] = sent(vision.describe_base64, base64.b64encode(img).decode(), mt)
assert all(len(v) == 1 for v in b1.values()), "a case sent other than one request"

# --- B2: what is read back
SCENE = ('{"obstacles_ahead": ["chair"], "free_space": "some", "doorway_visible": true, '
         '"important_objects": ["Double bed", 3, "", "nightstand"], "safest_direction": "LEFT"}')
MOVE = ('{"target_visible": "TRUE", "target_direction": " Left ", "target_reached": true, "obstacle_ahead": '
        '"false", "room_guess": " kitchen ", "action": "FORWARD", "distance_estimate": "far", "reasoning": "ok"}')
PRIOR = '{"kitchen": 0.9, "living room": 0.05, "bedroom": 0, "bathroom": 1}'
REPLIES = {
    "scene": SCENE, "move": MOVE, "prior": PRIOR,
    "scene fenced json": f"```json\n{SCENE}\n```", "scene fenced bare": f"```\n{SCENE}\n```",
    "prior fenced": f"```json\n{PRIOR}\n```",
    "prose before": f"Here it is: {SCENE}", "prose after": f"{MOVE} That is all.",
    "prose around a fence": f"Sure.\n```JSON\n{PRIOR}\n```\nDone.",
    "a fence inside a string": '{"free_space": "a ```json {} ``` b", "action": "LEFT"} end',
    "two objects": '{"free_space": "clear"} {"free_space": "none"}',
    "a list": "[1, 2]", "null": "null", "a number": "7", "a string": '"bed"',
    "cut short": SCENE[:60], "empty": "", "blank": "  \n ", "no json": "I cannot say.",
    "off the vocabulary": '{"action": "JUMP", "target_direction": "up", "distance_estimate": "2 m", '
                          '"path_ahead": "wall", "room_guess": 4, "target_reached": "yes"}',
    "objects a string": '{"important_objects": "bed", "objects": "bed"}',
    "prior out of range": PRIOR.replace("0.9", "1.2"),
    "prior a boolean": PRIOR.replace("0.9", "true"),
    "prior a key short": '{"kitchen": 0.9, "living room": 0.05, "bedroom": 0.01}',
}
assert len(REPLIES) == 24
PARSERS = {
    "brain scene": vision._parse_scene_json, "brain prior": room_prior.parse,
    "brain to_scene": lambda t: navigate.to_scene(vc._parse_navigate_json(t), "bed"),
    "service scene": vc._parse_scene_json, "service prior": vc.parse_room_prior,
    "service navigate": vc._parse_navigate_json, "service guidance": vc._parse_guidance_json,
    "service describe": vc._parse_describe_json, "service room": vc._parse_room_name,
}
b2 = {}
LOGS.take()
for (rname, text), (pname, parser) in itertools.product(REPLIES.items(), PARSERS.items()):
    b2[f"{pname}|{rname}"] = {"result": parser(text), "logged": LOGS.take()}
http = TestClient(service_app.app)
IMG = {"image_base64": base64.b64encode(JPEG).decode(), "media_type": "image/jpeg"}
ROUTES = {"/analyze": IMG, "/describe": IMG, "/room": IMG,
          "/navigate": {**IMG, "target_object": "bed"}, "/guidance": {**IMG, "target_object": "bed"},
          "/room-prior": {"target_object": "bed"}}
for (rname, text), (route, body), stop in itertools.product(
        REPLIES.items(), ROUTES.items(), ("end_turn", "max_tokens")):
    REPLY.update(text=text, stop=stop)
    r = http.post(route, json=body)
    b2[f"http {route}|{rname}|{stop}"] = {"status": r.status_code, "body": r.json(),
                                          "logged": LOGS.take()}
for value in (*navigate.DISTANCE_ESTIMATES, "2 m", None, 3):
    b2[f"distance|{value}"] = [navigate.to_scene({"distance_estimate": value}, "bed"),
                               vc._parse_navigate_json(json.dumps({"distance_estimate": value}))]
    LOGS.take()

# --- B3: rooms
FEATURES = [f for fs in rooms.ROOM_FEATURES.values() for f in fs]
cases = [["refrigerator", "white cabinets"], ["sofa", "television"], [], ["mysterious artifact"],
         ["REFRIGERATOR", "White Cabinets"], ["kitchen sink", "oven"], ["refrigerator", "oven", "sofa"],
         [""], ["  "], ["Double bed", 3, "nightstand"]]
cases += [[f] for f in FEATURES] + [list(p) for p in itertools.combinations(FEATURES, 2)]
cases += ["bed", None, 3, {"bed": 1}, ("bed",), True]
rng = random.Random(3440)
WORDS = FEATURES + ["", " ", "door", "BED ", "table", "a", "tv", 3, None, "white", "red rug", "sinks"]
cases += [[rng.choice(WORDS) for _ in range(rng.randrange(8))] for _ in range(2000)]
b3 = [[repr(c), rooms.identify_room(c), service_app.identify_room(c)] for c in cases]
b3_table = [list(rooms.ROOM_FEATURES), rooms.ROOM_FEATURES]

out = {"counts": {"b1": len(b1), "b2": len(b2), "b3": len(b3)},
       "b1": b1, "b2": b2, "b3": b3, "b3_table": b3_table, "texts": TEXTS}
OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False) + "\n")
print(json.dumps(out["counts"]), sha(OUT.read_bytes()))
