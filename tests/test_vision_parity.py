# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The vision service's copies of brain/'s prompt, reply parser and room logic
(section 3.415), and of the room prior's parser and the values both sides hold
(section 3.440).

service/vision_analyze/ is a self-contained build context, so it keeps its own
copies and they are mirrored by hand (CLAUDE.md section 6). This is the guard
on that hand step: change one side alone and a test here fails.

The sources are read with `ast`, never imported. Docstrings and comments are
free to differ; the code and the prompt text are not. The transport (Anthropic
API there, Bedrock Converse here) differs on purpose and is not compared.
The room prior's prompt, types and token cap have their own pins in
tests/test_room_prior.py.
"""

import ast

import pytest

from tests.conftest import REPO_ROOT

SERVICE = "service/vision_analyze"
VISION = ("brain/vision.py", f"{SERVICE}/vision_core.py")
ROOMS = ("brain/rooms.py", f"{SERVICE}/rooms_core.py")

# brain/vision.py: every top-level name is in exactly one of these three.
MIRRORED = {"_EMPTY_SCHEMA", "_FENCE", "_loads_object", "_parse_scene_json"}
# In both, and not equal: the prompt's difference is pinned below; the client
# and the logger are transport.
DIFFERENT = {"SCENE_PROMPT", "_get_client", "logger"}
# Compared by value, so no other top-level statement may touch them.
COMPARED = MIRRORED | {"SCENE_PROMPT", "ROOM_FEATURES", "identify_room",
                       "DISTANCE_ESTIMATES", "CLEAN_STOPS", "_CLEAN_STOPS",
                       "MAX_TARGET_CHARS", "parse", "parse_room_prior"}
BRAIN_ONLY = {"MODEL", "_client", "_MEDIA_TYPES", "_image_to_base64",
              "describe_image", "describe_frame", "describe_base64"}

ROOM_NAMES = {"ROOM_FEATURES", "identify_room"}

# 3.440: values each side keeps, as (file, name) on the brain's side and on the
# service's. Nothing else compares them.
VALUES = [
    (("brain/navigate.py", "DISTANCE_ESTIMATES"), (VISION[1], "DISTANCE_ESTIMATES")),
    (("brain/room_prior.py", "CLEAN_STOPS"), (VISION[1], "_CLEAN_STOPS")),
    (("brain/navigate.py", "MAX_TARGET_CHARS"), (f"{SERVICE}/app.py", "MAX_TARGET_CHARS")),
    (("brain/room_prior.py", "MAX_TARGET_CHARS"), (f"{SERVICE}/app.py", "MAX_TARGET_CHARS")),
]

# The service's SCENE_PROMPT is the brain's with these edits, as both stood in
# the initial import (d33c6e23d). Text outside them must stay identical.
PROMPT_EDITS = [
    ("You are viewing the world through a small indoor robot.\n"
     "Look at the image and describe:",
     "You are viewing a photo of a room, taken by the owner of a small indoor robot "
     "to help it understand the space.\nDescribe:"),
    ("4. important objects\n",
     '4. important objects (name each one specifically, e.g. "red backpack" '
     'not just "bag")\n'),
]


def _top_level(path):
    """{name: node} of a module's top-level functions, classes and assignments,
    docstrings dropped. A compared name bound twice, or touched by any other
    top-level statement (an append, a key assignment), fails: the change would
    otherwise hide from the comparison."""
    names = {}
    for node in ast.parse((REPO_ROOT / path).read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if ast.get_docstring(node) is not None:
                node.body = node.body[1:]
            found = [(node.name, node)]
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found = [(t.id, node.value) for t in targets if isinstance(t, ast.Name)]
        else:
            found = []
        if not found:
            touched = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} & COMPARED
            assert not touched, f"{path} changes {sorted(touched)} after defining it"
        for name, value in found:
            assert name not in names, f"{path} binds {name} twice"
            names[name] = value
    return names


def _same(name, paths):
    brain, service = (_top_level(p)[name] for p in paths)
    assert ast.dump(brain) == ast.dump(service), (
        f"{name} differs between {paths[0]} and {paths[1]}. The service keeps a "
        "copy (CLAUDE.md section 6): mirror the change by hand")


@pytest.mark.parametrize("name", sorted(MIRRORED))
def test_the_reply_parser_is_mirrored(name):
    _same(name, VISION)


@pytest.mark.parametrize("name", sorted(ROOM_NAMES))
def test_the_room_logic_is_mirrored(name):
    _same(name, ROOMS)


@pytest.mark.parametrize("brain, service", VALUES, ids=[f"{p}:{n}" for (p, n), _ in VALUES])
def test_the_values_both_sides_hold_are_equal(brain, service):
    ours, theirs = (ast.literal_eval(_top_level(path)[name]) for path, name in (brain, service))
    assert ours == theirs, (
        f"{brain[1]} in {brain[0]} is {ours!r}, {service[1]} in {service[0]} is {theirs!r}. "
        "Each side keeps its own (CLAUDE.md section 6): mirror the change by hand")


def test_the_room_prior_parser_is_mirrored():
    """The whole of it, not sample replies (tests/test_room_prior.py has
    those). Two names differ: the function's own and the types'."""
    brain = _top_level("brain/room_prior.py")["parse"]
    service = _top_level(VISION[1])["parse_room_prior"]
    brain.name = service.name
    for node in ast.walk(brain):
        if isinstance(node, ast.Name) and node.id == "TYPES":
            node.id = "ROOM_PRIOR_TYPES"
    assert ast.dump(brain) == ast.dump(service), (
        f"parse in brain/room_prior.py and parse_room_prior in {VISION[1]} differ. The "
        "service keeps a copy (CLAUDE.md section 6): mirror the change by hand")


def test_the_scene_prompt_differs_only_as_listed():
    brain, service = (ast.literal_eval(_top_level(p)["SCENE_PROMPT"]) for p in VISION)
    for theirs, ours in PROMPT_EDITS:
        assert brain.count(theirs) == 1 and service.count(ours) == 1, (
            f"SCENE_PROMPT: a line listed as different has changed: {theirs!r}. "
            "Mirror the change, or update PROMPT_EDITS if the difference is meant")
        brain = brain.replace(theirs, ours)
    assert brain == service, (
        f"SCENE_PROMPT differs between {VISION[0]} and {VISION[1]} outside "
        "PROMPT_EDITS: mirror the change by hand (CLAUDE.md section 6)")


@pytest.mark.parametrize("path, sender", [
    (VISION[0], "describe_base64"), (VISION[1], "describe_image_bytes")])
def test_the_compared_prompt_and_parser_are_the_ones_used(path, sender):
    """A prompt written inline in the call, or added to there, would leave
    SCENE_PROMPT in step with its mirror and not what is sent."""
    nodes = list(ast.walk(_top_level(path)[sender]))
    texts = [ast.unparse(v) for n in nodes if isinstance(n, ast.Dict)
             for k, v in zip(n.keys, n.values)
             if isinstance(k, ast.Constant) and k.value == "text"]
    assert texts == ["SCENE_PROMPT"], f"{path}: {sender} sends {texts}"
    assert not [n for n in nodes if isinstance(n, ast.keyword) and n.arg == "system"], (
        f"{path}: {sender} sends a system prompt the other side is not compared on")
    calls = {n.func.id for n in nodes
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "_parse_scene_json" in calls, f"{path}: {sender} parses with something else"


def test_every_name_in_brain_vision_is_classified():
    brain, service = (set(_top_level(p)) for p in VISION)
    assert brain == MIRRORED | DIFFERENT | BRAIN_ONLY, (
        "brain/vision.py gained or lost a top-level name. Say in this file "
        "whether the vision service mirrors it")
    assert brain & service == MIRRORED | DIFFERENT, (
        "the set of names both sides define changed: classify it here")


@pytest.mark.parametrize("path", ROOMS)
def test_both_room_modules_hold_only_the_mirrored_names(path):
    assert set(_top_level(path)) == ROOM_NAMES, (
        f"{path} gained or lost a top-level name: mirror it, and list it here")
