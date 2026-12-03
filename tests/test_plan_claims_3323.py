# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/plan_claims.py, 3.323: an orchestrator frees its own dead worker's claim.

A worker claims with PICAR_PARENT_SESSION naming the orchestrator; the
claim publishes digests of both cloud sessions. `release --child` by that
orchestrator frees it; anyone else is refused. Every origin here is a
local bare repo; no test reaches the real origin."""

import subprocess

import pytest

from tests.test_plan_claims import TOOLS, _git, owners, repo  # noqa: F401
from tests.test_plan_claims_origin import remote_refs
from tests.test_plan_claims_3179b import refuse_deletes, released
import plan_claims as pc  # noqa: E402

ORCH = "session_01ORCHESTRATORxyz"
WORKER = "session_01WORKERabc"
OTHER = "session_01SOMEONEELSE"


def as_cloud(monkeypatch, sid, parent=""):
    """Run as the cloud session `sid` (its container exports the cse_ form)."""
    monkeypatch.setenv("CLAUDE_CODE_REMOTE", "true")
    monkeypatch.setenv("CLAUDE_CODE_REMOTE_SESSION_ID", "cse_" + pc.session_core(sid))
    if parent:
        monkeypatch.setenv(pc.PARENT_ENV, parent)
    else:
        monkeypatch.delenv(pc.PARENT_ENV, raising=False)


def message(repo, sha):
    return subprocess.run(["git", "log", "-1", "--format=%B", sha], cwd=repo,
                          capture_output=True, text=True, check=True).stdout


def worker_claim(repo, owners, monkeypatch, step="3.90.A"):
    _, w = owners()
    as_cloud(monkeypatch, WORKER, parent=ORCH)
    return pc.claim(step, cwd=repo, me=w)


def test_session_core_joins_the_api_and_container_forms():
    assert pc.session_core("session_01X") == pc.session_core("cse_01X") == "01X"
    assert pc.cloud_digest("session_01X") == pc.cloud_digest("cse_01X")
    assert pc.cloud_digest("") == ""


# ---------- criterion 1: the claim carries both digests, only when asked ----------

def test_criterion_1_a_worker_claim_publishes_parent_and_worker(repo, owners, monkeypatch):
    c = worker_claim(repo, owners, monkeypatch)
    parsed = pc.parse_claim_message(message(repo, remote_refs(repo)["3.90.A"]))
    assert parsed["parent"] == pc.cloud_digest(ORCH) == c["parent"]
    assert parsed["worker"] == pc.cloud_digest(WORKER) == c["worker"]


def test_criterion_1_a_plain_claim_carries_neither(repo, owners, monkeypatch):
    _, a = owners()
    as_cloud(monkeypatch, WORKER)
    pc.claim("3.90.A", cwd=repo, me=a)
    msg = message(repo, remote_refs(repo)["3.90.A"])
    assert "parent:" not in msg and "worker:" not in msg
    parsed = pc.parse_claim_message(msg)
    assert "parent" not in parsed and "worker" not in parsed


# ---------- criterion 2: the parent frees it ----------

def test_criterion_2_the_parent_frees_its_workers_claim(repo, owners, monkeypatch):
    worker_claim(repo, owners, monkeypatch)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    assert pc.release("3.90.A", cwd=repo, me=o, child=WORKER) == ["3.90.A"]
    assert "3.90.A" not in remote_refs(repo)


def test_criterion_2_where_deletes_are_refused_it_leaves_a_released_record(repo, owners, monkeypatch):
    c = worker_claim(repo, owners, monkeypatch)
    refuse_deletes(repo)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    assert pc.release("3.90.A", cwd=repo, me=o, child=WORKER) == ["3.90.A"]
    rec = released(repo, "3.90.A")
    assert rec is not None and rec["was"] == c["sha"] and rec["forced"] == "child"
    remote, err = pc.remote_claims(repo)
    assert err is None and [x for x in remote if x["step"] == "3.90.A"] == []


def test_criterion_2_the_container_id_form_names_the_child_too(repo, owners, monkeypatch):
    worker_claim(repo, owners, monkeypatch)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    assert pc.release("3.90.A", cwd=repo, me=o, child="cse_01WORKERabc") == ["3.90.A"]


# ---------- criterion 3: everyone else is refused, nothing changes ----------

@pytest.mark.parametrize("caller,child,why", [
    (OTHER, WORKER, "not its parent"),
    (ORCH, OTHER, "holder is not"),
    ("", WORKER, "no cloud session id"),
])
def test_criterion_3_refusals_change_nothing(repo, owners, monkeypatch, caller, child, why):
    worker_claim(repo, owners, monkeypatch)
    before = remote_refs(repo)
    _, o = owners()
    if caller:
        as_cloud(monkeypatch, caller)
    else:
        monkeypatch.delenv("CLAUDE_CODE_REMOTE_SESSION_ID", raising=False)
        monkeypatch.delenv(pc.PARENT_ENV, raising=False)
    with pytest.raises(pc.ClaimRefused, match=why):
        pc.release("3.90.A", cwd=repo, me=o, child=child)
    assert remote_refs(repo) == before


def test_criterion_3_a_claim_with_no_parent_is_refused(repo, owners, monkeypatch):
    _, a = owners()
    as_cloud(monkeypatch, WORKER)
    pc.claim("3.90.A", cwd=repo, me=a)
    before = remote_refs(repo)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    with pytest.raises(pc.ClaimRefused, match="names no parent"):
        pc.release("3.90.A", cwd=repo, me=o, child=WORKER)
    assert remote_refs(repo) == before


def test_criterion_3_child_needs_one_step(repo, monkeypatch):
    as_cloud(monkeypatch, ORCH)
    with pytest.raises(SystemExit, match="one worker and one step"):
        pc.release(None, cwd=repo, child=WORKER)
    with pytest.raises(SystemExit, match="usage"):
        pc.main(["release", "--child", WORKER])


# ---------- criterion 4: no raw id on origin ----------

def test_criterion_4_no_raw_session_id_on_origin(repo, owners, monkeypatch):
    worker_claim(repo, owners, monkeypatch)
    msg = message(repo, remote_refs(repo)["3.90.A"])
    for raw in (ORCH, WORKER, pc.session_core(ORCH), pc.session_core(WORKER)):
        assert raw not in msg


def test_an_allow_keeps_the_parent_link(repo, owners, monkeypatch):
    """`allow` rewrites the claim on origin (3.320); the link must survive it."""
    _, w = owners()
    as_cloud(monkeypatch, WORKER, parent=ORCH)
    pc.claim("3.90.A", cwd=repo, me=w)
    pc.allow("3.90.A", cwd=repo, me=w, session="s-" + "a" * 12)
    parsed = pc.parse_claim_message(message(repo, remote_refs(repo)["3.90.A"]))
    assert parsed.get("parent") == pc.cloud_digest(ORCH)
    assert parsed.get("worker") == pc.cloud_digest(WORKER)


# ---------- review fixes ----------

def test_outside_the_cloud_the_parent_env_links_nothing_and_warns(repo, owners, monkeypatch, capsys):
    _, w = owners()
    monkeypatch.setenv(pc.PARENT_ENV, ORCH)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE_SESSION_ID", raising=False)
    c = pc.claim("3.90.A", cwd=repo, me=w)
    assert "parent" not in c and "worker" not in c
    assert "not a cloud session" in capsys.readouterr().err
    assert "parent:" not in message(repo, remote_refs(repo)["3.90.A"])


def test_a_cloud_id_without_the_cloud_flag_is_no_cloud_session(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_REMOTE_SESSION_ID", "cse_01X")
    assert pc.own_cloud_session() == ""


def test_a_later_plain_claim_inherits_the_sessions_parent(repo, owners, monkeypatch):
    """A hook's hint prints plain `claim <step>`; the link must survive it."""
    _, w = owners()
    as_cloud(monkeypatch, WORKER, parent=ORCH)
    pc.claim("3.90.A", cwd=repo, me=w)
    monkeypatch.delenv(pc.PARENT_ENV)
    c2 = pc.claim("3.91.A", cwd=repo, me=w)
    assert c2["parent"] == pc.cloud_digest(ORCH) and c2["worker"] == pc.cloud_digest(WORKER)
    parsed = pc.parse_claim_message(message(repo, remote_refs(repo)["3.91.A"]))
    assert parsed["parent"] == pc.cloud_digest(ORCH)


def test_a_reclaim_keeps_what_origin_published(repo, owners, monkeypatch):
    _, w = owners()
    as_cloud(monkeypatch, WORKER)
    pc.claim("3.90.A", cwd=repo, me=w)
    as_cloud(monkeypatch, WORKER, parent=ORCH)
    c = pc.claim("3.90.A", cwd=repo, me=w)
    assert "parent" not in c and "worker" not in c


def test_child_release_of_a_step_with_no_claim_is_refused(repo, monkeypatch):
    as_cloud(monkeypatch, ORCH)
    with pytest.raises(pc.ClaimRefused, match="not on origin"):
        pc.release("3.90.A", cwd=repo, child=WORKER)


def test_child_release_refuses_when_the_claim_moved_meanwhile(repo, owners, monkeypatch):
    c = worker_claim(repo, owners, monkeypatch)
    calls = []

    def moved(top, step, sha, me, forced=False):
        calls.append(forced)
        return False, True, "lease refused"
    monkeypatch.setattr(pc, "_withdraw", moved)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    with pytest.raises(pc.ClaimRefused, match="changed on origin"):
        pc.release("3.90.A", cwd=repo, me=o, child=WORKER)
    assert calls == ["child"] and remote_refs(repo)["3.90.A"] == c["sha"]


# ---------- Thermos bug pass fixes ----------

def test_a_second_child_release_finds_the_step_already_free(repo, owners, monkeypatch, capsys):
    worker_claim(repo, owners, monkeypatch)
    refuse_deletes(repo)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    assert pc.release("3.90.A", cwd=repo, me=o, child=WORKER) == ["3.90.A"]
    assert pc.release("3.90.A", cwd=repo, me=o, child=WORKER) == []
    assert "already a released record" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["release", "--child", "--force", "3.90.A"],
    ["release", "--child", WORKER, "--force", "3.90.A"],
    ["release", "--child", WORKER, "--unpushed", "3.90.A"],
    ["release", "--child", WORKER],
])
def test_child_with_other_flags_is_a_usage_error(argv):
    with pytest.raises(SystemExit, match="usage"):
        pc.main(argv)
