# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_headroom_load_3373.py

3.373.K, criterion 1: `tools/jetson/headroom_mission.sh` must notice a
stand-in perception loop that does no work. In 3.373's C2 and J the loop
loaded its models and died on its first frame, and all twelve runs read as
valid. The script's own blocks are run here with stub commands and a fake
clock; the board is out of reach.
"""

import json
import re
import subprocess
import sys
import time

import pytest

from tests.test_review_376p1 import JETSON

SCRIPT = (JETSON / "headroom_mission.sh").read_text()

# `date +%s` reads a counter that `sleep` moves, so 60 s pass at once.
# `python` is the stand-in loop: it writes what the test hands it, then stays
# alive (LOOP_DIES=1: ends) until the block is done with it.
STUB = r"""
set -uo pipefail
echo 1000 > "$OUT/clock"
date() { case "$1" in +%s) cat "$OUT/clock";; *) echo 12:00:00;; esac; }
sleep() {
  [ "$1" = 20 ] && [ "${LOOP_DIES:-0}" = 1 ] && wait "$PERC"   # dead by the end of the warm-up
  echo $(( $(cat "$OUT/clock") + ${1%.*} )) > "$OUT/clock"
}
python() {
  printf '%s\n' "$LOOP_SAYS"; echo "$LOOP_ERR" >&2
  [ "${LOOP_DIES:-0}" = 1 ] || exec /usr/bin/sleep 60 >/dev/null 2>&1
}
teardown() { kill ${PERC:-} 2>/dev/null; echo "TORN DOWN"; }
trap teardown EXIT
"""


def _load_block(tmp_path, says, policy="explore", err="FileNotFoundError: a frame", **env):
    """The script from `waitfor` to the end of the block that starts the loop."""
    waitfor = SCRIPT[SCRIPT.index("waitfor() {"):SCRIPT.index("\nteardown() {")]
    # From the lines that set the block up, whatever stands between them.
    start = SCRIPT.index("MEM=$!\n") + len("MEM=$!\n")
    block = SCRIPT[start:SCRIPT.index("( while true; do echo \"$(date +%T) $(wheel)\"")]
    (tmp_path / "run.log").touch()
    r = subprocess.run(
        ["bash", "-c", STUB + waitfor + "\n" + block + '\necho "MISSION wanted=${PERC_WANTED:-unset}"'],
        env={"OUT": str(tmp_path), "POLICY": policy, "LOOP_SAYS": says, "LOOP_ERR": err,
             "PATH": "/usr/bin:/bin", **env},
        capture_output=True, text=True, timeout=60)
    return r, int((tmp_path / "clock").read_text()) - 1000


def test_a_loop_that_loads_and_gives_no_frame_stops_before_the_mission(tmp_path):
    r, waited = _load_block(tmp_path, "loaded 1 pipeline")
    assert r.returncode == 3, r.stdout
    assert "MISSION" not in r.stdout
    assert "STOP: perception's first frame not reached in 60s" in r.stdout
    assert 60 <= waited <= 62
    assert "TORN DOWN" in r.stdout                # through the EXIT trap, as every stop is
    # The loop's error is kept, in its own file and in run.log.
    assert "FileNotFoundError: a frame" in (tmp_path / "perception.err").read_text()
    assert "FileNotFoundError: a frame" in (tmp_path / "run.log").read_text()


def test_a_frame_the_pipeline_could_not_process_is_no_frame(tmp_path):
    r, _ = _load_block(tmp_path, "loaded 1 pipeline\n12:00:00 3 unavailable")
    assert r.returncode == 3 and "MISSION" not in r.stdout


@pytest.mark.parametrize("status", ["detected", "absent"])
def test_a_loop_that_works_goes_on_to_the_mission(tmp_path, status):
    r, waited = _load_block(tmp_path, f"loaded 1 pipeline\n12:00:00 212 {status}")
    assert r.returncode == 0, r.stderr
    assert "MISSION wanted=1" in r.stdout
    assert 20 <= waited < 40       # the warm-up; a poll or two if the loop starts late


def test_a_loop_that_dies_while_warming_up_stops_before_the_mission(tmp_path):
    """One good frame, then a missing one: no whole mission on a dead load."""
    r, _ = _load_block(tmp_path, "loaded 1 pipeline\n12:00:00 212 detected", LOOP_DIES="1")
    assert r.returncode == 3 and "MISSION" not in r.stdout
    assert "STOP: the perception loop died while warming up" in r.stdout
    assert "FileNotFoundError: a frame" in (tmp_path / "run.log").read_text()


def test_tiered_runs_no_loop_and_is_not_held_to_one(tmp_path):
    r, waited = _load_block(tmp_path, "never started", policy="tiered")
    assert r.returncode == 0 and "MISSION wanted=0" in r.stdout and waited == 0
    r, _ = _load_block(tmp_path, "loaded 1 pipeline", policy="tiered", PERCEPTION_LOOP="1")
    assert r.returncode == 3


def test_the_stop_reaches_the_teardown_that_puts_the_board_back():
    """The trap is set before the loop starts, and no later line clears it."""
    trap = SCRIPT.index("\ntrap teardown EXIT\n")
    assert trap < SCRIPT.index("tools/jetson/perception_loop.py 3600")
    assert "trap -" not in SCRIPT[SCRIPT.index("sudo systemctl isolate multi-user.target"):]


def _summary(tmp_path, t0, frames, window=200, wanted=True, err=None):
    """Run the script's own summary over a finished mission's files.
    `frames`: (epoch second, status) pairs."""
    program = re.findall(r"<<'PY' \| tee [^\n]*\n(.*?)\nPY\n", SCRIPT, re.S)[-1]
    (tmp_path / "mem.log").write_text("".join(f"{t0 + i} 5400\n" for i in range(window + 1)))
    (tmp_path / "mission_end.json").write_text(json.dumps({"running": False, "outcome": "found"}))
    (tmp_path / "perception.log").write_text("loaded 1 pipeline\n" + "".join(
        f"{time.strftime('%T', time.localtime(t))} 212 {status}\n" for t, status in frames))
    if err:
        (tmp_path / "perception.err").write_text(err)
    r = subprocess.run(
        [sys.executable, "-", str(tmp_path), str(t0), str(t0 + window), "100 0 0.05", "4100 0 0.05",
         "0", "0", "0", "200", "200", "1" if wanted else "0"],
        input=program, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads((tmp_path / "summary.json").read_text()), r.stdout


NOON = int(time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1)))


def _at(rate, t0, window=200, status="detected"):
    return [(t0 + int(i / rate), status) for i in range(int(rate * window))]


def test_a_run_whose_loop_did_no_work_is_not_valid(tmp_path):
    """C2's and J's runs: the models loaded, no frame, everything else fine."""
    s, said = _summary(tmp_path, NOON, [], err="Traceback\nFileNotFoundError: a frame\n")
    assert s["valid"] is False and s["perception_fps"] == 0.0
    assert "FileNotFoundError: a frame" in said and "NOT A VALID MISSION MEASUREMENT" in said


@pytest.mark.parametrize("rate, valid", [(3.4, False), (3.5, True), (3.9, True)])
def test_the_rate_is_judged_over_the_missions_window(tmp_path, rate, valid):
    warm = [(NOON - 1 - i, "detected") for i in range(20) for _ in range(40)]   # before it: not counted
    s, _ = _summary(tmp_path, NOON, warm + _at(rate, NOON))
    assert s["valid"] is valid
    assert s["perception_fps"] == pytest.approx(rate, abs=0.01)


def test_frames_the_pipeline_could_not_process_do_not_count(tmp_path):
    s, _ = _summary(tmp_path, NOON, _at(4, NOON, status="unavailable"))
    assert s["valid"] is False and s["perception_fps"] == 0.0


def test_a_mission_over_midnight_keeps_its_frames(tmp_path):
    """The loop's log has a time and no date."""
    t0 = NOON + 12 * 3600 - 100
    s, _ = _summary(tmp_path, t0, _at(4, t0))
    assert s["valid"] is True and s["perception_frames"] == 800


def test_a_run_with_no_loop_by_design_keeps_its_verdict(tmp_path):
    s, _ = _summary(tmp_path, NOON, [], wanted=False)
    assert s["valid"] is True and s["perception_wanted"] is False and "perception_fps" not in s


@pytest.mark.parametrize("limit, sent", [(None, None), ("", None), ("600", 600.0)])
def test_a_run_can_give_its_mission_its_own_time_limit(tmp_path, limit, sent):
    """3.373.M: unset or empty leaves the config's own limit."""
    program = re.findall(r"<<'PY' >> [^\n]*\n(.*?)\nPY\n", SCRIPT, re.S)[0]
    (tmp_path / "httpx.py").write_text(
        "import json\n"
        "class Reply:\n"
        "    status_code, text = 200, ''\n"
        "    def json(self): return {'running': False, 'outcome': 'found'}\n"
        "class Client:\n"
        "    def __init__(self, **k): pass\n"
        "    def get(self, path): return Reply()\n"
        "    def post(self, path, json):\n"
        f"        open({str(tmp_path / 'sent.json')!r}, 'w').write(__import__('json').dumps(json))\n"
        "        return Reply()\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(tmp_path), "POLICY": "tiered",
           "APP_SHARED_SECRET": "x", **({} if limit is None else {"MISSION_LIMIT_S": limit})}
    r = subprocess.run([sys.executable, "-", str(tmp_path), "1500"], input=program, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    body = json.loads((tmp_path / "sent.json").read_text())
    assert body == {"target_object": "red backpack", "policy": "tiered",
                    **({"mission_time_limit_s": sent} if sent else {})}
