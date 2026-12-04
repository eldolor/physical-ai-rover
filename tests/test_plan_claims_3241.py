# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/plan_claims.py, 3.241: the claim gate fences only what another
session holds. A path in an unclaimed open step's Touches is warned about,
never refused; a held step's Touches and a section's own file still are
(docs/plans/ros-alignment/3.241-claim-gate-open-steps.md, criteria 1-5).
Same scratch repos as 3.139's tests: a local bare origin, real `sleep`
processes as owners."""

import os

import pytest

from tests.test_plan_claims import _git, owners, repo  # noqa: F401
from tests.test_plan_claims_origin import (_commit, _edit_hook, _install_pre_commit, _out,
                                           fake_claim)
from tests.test_plan_claims_3166 import _work
import plan_claims as pc  # noqa: E402
import plan_section as ps  # noqa: E402


def _push(repo, me, path="brain/a.py"):
    """(refusals, warnings) for a push to dev of one commit changing path."""
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, path)
    warnings = []
    out = pc.push_refusals(base, _out(repo, "rev-parse", "HEAD"), cwd=repo, me=me,
                           warnings=warnings)
    return out, warnings


# ---------- criterion 1 (a): an unclaimed open step warns, never refuses ----------

def test_a_unclaimed_open_steps_touches_pass_the_push_gate_with_a_warning(repo, owners):
    _, a = owners()
    out, warnings = _push(repo, a)                      # brain/a.py: 3.90.A and 3.91.B, unclaimed
    assert out == []
    text = " ".join(warnings)
    assert "brain/a.py" in text and "3.90.A" in text


def test_a_the_gate_prints_the_warning_and_does_not_refuse(repo, owners, monkeypatch, capsys):
    _, a = owners()
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, "brain/a.py")
    sha = _out(repo, "rev-parse", "HEAD")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("PICAR_CLAIM_PID", str(a["pid"]))
    monkeypatch.setattr(ps, "gate_dir", lambda: str(os.path.join(repo, ".git")))
    monkeypatch.setattr(ps, "warn_reviews", lambda *a_: None)
    ran = []
    monkeypatch.setattr(ps, "run_tests", lambda root, full, files=(): ran.append(full) or True)
    monkeypatch.setattr(ps, "spec_lint_ok", lambda *a_: True, raising=False)
    try:
        ps.cmd_gate(base, sha)
    except SystemExit as e:                             # only a claim refusal fails this test
        assert "claim" not in str(e), e
    err = capsys.readouterr().err
    assert "WARNING" in err and "3.90.A" in err and "brain/a.py" in err


def test_a_the_edit_hook_lets_an_unclaimed_steps_file_through(repo, owners):
    _, a = owners()
    for path in ("brain/a.py", "sim/maps/h.py", "control/x.py"):
        for mode in ("default", "auto"):
            assert _edit_hook(repo, path, a["pid"], mode) is None, (path, mode)


def test_a_the_pre_commit_hook_warns_on_an_unclaimed_steps_file(repo, owners):
    _, a = owners()
    _install_pre_commit(repo)
    os.makedirs(os.path.join(repo, "brain"))
    open(os.path.join(repo, "brain", "a.py"), "w").write("x\n")
    _git(repo, "add", "-A")
    r = _commit(repo, a["pid"], "on dev")
    assert r.returncode == 0, r.stderr
    assert "WARNING" in r.stderr and "3.90.A" in r.stderr and "brain/a.py" in r.stderr


# ---------- criterion 2 (b): another session's claim still refuses ----------

def test_b_a_step_held_by_another_session_refuses_the_push(repo, owners):
    _, a = owners()
    _, b = owners()
    b = dict(b, session="s-bbbbbbbb")
    pc.claim("3.90.A", cwd=repo, me=a)
    out, _ = _push(repo, b)
    text = " ".join(out)
    assert "brain/a.py" in text and "3.90.A" in text and "allow 3.90.A" in text
    d = _edit_hook(repo, "brain/a.py", b["pid"])
    assert d and d["permissionDecision"] == "deny"
    assert _edit_hook(repo, "brain/a.py", b["pid"], "default")["permissionDecision"] == "ask"


def test_b_a_step_held_on_another_machine_refuses_the_push(repo, owners):
    _, a = owners()
    fake_claim(repo, "3.90.A", host="h-far")
    out, _ = _push(repo, a)
    assert any("brain/a.py" in x and "3.90.A" in x for x in out), out


def test_b_a_whole_section_held_by_another_session_refuses_the_push(repo, owners):
    _, a = owners()
    fake_claim(repo, "3.90", host="h-far")
    out, _ = _push(repo, a, "sim/maps/h.py")              # 3.90.E's glob, inside the whole 3.90
    assert any("sim/maps/h.py" in x and "3.90" in x for x in out), out


def test_b_the_holder_itself_pushes_its_steps_files_without_a_warning(repo, owners):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    out, warnings = _push(repo, a)
    assert out == [] and not any("3.90.A" in w for w in warnings)


# ---------- criterion 3 (c): a section's own file still needs its claim ----------

def test_c_a_sections_own_file_without_its_claim_is_refused(repo, owners):
    _, a = owners()
    out, _ = _push(repo, a, f"{pc.DIR}/3.90-test.md")
    assert any("3.90-test.md" in x for x in out), out
    d = _edit_hook(repo, f"{pc.DIR}/3.90-test.md", a["pid"])
    assert d and d["permissionDecision"] == "deny"
    pc.claim("3.91.A", cwd=repo, me=a)                     # another section's claim: not enough
    assert _edit_hook(repo, f"{pc.DIR}/3.90-test.md", a["pid"])["permissionDecision"] == "deny"


def test_c_a_commit_on_a_plan_branch_without_its_claim_is_still_refused(repo, owners):
    _, a = owners()
    _git(repo, "checkout", "-q", "-b", "plan/3.90-test")
    _install_pre_commit(repo)
    open(os.path.join(repo, "x.txt"), "w").write("x\n")
    _git(repo, "add", "-A")
    r = _commit(repo, a["pid"], "unclaimed")
    assert r.returncode != 0 and "plan_section.py claim" in r.stderr, r.stderr


# ---------- criterion 4 (d): released and dead claims are free ----------

def test_d_a_released_claim_fences_nothing(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    pc.release("3.90.A", cwd=repo, me=a)
    out, warnings = _push(repo, b)
    assert out == [] and any("3.90.A" in w for w in warnings)


def test_d_a_dead_holder_on_this_host_fences_nothing(repo, owners):
    p, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    p.kill()
    p.wait()
    out, warnings = _push(repo, b)
    assert out == [] and any("3.90.A" in w for w in warnings)
    assert _edit_hook(repo, "brain/a.py", b["pid"]) is None


# ---------- criterion 5 (e): the person's bypass is unchanged ----------

def test_e_bypass_passes_a_held_step_and_a_section_file(repo, owners, monkeypatch):
    _, a = owners()
    fake_claim(repo, "3.90.A", host="h-far")
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, "brain/a.py")
    _work(repo, f"{pc.DIR}/3.91-other.md")
    sha = _out(repo, "rev-parse", "HEAD")
    assert pc.push_refusals(base, sha, cwd=repo, me=a)
    monkeypatch.setenv("PICAR_CLAIM_BYPASS", "1")
    assert pc.push_refusals(base, sha, cwd=repo, me=a) == []


def test_the_shared_status_files_never_warn(repo, owners):
    _, a = owners()
    path = os.path.join(repo, pc.DIR, "3.91-other.md")
    open(path, "w").write(open(path).read().replace("`control/x.py`", "`control/x.py`, `CLAUDE.md`"))
    _git(repo, "commit", "-qam", "3.91.A lists CLAUDE.md")
    out, warnings = _push(repo, a, "CLAUDE.md")
    assert out == [] and warnings == []


@pytest.mark.parametrize("held", [set(), {"3.90.A"}])
def test_tracked_fences_a_touches_entry_only_while_held(held):
    from tests.test_plan_claims import SECTION
    steps = pc.parse_steps(SECTION, "3.90")
    secs, hint = pc.tracked("brain/a.py", steps, held)
    assert (hint == "3.90.A") == bool(held)
    assert pc.open_steps_on("brain/a.py", steps, held) == ([] if held else ["3.90.A"])


# ---------- review fixes (code-review + Thermos, 2026-11-29) ----------

def test_review_a_whole_section_claim_is_named_by_the_edit_hook(repo, owners):
    """Both reviewers: foreign_claims_on read only the claim's own row, so a
    whole-section claim was refused as "claim 3.90.E" instead of named."""
    _, a = owners()
    _, b = owners()
    pc.claim("3.90", cwd=repo, me=a)
    d = _edit_hook(repo, "sim/maps/h.py", b["pid"], "default")
    assert d and d["permissionDecision"] == "ask" and "3.90" in d["permissionDecisionReason"]


def test_review_an_unreadable_process_list_frees_no_claim(repo, owners, monkeypatch):
    """Code review: with `ps` empty every claim on this host read as dead,
    so the gate failed open; now it holds them all."""
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    monkeypatch.setattr(pc, "processes", lambda: {})
    out, _ = _push(repo, b)
    assert any("brain/a.py" in x and "3.90.A" in x for x in out), out
