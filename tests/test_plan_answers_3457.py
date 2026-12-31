# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.457: what the plan tool answers. `ready --help` runs nothing, and a
`release` that freed nothing says so and exits other than 0.

`cmd_ready` is always stubbed: no test here may start a real `ready`. Every
origin is a local bare repo."""

import pytest

from tests.test_plan_claims import owners, repo  # noqa: F401
from tests.test_plan_claims_3323 import ORCH, WORKER, as_cloud, worker_claim
from tests.test_plan_claims_3179b import refuse_deletes
import plan_claims as pc  # noqa: E402
import plan_section as ps  # noqa: E402


def code(argv, main=ps.main) -> int:
    """The exit status the command line would give."""
    try:
        main(argv)
    except SystemExit as e:
        if e.code is None:
            return 0
        return e.code if isinstance(e.code, int) else 1
    return 0


@pytest.fixture
def ran(monkeypatch):
    calls = []
    monkeypatch.setattr(ps, "cmd_ready", lambda full=False: calls.append(full))
    monkeypatch.setattr(ps, "run_tests", lambda *a, **k: pytest.fail("a test run started"))
    return calls


@pytest.mark.parametrize("argv", [["ready", "--help"], ["ready", "--full", "--help"]])
def test_ready_help_prints_the_usage_and_runs_nothing(ran, capsys, argv):
    assert code(argv) == 0
    assert ran == []
    assert "plan_section.py ready [--full]" in capsys.readouterr().out


@pytest.mark.parametrize("args", [["--bogus"], ["-x"], ["full"], ["--full", "--bogus"],
                                  ["--full", "--full"], ["--bogus", "--full"],
                                  ["--bogus", "--help"], [""]])
def test_ready_with_an_unknown_argument_runs_nothing(ran, args):
    with pytest.raises(SystemExit) as e:
        ps.main(["ready", *args])
    assert e.value.code not in (0, None)
    assert "plan_section.py ready [--full]" in str(e.value.code)
    assert ran == []


@pytest.mark.parametrize("args, full", [([], False), (["--full"], True)])
def test_ready_and_ready_full_run_as_before(ran, args, full):
    assert code(["ready", *args]) == 0
    assert ran == [full]


@pytest.fixture
def mine(repo, owners, monkeypatch):
    """This process is one claim session, in the scratch checkout."""
    _, a = owners()
    monkeypatch.setattr(pc, "owner", lambda procs=None: a)
    monkeypatch.chdir(repo)
    return a


@pytest.mark.parametrize("main", [ps.main, pc.main], ids=["plan_section", "plan_claims"])
@pytest.mark.parametrize("flags", [[], ["--force"], ["--unpushed"]])
def test_release_of_a_step_nobody_holds_names_it_and_fails(mine, capsys, main, flags):
    with pytest.raises(SystemExit) as e:
        main(["release", *flags, "3.90.A"])
    assert e.value.code not in (0, None)
    assert "released nothing" in str(e.value.code) and "3.90.A" in str(e.value.code)
    assert capsys.readouterr().out == ""


def test_a_second_release_of_the_same_step_fails(mine, repo, capsys):
    pc.claim("3.90.A", cwd=repo, me=mine)
    assert code(["release", "3.90.A"]) == 0
    assert "released 3.90.A" in capsys.readouterr().out
    assert code(["release", "3.90.A"]) != 0


def test_a_second_release_fails_where_origin_refuses_deletes(mine, repo, capsys):
    refuse_deletes(repo)
    pc.claim("3.90.A", cwd=repo, me=mine)
    assert code(["release", "3.90.A"]) == 0
    capsys.readouterr()
    assert code(["release", "3.90.A"]) != 0


def test_bare_release_with_nothing_held_exits_zero(mine, capsys):
    assert code(["release"]) == 0
    assert capsys.readouterr().out == "released nothing\n"


def test_child_retry_on_a_released_record_stays_zero(repo, owners, monkeypatch, capsys):
    refuse_deletes(repo)
    worker_claim(repo, owners, monkeypatch)
    _, o = owners()
    as_cloud(monkeypatch, ORCH)
    monkeypatch.setattr(pc, "owner", lambda procs=None: o)
    monkeypatch.chdir(repo)
    argv = ["release", "--child", WORKER, "3.90.A"]
    assert code(argv) == 0
    capsys.readouterr()
    assert code(argv) == 0
    out = capsys.readouterr()
    assert "nothing to do" in out.err and out.out == "released nothing\n"
