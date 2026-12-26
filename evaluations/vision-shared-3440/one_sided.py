# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.440 B6: each one-sided edit must fail tests/test_vision_parity.py.

    python one_sided.py <a COPY of the repo's brain/ service/ config/ tests/ robot/ tools/>

Edits the copy, one at a time, and restores it. Never point it at a worktree.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
assert not (ROOT / ".git").exists(), "this edits its target: give it a copy"
VC, APP = "service/vision_analyze/vision_core.py", "service/vision_analyze/app.py"
VT = "brain/vision_text.py"


def add(text):
    return lambda s: s + "\n\n" + text + "\n"


def sub(a, b):
    def f(s):
        assert a in s, a
        return s.replace(a, b, 1)
    return f


EDITS = [
    ("brain redefines SCENE_PROMPT", "brain/vision.py", add('SCENE_PROMPT = "x"')),
    ("service redefines SCENE_PROMPT", VC, add('SCENE_PROMPT = "x"')),
    ("brain appends to SCENE_PROMPT", "brain/vision.py", add('SCENE_PROMPT += "x"')),
    ("service sends more than SCENE_PROMPT", VC, sub('{"text": SCENE_PROMPT}', '{"text": SCENE_PROMPT + "x"}')),
    ("brain redefines the scene parser", "brain/vision.py", add("def _parse_scene_json(text):\n    return {}")),
    ("service redefines the scene parser", VC, add("def _parse_scene_json(text):\n    return {}")),
    ("service redefines _loads_object", VC, add("def _loads_object(text):\n    return {}")),
    ("brain changes the empty schema in place", "brain/vision.py", add('_EMPTY_SCHEMA["x"] = 1')),
    ("service keeps its own _FENCE", VC, add('_FENCE = re.compile("x")')),
    ("brain redefines the room-prior prompt", "brain/room_prior.py", add('PROMPT = "x"')),
    ("service redefines the room-prior prompt", VC, add('ROOM_PRIOR_PROMPT = "x"')),
    ("brain redefines the room-prior parser", "brain/room_prior.py", add("def parse(text):\n    return None")),
    ("service redefines the room-prior parser", VC, add("def parse_room_prior(text):\n    return None")),
    ("brain redefines the room-prior types", "brain/room_prior.py", add('TYPES = ("kitchen",)')),
    ("service keeps its own room-prior cap", VC, add("ROOM_PRIOR_MAX_TOKENS = 5")),
    ("brain redefines DISTANCE_ESTIMATES", "brain/navigate.py", add('DISTANCE_ESTIMATES = ("far",)')),
    ("service redefines DISTANCE_ESTIMATES", VC, add('DISTANCE_ESTIMATES = ("far",)')),
    ("brain redefines CLEAN_STOPS", "brain/room_prior.py", add("CLEAN_STOPS = (None,)")),
    ("service redefines _CLEAN_STOPS", VC, add("_CLEAN_STOPS = (None,)")),
    ("brain redefines the target cap", "brain/navigate.py", add("MAX_TARGET_CHARS = 9")),
    ("service redefines the target cap", APP, add("MAX_TARGET_CHARS = 9")),
    ("service redefines the room matcher", APP, add("def identify_room(x):\n    return 'x'")),
    ("service keeps its own ROOM_FEATURES", APP, add("ROOM_FEATURES = {}")),
    ("a shared scene line changes", VT, sub("3. visible doorways", "3. visible doors")),
    ("the room-prior prompt changes", VT, sub("typical homes", "most homes")),
    ("a shared cap changes", VT, sub("MAX_TARGET_CHARS = 200", "MAX_TARGET_CHARS = 300")),
    ("a shared file imports robot by name", VT, add('__import__("robot.identity")')),
    ("a cap is changed where it is sent", VC, sub('{"maxTokens": SCENE_MAX_TOKENS}', '{"maxTokens": 9}')),
    ("a shared file imports brain", VT, sub("import re\n", "import re\nfrom brain.model_config import MODELS\n")),
    ("the zip stops shipping rooms.py", "service/lambda/build.sh", sub('cp "$ROOT/brain/rooms.py" ', '# "$ROOT/brain/rooms.py" ')),
    ("the image stops shipping vision_text.py", "service/vision_analyze/Dockerfile",
     sub("rooms.py vision_text.py .", "rooms.py .")),
    ("the link becomes a copy", "service/vision_analyze/rooms.py", None),
]


def run():
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x",
                        "tests/test_vision_parity.py"], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode, next((x for x in r.stdout.splitlines() if x.startswith("FAILED")), "")[:110]


assert run()[0] == 0, "the untouched copy must pass"
missed = 0
for what, name, edit in EDITS:
    path = ROOT / name
    before = path.read_text()
    if edit is None:
        target = os.readlink(path)
        path.unlink()
        path.write_text(before)
    else:
        path.write_text(edit(before))
    code, line = run()
    if edit is None:
        path.unlink()
        path.symlink_to(target)
    else:
        path.write_text(before)
    missed += code != 1
    print("caught" if code == 1 else "MISSED", "|", what, "|", line.replace("FAILED tests/test_vision_parity.py::", ""))
assert run()[0] == 0, "the copy was not restored"
print(f"{len(EDITS) - missed} of {len(EDITS)} caught")
sys.exit(bool(missed))
