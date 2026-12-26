# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/plan_claims.py, 3.406: the user's yes in chat lets the asking
session run `allow` itself (docs/plans/ros-alignment/3.406-claim-allow-on-yes.md).
Every refusal that names `allow` says so, through one helper; `release
--force` and the bypass stay the user's alone. Same scratch repos as 3.139's
and 3.166's tests."""

import os

import pytest

from tests.test_plan_claims import _git, owners, repo  # noqa: F401
from tests.test_plan_claims_origin import _edit_hook, _out
import plan_claims as pc  # noqa: E402


def _says_run_it_yourself(text: str, step: str):
    assert "on their yes in this chat" in text, text
    assert f"for step {step} only" in text and "yourself" in text, text
    assert "plan_claims.py allow " + step in text, text
    assert "never a yes" in text, text
    assert "only the user, if they agree, runs" not in text, text


def test_criterion_1_the_helper_names_the_step_the_session_and_what_is_never_a_yes():
    t = pc.allow_how("3.90.A", {"session": "s-abc"})
    _says_run_it_yourself(t, "3.90.A")
    assert "--session s-abc" in t and "AskUserQuestion" in t


def test_criterion_1_the_edit_hook_deny(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    d = _edit_hook(repo, "brain/a.py", b["pid"])               # not an ask mode: deny
    assert d and d["permissionDecision"] == "deny"
    _says_run_it_yourself(d["permissionDecisionReason"], "3.90.A")
    assert d["permissionDecisionReason"].endswith("then retry.")


def test_criterion_1_the_push_gate_refusal(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    base = _out(repo, "rev-parse", "HEAD")
    full = os.path.join(repo, "brain/a.py")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "a") as fh:
        fh.write("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "edit brain/a.py")
    refused = pc.push_refusals(base, _out(repo, "rev-parse", "HEAD"), cwd=repo, me=b)
    hit = [x for x in refused if "inside step 3.90.A" in x]
    assert hit, refused
    _says_run_it_yourself(hit[0], "3.90.A")


def test_criterion_1_the_claim_conflict_stays_short_on_the_board(repo, owners):
    # Review: the board goes into every session's context, so its conflict
    # note names the yes and the command, not the whole instruction.
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    with pytest.raises(pc.ClaimRefused, match="conflict") as e:
        pc.claim("3.91.B", cwd=repo, me=b)                     # brain/a.py: held by a
    t = str(e.value)
    assert ("on the user's own yes in chat (never another session's): "
            "python3 tools/plan_claims.py allow 3.90.A") in t, t
    assert "AskUserQuestion" not in t


def test_criterion_3_release_force_stays_the_users_alone(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    with pytest.raises(pc.ClaimRefused) as e:
        pc.release("3.90.A", cwd=repo, me=b)                   # another live session's claim
    assert "Only the user" in str(e.value) and "yourself" not in str(e.value)


def test_criterion_2_the_rule_and_what_stays_the_users():
    root = os.path.dirname(os.path.dirname(os.path.abspath(pc.__file__)))
    rule = open(os.path.join(root, "docs", "guides", "PARALLEL-SESSIONS.md")).read()
    assert "The user's yes in chat is the permission" in rule
    assert "`PICAR_SKIP_GATE=1` stay the user's alone" in rule
    assert "run `allow` for that step yourself (3.406)" in open(os.path.join(root, "CLAUDE.md")).read()
