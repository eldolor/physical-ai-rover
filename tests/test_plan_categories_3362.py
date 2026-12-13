# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.362: every plan section names one category, the index groups by it,
`board --category` filters by it, and `new` writes it.

Criteria in docs/plans/ros-alignment/3.362-plan-categories.md."""
import os
import subprocess
import sys

import pytest

from tests.test_plan_claims import _git, owners, repo  # noqa: F401
from tests.test_plan_gate_3320 import plan  # noqa: F401
import plan_claims as pc  # noqa: E402
import plan_section as ps  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------- criterion 1: every section names one agreed category ----------

def test_every_section_names_an_agreed_category():
    assert ps.bad_categories(ROOT) == [], (
        "add `*Category: <name>.*` under the section's index line (3.362)")


def test_the_category_line_is_parsed_with_and_without_a_second_name():
    assert ps.parse_category("# 3.1 x\n\n*i*\n\n*Category: safety.*\n") == ("safety", "")
    assert ps.parse_category("*Category: safety; also rover.*") == ("safety", "rover")
    assert ps.parse_category("# 3.1 x\n\nno line\n") == ("", "")
    late = "\n" * ps.CATEGORY_LINES + "*Category: safety.*\n"
    assert ps.parse_category(late) == ("", ""), "only the first lines are read"
    for nl in ("\r\n", "\r"):
        assert ps.parse_category(f"# 3.1 x{nl}{nl}*Category: twin.*{nl}") == ("twin", "")


def test_the_tree_and_a_commit_read_the_same_category(tmp_path):
    """index (the tree) and the gate (a blob) parse a CR file alike."""
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        os.environ.pop(k, None)
    d = tmp_path / ps.DIR
    d.mkdir(parents=True)
    (d / "3.1-a.md").write_bytes("# 3.1 \u00e9\r\r*Category: rover.*\r".encode())
    _git(tmp_path, "init", "-q", "-b", "dev")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "a")
    assert ps.categories(str(tmp_path)) == ps.categories_at(str(tmp_path), "HEAD") == {
        "3.1-a.md": "rover"}


def test_a_missing_or_unknown_category_is_named(tmp_path):
    d = tmp_path / ps.DIR
    d.mkdir(parents=True)
    (d / "3.1-a.md").write_text("# 3.1 a\n\n*Category: safety.*\n")
    (d / "3.2-b.md").write_text("# 3.2 b\n\nnothing\n")
    (d / "3.3-c.md").write_text("# 3.3 c\n\n*Category: hats.*\n")
    (d / "3.4-d.md").write_text("# 3.4 d\n\n*Category: safety; also hats.*\n")
    (d / "README.md").write_text("not a section\n")
    bad = ps.bad_categories(str(tmp_path))
    assert len(bad) == 3
    assert bad[0].startswith("3.2-b.md: no `*Category")
    assert bad[1].startswith("3.3-c.md: `hats`") and bad[2].startswith("3.4-d.md: `hats`")


# ---------- criterion 2: the grouped index ----------

def test_the_grouped_index_lists_every_section_once_under_its_category():
    index = open(os.path.join(ROOT, ps.INDEX)).read()
    grouped = index.split(ps.CATEGORIES_START, 1)[1].split(ps.CATEGORIES_END, 1)[0]
    numbered = index.split(ps.SECTIONS_START, 1)[1].split(ps.SECTIONS_END, 1)[0]
    cats = ps.categories(ROOT)
    under, current = {}, None
    for line in grouped.splitlines():
        if line.startswith("### `"):
            current = line.split("`")[1]
        elif line.startswith("| ["):
            f = line.split("](", 1)[1].split(")", 1)[0]
            assert f not in under, f"{f} listed twice"
            under[f] = current
    assert under == cats, "each section under its own primary category"
    assert sorted(l for l in grouped.splitlines() if l.startswith("| [")) == \
        sorted(l for l in numbered.splitlines() if l.startswith("| ["))
    assert "uncategorised" not in grouped


def test_an_uncategorised_section_still_appears_in_the_index(tmp_path):
    d = tmp_path / ps.DIR
    d.mkdir(parents=True)
    (d / "3.1-a.md").write_text("# 3.1 a\n\n*Category: rover.*\n")
    (d / "3.2-b.md").write_text("# 3.2 b\n")
    text = ps.render_index(ps.sections(str(tmp_path)), ps.categories(str(tmp_path)))
    grouped = text.split(ps.CATEGORIES_START, 1)[1]
    assert grouped.index("### `rover`:") < grouped.index("[3.1](3.1-a.md)")
    assert grouped.index("### `uncategorised`") < grouped.index("[3.2](3.2-b.md)")


def test_the_gate_sees_a_category_change_in_a_commit(tmp_path):
    """index_fresh_at reads the categories of the commit, not the tree."""
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        os.environ.pop(k, None)
    d = tmp_path / ps.DIR
    d.mkdir(parents=True)
    (d / "3.1-a.md").write_text("# 3.1 a\n\n*Category: rover.*\n")
    ps.write_index(str(tmp_path))
    _git(tmp_path, "init", "-q", "-b", "dev")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "a")
    assert ps.index_fresh_at(str(tmp_path), "HEAD")
    (d / "3.1-a.md").write_text("# 3.1 a\n\n*Category: twin.*\n")
    _git(tmp_path, "commit", "-qam", "recategorised, index not regenerated")
    assert not ps.index_fresh_at(str(tmp_path), "HEAD")


# ---------- criterion 3: board --category ----------

def _categorise(repo, sec, name):
    p = os.path.join(repo, pc.DIR, sec)
    text = open(p).read().split("\n", 1)
    open(p, "w").write(f"{text[0]}\n\n*Category: {name}.*\n{text[1]}")


def test_board_by_category_lists_only_that_category(repo, owners):  # noqa: F811
    _categorise(repo, "3.90-test.md", "safety")
    _categorise(repo, "3.91-other.md", "twin")
    _git(repo, "commit", "-qam", "categories")
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")
    whole = pc.cmd_board(cwd=repo)
    safety = pc.cmd_board(cwd=repo, category="safety")
    twin = pc.cmd_board(cwd=repo, category="twin")
    rows = lambda t: sorted(l for l in t.splitlines() if l[:1] != " ")  # noqa: E731
    ids = lambda t: {l.split()[1] for l in rows(t)}  # noqa: E731
    assert ids(safety) == {i for i in ids(whole) if i.startswith("3.90.")} != set()
    assert ids(twin) == {i for i in ids(whole) if i.startswith("3.91.")} != set()
    assert sorted(rows(safety) + rows(twin)) == rows(whole)
    assert pc.cmd_board(cwd=repo, category="rover") == "no open steps"
    assert pc.cmd_board(cwd=repo, category="uncategorised") == "no open steps"
    _, a = owners()
    pc.claim("3.90.A", cwd=repo, me=a)
    assert "3.90.A" in pc.cmd_board(cwd=repo, category="safety"), "a claimed step stays"


def test_board_refuses_an_unknown_category():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "plan_section.py"), "board",
                        "--category", "hats"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode and "board --category: one of safety" in r.stderr


# ---------- criterion 5: new ----------

def test_new_refuses_an_unknown_category_before_reserving(monkeypatch):
    def no_git(*a, **k):
        raise AssertionError("nothing may be reserved")
    monkeypatch.setattr(ps, "git", no_git)
    monkeypatch.setattr(ps, "top", no_git)
    with pytest.raises(SystemExit, match="`hats` is not a category"):
        ps.cmd_new("x", "X", "hats")


def test_the_categories_are_the_agreed_thirteen():
    assert list(ps.CATEGORIES) == [
        "safety", "body", "explore", "find", "perception", "maps", "ros", "simulator",
        "body-agnostic", "twin", "jetson", "rover", "tooling"]


# ---------- the index under `merge=union` (3.319, 3.320) ----------

def test_two_sections_landing_in_categories_rebase_to_a_fresh_index(plan, monkeypatch):  # noqa: F811
    """With the categories already on dev, two sessions each add a row under
    a different heading, the lower number landing first (the common case;
    a higher number landing first misorders rows in BOTH tables, 3.319, and
    `ready` regenerates). No line holds a count, so the rebase is clean and
    the index is what `index` writes."""
    from tests.test_plan_gate_3320 import _out
    import subprocess as sp

    def section(path, num, slug, cat, push=False):
        (path / ps.DIR / f"{num}-{slug}.md").write_text(f"# {num} {slug}\n\n*Category: {cat}.*\n")
        ps.write_index(str(path))
        _git(path, "add", "-A")
        _git(path, "commit", "-qm", num)
        if push:
            _git(path, "push", "-q", "origin", "dev")

    setup = plan.clone("setup")
    section(setup, "3.1", "first", "safety")
    section(setup, "3.5", "five", "twin", push=True)
    mine = plan.clone("mine")
    section(mine, "3.7", "mine", "twin")
    section(plan.clone("other"), "3.6", "theirs", "safety", push=True)
    _git(mine, "fetch", "-q", "origin")
    r = sp.run(["git", "rebase", "-q", "origin/dev"], cwd=mine, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert _out(mine, "status", "--porcelain") == ""
    assert ps.index_fresh_at(str(mine), "HEAD"), (mine / ps.INDEX).read_text()


def test_a_section_with_no_category_is_never_hidden_silently(repo):  # noqa: F811
    _categorise(repo, "3.90-test.md", "safety")      # 3.91 keeps no category
    _git(repo, "commit", "-qam", "one category")
    _git(repo, "push", "-q", "origin", "dev")
    _git(repo, "fetch", "-q", "origin")
    ids = lambda t: {l.split()[1] for l in t.splitlines()  # noqa: E731
                     if l[:1] not in (" ", "(")}
    safety = pc.cmd_board(cwd=repo, category="safety")
    assert ids(safety) and all(i.startswith("3.90.") for i in ids(safety))
    assert "row(s) with no category: board --category uncategorised" in safety
    rest = pc.cmd_board(cwd=repo, category="uncategorised")
    assert ids(rest) and all(i.startswith("3.91.") for i in ids(rest))
    assert "no category:" not in rest
