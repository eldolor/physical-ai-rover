# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/plan_claims.py, 3.166: the claim tools' frictions of 2026-11-06/07
(docs/plans/ros-alignment/3.166-claim-tool-fixes.md, F1-F6), each red on
`dev` before the fix (criterion K1). Same scratch repos as 3.139's tests:
a local bare origin, real `sleep` processes as owners."""

import json
import os
import subprocess

import pytest

from tests.test_plan_claims import _git, owners, repo  # noqa: F401
from tests.test_plan_claims_origin import _edit_hook, _out
import plan_claims as pc  # noqa: E402


def _rewrite(repo, name, old, new):
    path = os.path.join(repo, pc.DIR, name)
    text = open(path).read()
    assert old in text
    open(path, "w").write(text.replace(old, new))


def _to_dev(repo, msg):
    _git(repo, "commit", "-qam", msg)
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")


def _work(repo, path, msg="work"):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "a") as fh:
        fh.write("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


# ---------- F1: Touches are read from the plan, not frozen in the claim ----------

def test_f1_a_narrowed_row_frees_edits_at_once(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)                    # stores `brain/a.py`, `sim/`
    _rewrite(repo, "3.90-test.md", "`brain/a.py`, `sim/` |", "`brain/a.py` |")
    _to_dev(repo, "3.90.A narrowed")
    # sim/x.py is in no step now (3.90.E's glob is sim/maps/*.py): free to B.
    assert _edit_hook(repo, "sim/x.py", b["pid"]) is None
    d = _edit_hook(repo, "brain/a.py", b["pid"])           # still A's
    assert d and d["permissionDecision"] == "deny" and "3.90.A" in d["permissionDecisionReason"]


# ---------- F2: an unclaimed step's top-level directory fences nothing ----------

def test_f2_an_unclaimed_top_level_directory_fences_nothing(repo, owners):
    _, a = owners()
    steps = pc.parse_steps(open(os.path.join(repo, pc.DIR, "3.90-test.md")).read(), "3.90")
    assert pc.tracked("sim/x.py", steps) == (set(), "")          # 3.90.A's `sim/`, unclaimed
    # 3.241: unclaimed, a file, a glob and a deeper directory fence nothing either;
    # held, each fences.
    held = {"3.90.A", "3.90.E", "3.90.Q"}
    assert pc.tracked("brain/a.py", steps) == (set(), "")
    assert pc.tracked("brain/a.py", steps, held)[1] == "3.90.A"
    assert pc.tracked("sim/maps/h.py", steps, held)[1] in ("3.90.A", "3.90.E")
    deep = [dict(steps[0], id="3.90.Q", touches=["evaluations/q/"])]
    assert pc.tracked("evaluations/q/run.py", deep, held)[1] == "3.90.Q"
    assert _edit_hook(repo, "sim/x.py", a["pid"]) is None
    # Held, it fences again: another session's claim covers its whole Touches.
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=b)
    d = _edit_hook(repo, "sim/x.py", a["pid"])
    assert d and d["permissionDecision"] == "deny"


# ---------- F3: a lost push race, and a release before the push landed ----------

def test_f3_a_step_done_only_on_this_branch_can_be_claimed_again(repo, owners):
    _, a = owners()
    _git(repo, "checkout", "-q", "-b", "plan/3.90-test")
    _rewrite(repo, "3.90-test.md", "| 3.90.A | First | -- | -- | `brain/a.py`, `sim/` | open |",
             "| 3.90.A | First | -- | -- | `brain/a.py`, `sim/` | done |")
    _git(repo, "commit", "-qam", "3.90.A done (the push to dev lost its race)")
    c = pc.claim("3.90.A", cwd=repo, me=a)
    assert c["step"] == "3.90.A"


def test_f3_release_with_unpushed_work_is_refused_unless_asked(repo, owners):
    _, a = owners()
    _git(repo, "checkout", "-q", "-b", "plan/3.90-test")
    pc.claim("3.90.A", cwd=repo, me=a)
    _work(repo, "brain/a.py")                              # not on origin/dev
    with pytest.raises(SystemExit, match="--unpushed"):
        pc.release("3.90.A", cwd=repo, me=a)
    assert pc.release("3.90.A", cwd=repo, me=a, unpushed=True) == ["3.90.A"]


# ---------- F4: a section with no Steps table can be claimed whole ----------

def test_f4_a_section_without_a_table_is_claimable_whole(repo, owners):
    _, a = owners()
    open(os.path.join(repo, pc.DIR, "3.92-notes.md"), "w").write("# 3.92 Notes\n\nNo table.\n")
    _git(repo, "add", "-A")
    _to_dev(repo, "3.92 has no step table")
    assert pc.Board(repo, me=a, remote=False).whole("3.92") is not None
    assert pc.claim("3.92", cwd=repo, me=a)["step"] == "3.92"


# ---------- F5: refusals name the holding claim; allow from any shell ----------

def test_f5_the_push_gate_names_the_holding_claim_and_the_allow_command(repo, owners):
    _, a = owners()
    _, b = owners()
    b = dict(b, session="s-bbbbbbbb")
    pc.claim("3.90.A", cwd=repo, me=a)
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, "brain/a.py")
    out = pc.push_refusals(base, _out(repo, "rev-parse", "HEAD"), cwd=repo, me=b)
    text = " ".join(out)
    assert "brain/a.py" in text
    assert "allow 3.90.A --session s-bbbbbbbb" in text            # the holding claim, B's id
    assert "plan_section.py claim 3.90.A" not in text             # never "claim" a held step
    # The user's allow, run from a shell, lets the push through as it lets the edit.
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    assert pc.push_refusals(base, _out(repo, "rev-parse", "HEAD"), cwd=repo, me=b) == []


def test_f5_allow_names_a_session_and_works_without_a_claude_process(repo, owners, monkeypatch):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    monkeypatch.setenv("PICAR_CLAIM_PID", "1")                     # no Claude process above
    c = pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    assert any(x.get("session") == "s-bbbbbbbb" for x in c["allowed"])
    me_b = {"pid": 99999, "start": "x", "session": "s-bbbbbbbb", "host": pc.host()}
    procs = pc.processes()
    assert pc.foreign_claims_on("brain/a.py", pc.repo(repo)[1], procs, me_b) == []


# ---------- F6: --accept-overlap reaches an active, unclaimed same-section branch ----------

def test_f6_accept_overlap_reaches_an_active_unclaimed_branch_of_the_section(repo, owners, tmp_path):
    _, a = owners()
    _, b = owners()
    # A worked on 3.90 in its own worktree, released its claim, and left a commit unpushed.
    wt = str(tmp_path / "wt-a")
    _git(repo, "worktree", "add", "-q", "-b", "plan/3.90-test", wt, "dev")
    _work(wt, "brain/a.py", "unpushed")
    with pytest.raises(pc.ClaimRefused, match="active"):
        pc.claim("3.90.E", cwd=repo, me=b)
    c = pc.claim("3.90.E", cwd=repo, me=b, accept_overlap=True)
    assert any("plan/3.90-test" in x for x in c["accepted_overlap"])
    # Another session's CLAIM still refuses, flag or not.
    pc.release("3.90.E", cwd=repo, me=b)
    _, d = owners()
    pc.claim("3.90.A", cwd=repo, me=d, accept_overlap=True)
    _, e = owners()
    with pytest.raises(pc.ClaimRefused, match="held by|claimed"):
        pc.claim("3.90.E", cwd=repo, me=e, accept_overlap=True)


# ---------- K3: an old claim file is read as before ----------

def test_k3_a_claim_file_written_by_devs_code_is_read_fenced_and_released(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    path = os.path.join(pc.claims_dir(pc.repo(repo)[1]), "3.90.A.json")
    old = json.load(open(path))
    for k in list(old):                                # only dev's fields, nothing new
        if k not in ("step", "section", "title", "touches", "pid", "start", "session", "host",
                     "worktree", "branch", "accepted_overlap", "claimed_at", "at", "sha"):
            old.pop(k)
    json.dump(old, open(path, "w"))
    d = _edit_hook(repo, "brain/a.py", b["pid"])
    assert d and d["permissionDecision"] == "deny"
    assert pc.release("3.90.A", cwd=repo, me=a) == ["3.90.A"]


# ---------- review fixes (Thermos + code-review, round 1) ----------

def test_review_a_push_with_nothing_fenced_never_reads_origins_claims(repo, owners, monkeypatch):
    _, a = owners()
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, "free/notes.txt")
    monkeypatch.setattr(pc, "remote_claims", lambda top, timeout=0: ([], "origin unreadable"))
    assert pc.push_refusals(base, _out(repo, "rev-parse", "HEAD"), cwd=repo, me=a) == []


def test_review_unreadable_tables_keep_the_foreign_claim_check(repo, owners, monkeypatch):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    monkeypatch.setattr(pc, "quick_steps", lambda *a_, **k: (_ for _ in ()).throw(ValueError("bad")))
    procs = pc.processes()
    assert pc.safe_steps(repo) == []
    hits = pc.foreign_claims_on("brain/a.py", pc.repo(repo)[1], procs, b, pc.safe_steps(repo))
    assert [c["step"] for c in hits] == ["3.90.A"]                 # the stored Touches


def test_review_a_row_that_does_not_parse_keeps_the_stored_touches():
    c = {"step": "3.90.A", "touches": ["brain/a.py"]}
    assert pc.current_touches(c, [{"id": "3.90.A", "touches": [], "stray": "oops"}]) == ["brain/a.py"]
    assert pc.current_touches(c, [{"id": "3.90.A", "touches": ["x/"], "stray": ""}]) == ["x/"]


def test_review_a_whole_section_claim_keeps_unpushed_code(repo, owners):
    _, a = owners()
    _git(repo, "checkout", "-q", "-b", "plan/3.90-test")
    pc.claim("3.90", cwd=repo, me=a)
    _work(repo, "anywhere/code.py")
    with pytest.raises(SystemExit, match="--unpushed"):
        pc.release("3.90", cwd=repo, me=a)


def test_review_allow_refuses_a_non_ascii_pid(repo, owners):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    with pytest.raises(SystemExit, match="no process"):
        pc.allow("3.90.A", cwd=repo, session="pid:\u00b2")


# ---------- 3.370: a claim whose holder allowed this session does not refuse its claim ----------

def test_3370_an_allow_lets_a_claim_overlap_the_allowing_claims_touches(repo, owners):
    _, a = owners()
    _, b = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    with pytest.raises(pc.ClaimRefused, match="conflict"):
        pc.claim("3.91.B", cwd=repo, me=b)                      # brain/a.py: held by a
    pc.allow("3.90.A", cwd=repo, me=b)                          # the user lets b in
    c = pc.claim("3.91.B", cwd=repo, me=b)
    assert c["step"] == "3.91.B"
    # Review: the allowing holder is let back in by the new claim, so it
    # keeps editing its own Touches, and still reads as holding its step.
    common = pc.repo(repo)[1]
    assert any(pc.same_owner(x, a) for x in c["allowed"])
    assert pc.foreign_claims_on("brain/a.py", common, pc.processes(), a) == []
    assert pc.foreign_claims_on("brain/a.py", common, pc.processes(), b) == []
    # The allow reaches only its own claim: a third session is still refused.
    pc.release("3.91.B", cwd=repo, me=b)
    _, d = owners()
    with pytest.raises(pc.ClaimRefused, match="conflict"):
        pc.claim("3.91.B", cwd=repo, me=d)


def test_3370_review_an_allow_on_this_host_only_still_lets_the_claim_stand(repo, owners):
    # Both reviewers: an allow that could not reach origin (a session not
    # named by its digest) passed the board but the recheck against origin
    # withdrew the claim as "claimed on origin meanwhile".
    _, a = owners()
    _, b = owners()
    b = {**b, "session": "not-a-digest"}
    pc.claim("3.90.A", cwd=repo, me=a)
    out = pc.allow("3.90.A", cwd=repo, me=b)
    assert "warning" in out
    c = pc.claim("3.91.B", cwd=repo, me=b)
    assert c["step"] == "3.91.B"
