# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.320: the push gate's recorded pass survives another section landing
(the generated plan index is left out of the change id, and `ready` records
under it), and an `allow` reaches origin, so the gate on another host sees
it. Every origin here is a local bare repo; no test reaches the real one."""

import os
import subprocess as sp
import time
import types

import pytest

from tests.test_plan_claims import TOOLS, _git, owners, repo  # noqa: F401
from tests.test_plan_claims_origin import _out, as_host, other_machine
import plan_claims as pc  # noqa: E402
import plan_section as ps  # noqa: E402

TOOL = "".join(f"line {i}\n" for i in range(1, 11))


# ---------- criteria 1-3: the change id and the index ----------

@pytest.fixture
def plan(tmp_path, monkeypatch):
    """A bare origin whose dev holds section 3.1, the generated index (with
    the real repo's `merge=union` attribute) and tool.py; `clone(name)`
    gives another checkout of it. The gate's records live in tmp_path."""
    for k in set(os.environ) - set(ps.scrubbed_env()):
        monkeypatch.delenv(k)                 # repo-local GIT_* only (2026-10-09)
    # The tests' own bare `git rebase` commits too: an identity of their own,
    # never the host's (the board's bench checkout has none; 3.385.E fix11).
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@t")
    records = tmp_path / "gate"
    records.mkdir()
    monkeypatch.setattr(ps, "gate_dir", lambda: str(records))
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "dev", str(bare))
    seed = tmp_path / "seed"
    (seed / ps.DIR).mkdir(parents=True)
    (seed / ".gitattributes").write_text(open(os.path.join(os.path.dirname(TOOLS),
                                                           ".gitattributes")).read())
    (seed / ps.DIR / "3.1-first.md").write_text("# 3.1 First\n")
    (seed / "tool.py").write_text(TOOL)
    ps.write_index(str(seed))
    _git(seed.parent, "init", "-q", "-b", "dev", str(seed))
    _git(seed, "add", "-A")
    _git(seed, "commit", "-qm", "base")
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "-q", "origin", "dev")

    def clone(name):
        path = tmp_path / name
        _git(tmp_path, "clone", "-q", "-b", "dev", str(bare), str(path))
        return path

    return types.SimpleNamespace(clone=clone, records=records)


def _section(path, num, slug, code=None):
    """A section's reserved commit (its file and index row), plus a code edit."""
    (path / ps.DIR / f"{num}-{slug}.md").write_text(f"# {num} {slug}\n")
    ps.write_index(str(path))
    if code:
        name, text = code
        (path / name).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", f"{num}")


def _land(plan, num, slug, code=None):
    """Another session lands a section on dev."""
    other = plan.clone(f"lands-{num}")
    _section(other, num, slug, code)
    _git(other, "push", "-q", "origin", "dev")


def _gate(monkeypatch, path):
    """Run the real gate on HEAD against origin's dev; the claim check and
    the tier are stubbed. Returns the tiers that ran ([] = the pass was found)."""
    monkeypatch.chdir(path)
    _git(path, "fetch", "-q", "origin")
    ran = []
    monkeypatch.setattr(ps, "run_tests", lambda root, full, files=(): ran.append(full) or True)
    monkeypatch.setattr(ps, "_claims", lambda: types.SimpleNamespace(
        push_refusals=lambda *a, **k: []))
    ps.cmd_gate(_out(path, "rev-parse", "origin/dev"), _out(path, "rev-parse", "HEAD"))
    return ran


def _ready(monkeypatch, path):
    monkeypatch.chdir(path)
    monkeypatch.setattr(ps, "run_tests", lambda root, full, files=(): True)
    ps.cmd_ready()


def test_criterion_1_ready_s_pass_survives_another_section_landing(plan, monkeypatch):
    mine = plan.clone("mine")
    _git(mine, "checkout", "-qb", "plan/3.3-mine")
    _section(mine, "3.3", "mine", ("tool.py", TOOL.replace("line 8\n", "line 8, mine\n")))
    _ready(monkeypatch, mine)
    _land(plan, "3.2", "theirs", ("other.py", "x = 1\n"))     # its row lands next to ours
    _git(mine, "fetch", "-q", "origin")
    before = _out(mine, "rev-parse", "HEAD")
    r = sp.run(["git", "rebase", "-q", "origin/dev"], cwd=mine, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr                         # a clean rebase: no conflict
    assert _out(mine, "rev-parse", "HEAD") != before
    assert _out(mine, "status", "--porcelain") == ""           # nothing regenerated
    assert ps.index_fresh_at(str(mine), "HEAD")
    assert _gate(monkeypatch, mine) == []                      # the pass was found: no tier


def test_criterion_1_the_gate_s_own_pass_survives_too_and_red_before(plan, monkeypatch):
    """The gate records the change id itself; with the index in the id (as
    before 3.320) the same rebase lost it."""
    mine = plan.clone("mine")
    _git(mine, "checkout", "-qb", "plan/3.3-mine")
    _section(mine, "3.3", "mine", ("tool.py", TOOL.replace("line 8\n", "line 8, mine\n")))
    assert _gate(monkeypatch, mine) == [False]                 # ran once, recorded
    old_cid = ps.diff_id(ps.tree_diff(str(mine), "origin/dev", "HEAD", exclude=()))
    _land(plan, "3.2", "theirs")
    _git(mine, "fetch", "-q", "origin")
    _git(mine, "rebase", "-q", "origin/dev")
    assert _gate(monkeypatch, mine) == []
    assert ps.diff_id(ps.tree_diff(str(mine), "origin/dev", "HEAD", exclude=())) != old_cid


def test_criterion_2_a_rebase_that_changes_the_code_diff_reruns_the_tier(plan, monkeypatch):
    mine = plan.clone("mine")
    _git(mine, "checkout", "-qb", "plan/3.3-mine")
    _section(mine, "3.3", "mine", ("tool.py", TOOL.replace("line 8\n", "line 8, mine\n")))
    _ready(monkeypatch, mine)
    # Theirs edits line 5: no conflict, but inside our hunk's context.
    _land(plan, "3.2", "theirs", ("tool.py", TOOL.replace("line 5\n", "line 5, theirs\n")))
    _git(mine, "fetch", "-q", "origin")
    _git(mine, "rebase", "-q", "origin/dev")
    assert _gate(monkeypatch, mine) == [False]                 # not found: the tier ran


def test_criterion_3_a_stale_index_refuses_a_reused_pass_and_index_fixes_it(plan, monkeypatch):
    """A union merge can leave rows out of order (a higher number landed
    first): the reused pass is refused until `index` is committed, and that
    commit (the index alone) keeps the change id."""
    mine = plan.clone("mine")
    _git(mine, "checkout", "-qb", "plan/3.2-mine")
    _section(mine, "3.2", "mine", ("tool.py", TOOL.replace("line 8\n", "line 8, mine\n")))
    _ready(monkeypatch, mine)
    _land(plan, "3.3", "theirs")
    _git(mine, "fetch", "-q", "origin")
    _git(mine, "rebase", "-q", "origin/dev")
    assert not ps.index_fresh_at(str(mine), "HEAD")
    with pytest.raises(SystemExit, match="plan_section.py index"):
        _gate(monkeypatch, mine)
    ps.write_index(str(mine))
    _git(mine, "commit", "-qam", "index")
    assert _gate(monkeypatch, mine) == []


def test_criterion_3_a_dropped_row_is_stale(plan):
    mine = plan.clone("mine")
    _section(mine, "3.2", "mine")
    idx = mine / ps.INDEX
    idx.write_text("".join(l for l in idx.read_text().splitlines(True) if "[3.1]" not in l))
    _git(mine, "commit", "-qam", "drop a row")
    assert ps.index_fresh_at(str(mine), "HEAD~1") and not ps.index_fresh_at(str(mine), "HEAD")


def test_the_index_read_from_a_commit_matches_the_working_tree():
    root = os.path.dirname(TOOLS)
    head = sp.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    assert ps.sections_at(root, head) == ps.sections(root) or sp.run(
        ["git", "status", "--porcelain", "--", ps.DIR], cwd=root, capture_output=True, text=True).stdout


def test_the_index_alone_has_no_change_id(plan):
    mine = plan.clone("mine")
    ps.write_index(str(mine))
    (mine / ps.INDEX).write_text((mine / ps.INDEX).read_text() + "\n")
    _git(mine, "commit", "-qam", "index only")
    assert ps.change_id("HEAD~1", "HEAD", str(mine)) == ""
    assert ps.commit_diff_id("HEAD", str(mine)) == ""


# ---------- criteria 4-6: an allow reaches origin ----------

def _work(repo, path):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "a") as fh:
        fh.write("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"edit {path}")


def test_criterion_4_an_allow_on_one_host_is_seen_by_the_gate_on_another(repo, owners, tmp_path):
    _, a = owners()
    with as_host("h-desk"):
        a = dict(a, host="h-desk", session="s-aaaaaaaa")
        pc.claim("3.90.A", cwd=repo, me=a)
    far = other_machine(repo, tmp_path)
    with as_host("h-cloud"):
        b = {"pid": 4242, "start": "x", "session": "s-bbbbbbbb", "host": "h-cloud"}
        c = {"pid": 4343, "start": "y", "session": "s-cccccccc", "host": "h-cloud"}
        base = _out(far, "rev-parse", "HEAD")
        _work(far, "brain/a.py")
        head = _out(far, "rev-parse", "HEAD")
        refused = pc.push_refusals(base, head, cwd=far, me=b)
        assert any("inside step 3.90.A" in x for x in refused)          # red before the allow
    with as_host("h-desk"):
        out = pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")       # the user, on the desktop
        assert "warning" not in out
    with as_host("h-cloud"):
        assert pc.push_refusals(base, head, cwd=far, me=b) == []        # seen from origin
        assert any("inside step 3.90.A" in x for x in pc.push_refusals(base, head, cwd=far, me=c))
        assert not os.path.isdir(os.path.join(pc.repo(far)[1], "plan-claims")) or \
            "3.90.A" not in [x["step"] for x in pc.read_claims(pc.repo(far)[1])]


def test_criterion_4_an_allow_can_be_made_from_the_host_without_the_claim(repo, owners, tmp_path):
    """A claim held on the desktop, allowed from a cloud clone (origin only)."""
    _, a = owners()
    with as_host("h-desk"):
        pc.claim("3.90.A", cwd=repo, me=dict(a, host="h-desk", session="s-aaaaaaaa"))
    far = other_machine(repo, tmp_path)
    with as_host("h-cloud"):
        out = pc.allow("3.90.A", cwd=far, session="s-bbbbbbbb")
        assert [x["session"] for x in out["allowed"]] == ["s-bbbbbbbb"]
    remote, err = pc.remote_claims(repo)
    assert not err and remote[0]["allowed"] == [{"session": "s-bbbbbbbb"}]


def test_criterion_5_the_holder_keeps_its_claim_after_the_allow(repo, owners):
    _, a = owners()
    a = dict(a, session="s-aaaaaaaa")
    held = pc.claim("3.90.A", cwd=repo, me=a)
    base = _out(repo, "rev-parse", "HEAD")
    _work(repo, "brain/a.py")
    head = _out(repo, "rev-parse", "HEAD")
    assert pc.push_refusals(base, head, cwd=repo, me=a) == []
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    remote, _ = pc.remote_claims(repo)
    assert remote[0]["sha"] != held["sha"]                             # origin's commit replaced
    assert pc.read_claims(pc.repo(repo)[1])[0]["sha"] == remote[0]["sha"]   # the file follows
    assert pc.push_refusals(base, head, cwd=repo, me=a) == []
    # A local file still naming the old sha (the holder on another host) is still the holder's.
    assert pc.on_origin({**held, "sha": held["sha"]}, remote)
    assert not pc.on_origin({**held, "session": "s-ffffffff"}, remote)
    assert pc.release("3.90.A", cwd=repo, me=a) == ["3.90.A"]
    assert pc.remote_claims(repo)[0] == []


def test_criterion_6_a_second_allow_keeps_the_first_and_the_message_round_trips(repo, owners):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=dict(a, session="s-aaaaaaaa"))
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    sha1 = pc.remote_claims(repo)[0][0]["sha"]
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")                 # again: nothing pushed
    assert pc.remote_claims(repo)[0][0]["sha"] == sha1
    pc.allow("3.90.A", cwd=repo, session="s-cccccccc")
    r = pc.remote_claims(repo)[0][0]
    assert r["allowed"] == [{"session": "s-bbbbbbbb"}, {"session": "s-cccccccc"}]
    assert r["session"] == "s-aaaaaaaa" and r["step"] == "3.90.A"     # the claim itself kept


def test_criterion_6_old_readers_and_claims_without_allowed(repo, owners):
    msg = pc.claim_message({"step": "3.90.A", "section": "3.90", "title": "t", "session": "s-aaaaaaaa",
                            "worktree": "/x/wt", "branch": "b", "host": "h", "pid": 1, "start": "s",
                            "at": "now", "allowed": [{"session": "s-bbbbbbbb"},
                                                     {"session": "", "host": "h-1", "pid": 7,
                                                      "start": "Thu Jan  1 00:00:00 1970"},
                                                     {"session": "raw-uuid-not-a-digest"}]})
    assert "raw-uuid" not in msg                                       # never published
    c = pc.parse_claim_message(msg)
    assert c["allowed"] == [{"session": "s-bbbbbbbb"},
                            {"session": "", "host": "h-1", "pid": 7, "start": "Thu Jan  1 00:00:00 1970"}]
    # A pre-3.320 reader: only its MSG_KEYS, so the claim reads as before.
    old = {}
    for line in msg.split("\n")[1:]:
        k, sep, v = line.partition(": ")
        if sep and k in pc.MSG_KEYS:
            old[k] = v
    assert old["step"] == "3.90.A" and old["session"] == "s-aaaaaaaa"
    plain = pc.claim_message({k: "v" for k in pc.MSG_KEYS})
    assert "allowed" not in plain and "allowed" not in pc.parse_claim_message(plain)


def test_criterion_6_origin_unreachable_writes_the_local_file_and_warns(repo, owners, monkeypatch,
                                                                       capsys):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    monkeypatch.setattr(pc, "remote_claims", lambda top, *k, **kw: ([], "no network"))
    out = pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    assert "another host will not see it" in out["warning"]
    assert any(x.get("session") == "s-bbbbbbbb"
               for x in pc.read_claims(pc.repo(repo)[1])[0]["allowed"])
    monkeypatch.chdir(repo)
    pc.main(["allow", "3.90.A", "--session", "s-cccccccc"])           # the CLI, unchanged
    assert "WARNING" in capsys.readouterr().err


def test_an_allow_on_a_claim_nobody_holds_is_refused(repo):
    with pytest.raises(SystemExit, match="no claim on 3.90.A"):
        pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")


# ---------- review fixes ----------

def test_review_allow_never_rewrites_a_claim_whose_holder_cannot_be_read(repo, owners, monkeypatch):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=dict(a, session="s-aaaaaaaa"))
    real = pc.remote_claims
    sha = real(repo)[0][0]["sha"]

    def blank(top, *k, **kw):
        cs, err = real(top, *k, **kw)
        return [{"step": c["step"], "section": c["section"], "sha": c["sha"], "host": "?"}
                for c in cs], "could not read the holder of 3.90.A"
    monkeypatch.setattr(pc, "remote_claims", blank)
    with pytest.raises(SystemExit, match="could not be read"):
        pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    assert real(repo)[0][0]["sha"] == sha


def test_review_an_allow_keeps_the_claim_s_age(repo, owners):
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=dict(a, session="s-aaaaaaaa"))
    before = pc.remote_claims(repo)[0][0]["committed"]
    time.sleep(1.1)
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    after = pc.remote_claims(repo)[0][0]
    assert after["committed"] == before and after["allowed"]


def test_review_release_wins_a_race_with_an_allow(repo, owners, monkeypatch):
    """release read sha S1; an allow (another host) moved the ref to S2 meanwhile."""
    _, a = owners()
    a = dict(a, session="s-aaaaaaaa")
    pc.claim("3.90.A", cwd=repo, me=a)
    real = pc.remote_claims
    stale = real(repo)
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    calls = []

    def first_stale(top, *k, **kw):
        calls.append(1)
        return stale if len(calls) == 1 else real(top, *k, **kw)
    monkeypatch.setattr(pc, "remote_claims", first_stale)
    assert pc.release("3.90.A", cwd=repo, me=a) == ["3.90.A"]
    monkeypatch.setattr(pc, "remote_claims", real)
    assert real(repo)[0] == []                                         # really gone on origin


def test_review_claim_again_after_a_far_allow_keeps_the_local_allows(repo, owners, tmp_path):
    _, a = owners()
    a = dict(a, session="s-aaaaaaaa")
    pc.claim("3.90.A", cwd=repo, me=a)
    pc.allow("3.90.A", cwd=repo, session="s-bbbbbbbb")
    far = other_machine(repo, tmp_path)
    with as_host("h-far"):
        pc.allow("3.90.A", cwd=far, session="s-cccccccc")
    c = pc.claim("3.90.A", cwd=repo, me=a)
    assert {x["session"] for x in c["allowed"]} == {"s-bbbbbbbb", "s-cccccccc"}
    assert c["sha"] == pc.remote_claims(repo)[0][0]["sha"]


def test_review_a_review_recorded_before_3320_still_counts(plan, monkeypatch):
    mine = plan.clone("mine")
    monkeypatch.chdir(mine)
    _section(mine, "3.2", "mine", ("tool.py", TOOL + "more\n"))
    old_id = ps.diff_id(ps.tree_diff(str(mine), "HEAD", exclude=()))
    with open(os.path.join(ps.gate_dir(), f"review-{old_id}"), "w") as fh:
        fh.write("code-review then x\n")
    assert ps.review_warnings("HEAD~1", "HEAD", str(mine)) == []
