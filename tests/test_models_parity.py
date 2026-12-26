# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y17 (section 3.284): config/models.json is the one place a cloud model id lives.

The criteria are in docs/plans/ros-alignment/3.284-y17-models-config.md:

* a. no model-id literal outside models.json and the excluded trees (a grep);
* b. cloudformation/serverless.yaml's defaults equal models.json, and no other
  live template carries a model parameter;
* d. today's values, byte for byte: the phase moves them, it changes none;
* e. both Lambda zips ship the file;
* f. a missing or broken file raises, naming the path.

The vision service's half of d-f is service/vision_analyze/tests/test_models_config.py.
"""

import json
import os
import re
import subprocess

import pytest
import yaml

from tests.conftest import REPO_ROOT

MODELS_JSON = REPO_ROOT / "config" / "models.json"
CFN = REPO_ROOT / "cloudformation"

# Criterion a's pattern: Anthropic ids in both spellings, the inference-profile
# prefixes, and the other vendors' Bedrock ids this project has used.
MODEL_ID_RE = (r"anthropic\.claude|us\.anthropic|global\.anthropic"
               r"|claude-(opus|sonnet|haiku|fable)|amazon\.nova|qwen\.qwen|us\.openai")
EXCLUDED = ("config/models.json", "tests", "service/vision_analyze/tests", "docs",
            "docs-review", "evaluations", "cloudformation")

# The stacks deleted 2026-09-05 (PLAN-aws-cost-redesign.md): frozen records,
# kept for B5 and tests/test_alb_routes.py, never deployed again. Their
# defaults are history, so they are not held to models.json.
DELETED_STACKS = {"admin.yaml", "service.yaml"}

# serverless.yaml parameter -> the models.json route its default must equal.
SERVERLESS_PARAMS = {"NavigateModelId": "navigate", "RoomModelId": "room"}


def _models():
    return json.loads(MODELS_JSON.read_text())


class _CfnLoader(yaml.SafeLoader):
    """Reads a template's !Ref / !Sub / !If as plain values: only the
    Parameters block matters here."""


_CfnLoader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _parameters(template):
    return (yaml.load(template.read_text(), Loader=_CfnLoader) or {}).get("Parameters") or {}


def _is_model_parameter(name, spec):
    default = str((spec or {}).get("Default", ""))
    return name.endswith("ModelId") or re.search(MODEL_ID_RE, default) is not None


# --- a ---------------------------------------------------------------------

def test_no_model_id_literal_outside_models_json():
    r = subprocess.run(
        ["git", "grep", "--untracked", "-nE", MODEL_ID_RE, "--", "."]
        + [f":!{path}" for path in EXCLUDED],
        cwd=REPO_ROOT, capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stderr        # 1: no match
    assert r.stdout == "", (
        "a model id outside config/models.json (Y17, 3.284). Read it from "
        "models.json, or name the model in words in prose:\n" + r.stdout)


def test_the_pattern_matches_every_spelling():
    """The pattern is live: each spelling the project has used matches."""
    for literal in ("us.anthropic.claude-opus-5-5", "anthropic.claude-opus-5-5",
                    "claude-sonnet-5", "amazon.nova-lite-v1:0",
                    "qwen.qwen3-vl-235b-a22b", "us.openai.gpt-6-astra",
                    "global.anthropic.claude-fable-5-1"):
        assert re.search(MODEL_ID_RE, literal), literal


# --- b ---------------------------------------------------------------------

def test_serverless_defaults_equal_models_json():
    params = _parameters(CFN / "serverless.yaml")
    routes = _models()["bedrock"]["routes"]
    for name, route in SERVERLESS_PARAMS.items():
        assert params[name]["Default"] == routes[route], (
            f"serverless.yaml's {name} default disagrees with models.json's "
            f"bedrock.routes.{route}: the env var wins, so the template decides "
            "which model every call uses (CLAUDE.md section 6)")


def test_every_model_parameter_in_a_live_template_is_checked():
    unchecked = []
    for template in sorted(CFN.glob("*.yaml")):
        if template.name in DELETED_STACKS:
            continue
        for name, spec in _parameters(template).items():
            if not _is_model_parameter(name, spec):
                continue
            if template.name == "serverless.yaml" and name in SERVERLESS_PARAMS:
                continue
            unchecked.append(f"{template.name}:{name}")
    assert unchecked == [], (
        f"model parameters not held to config/models.json: {unchecked}. "
        "Add each to SERVERLESS_PARAMS (or a list of its own) in this test.")


def test_the_deleted_stacks_are_still_the_only_exception():
    """If one is removed from the repo, drop it here; if one comes back to
    life, it leaves DELETED_STACKS and joins the parity check."""
    for name in DELETED_STACKS:
        assert (CFN / name).is_file(), name
        assert any(_is_model_parameter(n, s) for n, s in _parameters(CFN / name).items())


# --- d: today's values, byte for byte ---------------------------------------

def test_brain_values_unchanged():
    from brain import room_prior, vision
    assert vision.MODEL == "claude-sonnet-5"
    assert room_prior.MODEL_ID == "us.anthropic.claude-opus-5-5"


def test_admin_values_unchanged():
    from control import admin_prices, admin_server
    assert admin_prices.PRICES_PER_MTOK == {
        "us.anthropic.claude-opus-4-5-20251101-v1:0": (5.50, 27.50),
        "us.anthropic.claude-opus-5": (5.50, 27.50),
        "us.anthropic.claude-opus-5-5": (4.40, 22.00),
        "us.anthropic.claude-fable-5-1": (11.00, 55.00),
        "global.anthropic.claude-fable-5-1": (11.00, 55.00),
        "us.openai.gpt-6-astra": (11.00, 55.00),
    }
    assert all(isinstance(p, tuple) for p in admin_prices.PRICES_PER_MTOK.values())
    # The module constant reads the env var at import; the suite runs without it.
    # 3.382 (2026-12-15): the judge moved to Opus 5.5 after 20 real calls.
    assert _models()["bedrock"]["routes"]["judge"] == "us.anthropic.claude-opus-5-5"
    if not os.environ.get("BEDROCK_JUDGE_MODEL_ID"):   # an override wins, as it should
        assert admin_server.JUDGE_MODEL_ID == "us.anthropic.claude-opus-5-5"


def test_every_bedrock_route_is_on_opus_55_since_3382():
    """3.382: navigate, guidance, judge and the default (/describe, /analyze)
    on Opus 5.5, each confirmed by 20 real calls at effort low. Bedrock
    refuses Sonnet 4.5 to this account; the user skipped Sonnet 5.5."""
    routes = _models()["bedrock"]["routes"]
    for route in ("default", "navigate", "guidance", "judge", "room", "board_summary"):
        assert routes[route] == "us.anthropic.claude-opus-5-5", route
    choices = [c["id"] for c in _models()["bedrock"]["navigate_choices"]]
    assert choices[0] == routes["navigate"]
    assert "us.anthropic.claude-opus-4-5-20251101-v1:0" in choices
    # Refused by Bedrock to this account (legacy, unused): off the picker.
    assert "us.anthropic.claude-sonnet-4-5-20250929-v1:0" not in choices


def test_every_thinking_route_is_on_the_effort_list():
    """A route on Opus 5.5 without the effort field cuts replies (3.70 S2b,
    3.382 pass A). The judge's caller is walk_eval, the others vision_core."""
    from control import walk_eval
    effort = set(_models()["bedrock"]["effort_models"])
    for route in ("default", "navigate", "guidance", "judge", "room"):
        assert _models()["bedrock"]["routes"][route] in effort, route
    assert walk_eval.EFFORT_MODELS == frozenset(effort)


def test_the_judge_is_priced_at_the_caps_it_sends():
    from control import admin_prices, walk_eval
    assert admin_prices.JUDGE_OUT_TOKENS == walk_eval.JUDGE_MAX_TOKENS == 600
    assert admin_prices.COLLISION_OUT_TOKENS == walk_eval.COLLISION_MAX_TOKENS


def test_inventory_label_values_unchanged():
    from tools import inventory_label as il
    assert il.JUDGE_MODEL == "anthropic.claude-opus-5-5"
    assert il.JUDGE_REGION == "us-east-1"
    assert (il.PRICE_IN, il.PRICE_OUT) == (4.00, 20.00)


def test_room_defaults_agree_across_the_wall():
    """brain/room_prior.py and vision_core.ROOM_MODEL_ID read one key now."""
    from brain import room_prior
    assert room_prior.MODEL_ID == _models()["bedrock"]["routes"]["room"]


# --- e: both Lambda zips ship the file ----------------------------------------

def test_build_sh_ships_models_json_to_both_zips():
    build = (REPO_ROOT / "service" / "lambda" / "build.sh").read_text()
    assert re.search(r'cp "\$ROOT/config/models\.json"\s+"\$BUILD/vision/"', build), (
        "the vision zip is flat: models.json must sit beside vision_core.py")
    assert re.search(r'cp "\$ROOT/config/models\.json"\s+"\$BUILD/walks/config/"', build), (
        "admin_prices.py reads config/models.json beside control/")


def test_vision_dockerfile_ships_models_json():
    dockerfile = (REPO_ROOT / "service" / "vision_analyze" / "Dockerfile").read_text()
    assert "COPY --from=config models.json ." in dockerfile


# --- f: missing or broken fails loudly ----------------------------------------

@pytest.mark.parametrize("body", [None, "{not json"])
def test_a_missing_or_broken_file_raises_naming_it(tmp_path, body):
    from brain import model_config
    from control import admin_prices
    path = tmp_path / "models.json"
    if body is not None:
        path.write_text(body)
    for load in (model_config.load, admin_prices.load_models):
        with pytest.raises(RuntimeError, match=re.escape(str(path))):
            load(path)


def test_board_summaries_use_their_own_current_route():
    """3.367.I: Opus 5.5 (confirmed by the room route's real calls), priced here."""
    from control import admin_prices, admin_server
    assert _models()["bedrock"]["routes"]["board_summary"] == "us.anthropic.claude-opus-5-5"
    assert _models()["bedrock"]["routes"]["board_summary"] == _models()["bedrock"]["routes"]["room"]
    assert admin_prices.price_of("us.anthropic.claude-opus-5-5") == (4.40, 22.00)
    if not os.environ.get("BEDROCK_BOARD_SUMMARY_MODEL_ID"):
        assert admin_server.BOARD_SUMMARY_MODEL_ID == "us.anthropic.claude-opus-5-5"
