# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.M: the board loop (`m_board.sh`) and its rows (`m_row.py`), with
stub commands and a stub harness. The board is out of reach."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "mission-record-3373"

# The harness: says what it was given, checks the lock as a real one does,
# and leaves a record the way the brain does.
HARNESS = r"""
out="$1"
flock -n "$HOME/.picar-board.lock" true && echo free >> "$ROOT_DIR/lock_was_free"
echo "$PWD $POLICY ${MISSION_LIMIT_S:-config} [$INVENTORY_BUCKET] $PERCEPTION_LOOP $CLOUD $VLM" >> "$ROOT_DIR/ran"
ls recordings >> "$ROOT_DIR/recordings_at_start"
[ "$POLICY" = tiered ] && [ -e "$ROOT_DIR/fail_tiered" ] && exit 3
mkdir -p recordings/missions/m1/sensors recordings/inventory
echo '{"unfinished": false, "elapsed_s": 60.0, "frames_failed": 0, "rows_dropped": 0, "identity": {"git_revision": "abc", "dirty": false}}' > recordings/missions/m1/meta.json
printf '{"kind": "start"}\n{"kind": "step", "inputs": {}}\n{"kind": "step"}\n' > recordings/missions/m1/trace.jsonl
echo '{"outcome": "found", "ticks": 2, "tick_time_s": {"n": 150, "p90": 0.7}, "record": {"dir": "recordings/missions/m1"}}' > "$out/mission_end.json"
echo '{"valid": true, "wheel_late_ticks": 0, "perception_fps": 4.0}' > "$out/summary.json"
echo 'GR3D_FREQ 20% tj@50.5C' > "$out/tegrastats.log"
"""


@pytest.fixture
def board(tmp_path):
    root, home, bin_ = tmp_path / "root", tmp_path / "home", tmp_path / "bin"
    for d in (home, bin_):
        d.mkdir()
    for arm in ("base", "branch"):
        (root / arm / "tools" / "jetson").mkdir(parents=True)
        (root / arm / "tools" / "jetson" / "headroom_mission.sh").write_text(HARNESS)
        (root / arm / "recordings").mkdir()
        (root / arm / "recordings" / "a-walk").symlink_to(tmp_path)
    (root / "m_row.py").write_text((EVAL / "m_row.py").read_text())
    for name, does in (("sudo", 'echo "$@" >> "$ROOT_DIR/sudo"'), ("systemctl", "echo active"), ("docker", ":")):
        (bin_ / name).write_text(f"#!/bin/bash\n{does}\n")
        (bin_ / name).chmod(0o755)

    def run(plan, **env):
        (root / "plan").write_text(plan)
        return subprocess.run(
            ["bash", str(EVAL / "m_board.sh"), str(root), str(root / "plan")],
            env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(home), "ROOT_DIR": str(root),
                 "WAIT_S": "1", **env}, capture_output=True, text=True, timeout=60)
    return root, home, run


def _rows(root):
    return [json.loads(x) for x in (root / "rows.jsonl").read_text().splitlines()]


def test_the_loop_runs_the_plan_under_its_own_lock_and_puts_the_board_back(board):
    root, home, run = board
    r = run("e1 1 explore base\ne2 1 explore branch\nt1 1 tiered base\n")
    assert r.returncode == 0, r.stderr
    ran = (root / "ran").read_text().splitlines()
    assert ran == [f"{root}/base explore config [] 1 off none",
                   f"{root}/branch explore config [] 1 off none",
                   f"{root}/base tiered 600 [] 1 off none"]
    assert not (root / "lock_was_free").exists()
    # Every mission starts from the frame links alone; the last one's is kept.
    assert (root / "recordings_at_start").read_text().split() == ["a-walk"] * 3
    assert (root / "kept" / "t1" / "missions" / "m1").is_dir()       # e1's record, moved before t1
    assert [(x["run"], x["event"]) for x in _rows(root)] == [
        (n, e) for n in ("e1", "e2", "t1") for e in ("started", "ended")]
    done = _rows(root)[1]
    assert done["valid"] and done["steps"] == 2 and done["steps_with_inputs"] == 1
    assert done["gpu_load_mean_pct"] == 20 and done["tj_max_c"] == 50.5
    assert (home / ".picar-board.owner").read_text() == ""
    assert "systemctl start picar-stack\nsystemctl start picar-ngrok" in (root / "sudo").read_text()


def test_a_failed_run_has_its_row_and_no_run_starts_twice(board):
    root, _, run = board
    (root / "fail_tiered").touch()
    run("t1 1 tiered base\ne1 1 explore base")          # no newline at the end
    ended = [x for x in _rows(root) if x["event"] == "ended"]
    assert [(x["run"], x["valid"], x["rc"]) for x in ended] == [("t1", False, 3), ("e1", True, 0)]
    # A killed loop leaves `started` alone: still never started again.
    with open(root / "rows.jsonl", "a") as f:
        f.write('{"run": "e2", "pair": 1, "policy": "explore", "arm": "branch", "event": "started"}\n')
    before = (root / "ran").read_text()
    r = run("t1 1 tiered base\ne1 1 explore base\ne2 1 explore branch\n")
    assert (root / "ran").read_text() == before and r.stdout.count("not started again") == 3


def test_a_board_held_by_another_session_is_left_alone(board):
    root, home, run = board
    (home / ".picar-board.owner").write_text("someone else\n")
    with subprocess.Popen(["flock", str(home / ".picar-board.lock"), "sleep", "30"]) as p:
        while subprocess.run(["flock", "-n", str(home / ".picar-board.lock"), "true"]).returncode == 0:
            assert p.poll() is None
        r = run("e1 1 explore base\n")
        subprocess.run(["pkill", "-P", str(p.pid)])      # the sleep; flock ends with it
    assert r.returncode == 75 and not (root / "ran").exists() and not (root / "sudo").exists()
    assert (home / ".picar-board.owner").read_text() == "someone else\n"


def test_a_setup_fault_stops_the_loop_before_it_uses_up_the_plan(board):
    root, _, run = board
    (root / "fail_tiered").touch()
    r = run("".join(f"t{i} {i} tiered base\n" for i in range(1, 5)))
    assert "STOP: two runs in a row" in r.stdout
    assert {x["run"] for x in _rows(root)} == {"t1", "t2"}
    assert "systemctl start picar-stack\nsystemctl start picar-ngrok" in (root / "sudo").read_text()


def test_what_an_earlier_mission_left_stops_the_loop_if_it_cannot_be_moved(board):
    root, _, run = board
    (root / "base" / "recordings" / "inventory").mkdir()
    (root / "kept" / "e1" / "inventory" / "old").mkdir(parents=True)     # in mv's way
    r = run("e1 1 explore base\n")
    assert "still holds an earlier mission's files" in r.stdout and not (root / "ran").exists()


def test_a_record_with_no_trace_still_gives_its_ticks(board):
    root, _, run = board
    for arm in ("base", "branch"):
        h = root / arm / "tools" / "jetson" / "headroom_mission.sh"
        h.write_text(HARNESS + "rm recordings/missions/m1/trace.jsonl\n")
    run("e1 1 explore base\n")
    done = _rows(root)[1]
    assert done["valid"] and done["steps"] == 0 and done["tick_time_s"]["p90"] == 0.7


def test_different_harnesses_or_an_old_runs_files_stop_the_loop(board):
    root, _, run = board
    (root / "out" / "e1").mkdir(parents=True)
    assert "is there already" in run("e1 1 explore base\n").stdout
    (root / "base" / "tools" / "jetson" / "headroom_mission.sh").write_text(HARNESS + "\n")
    assert run("e2 1 explore base\n").returncode == 2
    assert not (root / "ran").exists()


# ---------- the score ----------

def _score():
    spec = importlib.util.spec_from_file_location("m_score", EVAL / "m_score.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(run, pair, arm, p90, late=0, valid=True):
    return {"run": run, "pair": pair, "policy": "explore", "arm": arm, "event": "ended",
            "valid": valid, "wheel_late_ticks": late, "mb_per_min": 1.0,
            "tick_time_s": {"n": 200, "p50": 0.5, "p90": p90}}


def test_the_score_is_the_ratio_of_the_means_and_the_bar_is_ten():
    m = _score()
    at = [_run("a", 1, "base", 1.0), _run("b", 1, "branch", 1.2),
          _run("c", 2, "branch", 3.18), _run("d", 2, "base", 3.0)]
    got = m.score(at)
    assert got["p90_rise_pct"] == 9.5 and got["met"]           # 4.38 over 4.0
    assert got["paired_rise_pct"]["each"] == [20.0, 6.0]
    assert got["paired_rise_ms"]["mean"] == 190.0
    assert not m.score([*at[:3], _run("d", 2, "base", 2.9)])["met"]
    assert not m.score([at[0], _run("b", 1, "branch", 1.0, late=1)])["met"]


def test_a_repeated_pair_stands_in_the_first_ones_place():
    m = _score()
    good = [_run("a", 1, "base", 1.0), _run("b", 1, "branch", 1.0)]
    bad = [_run("c", 2, "base", 1.0), _run("d", 2, "branch", 9.0, valid=False)]
    assert (m.score(good + bad)["pairs"], m.score(good + bad)["pairs_left_out"]) == (1, 1)
    again = [_run("cr", 2, "base", 1.0), _run("dr", 2, "branch", 1.1)]
    got = m.score(good + bad + again)
    assert (got["pairs"], got["pairs_run_again"], got["pairs_left_out"]) == (2, 1, 0)
    assert got["paired_rise_pct"]["each"] == [0.0, 10.0]


def test_no_pair_that_counts_is_a_bar_not_met():
    got = _score().score([_run("a", 1, "base", 1.0), _run("b", 1, "branch", 1.0, valid=False)])
    assert got == {"pairs": 0, "pairs_run_again": 0, "pairs_left_out": 1, "met": False}


def test_a_run_that_was_cut_is_not_valid():
    cut = {"run": "a", "pair": 1, "policy": "explore", "arm": "base", "event": "started"}
    assert _score().finished([cut])[0]["valid"] is False


def test_the_boards_numbers_hold():
    """The Jetson's 36 runs of 2026-12-24 (simulated body), scored again."""
    m, said = _score(), json.loads((EVAL / "m.json").read_text())
    runs = said["runs"]
    assert len(runs) == 36 and all(r["valid"] for r in runs)
    for policy, n, rise, ci in (("explore", 10, -3.3, [-7.4, 1.3]), ("tiered", 8, -0.1, [-2.9, 2.7])):
        got = m.score([r for r in runs if r["policy"] == policy])
        assert got == said[policy]
        assert (got["pairs"], got["pairs_run_again"], got["pairs_left_out"]) == (n, 0, 0)
        assert got["met"] and got["late_ticks"] == {"base": 0, "branch": 0}
        assert got["p90_rise_pct"] == rise and got["paired_rise_pct"]["ci95"] == ci
    for r in runs:
        assert r["steps_with_inputs"] == (r["steps"] if r["arm"] == "branch" else 0)
        assert r["frames"] == r["steps"] and not r["frames_failed"] and not r["rows_dropped"]
