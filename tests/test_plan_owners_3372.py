# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.372: orchestrator scopes are files, every open step has an owner
scope, the registry's table is generated, and `board --owner` filters.

Criteria in docs/plans/ros-alignment/3.372-orchestrator-scopes.md."""
import os
import subprocess
import sys

from tests.test_plan_claims import _git, owners, repo  # noqa: F401
import plan_claims as pc  # noqa: E402
import plan_section as ps  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCOPE = ("---\nscope: {name}\nkind: cloud\nsession: none\nhandoff: none\nslots: 0\n"
         "running: none\npaused: no\nupdated: 2026-12-10\n---\n\n# {name}\n\n## Queue\n")


def _scope(root, name, text=None):
    d = os.path.join(root, ps.SCOPES_DIR)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"{name}.md"), "w") as fh:
        fh.write(SCOPE.format(name=name) if text is None else text)


# ---------- criterion 1: every open step has an owner that is a scope ----------

def test_every_open_step_in_the_repo_has_an_owner_scope():
    assert ps.bad_owners(ROOT) == [], (
        "add `*Owner: <scope>.*` under the section's category line (3.372)")


def test_the_owner_line_is_parsed_with_and_without_overrides():
    assert ps.parse_owner("# 3.1 x\n\n*Owner: desktop.*\n") == ("desktop", {}, [])
    o = ps.parse_owner("*Owner: ros-alignment; 3.248.C missions, 3.230.D-live desktop.*")
    assert o == ("ros-alignment", {"3.248.C": "missions", "3.230.D-live": "desktop"}, [])
    assert ps.owner_of("3.248.C", o) == "missions" and ps.owner_of("3.248.B", o) == "ros-alignment"
    assert ps.parse_owner("*Owner: a; nonsense.*")[2] == ["nonsense"]
    assert ps.parse_owner("no line") == ("", {}, [])
    assert ps.parse_owner("\n" * ps.CATEGORY_LINES + "*Owner: a.*") == ("", {}, []), \
        "only the first lines are read"
    assert ps.parse_owner("# 3.1 x\r\n\r\n*Owner: a.*\r\n")[0] == "a"
    assert ps.parse_owner("*Owner: a; 3.2.D_live b.*")[1] == {"3.2.D_live": "b"}, "ids as STEP_ID_RE"


def _section(root, name, owner_line, rows):
    d = os.path.join(root, ps.DIR)
    os.makedirs(d, exist_ok=True)
    table = "\n".join(f"| {sid} | t | -- | -- | `a.py` | {state} |" for sid, state in rows)
    with open(os.path.join(d, name), "w") as fh:
        fh.write(f"# {name[:4]} t\n\n*Category: tooling.*\n\n{owner_line}\n\n## Steps\n\n"
                 "| Step | What | Needs | Waits | Touches | State |\n|---|---|---|---|---|---|\n"
                 f"{table}\n")


def test_missing_unknown_and_stray_owners_are_named(tmp_path):
    root = str(tmp_path)
    _scope(root, "alpha")
    _section(root, "3.1-a.md", "*Owner: alpha.*", [("3.1.A", "open")])
    _section(root, "3.2-b.md", "", [("3.2.A", "open"), ("3.2.B", "done")])
    _section(root, "3.3-c.md", "", [("3.3.A", "done"), ("3.3.B", "dropped")])
    _section(root, "3.4-d.md", "*Owner: beta.*", [("3.4.A", "open")])
    _section(root, "3.5-e.md", "*Owner: alpha; 3.5.Z alpha, junk.*", [("3.5.A", "open")])
    _section(root, "3.6-f.md", "*Owner: alpha; 3.6.B beta.*", [("3.6.A", "open"), ("3.6.B", "done")])
    bad = ps.bad_owners(root)
    text = "\n".join(bad)
    assert "3.1-a.md" not in text
    assert "3.2-b.md: open steps with no owner (3.2.A)" in text
    assert "3.3-c.md" not in text, "a section with nothing open needs no owner"
    assert "3.4-d.md: owner `beta` has no scope file" in text
    assert "3.5-e.md: `junk`" in text and "names 3.5.Z, which is not in its Steps table" in text
    assert "3.6-f.md: owner `beta` has no scope file" in text, "an override's scope is checked too"


# ---------- criterion 2: scope files parse ----------

def test_every_scope_file_in_the_repo_parses():
    assert ps.bad_scopes(ROOT) == []
    assert set(ps.scopes(ROOT)) >= {"ros-alignment", "body-agnostic", "physics-sim",
                                    "desktop", "missions"}


def test_a_bad_scope_header_is_named(tmp_path):
    root = str(tmp_path)
    _scope(root, "good")
    _scope(root, "nohead", "# nohead\n")
    _scope(root, "wrong", SCOPE.format(name="other").replace("kind: cloud", "kind: moon"))
    _scope(root, "short", "---\nscope: short\n---\n")
    _scope(root, "README", "about the directory\n")
    bad = "\n".join(ps.bad_scopes(root))
    assert "good.md" not in bad and "README" not in bad
    assert "nohead.md: no header" in bad
    assert "wrong.md: `scope: other` is not the file's name" in bad
    assert "wrong.md: `kind: moon`" in bad
    assert "short.md: header lacks kind" in bad


def test_the_header_and_body_split():
    head, body = ps.parse_scope(SCOPE.format(name="x") + "1. 3.1.A\n")
    assert head["scope"] == "x" and head["paused"] == "no"
    assert body.strip().endswith("1. 3.1.A")
    assert ps.parse_scope("---\nscope: x\n")[0] == {}, "an unclosed header is no header"
    assert ps.parse_scope("---\rscope: x\r---\rbody")[0] == {"scope": "x"}, "a bare CR file"


# ---------- criterion 3: the registry's table is generated ----------

def test_the_registry_table_is_current():
    with open(os.path.join(ROOT, ps.REGISTRY)) as fh:
        text = fh.read()
    assert ps.registry_text(ROOT, text) == text, (
        "run `python tools/plan_section.py scopes` after changing a scope file (3.372)")


def test_the_table_has_one_row_per_scope_file(tmp_path):
    root = str(tmp_path)
    _scope(root, "alpha")
    _scope(root, "beta")
    text = f"x\n{ps.SCOPES_START}\nold\n{ps.SCOPES_END}\ny\n"
    out = ps.registry_text(root, text)
    assert out.startswith("x\n") and out.endswith("\ny\n") and "old" not in out
    assert "| [alpha](orchestrators/alpha.md) | cloud |" in out
    assert "| [beta](orchestrators/beta.md) |" in out
    assert ps.registry_text(root, out) == out
    _scope(root, "gamma", SCOPE.format(name="gamma").replace("running: none", "running: a | b"))
    row = next(l for l in ps.registry_text(root, text).splitlines() if "[gamma]" in l)
    assert "a \\| b" in row and row.count(" | ") == 7, "a pipe in a value stays in its cell"


# ---------- criterion 4: board --owner ----------

def _own(repo, sec, line):
    p = os.path.join(repo, pc.DIR, sec)
    text = open(p).read().split("\n", 1)
    open(p, "w").write(f"{text[0]}\n\n{line}\n{text[1]}")


def test_board_by_owner_lists_only_that_scope(repo, owners):  # noqa: F811
    _own(repo, "3.90-test.md", "*Owner: alpha; 3.90.B beta.*")
    _own(repo, "3.91-other.md", "*Owner: beta.*")
    _scope(repo, "alpha")
    _scope(repo, "beta")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qam", "owners")
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")
    whole = pc.cmd_board(cwd=repo)
    alpha = pc.cmd_board(cwd=repo, owner="alpha")
    beta = pc.cmd_board(cwd=repo, owner="beta")
    rows = lambda t: sorted(l for l in t.splitlines() if l[:1] not in (" ", "("))  # noqa: E731
    ids = lambda t: {l.split()[1] for l in rows(t)}  # noqa: E731
    assert "3.90.B" in ids(beta) and "3.90.B" not in ids(alpha)
    assert ids(alpha) and all(i.startswith("3.90.") for i in ids(alpha))
    # A claim row for a step this board cannot read takes its line's override.
    assert ps.owner_of("3.90.B", ps.parse_owner("*Owner: alpha; 3.90.B beta.*")) == "beta"
    assert sorted(rows(alpha) + rows(beta)) == rows(whole)
    assert pc.cmd_board(cwd=repo, owner="gamma") == "no open steps"
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    assert "3.90.A" in pc.cmd_board(cwd=repo, owner="alpha"), "a claimed step stays"


def test_a_row_with_no_owner_is_never_hidden_silently(repo):  # noqa: F811
    _own(repo, "3.90-test.md", "*Owner: alpha.*")    # 3.91 has none
    _scope(repo, "alpha")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qam", "one owner")
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")
    alpha = pc.cmd_board(cwd=repo, owner="alpha")
    assert "row(s) with no owner" in alpha
    _own(repo, "3.91-other.md", "*Owner: ghost.*")   # a scope with no file is not hidden either
    _git(repo, "commit", "-qam", "a ghost owner")
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")
    assert "row(s) with no owner, or an owner with no scope file" in pc.cmd_board(
        cwd=repo, owner="alpha")


def test_board_refuses_an_unknown_owner():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "plan_section.py"), "board",
                        "--owner", "nobody"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode and "board --owner: one of" in r.stderr and "ros-alignment" in r.stderr


# ---------- criterion 6: nothing about who runs what changed ----------

def test_the_owners_carry_over_from_the_per_owner_lists():
    """Spot checks against ROADMAP.md at e2627c002 and the moved queues."""
    def owner(sec, step):
        f = next(f for f in os.listdir(os.path.join(ROOT, ps.DIR)) if f.startswith(sec + "-"))
        return ps.owner_of(step, ps.parse_owner(open(os.path.join(ROOT, ps.DIR, f)).read()))
    assert owner("3.248", "3.248.C") == "missions"
    assert owner("3.248", "3.248.B") == "ros-alignment"
    assert owner("3.230", "3.230.D-live") == "desktop"
    assert owner("3.81", "3.81.F") == "desktop" and owner("3.81", "3.81.D") == "ros-alignment"
    for sec in ("3.329", "3.332", "3.337", "3.347"):
        assert owner(sec, sec + ".X") == "physics-sim"
    for sec in ("3.135", "3.136", "3.137", "3.342"):
        assert owner(sec, sec + ".X") == "desktop"
    for sec in ("3.353", "3.357", "3.358", "3.363"):
        assert owner(sec, sec + ".X") == "missions"
    for sec in ("3.91", "3.260", "3.308", "3.360", "3.335", "3.361"):
        assert owner(sec, sec + ".X") == "ros-alignment"
