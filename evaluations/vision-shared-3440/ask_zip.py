# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.440 B4: ask the unpacked vision zip's own handler, with a fake Bedrock.

    cd <dir holding the zip's first-party files> && <python with the lock's deps> ask_zip.py

Asserts that every first-party module comes from the current directory.
"""
import base64
import io
import json
import os
import sys

HERE = os.path.realpath(os.getcwd())
sys.path[0] = HERE                      # not this script's directory: the task root
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")

import app                              # noqa: E402
import rooms                            # noqa: E402
import vision_core                      # noqa: E402
import vision_handler                   # noqa: E402
import vision_text                      # noqa: E402
from PIL import Image                   # noqa: E402

for m in (app, rooms, vision_core, vision_handler, vision_text):
    assert os.path.dirname(os.path.realpath(m.__file__)) == HERE, m.__file__
    assert not os.path.islink(m.__file__), m.__file__
assert "brain" not in sys.modules

TEXT = {}


class Fake:
    def converse(self, **kw):
        return {"output": {"message": {"content": [{"text": TEXT["reply"]}]}}, "stopReason": "end_turn"}


vision_core._get_client = lambda model_id=None: Fake()


def ask(method, path, body=None):
    r = vision_handler.handler({
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
        "headers": {"content-type": "application/json", "host": "x"},
        "requestContext": {"http": {"method": method, "path": path, "sourceIp": "127.0.0.1",
                                    "protocol": "HTTP/1.1", "userAgent": "t"}, "stage": "$default"},
        "body": json.dumps(body) if body else None, "isBase64Encoded": False}, None)
    return r["statusCode"], json.loads(r["body"])


buf = io.BytesIO()
Image.new("RGB", (32, 24)).save(buf, "JPEG")
print("health", ask("GET", "/health")[0])
TEXT["reply"] = '```json\n{"important_objects": ["Double bed", "nightstand"], "free_space": "some"}\n```'
status, got = ask("POST", "/analyze", {"image_base64": base64.b64encode(buf.getvalue()).decode()})
assert (status, got["room_guess"], got["free_space"]) == (200, "bedroom", "some"), (status, got)
print("analyze", status, got["room_guess"])
TEXT["reply"] = '{"kitchen": 0.9, "living room": 0.05, "bedroom": 0, "bathroom": 1}'
status, got = ask("POST", "/room-prior", {"target_object": "mug"})
assert (status, got["prior"]["kitchen"]) == (200, 0.9), (status, got)
print("room-prior", status, got["prior"])
