# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The text and logic that brain/ and the cloud vision service share are one
copy (section 3.440; until then two, mirrored by hand and held equal by 3.415).

`brain/rooms.py` and `brain/vision_text.py` are the copy. The service imports
them flat: through symlinks in the repo, and as files that
service/lambda/build.sh and the service's Dockerfile copy in. A test here fails
when one side takes back a copy of its own or changes a shared value, when a
build stops shipping a file, and when a shared prompt changes at all: an edit
there changes what a paid route sends at its next deploy.

The sources are read with `ast`, never imported into this process.
"""

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from tests.conftest import REPO_ROOT

SERVICE = "service/vision_analyze"
SHARED = ("rooms", "vision_text")

# Who takes what: {file: {(module, shared name): the name it is read under}}.
TAKES = {
    "brain/vision.py": {
        ("vision_text", "SCENE_PROMPT_ROBOT"): "SCENE_PROMPT",
        ("vision_text", "_EMPTY_SCHEMA"): "_EMPTY_SCHEMA",
        ("vision_text", "_parse_scene_json"): "_parse_scene_json"},
    "brain/room_prior.py": {
        ("vision_text", "ROOM_PRIOR_PROMPT"): "PROMPT",
        ("vision_text", "ROOM_PRIOR_TYPES"): "TYPES",
        ("vision_text", "ROOM_PRIOR_MAX_TOKENS"): "MAX_TOKENS",
        ("vision_text", "parse_room_prior"): "parse",
        ("vision_text", "CLEAN_STOPS"): "CLEAN_STOPS",
        ("vision_text", "MAX_TARGET_CHARS"): "MAX_TARGET_CHARS"},
    "brain/navigate.py": {
        ("vision_text", "DISTANCE_ESTIMATES"): "DISTANCE_ESTIMATES",
        ("vision_text", "MAX_TARGET_CHARS"): "MAX_TARGET_CHARS"},
    f"{SERVICE}/vision_core.py": {
        ("vision_text", "SCENE_PROMPT_PHOTO"): "SCENE_PROMPT",
        ("vision_text", "_loads_object"): "_loads_object",
        ("vision_text", "_parse_scene_json"): "_parse_scene_json",
        ("vision_text", "ROOM_PRIOR_PROMPT"): "ROOM_PRIOR_PROMPT",
        ("vision_text", "ROOM_PRIOR_MAX_TOKENS"): "ROOM_PRIOR_MAX_TOKENS",
        ("vision_text", "parse_room_prior"): "parse_room_prior",
        ("vision_text", "DISTANCE_ESTIMATES"): "DISTANCE_ESTIMATES",
        ("vision_text", "CLEAN_STOPS"): "_CLEAN_STOPS"},
    f"{SERVICE}/app.py": {
        ("rooms", "identify_room"): "identify_room",
        ("vision_text", "MAX_TARGET_CHARS"): "MAX_TARGET_CHARS"},
}

PROMPT_SHA256 = {
    "SCENE_PROMPT_ROBOT": "7e499eef3073e9ca3a1b8fc9ffcd08a95a09b898770a39163aa296d2364e9966",
    "SCENE_PROMPT_PHOTO": "22df27227912467b5a747f5a83f421a80e0cdd31a442bc9e36fda7cb08dffd3e",
    "ROOM_PRIOR_PROMPT": "df515a68765ac89b975b1b50480dfa96529195278fcc71cb18a8bd14cc90129e",
}
ON_PURPOSE = (
    "This text reaches a PAID cloud route (the deployed vision service), and only at its next "
    "DEPLOY: until then the service sends the old text. If the change is meant, confirm it with a "
    "real call (CLAUDE.md section 6), update the pin in this commit, and ask for the deploy")
VALUES = {
    "DISTANCE_ESTIMATES": ("within_one_step", "a_few_steps", "far", "unknown"),
    "MAX_TARGET_CHARS": 200,
    "CLEAN_STOPS": (None, "end_turn", "stop_sequence"),
    "ROOM_PRIOR_TYPES": ("kitchen", "living room", "bedroom", "bathroom"),
    "ROOM_PRIOR_MAX_TOKENS": 512,
    "_EMPTY_SCHEMA": {"obstacles_ahead": [], "free_space": "unknown", "doorway_visible": False,
                      "important_objects": [], "safest_direction": "STOP"},
}


def _tree(path):
    return ast.parse((REPO_ROOT / path).read_text())


def _defined(module) -> set:
    """Every top-level name a shared file defines, `logger` aside."""
    names = set()
    for node in _tree(f"brain/{module}.py").body:
        if isinstance(node, ast.FunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return names - {"logger"}


def _base(node):
    while isinstance(node, (ast.Subscript, ast.Attribute)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


@pytest.mark.parametrize("path", sorted(TAKES))
def test_each_side_takes_the_shared_names_and_keeps_none(path):
    prefix = "brain." if path.startswith("brain/") else ""
    tree = _tree(path)
    taken = {(node.module.removeprefix(prefix), a.name): a.asname or a.name
             for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
             and node.module in {prefix + m for m in SHARED} for a in node.names}
    assert taken == TAKES[path], f"{path}: what it takes from the shared files changed; say so in TAKES"

    guarded = set(taken.values()) | _defined("rooms") | _defined("vision_text")
    for node in ast.walk(tree):
        bound = set()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound = {node.name}
        elif isinstance(node, ast.arg):
            bound = {node.arg}
        elif isinstance(node, (ast.Name, ast.Subscript, ast.Attribute)) and not isinstance(node.ctx, ast.Load):
            bound = {_base(node)}
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "module", None) not in {
                prefix + m for m in SHARED}:
            bound = {a.asname or a.name for a in node.names}
        assert not bound & guarded, (
            f"{path}:{node.lineno} binds or changes {sorted(bound & guarded)}: the one copy is in "
            "brain/rooms.py and brain/vision_text.py (3.440). Edit it there")
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ImportFrom)):
            continue
        touched = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} & guarded
        assert not touched, f"{path}:{node.lineno} touches {sorted(touched)} after importing it"


@pytest.mark.parametrize("module", SHARED)
def test_the_service_directory_links_to_the_one_copy(module):
    link = REPO_ROOT / SERVICE / f"{module}.py"
    assert link.is_symlink() and os.readlink(link) == f"../../brain/{module}.py", (
        f"{link} must be a symlink to brain/{module}.py, never a copy")


@pytest.mark.parametrize("module", SHARED)
def test_a_shared_file_imports_only_the_standard_library(module):
    """In the zip and the image there is no brain/ to import from."""
    found = set()
    for node in ast.walk(_tree(f"brain/{module}.py")):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or "").split(".")[0])
    assert found <= set(sys.stdlib_module_names), sorted(found - set(sys.stdlib_module_names))


# In a clean process: every module loaded by importing one shared file.
_LOADED = """
import sys
before = set(sys.modules)
import {name}
new = {{m for m in set(sys.modules) - before if m.split(".")[0] not in sys.stdlib_module_names}}
print(sorted(new))
"""


@pytest.mark.parametrize("module", SHARED)
@pytest.mark.parametrize("cwd, prefix, also", [(".", "brain.", {"brain"}), (SERVICE, "", set())],
                         ids=["as brain's", "flat, as the service's"])
def test_loading_a_shared_file_loads_nothing_else(module, cwd, prefix, also):
    """The rule above at run time, both ways the file is loaded: nothing from
    brain/, robot/ or a package, by whatever kind of import."""
    r = subprocess.run([sys.executable, "-c", _LOADED.format(name=prefix + module)], cwd=REPO_ROOT / cwd,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert set(ast.literal_eval(r.stdout)) == {prefix + module} | also


def _shared_values():
    """vision_text's values, read in a clean process."""
    code = ("import json, vision_text as v; print(json.dumps({n: repr(getattr(v, n)) for n in "
            f"{sorted([*PROMPT_SHA256, *VALUES])!r}}}))")
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT / SERVICE,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return {n: ast.literal_eval(v) for n, v in json.loads(r.stdout).items()}


def test_a_shared_prompt_or_value_changes_only_on_purpose():
    got = _shared_values()
    for name, want in PROMPT_SHA256.items():
        assert hashlib.sha256(got[name].encode()).hexdigest() == want, f"{name} changed. {ON_PURPOSE}"
    for name, want in VALUES.items():
        assert got[name] == want, f"{name} changed. {ON_PURPOSE}"


# One request a route, through a fake client, less the model id and the effort
# field (config/models.json's, pinned in test_models_parity.py).
_REQUESTS = """
import hashlib, io, json
import vision_core as vc
from PIL import Image
sent = []
class Fake:
    def converse(self, **kw):
        sent.append(kw)
        return {"output": {"message": {"content": [{"text": "{}"}]}}, "stopReason": "end_turn"}
vc._get_client = lambda model_id=None: Fake()
buf = io.BytesIO()
Image.new("RGB", (32, 24)).save(buf, "PNG")
img, out = buf.getvalue(), {}
for route, call in {
        "/analyze": lambda: vc.describe_image_bytes(img, "image/png"),
        "/describe": lambda: vc.describe_image_bytes_person(img, "image/png"),
        "/navigate": lambda: vc.describe_image_bytes_navigate(
            img, "red backpack", "image/png", ["kitchen"], prompt_variant="default"),
        "/guidance": lambda: vc.describe_image_bytes_guidance(img, "red backpack", "image/png"),
        "/room": lambda: vc.describe_image_bytes_room(img, "image/png"),
        "/room-prior": lambda: vc.describe_room_prior("red backpack")}.items():
    sent.clear()
    call()
    (kw,) = sent
    kw = {k: v for k, v in kw.items() if k not in ("modelId", "additionalModelRequestFields")}
    for part in kw["messages"][0]["content"]:
        if "image" in part:
            assert part["image"]["source"].pop("bytes") == img
    out[route] = hashlib.sha256(json.dumps(kw, sort_keys=True).encode()).hexdigest()
print(json.dumps(out))
"""
# As dev sent them at 398139d78, before the text was shared (3.440 B1).
REQUEST_SHA256 = {
    "/analyze": "7e5e9d964fde99eba80f03517e5d63bc1832d320cbf24bdc145b4a290356f633",
    "/describe": "504d9b2a631c078174765a017d040b477756ffea88700f888c5eaa06f206722e",
    "/navigate": "a11eafe15ebcac0162e743de21a61f468bb7e568bb16564122e902d9d3abbe9c",
    "/guidance": "e125578c6197f4101a37580408f83892423c968620004a981e14dd6c581cf101",
    "/room": "d567863bc037e8a4004359b5da776a22a982dabea1fb782c1d3dc217ee388fe9",
    "/room-prior": "99d93e86b20026021ff85e9b4b1f6aa0f2e250bdfd97d2924698d44d291d05a2",
}


def _requests(service_dir) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BEDROCK_", "NAVIGATE_"))}
    env.setdefault("AWS_DEFAULT_REGION", "us-east-2")
    r = subprocess.run([sys.executable, "-c", _REQUESTS], cwd=service_dir, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_what_the_service_sends_changes_only_on_purpose():
    got = _requests(REPO_ROOT / SERVICE)
    changed = sorted(route for route in REQUEST_SHA256 if got[route] != REQUEST_SHA256[route])
    assert not changed, f"the request {changed} sends has changed. {ON_PURPOSE}"


@pytest.mark.parametrize("path, sender", [
    ("brain/vision.py", "describe_base64"), (f"{SERVICE}/vision_core.py", "describe_image_bytes")])
def test_the_shared_prompt_and_parser_are_the_ones_used(path, sender):
    """A prompt written inline in the call, or added to there, would leave
    SCENE_PROMPT shared and not what is sent."""
    nodes = [n for f in _tree(path).body if getattr(f, "name", None) == sender for n in ast.walk(f)]
    texts = [ast.unparse(v) for n in nodes if isinstance(n, ast.Dict)
             for k, v in zip(n.keys, n.values)
             if isinstance(k, ast.Constant) and k.value == "text"]
    assert texts == ["SCENE_PROMPT"], f"{path}: {sender} sends {texts}"
    assert not [n for n in nodes if isinstance(n, ast.keyword) and n.arg == "system"], (
        f"{path}: {sender} sends a system prompt")
    calls = {n.func.id for n in nodes
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "_parse_scene_json" in calls, f"{path}: {sender} parses with something else"


# ---------- what each build ships stands alone ----------

def _zip_files():
    """build.sh's copy lines for the vision zip."""
    text = (REPO_ROOT / "service/lambda/build.sh").read_text()
    return re.findall(r'^cp "\$ROOT/([^"]+)"\s+"\$BUILD/vision/"$', text, re.M)


def _image_files():
    """The Dockerfile's COPY lines; a named context is the repo directory of
    its name, as its build command passes it."""
    out = []
    for args in re.findall(r"^COPY (.+) \.$", (REPO_ROOT / SERVICE / "Dockerfile").read_text(), re.M):
        source, names = SERVICE, args.split()
        if names[0].startswith("--from="):
            source = names.pop(0).removeprefix("--from=")
        out += [f"{source}/{n}" for n in names]
    return out


def test_an_edit_to_a_shipped_file_asks_for_the_thermos_pass():
    """The push gate's risky paths (CLAUDE.md section 6: paid cloud calls)
    hold every file the service ships, the ones from brain/ included."""
    import plan_section                          # tests/conftest.py puts tools/ on the path
    for name in {*_zip_files(), *_image_files()} - {"config/models.json", f"{SERVICE}/requirements.lock"}:
        assert plan_section.risky([name]), name


@pytest.mark.parametrize("files", [_zip_files, _image_files])
def test_what_a_build_ships_starts_without_the_repo(files, tmp_path):
    shipped = files()
    assert {"brain/rooms.py", "brain/vision_text.py"} <= set(shipped), (
        f"the shared files come from brain/ itself, not the links: {shipped}")
    flat = tmp_path / "a" / "b" / "flat"                       # deep: no config/ two above it
    flat.mkdir(parents=True)
    for name in shipped:
        shutil.copy(REPO_ROOT / name, flat)
    code = ("import sys, app, vision_core, rooms, vision_text\n"
            "from fastapi.testclient import TestClient\n"
            "assert TestClient(app.app).get('/health').status_code == 200\n"
            "print([m.__file__ for m in (app, vision_core, rooms, vision_text)])")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.setdefault("AWS_DEFAULT_REGION", "us-east-2")
    r = subprocess.run([sys.executable, "-c", code], cwd=flat, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    loaded = ast.literal_eval(r.stdout.strip().splitlines()[-1])
    assert all(os.path.dirname(p) == os.path.realpath(flat) or os.path.dirname(p) == str(flat)
               for p in loaded), loaded
