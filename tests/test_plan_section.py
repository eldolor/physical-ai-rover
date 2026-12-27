# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/plan_section.py -- the parallel-sessions tooling
(docs/guides/PARALLEL-SESSIONS.md)."""

import os
import sys
import time
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import plan_section as ps  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_every_section_has_a_file_and_the_index_is_fresh():
    secs = ps.sections(ROOT)
    nums = [n for n, _, _ in secs]
    assert len(nums) == len(set(nums)), "duplicate section numbers"
    index = open(os.path.join(ROOT, ps.INDEX)).read()
    for n, _, f in secs:
        assert f"[{n}]({f})" in index, f"{f} missing from the index: run plan_section.py index"


def test_the_main_plan_no_longer_holds_sections():
    text = open(os.path.join(ROOT, ps.PLAN)).read()
    assert not any(ps.HEAD_RE.match(l) for l in text.split("\n"))


def test_resources_never_collide_between_sections():
    seen = {}
    for minor in range(1, 100):
        r = ps.resources(f"3.{minor}")
        for k in ("PICAR_ROBOT_PORT", "PICAR_BRIDGE_PORT", "ROS_DOMAIN_ID", "PICAR_ROS_CONTAINER"):
            key = (k, r[k])
            assert key not in seen, f"3.{minor} and {seen[key]} share {k}"
            seen[key] = f"3.{minor}"
        assert r["ROS_IMAGE"] != "vision-picar-ros:latest"
        assert r["ROS_DOMAIN_ID"] not in (0, 73, 74) and r["ROS_DOMAIN_ID"] <= 101
        assert r["PICAR_ROBOT_PORT"] >= 9000


def test_slugs_are_file_safe():
    assert ps.slugify("The stop distance follows `speed` (2026-10-07): less room") \
        == "the-stop-distance-follows-speed-less"


def test_the_push_gate_skips_the_suite_only_for_docs():
    """A docs-only push runs the spec lint; anything that touches code,
    tests or config runs the fast tier (user, 2026-10-09)."""
    assert ps.docs_only(["docs/guides/INTRODUCTION.md", "CLAUDE.md"])
    assert ps.docs_only(["docs-review/REPORT.md"])
    assert not ps.docs_only([])
    assert not ps.docs_only(["docs/guides/INTRODUCTION.md", "robot/safety.py"])
    assert not ps.docs_only(["config/robot.yaml"])
    assert not ps.docs_only(["tests/test_ui.py"])


def test_the_fast_tier_leaves_out_only_the_slow_files():
    """The browser, live-stack and sweep files go to the nightly run; the
    quick safety, contract and failsafe files must stay in the tier, and
    every file named as slow must exist (a rename would otherwise quietly
    put it back in the push gate's tier)."""
    import fnmatch
    ignored = [a.split("=", 1)[1] for a in ps.SLOW_TESTS]
    tests = sorted(os.listdir(os.path.join(os.path.dirname(__file__))))
    left_out = {t for t in tests for g in ignored if fnmatch.fnmatch(f"tests/{t}", g)}
    assert {"test_ui.py", "test_slam_live.py", "test_arrival.py"} <= left_out
    for kept in ("test_robot_contract.py", "test_world_contract.py",
                 "test_failsafes.py", "test_depth_veto.py", "test_pivot_safety.py",
                 "test_authority.py", "test_spec_lint.py", "test_ros_containment.py"):
        assert kept not in left_out
    assert set(ps.SLOW_FILES) <= set(tests)


def test_the_fast_tier_runs_on_half_the_cores_by_default(monkeypatch, capsys):
    """3.121: xdist workers are half the usable cores, fewer by
    `PICAR_TEST_WORKERS`, never more; each file whole on one worker."""
    monkeypatch.delenv("PICAR_TEST_WORKERS", raising=False)
    monkeypatch.delenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", raising=False)
    monkeypatch.setattr(ps, "usable_cores", lambda: 12)
    monkeypatch.setattr(ps, "xdist_starts", lambda py, root, load: True)
    assert ps.worker_count() == 6
    assert ps.parallel_args(sys.executable, ROOT) == ["-n", "6", "--dist", "loadfile"]
    monkeypatch.setenv("PICAR_TEST_WORKERS", "3")
    assert ps.parallel_args(sys.executable, ROOT) == ["-n", "3", "--dist", "loadfile"]
    monkeypatch.setenv("PICAR_TEST_WORKERS", "24")
    assert ps.worker_count() == 6 and "over half" in capsys.readouterr().out
    monkeypatch.setenv("PICAR_TEST_WORKERS", "x")
    assert ps.worker_count() == 6 and "not a number" in capsys.readouterr().out
    monkeypatch.setenv("PICAR_TEST_WORKERS", "")
    assert ps.worker_count() == 6 and capsys.readouterr().out == ""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    assert ps.parallel_args(sys.executable, ROOT)[:2] == ["-p", "xdist.plugin"]


def test_one_worker_or_no_xdist_runs_serially(monkeypatch, capsys):
    monkeypatch.setattr(ps, "usable_cores", lambda: 12)
    monkeypatch.setenv("PICAR_TEST_WORKERS", "1")
    assert ps.parallel_args(sys.executable, ROOT) == []
    monkeypatch.setenv("PICAR_TEST_WORKERS", "4")
    assert ps.parallel_args("/bin/false", ROOT) == []      # an interpreter that cannot
    assert "runs serially" in capsys.readouterr().out
    # The real check, in this venv: pytest starts one worker if xdist is
    # installed, and says no -- never raises -- if it is not.
    import importlib.util
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    assert ps.xdist_starts(sys.executable, ROOT, []) == bool(importlib.util.find_spec("xdist"))


def test_the_core_count_without_an_affinity_call(monkeypatch):
    """macOS has no `sched_getaffinity`: the host's count, or 2 without one."""
    monkeypatch.delattr(ps.os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(ps.os, "cpu_count", lambda: 10)
    assert ps.usable_cores() <= 10
    monkeypatch.setattr(ps.os, "cpu_count", lambda: None)
    assert 1 <= ps.usable_cores() <= 2


def _no_desktop_lock(monkeypatch, held):
    """Record the desktop lock's modes instead of taking it (3.128)."""
    import contextlib
    import desktop_lock

    @contextlib.contextmanager
    def fake(mode, why="", wait=True, queue=True, **_):   # 3.403: priority, default
        held.append(mode if queue else f"{mode}, unqueued")
        yield mode

    @contextlib.contextmanager
    def slot(why="", out=None, poll_s=1.0):         # 3.326's suite slot
        held.append("slot")
        yield "4242"
    monkeypatch.setattr(desktop_lock, "held", fake)
    monkeypatch.setattr(desktop_lock, "suite_slot", slot)
    # 3.326's own scope: tests read the pytest command line as it was.
    monkeypatch.setattr(desktop_lock, "_SCOPE", [False])
    # 3.255's up-front exclusive check reads the real lock: a file of its
    # own, so `ready`'s shared hold over this suite is not a parent's.
    import tempfile
    monkeypatch.setenv("PICAR_DESKTOP_LOCK_DIR", tempfile.mkdtemp(prefix="picar-lock-"))
    monkeypatch.delenv(desktop_lock.ENV, raising=False)
    # Under `ready` this suite runs in a slot: its token would reach the
    # exclusive runs' environments too (and does, by design).
    monkeypatch.delenv(desktop_lock.SLOT_ENV, raising=False)


def test_the_suite_runs_under_the_desktop_lock(monkeypatch):
    """3.128: the fast tier (`ready`, the push gate) holds the desktop lock
    shared, waiting for a live run but not for another suite; `ready
    --full` holds it exclusive. pytest sees the mode, so its own heavy runs
    pass through."""
    held, envs = [], []
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: [])
    monkeypatch.setattr(ps, "venv_python", lambda root: sys.executable)
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: (cmd[1:3] == ["-m", "pytest"] and envs.append(kw["env"])) or
                        type("R", (), {"returncode": 0, "stdout": ""})())
    _no_desktop_lock(monkeypatch, held)
    assert ps.run_tests(ROOT, full=False) and ps.run_tests(ROOT, full=True)
    # 3.129: a push's fast tier skips the queue; 3.255: its timing pass then
    # queues for the lock exclusive, as `ready --full` does.
    # 3.326: only the fast tier takes a suite slot, before its shared hold,
    # and its pytest is told so; the exclusive runs are alone anyway.
    assert held == ["slot", "shared, unqueued", "exclusive", "exclusive"]
    assert [e["PICAR_DESKTOP_LOCK"] for e in envs] == ["shared", "exclusive", "exclusive"]
    assert [e.get("PICAR_SUITE_SLOT") for e in envs] == ["4242", None, None]


def test_only_the_fast_tier_runs_in_parallel(monkeypatch):
    """`ready --full` (and so the nightly's browser and live-stack tests)
    stays one process; the fast tier gets the xdist arguments."""
    ran = []
    monkeypatch.setattr(ps, "usable_cores", lambda: 12)
    monkeypatch.setattr(ps, "xdist_starts", lambda py, root, load: True)
    monkeypatch.setenv("PICAR_TEST_WORKERS", "4")
    monkeypatch.delenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", raising=False)
    monkeypatch.setattr(ps, "venv_python", lambda root: sys.executable)
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or
                        type("R", (), {"returncode": 0, "stdout": ""})())
    _no_desktop_lock(monkeypatch, [])
    assert ps.run_tests(ROOT, full=True)
    assert ps.run_tests(ROOT, full=False)
    full, fast, timing = [c for c in ran if c[1:3] == ["-m", "pytest"]]
    assert "-n" not in full and not any(a.startswith("--ignore") for a in full)
    assert "-m" not in full[3:]                     # the full suite: every test, timing too
    assert fast[fast.index("-n"):][:4] == ["-n", "4", "--dist", "loadfile"]
    assert fast[fast.index("-m", 3):][:2] == ["-m", "not timing"]
    assert "-n" not in timing and timing[timing.index("-m", 3):][:2] == ["-m", "timing"]


def test_a_clean_rebase_keeps_the_change_id(tmp_path, monkeypatch):
    """The gate keys a pass on the change, so a rebase onto another
    session's push does not rerun the tier; a different change does."""
    import subprocess as sp

    # The pre-push hook runs this suite with git's GIT_DIR (and friends) set.
    # Inherited, every `git` below -- config, commit, checkout -- acts on the
    # REAL repository, not tmp_path: on 2026-10-09 it set the repo's identity
    # to "t", moved a plan branch and created `main`/`mine` there.
    for k in set(os.environ) - set(ps.scrubbed_env()):
        monkeypatch.delenv(k)      # the gate's own scrub: repo-local GIT_* only

    def g(*a):
        return sp.run(["git", *a], cwd=tmp_path, check=True, capture_output=True,
                      text=True).stdout.strip()

    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@example.com")
    g("config", "user.name", "t")
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "b.txt").write_text("b\n")
    g("add", "."); g("commit", "-qm", "base")
    base = g("rev-parse", "HEAD")
    g("checkout", "-qb", "mine")
    (tmp_path / "a.txt").write_text("a\nmine\n")
    g("commit", "-qam", "mine")
    before = ps.change_id(base, g("rev-parse", "HEAD"), str(tmp_path))
    g("checkout", "-q", "main")
    (tmp_path / "b.txt").write_text("b\ntheirs\n")
    g("commit", "-qam", "theirs")
    theirs = g("rev-parse", "HEAD")
    g("checkout", "-q", "mine"); g("rebase", "-q", "main")
    after = ps.change_id(theirs, g("rev-parse", "HEAD"), str(tmp_path))
    assert before and before == after
    (tmp_path / "a.txt").write_text("a\nmine, edited\n")
    g("commit", "-qam", "edit")
    assert ps.change_id(theirs, g("rev-parse", "HEAD"), str(tmp_path)) != before


def test_a_scratch_repo_never_touches_the_repo_a_hook_points_at(tmp_path, monkeypatch):
    """2026-10-09: the pre-push hook exports GIT_DIR, the gate ran the suite,
    and test_a_clean_rebase_keeps_the_change_id's scratch `git init` re-
    initialised the real repository (a "t" identity, a "base" commit on the
    branch being pushed, a stray branch). With GIT_DIR pointing at a
    sentinel repo, a git child given scrubbed_env() must leave it alone.
    Red with the environment passed through as it is."""
    import subprocess as sp
    sentinel = tmp_path / "sentinel"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sp.run(["git", "init", "-q", "-b", "work", str(sentinel)], check=True)
    monkeypatch.setenv("GIT_DIR", str(sentinel / ".git"))
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.bare'='true'")
    env = ps.scrubbed_env()
    assert "GIT_DIR" not in env and "GIT_CONFIG_PARAMETERS" not in env
    sp.run(["git", "init", "-q", "-b", "main"], cwd=scratch, check=True, env=env)
    sp.run(["git", "config", "user.name", "t"], cwd=scratch, check=True, env=env)
    sp.run(["git", "checkout", "-qb", "mine"], cwd=scratch, check=True, env=env)
    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_CONFIG_PARAMETERS")

    def sentinel_git(*a):
        return sp.run(["git", "-C", str(sentinel), *a], capture_output=True,
                      text=True).stdout.strip()
    assert sentinel_git("config", "--local", "--get", "user.name") == ""
    assert sentinel_git("for-each-ref", "--format=%(refname:short)", "refs/heads") == ""
    assert sentinel_git("symbolic-ref", "HEAD") == "refs/heads/work"
    assert (scratch / ".git").is_dir()


def test_the_scrub_keeps_the_environment_s_own_git_config():
    """The cloud git proxy injects config via GIT_CONFIG_COUNT/KEY_n/VALUE_n
    and needs GIT_SSL_CAINFO; scrubbing them would break every git call."""
    drop = set(ps.repo_local_git_vars())
    assert "GIT_DIR" in drop and "GIT_WORK_TREE" in drop and "GIT_INDEX_FILE" in drop
    assert "GIT_CONFIG_COUNT" not in drop and "GIT_SSL_CAINFO" not in drop


def _scratch_repo(tmp_path, monkeypatch):
    """A throwaway repo, with no GIT_* variable able to point git anywhere
    else (2026-10-09), and the gate's records kept in tmp_path too."""
    import subprocess as sp
    for k in set(os.environ) - set(ps.scrubbed_env()):
        monkeypatch.delenv(k)      # the gate's own scrub: repo-local GIT_* only
    repo = tmp_path / "repo"
    repo.mkdir()
    records = tmp_path / "gate"
    records.mkdir()
    monkeypatch.setattr(ps, "gate_dir", lambda: str(records))
    monkeypatch.chdir(repo)

    def g(*a):
        return sp.run(["git", *a], cwd=repo, check=True, capture_output=True,
                      text=True).stdout.strip()
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@example.com")
    g("config", "user.name", "t")
    (repo / "README.md").write_text("r\n")
    g("add", "."); g("commit", "-qm", "base")
    return repo, g


def test_an_unreviewed_code_commit_is_warned_about_and_a_record_clears_it(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    (repo / "tool.py").write_text("x = 1\n")
    g("add", "."); g("commit", "-qm", "a tool")
    head = g("rev-parse", "HEAD")
    assert [w for w in ps.review_warnings(base, head, str(repo)) if "no /code-review" in w]
    ps.cmd_reviewed([f"{base}..{head}"])
    assert ps.review_warnings(base, head, str(repo)) == []


def test_a_review_record_survives_a_rebase(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    g("checkout", "-qb", "mine")
    (repo / "tool.py").write_text("x = 1\n")
    g("add", "."); g("commit", "-qm", "a tool")
    ps.cmd_reviewed([f"{base}..HEAD"])
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 2\n")
    g("add", "."); g("commit", "-qm", "theirs")
    theirs = g("rev-parse", "HEAD")
    g("checkout", "-q", "mine"); g("rebase", "-q", "main")
    assert ps.review_warnings(theirs, g("rev-parse", "HEAD"), str(repo)) == []


def test_a_risky_path_asks_for_the_thermos_pass_too(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    (repo / "robot").mkdir()
    (repo / "robot" / "safety.py").write_text("STOP = 20\n")
    g("add", "."); g("commit", "-qm", "safety")
    head = g("rev-parse", "HEAD")
    ps.cmd_reviewed([f"{base}..{head}"])
    assert [w for w in ps.review_warnings(base, head, str(repo)) if "Thermos" in w]
    ps.cmd_reviewed(["--thermos", f"{base}..{head}"])
    assert ps.review_warnings(base, head, str(repo)) == []


def test_docs_need_no_review_and_the_warning_never_stops_a_push(tmp_path, monkeypatch, capsys):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    (repo / "notes.md").write_text("n\n")
    g("add", "."); g("commit", "-qm", "notes")
    assert ps.review_warnings(base, g("rev-parse", "HEAD"), str(repo)) == []
    ps.warn_reviews("not-a-commit", "HEAD", str(repo))        # must not raise
    assert "review check skipped" in capsys.readouterr().err


def test_reviewing_one_commit_records_that_commit_only(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    (repo / "a.py").write_text("a = 1\n")
    g("add", "."); g("commit", "-qm", "a")
    (repo / "b.py").write_text("b = 1\n")
    g("add", "."); g("commit", "-qm", "b")
    ps.cmd_reviewed([g("rev-parse", "HEAD")])            # just b, not a and its history
    left = ps.review_warnings(base, g("rev-parse", "HEAD"), str(repo))
    assert len(left) == 1 and " a -- no /code-review" in left[0]


def test_the_risky_list_covers_what_claude_md_names():
    """CLAUDE.md section 6's risky kinds, one known module each: stored data,
    sidecars, paid cloud calls, motion and the gate itself."""
    for path in ("control/inventory_store.py", "control/reconfirm.py", "brain/tiered.py",
                 "control/perception_eval.py", "robot/safety.py", "robot/safety_geometry.py",
                 "robot/safety_hold.py", "control/mission_runner.py",
                 "brain/explore.py", "tools/hooks/pre-push", "cloudformation/serverless.yaml"):
        assert ps.risky([path]), path
    assert not ps.risky(["tests/test_explore.py", "docs/README.md"])


def test_a_model_id_change_asks_for_the_thermos_pass():
    """3.441: config/models.json holds every cloud model id, the paid routes' included."""
    assert ps.risky(["config/models.json"])
    assert not ps.risky(["config/robot.yaml"])


def test_a_closed_stderr_never_stops_a_push(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    base = g("rev-parse", "HEAD")
    (repo / "tool.py").write_text("x = 1\n")
    g("add", "."); g("commit", "-qm", "a tool")

    class Closed:
        def write(self, *_a):
            raise BrokenPipeError("stderr closed")

        def flush(self):
            raise BrokenPipeError("stderr closed")
    monkeypatch.setattr(ps.sys, "stderr", Closed())
    ps.warn_reviews(base, g("rev-parse", "HEAD"), str(repo))      # must not raise


def test_a_coloured_git_config_still_gives_a_patch_id(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    g("config", "color.ui", "always")       # a user's setting must not empty the id
    (repo / "tool.py").write_text("x = 1\n")
    g("add", "."); g("commit", "-qm", "a tool")
    assert ps.commit_diff_id(g("rev-parse", "HEAD"), str(repo))


def test_moving_a_risky_file_away_still_asks_for_thermos(tmp_path, monkeypatch):
    repo, g = _scratch_repo(tmp_path, monkeypatch)
    (repo / "robot").mkdir()
    (repo / "robot" / "safety.py").write_text("STOP = 20\n" * 20)
    g("add", "."); g("commit", "-qm", "safety")
    base = g("rev-parse", "HEAD")
    g("mv", "robot/safety.py", "robot/veto.py")
    g("commit", "-qm", "rename")
    ps.cmd_reviewed([f"{base}..HEAD"])
    assert [w for w in ps.review_warnings(base, g("rev-parse", "HEAD"), str(repo)) if "Thermos" in w]


def test_ports_past_3_99_do_not_wrap():
    """3.107: 3.104 got 3.4's ports and 3.106 3.6's (minor % 100). Ports need
    not wrap: unique for any section, below the ephemeral range, and 3.1-3.99
    unchanged."""
    seen = {}
    for minor in range(1, 2001):
        r = ps.resources(f"3.{minor}")
        for k in ("PICAR_ROBOT_PORT", "PICAR_BRAIN_PORT", "PICAR_BRIDGE_PORT"):
            assert (k, r[k]) not in seen, f"3.{minor} and {seen[(k, r[k])]} share {k}"
            seen[(k, r[k])] = f"3.{minor}"
        assert r["PICAR_BRIDGE_PORT"] < 32768
        if minor < 100:
            assert r["PICAR_ROBOT_PORT"] == 9000 + 10 * minor
        assert 1 <= r["ROS_DOMAIN_ID"] <= 101 and r["ROS_DOMAIN_ID"] not in (73, 74)


def test_env_names_an_active_section_on_the_same_ros_domain():
    """3.107: domains must stay in 1-101, so past 3.99 two sections share one;
    `env` says so, as a comment `eval` ignores, when the other is active."""
    text = ps.env_text("3.106", others=["3.6", "3.50", "3.106"])
    warn = [l for l in text.splitlines() if "ROS domain" in l and "3.6" in l]
    assert warn and warn[0].startswith("#"), text
    assert "3.50" not in "".join(warn)
    assert all(l.startswith(("export ", "#")) for l in text.splitlines())
    assert not [l for l in ps.env_text("3.50", others=["3.6"]).splitlines() if "share" in l]


def test_env_for_a_named_section_still_works_outside_a_checkout(monkeypatch):
    """Thermos on a74d873: `env 3.106` needed no git before 3.107's check of
    active sections; outside a repo it now raised. No warnings then."""
    def no_repo(*a, **k):
        raise SystemExit("fatal: not a git repository")
    monkeypatch.setattr(ps, "top", no_repo)
    text = ps.env_text("3.106")
    assert "export PICAR_ROBOT_PORT=10060" in text and "WARNING" not in text


def test_env_header_shows_the_quoted_eval():
    """/code-review on a74d873: unquoted, `eval $(... env)` joins the lines
    into one comment and exports nothing."""
    assert 'eval "$(python tools/plan_section.py env)"' in ps.env_text("3.44", others=[])


def test_a_section_whose_ports_would_reach_the_ephemeral_range_is_refused():
    ps.resources("3.2376")
    with pytest.raises(SystemExit):
        ps.resources("3.2377")


def test_active_sections_skips_prunable_worktrees(monkeypatch):
    porcelain = ("worktree /a\nHEAD 1\nbranch refs/heads/plan/3.6-old\nprunable gitdir file points to non-existent location\n\n"
                 "worktree /b\nHEAD 2\nbranch refs/heads/plan/3.50-live\n")
    monkeypatch.setattr(ps, "git", lambda *a, **k: porcelain)
    assert ps.active_sections("/x") == ["3.50"]


def test_a_far_out_branch_elsewhere_does_not_break_env():
    """/code-review on f624674: the warning computed every other section's
    full resources, so a worktree on 3.2400 made `env` fail everywhere."""
    text = ps.env_text("3.50", others=["3.2400", "3.150"])
    assert "export PICAR_ROBOT_PORT=9500" in text and "3.150" in text


# ---- 3.319: the section index survives stacked rebases ----

def _igit(cwd, *a):
    import subprocess
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)
    return r


def _idx_repo(tmp_path):
    """A throwaway repo with dev's .gitattributes and tool."""
    import shutil
    d = tmp_path / "r"
    (d / "tools").mkdir(parents=True)
    (d / ps.DIR).mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "tools", "plan_section.py"), d / "tools")
    shutil.copy(os.path.join(ROOT, ".gitattributes"), d)
    _igit(d, "init", "-q", "-b", "dev")
    _igit(d, "config", "user.email", "t@t")
    _igit(d, "config", "user.name", "t")
    _igit(d, "config", "core.hooksPath", "/dev/null")
    return d


def _idx_section(d, n, title, msg):
    import subprocess
    (d / ps.DIR / f"3.{n}-s{n}.md").write_text(f"# 3.{n} {title}\n")
    subprocess.run([sys.executable, "tools/plan_section.py", "index"], cwd=d, check=True,
                   capture_output=True)
    _igit(d, "add", "-A")
    _igit(d, "commit", "-qm", msg)


def _stacked_rebase(tmp_path):
    """Branch B adds a row, then retitles it; dev meanwhile gains A's row.
    B is rebased onto dev: git replays B's two commits one at a time."""
    d = _idx_repo(tmp_path)
    _idx_section(d, 1, "one", "1")
    _idx_section(d, 2, "two", "2")
    _igit(d, "checkout", "-qb", "A")
    _idx_section(d, 3, "a-first", "A")
    _igit(d, "checkout", "-q", "dev")
    _igit(d, "checkout", "-qb", "B")
    _idx_section(d, 4, "b-first", "B1")
    _idx_section(d, 4, "b-renamed", "B2")
    _igit(d, "checkout", "-q", "dev")
    _igit(d, "merge", "-q", "A")
    _igit(d, "checkout", "-q", "B")
    r = _igit(d, "rebase", "dev")
    assert r.returncode == 0, r.stdout + r.stderr
    return d


def _fresh(d):
    return ps.render_index(ps.sections(str(d)), ps.categories(str(d)))


def test_the_stacked_rebase_really_duplicates_rows(tmp_path):
    """B1: dev's `merge=union` plus a replayed retitle leaves two rows for
    one section, so the committed index is not what `index` writes."""
    d = _stacked_rebase(tmp_path)
    text = (d / ps.INDEX).read_text()
    rows = text.split(ps.SECTIONS_START, 1)[1].split(ps.SECTIONS_END, 1)[0]
    assert rows.count("[3.4]") == 2, text
    assert text != _fresh(d)


def test_ready_repairs_the_index_after_a_rebase_without_a_manual_step(tmp_path):
    """B2: the repair `ready` runs leaves the file equal to a fresh `index`,
    committed, with nothing else touched."""
    d = _stacked_rebase(tmp_path)
    assert ps.refresh_index(str(d)) is True
    assert (d / ps.INDEX).read_text() == _fresh(d)
    assert _igit(d, "status", "--porcelain").stdout == ""
    assert ps.refresh_index(str(d)) is False          # nothing left to do


def test_the_gate_refuses_a_genuinely_stale_index(tmp_path):
    """B3: a section file with no row is stale, and the gate says so."""
    d = _idx_repo(tmp_path)
    _idx_section(d, 1, "one", "1")
    (d / ps.DIR / "3.2-s2.md").write_text("# 3.2 two\n")     # no `index` run
    _igit(d, "add", "-A")
    _igit(d, "commit", "-qm", "forgot the index")
    with pytest.raises(SystemExit, match="stale"):
        ps.refuse_stale_index(str(d))
    ps.refresh_index(str(d))
    ps.refuse_stale_index(str(d))                     # fixed: no refusal


@pytest.mark.skipif(not os.path.exists("/proc/self/oom_score_adj"), reason="Linux only")
def test_the_suites_pytest_dies_first(monkeypatch, tmp_path):
    """3.326 criterion 4: the pytest `plan_section` starts has
    oom_score_adj 1000 (a real child process reads its own)."""
    out = tmp_path / "score"
    # `python -m pytest ...` run in tmp_path finds this `pytest` first.
    (tmp_path / "pytest.py").write_text(
        f"open({str(out)!r}, 'w').write(open('/proc/self/oom_score_adj').read())\n")
    if int(open("/proc/self/oom_score_adj").read()) < 1000:   # else a child inherits it anyway
        assert ps._pytest(sys.executable, str(tmp_path), [], None) == 0
        assert out.read_text().strip() == "1000"
    import desktop_lock
    seen = {}
    monkeypatch.setattr(desktop_lock, "_SCOPE", [False])
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd, **kw) or
                        type("R", (), {"returncode": 0, "stdout": ""})())
    assert ps._pytest(sys.executable, str(tmp_path), ["-x"], None) == 0
    assert seen["preexec_fn"] is desktop_lock.oom_first
    assert seen["cmd"][-1] == "-x" and "pytest" in seen["cmd"]


def test_a_capped_fast_tier_says_when_its_cap_killed_it(monkeypatch, capsys):
    """3.391 criterion 4: the fast tier's pytest runs in a named scope with
    the memory cap; killed there, `_pytest` says it was the cap and names
    the journal unit, or says oomd did it. An uncapped run gets neither,
    and a plain failure (exit 1) never reads the journal."""
    import desktop_lock
    seen, asked, rc, who = {}, [], [-9], [("kernel", "8G")]
    monkeypatch.setattr(desktop_lock, "_SCOPE", [True])
    monkeypatch.delenv("PICAR_OWN_SCOPE", raising=False)
    for env in ("PICAR_SUITE_MEMORY_MAX", "PICAR_SUITE_MEMORY_SWAP_MAX", "PICAR_SUITE_OOMD_LIMIT"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(desktop_lock, "_PROPS_OK", {tuple(desktop_lock.suite_limits()): True})
    monkeypatch.setattr(desktop_lock, "scope_oom_kill", lambda unit, wait_s=5.0:
                        asked.append(unit) or who[0])

    def run(cmd, **kw):
        if "pytest" in cmd:
            seen.update(cmd=cmd)
        return type("R", (), {"returncode": rc[0], "stdout": ""})()
    monkeypatch.setattr(ps.subprocess, "run", run)
    assert ps._pytest(sys.executable, ".", ["-x"], None, capped=True) == -9
    cmd = seen["cmd"]
    assert "MemoryMax=8G" in cmd and "MemorySwapMax=1G" in cmd and "OOMPolicy=stop" in cmd
    assert "ManagedOOMMemoryPressureLimit=20%" in cmd
    unit = cmd[cmd.index("--unit") + 1]
    assert asked == [unit] and unit.startswith("picar-suite-")
    out = capsys.readouterr().out
    assert "KILLED AT ITS MEMORY CAP" in out and "(MemoryMax=8G, MemorySwapMax=1G;" in out
    assert unit in out
    assert "at a 8G peak" in out
    who[0] = ("systemd-oomd", "3.1G")
    assert ps._pytest(sys.executable, ".", ["-x"], None, capped=True) == -9
    out = capsys.readouterr().out
    assert "KILLED BY SYSTEMD-OOMD at a 3.1G peak" in out and "MEMORY CAP" not in out
    assert "(MemoryMax=8G, MemorySwapMax=1G)" in out
    asked.clear()
    assert ps._pytest(sys.executable, ".", ["-x"], None) == -9      # uncapped
    assert "--unit" not in seen["cmd"] and not any("Memory" in a for a in seen["cmd"])
    assert asked == [] and "KILLED" not in capsys.readouterr().out
    rc[0] = 1                                                        # a plain failure
    assert ps._pytest(sys.executable, ".", ["-x"], None, capped=True) == 1
    assert asked == [] and "KILLED" not in capsys.readouterr().out
    rc[0], who[0] = -9, ("", "")                                     # killed, not by OOM
    assert ps._pytest(sys.executable, ".", ["-x"], None, capped=True) == -9
    assert len(asked) == 1 and "KILLED" not in capsys.readouterr().out


def test_pytest_runs_get_a_per_run_temp_root_on_disk(monkeypatch, tmp_path):
    """3.391 D criterion 7: inside `run_tmp()` every pytest `_pytest` starts
    gets PYTEST_DEBUG_TEMPROOT=<parent>/pt<random> and the root's lock; the
    root is gone after the run, a failure included; `run_tests` runs inside
    one; PICAR_PYTEST_TMP=0, or a parent that cannot take a root, leaves
    pytest's own choice."""
    import desktop_lock
    monkeypatch.setenv("PICAR_PYTEST_TMP_PARENT", str(tmp_path))
    monkeypatch.delenv("PICAR_PYTEST_TMP", raising=False)
    monkeypatch.setattr(desktop_lock, "_SCOPE", [False])
    runs = []
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: runs.append(kw) or
                        type("R", (), {"returncode": 0, "stdout": ""})())
    with ps.run_tmp() as got:
        root = tmp_path / os.path.basename(got)
        assert root.parent == tmp_path and root.name.startswith(ps.TMP_PREFIX)
        assert root.is_dir() and (root.stat().st_mode & 0o777) == 0o700
        assert (root / ps.TMP_MARK).exists()
        ps._pytest(sys.executable, ".", [], None)
        with ps.run_tmp() as inner:             # nested: the outer root serves
            assert inner is None
    py = [kw for kw in runs if "pass_fds" in kw][-1]
    assert py["env"]["PYTEST_DEBUG_TEMPROOT"] == str(root) and len(py["pass_fds"]) == 1
    assert not root.exists() and ps._RUN_TMP == []
    with pytest.raises(RuntimeError):
        with ps.run_tmp() as got:
            raise RuntimeError("the suite crashed")
    assert not os.path.exists(got) and ps._RUN_TMP == []
    seen = []
    monkeypatch.setattr(ps, "_run_tests", lambda root, full, files=(): seen.append(
        [p for p, _ in ps._RUN_TMP]) or True)
    assert ps.run_tests(".", full=False) and len(seen[0]) == 1 and not os.path.exists(seen[0][0])
    monkeypatch.setenv("PICAR_PYTEST_TMP", "0")
    with ps.run_tmp() as got:
        assert got is None
    monkeypatch.delenv("PICAR_PYTEST_TMP")
    ro = tmp_path / "ro"
    ro.mkdir(mode=0o500)
    monkeypatch.setenv("PICAR_PYTEST_TMP_PARENT", str(ro))
    if os.access(ro, os.W_OK):                  # root ignores the mode
        pytest.skip("this user can write anywhere")
    with ps.run_tmp() as got:
        assert got is None and ps._RUN_TMP == []
    # A root made whose mark cannot be locked is removed at once (no mark
    # would let a later sweep find it).
    monkeypatch.setenv("PICAR_PYTEST_TMP_PARENT", str(tmp_path))
    import fcntl
    def no_flock(fd, op):
        raise OSError(37, "No locks available")
    monkeypatch.setattr(fcntl, "flock", no_flock)
    before = set(os.listdir(tmp_path))
    with ps.run_tmp() as got:
        assert got is None
    assert set(os.listdir(tmp_path)) == before


def test_a_killed_runs_temp_root_goes_at_the_next_start(tmp_path, monkeypatch):
    """3.391 D criterion 7: a marked root nobody holds is removed when the
    next run starts. A root whose lock a process holds (a live run, or a
    pytest that outlived its run), a young one, one with no mark, and a
    link all stay."""
    import fcntl
    monkeypatch.setenv("PICAR_PYTEST_TMP_PARENT", str(tmp_path))
    monkeypatch.delenv("PICAR_PYTEST_TMP", raising=False)

    def root(name, age=600, mark=True):
        d = tmp_path / name
        (d / "pytest-of-x").mkdir(parents=True)
        if mark:
            (d / ps.TMP_MARK).touch()
            os.utime(d / ps.TMP_MARK, (time.time() - age, time.time() - age))
        return d
    dead, held, young = root("ptdead"), root("ptheld"), root("ptyoung", age=1)
    stray = root("ptstray", age=ps.TMP_SWEEP_MAX_S + 60)       # held, but past the ceiling
    fd2 = os.open(stray / ps.TMP_MARK, os.O_RDWR)
    fcntl.flock(fd2, fcntl.LOCK_EX)
    unmarked = root("ptnomark", mark=False)
    fd = os.open(held / ps.TMP_MARK, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    target = root("other")
    (tmp_path / "ptlink").symlink_to(target)
    try:
        with ps.run_tmp():
            pass
    finally:
        os.close(fd)
        os.close(fd2)
    assert not dead.exists() and not stray.exists()
    assert held.exists() and young.exists() and unmarked.exists()
    assert (tmp_path / "ptlink").is_symlink() and target.is_dir()


def test_a_misnamed_temp_parent_says_so(tmp_path, monkeypatch, capsys):
    """3.391 (review): a PICAR_PYTEST_TMP_PARENT that is not a directory
    falls back to the system's temp folder, and says so."""
    monkeypatch.setenv("PICAR_PYTEST_TMP_PARENT", str(tmp_path / "typo"))
    import tempfile
    assert ps._tmp_parent() == tempfile.gettempdir()
    assert "is not a directory" in capsys.readouterr().err


def test_the_default_temp_root_leaves_room_for_a_socket_path():
    """3.391 D: AF_UNIX paths stop at 108 bytes. The deepest socket the suite
    binds under tmp_path (test_board_backup_3380: `recordings/s.sock` in a
    test dir pytest cuts to 30 characters) fits under the default root with
    this user, a 2-digit run (the root is new each run, so pytest counts
    from 0) and a 2-digit worker."""
    import getpass
    root = f"{ps.TMP_PARENT}/{ps.TMP_PREFIX}{'x' * 8}"      # mkdtemp adds 8 characters
    path = (f"{root}/pytest-of-{getpass.getuser()}/pytest-99/popen-gw99/{'t' * 30}0"
            f"/recordings/s.sock")
    assert len(path.encode()) < 108, len(path)


def test_sweeps_for_selects_by_touched_file():
    """3.305.F (a): a range touching explore, frontier or room_labels runs
    both sweep pins; one touching none runs neither."""
    for f in ("brain/explore.py", "brain/frontier.py", "brain/room_labels.py"):
        assert ps.sweeps_for(["docs/x.md", f]) == ["tests/test_walk_dist_sweep.py",
                                                    "tests/test_survey_sweep.py"]
    assert ps.sweeps_for(["brain/agent.py", "tools/plan_section.py", "tests/test_explore.py"]) == []
    assert ps.sweeps_for([]) == []
    assert all(os.path.exists(os.path.join(ROOT, f)) for f in ps.SWEEP_PINS)


def test_range_files_warns_when_it_cannot_compute_the_range(capsys):
    """3.305.G (G1, G2): a missing base or empty base gives None (3.396.A) and a stderr
    warning; a good range gives its files and no warning."""
    assert ps.range_files(ROOT, "no-such-ref-3305g", "HEAD") is None
    err = capsys.readouterr().err
    assert "no-such-ref-3305g" in err and "sweep-pin check could not run" in err
    assert ps.range_files(ROOT, "", "abc123") is None
    err = capsys.readouterr().err
    assert "abc123" in err and "sweep-pin check could not run" in err
    assert ps.range_files(ROOT, "HEAD", "HEAD") == []
    assert capsys.readouterr().err == ""
    if ps.git("rev-parse", "--is-shallow-repository", cwd=ROOT) == "false":
        first = ps.git("rev-list", "--max-parents=0", "HEAD", cwd=ROOT).splitlines()[-1]
        assert ps.range_files(ROOT, first, "HEAD") != []
        assert capsys.readouterr().err == ""


def test_run_tests_runs_the_sweep_pins_after_the_fast_tier(monkeypatch):
    """3.305.F (a, c): one extra pytest call, between the fast tier and the
    timing pass, only when the range touches a trigger; `full` never adds it."""
    ran = []
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: [])
    monkeypatch.setattr(ps, "venv_python", lambda root: sys.executable)
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or
                        type("R", (), {"returncode": 0, "stdout": ""})())
    _no_desktop_lock(monkeypatch, [])

    def calls(**kw):
        ran.clear()
        assert ps.run_tests(ROOT, **kw)
        return [c for c in ran if c[1:3] == ["-m", "pytest"]]

    plain = calls(full=False, files=["brain/agent.py"])
    assert len(plain) == 2                                   # fast tier, timing pass: as before
    swept = calls(full=False, files=["brain/explore.py"])
    assert len(swept) == 3 and all(p in swept[1] for p in ps.SWEEP_PINS)
    assert not any(p in swept[0] for p in ps.SWEEP_PINS)     # the fast tier ignores them
    assert ps.TIMING_MARK in swept[2] and not any(p in swept[2] for p in ps.SWEEP_PINS)
    assert len(calls(full=True, files=["brain/explore.py"])) == 1


def test_a_failing_sweep_pin_fails_the_run(monkeypatch):
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: [])
    monkeypatch.setattr(ps, "venv_python", lambda root: sys.executable)
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, **kw: type(
        "R", (), {"returncode": 1 if ps.SWEEP_PINS[0] in cmd else 0, "stdout": ""})())
    _no_desktop_lock(monkeypatch, [])
    assert not ps.run_tests(ROOT, full=False, files=["brain/frontier.py"])
