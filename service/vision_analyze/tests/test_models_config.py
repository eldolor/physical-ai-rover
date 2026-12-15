# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y17 (section 3.284): vision_core reads config/models.json and keeps no default of its own.

The service's half of the criteria in
docs/plans/ros-alignment/3.284-y17-models-config.md:

* d. today's values, byte for byte (the phase changes no model);
* e. in the Lambda zip's layout -- vision_core.py with models.json beside it
  and no repo around it -- the same values load;
* f. with no models.json anywhere, the import fails, naming where it looked.

The repo half (the grep, serverless.yaml's defaults, build.sh) is
tests/test_models_parity.py.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import vision_core

SERVICE_DIR = Path(__file__).resolve().parent.parent
REPO_MODELS = SERVICE_DIR.parents[1] / "config" / "models.json"

# Every default this module had as a literal before Y17. Changing one is a
# model change: a phase of its own, confirmed with a real call (CLAUDE.md 6).
TODAY = {
    "MODEL_ID": "us.anthropic.claude-opus-5-5",  # 3.382: Bedrock refuses Sonnet 4.5
    # 3.382 (2026-12-15): both on Opus 5.5, confirmed by 20 real calls each.
    "NAVIGATE_MODEL_ID": "us.anthropic.claude-opus-5-5",
    "GUIDANCE_MODEL_ID": "us.anthropic.claude-opus-5-5",
    "ROOM_MODEL_ID": "us.anthropic.claude-opus-5-5",
    "NAVIGATE_MODEL_CHOICES": [
        ["us.anthropic.claude-opus-5-5", "Claude Opus 5.5 (default)"],
        ["us.anthropic.claude-opus-4-5-20251101-v1:0", "Claude Opus 4.5 (previous default)"],
        ["us.anthropic.claude-fable-5-1", "Claude Fable 5.1 (newest, unmeasured)"],
        ["us.anthropic.claude-opus-5", "Claude Opus 5 (newest Opus, unmeasured)"],
        ["us.openai.gpt-6-astra", "GPT-6 Astra (OpenAI, unmeasured)"],
        ["us.anthropic.claude-sonnet-4-5-20250929-v1:0", "Claude Sonnet 4.5 (cautious)"],
        ["qwen.qwen3-vl-235b-a22b", "Qwen3-VL (non-Anthropic)"],
        ["amazon.nova-lite-v1:0", "Nova Lite (cheap baseline)"],
    ],
    "MODEL_REGIONS": {"us.anthropic.claude-fable-5-1": "us-east-1",
                      "global.anthropic.claude-fable-5-1": "us-east-1"},
    "ROOM_EFFORT_MODELS": ["us.anthropic.claude-opus-5-5"],
}

# Prints the values above from whichever vision_core.py the cwd holds.
_DUMP = (
    "import json, vision_core as c; print(json.dumps({"
    "'MODEL_ID': c.MODEL_ID, 'NAVIGATE_MODEL_ID': c.NAVIGATE_MODEL_ID,"
    "'GUIDANCE_MODEL_ID': c.GUIDANCE_MODEL_ID, 'ROOM_MODEL_ID': c.ROOM_MODEL_ID,"
    "'NAVIGATE_MODEL_CHOICES': [list(i) for i in c.NAVIGATE_MODEL_CHOICES.items()],"
    "'MODEL_REGIONS': c.MODEL_REGIONS,"
    "'ROOM_EFFORT_MODELS': sorted(c.ROOM_EFFORT_MODELS)}))")

_BEDROCK_ENV = ("BEDROCK_MODEL_ID", "BEDROCK_ANALYZE_MODEL_ID", "BEDROCK_NAVIGATE_MODEL_ID",
                "BEDROCK_GUIDANCE_MODEL_ID", "BEDROCK_ROOM_MODEL_ID",
                "BEDROCK_NAVIGATE_MODEL_CHOICES", "BEDROCK_MODEL_REGIONS")


def _clean_env():
    env = {k: v for k, v in os.environ.items() if k not in _BEDROCK_ENV}
    env.setdefault("AWS_DEFAULT_REGION", "us-east-2")
    return env


def _flat_copy(tmp_path, with_models):
    """The vision zip's layout (service/lambda/build.sh): flat, no repo above."""
    flat = tmp_path / "lambda" / "vision"
    flat.mkdir(parents=True)
    shutil.copy(SERVICE_DIR / "vision_core.py", flat)
    if with_models:
        shutil.copy(REPO_MODELS, flat)
    return flat


def _import_in(cwd):
    # `-c` puts the cwd (the flat dir) first on sys.path, as the Lambda's
    # task root is: this vision_core.py, not the repo's, is the one imported.
    return subprocess.run([sys.executable, "-c", _DUMP], cwd=cwd, env=_clean_env(),
                          capture_output=True, text=True, timeout=60)


def test_values_unchanged_in_this_process():
    if any(os.environ.get(k) for k in _BEDROCK_ENV):
        pytest.skip("a BEDROCK_* override is set in this shell; the flat-copy test covers it")
    got = {
        "MODEL_ID": vision_core.MODEL_ID,
        "NAVIGATE_MODEL_ID": vision_core.NAVIGATE_MODEL_ID,
        "GUIDANCE_MODEL_ID": vision_core.GUIDANCE_MODEL_ID,
        "ROOM_MODEL_ID": vision_core.ROOM_MODEL_ID,
        "NAVIGATE_MODEL_CHOICES": [list(i) for i in vision_core.NAVIGATE_MODEL_CHOICES.items()],
        "MODEL_REGIONS": vision_core.MODEL_REGIONS,
        "ROOM_EFFORT_MODELS": sorted(vision_core.ROOM_EFFORT_MODELS),
    }
    assert got == TODAY


def test_the_lambda_layout_loads_the_same_values(tmp_path):
    flat = _flat_copy(tmp_path, with_models=True)
    r = _import_in(flat)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == TODAY


def test_beside_the_module_wins_over_the_repo(tmp_path):
    """The zip's own copy is the one read, never a stale repo one."""
    flat = _flat_copy(tmp_path, with_models=True)
    models = json.loads((flat / "models.json").read_text())
    models["bedrock"]["routes"]["guidance"] = "planted-beside"
    (flat / "models.json").write_text(json.dumps(models))
    assert vision_core._load_models(
        (flat / "models.json", REPO_MODELS))["bedrock"]["routes"]["guidance"] == "planted-beside"


def test_no_models_json_fails_the_import_naming_where_it_looked(tmp_path):
    flat = _flat_copy(tmp_path, with_models=False)
    r = _import_in(flat)
    assert r.returncode != 0
    assert "RuntimeError: no model config" in r.stderr
    assert str(flat / "models.json") in r.stderr


def test_the_image_layout_has_no_repo_fallback_and_does_not_raise():
    """/app/vision_core.py (the Docker image) has two parents: parents[2]
    raised IndexError at import before the review fix."""
    assert vision_core._models_candidates(Path("/app/vision_core.py")) == (
        Path("/app/models.json"),)
    assert vision_core._models_candidates(Path("/var/task/vision_core.py")) == (
        Path("/var/task/models.json"), Path("/config/models.json"))


def test_the_real_candidates_put_beside_first():
    assert vision_core._MODELS_CANDIDATES[0] == SERVICE_DIR / "models.json"
    assert vision_core._MODELS_CANDIDATES[1] == REPO_MODELS


def test_no_stray_copy_beside_the_module_in_the_repo():
    """A copy here would win over config/models.json for the suite and a local
    uvicorn; only the Lambda zip and the image put one there."""
    assert not (SERVICE_DIR / "models.json").exists(), (
        "service/vision_analyze/models.json shadows config/models.json; delete it")


def test_a_broken_models_json_fails_naming_it(tmp_path):
    bad = tmp_path / "models.json"
    bad.write_text("{not json")
    try:
        vision_core._load_models((bad,))
    except RuntimeError as e:
        assert str(bad) in str(e)
    else:
        raise AssertionError("a broken models.json loaded")
