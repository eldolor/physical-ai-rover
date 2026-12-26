# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.240: tools/rover/test_day.py without a board. The board is a fake that
answers the survey's reads and records every command, so these pin the
routine's ORDER (the state written before the first change, the lock taken
first and released last, a failure putting the board back) and that
`--check` changes nothing. The live rehearsal is
tests/test_rover_rehearsal_live.py."""

import json
import os
import time
import types

import pytest

from tools.rover import test_day as td


class FakeBoard(td.Board):
    """Answers the reads a healthy board would; `fail_on` makes the first
    command containing it fail."""

    def __init__(self, dry=False, fail_on=None, devices_missing=(), sudo=True,
                 dropin=False, state=None, rev="abc1234", mode="hardware", containers="",
                 drop=None, tilt=None, fresh=True):
        super().__init__(ssh="ssh fake", dry=dry)
        self.fail_on, self.missing, self.sudo = fail_on, devices_missing, sudo
        self.dropin, self.state, self.rev = dropin, state, rev
        self.mode, self.containers = mode, containers
        self.drop = drop                 # the depth driver's drop state in /health (None: no driver)
        self.tilt = tilt                 # 3.331.G: /health's tilt block (None: none)
        self.fresh = fresh               # 3.331.G: the OAK-D's frames fresh
        self.copied = []

    def sh(self, script, change=True, check=True, timeout=300):
        self.log.append(("change" if change else "read", script))
        if change and self.dry:
            return ""
        if self.fail_on and self.fail_on in script:
            self.fail_on = None
            raise td.BoardError(f"failed: {script}")
        if "is-active" in script and not change:
            return "active"
        if "rev-parse HEAD" in script:
            return "1" * 40
        if f"test -e {td.DROPIN}" in script:
            return "yes" if self.dropin else "no"
        if f"test -e {td.STATE}" in script:
            return "yes" if self.state else "no"
        if f"cat {td.STATE}" in script:
            return json.dumps(self.state) if self.state else ""
        if "docker ps -a" in script:
            return self.containers
        if "docker images" in script:
            return "vision-picar-ros:plan-3.221"
        if "/dev/picar-board" in script:
            return "\n".join(f"{d} {'no' if d in self.missing else 'yes'}"
                             for d in ("/dev/picar-board", "/dev/picar-lidar", "/dev/video0", "/dev/ttyTHS1"))
        if "sudo -n true" in script:
            return "yes" if self.sudo else "no"
        if "ngrok.yml" in script:
            return "example.ngrok.app"
        if "&& echo up || echo down" in script:
            return "up"
        if "/health" in script:
            return json.dumps({"status": "ok", "mode": self.mode,
                               "identity": {"git_revision": self.rev},
                               **({"depth": {"drop": self.drop, "fresh": self.fresh, "frames": 9}}
                                  if self.drop else {}),
                               **({"tilt": self.tilt} if self.tilt is not None else {})})
        if f"printf %s" in script and td.STATE in script:
            self.state = json.loads(script.split("printf %s ", 1)[1].rsplit(" > ", 1)[0].strip("'"))
        return ""

    def scp(self, local, remote):
        self.log.append(("change", f"scp {local} -> {remote}"))
        self.copied.append(remote)

    def changes(self):
        return [s for kind, s in self.log if kind == "change"]


@pytest.fixture
def locks(monkeypatch):
    calls = []

    class Done:
        def __init__(self, rc=0):
            self.returncode, self.stdout, self.stderr = rc, "", ""

    def fake_lock(cmd, *extra):
        calls.append(cmd)
        return Done(0)

    monkeypatch.setattr(td, "lock", fake_lock)
    # td's own name, never the module's `sleep`: a thread an earlier test left
    # polling would spin, and `tmp_path` then took up to 60 s (3.396.J).
    monkeypatch.setattr(td, "time", types.SimpleNamespace(**{**vars(time), "sleep": lambda s: None}))
    return calls


@pytest.fixture
def no_bundle(monkeypatch):
    """send_bundle runs real git in this checkout; the routine's tests stand
    a recorder in for it (test_send_bundle_* run it in a scratch repo)."""
    def fake(b, sha, old):
        b.scp("x.bundle", td.BUNDLE)
        b.sh(f"git fetch {td.BUNDLE}")
    monkeypatch.setattr(td, "send_bundle", fake)


# ---------- keys ----------

def test_keys_parse_and_refuse_what_a_drop_in_cannot_hold():
    assert td.parse_keys(["A_B=1", "ROBOT_COMMAND_URL="]) == {"A_B": "1", "ROBOT_COMMAND_URL": ""}
    for bad in ("lower=1", "NOEQUALS", 'Q=a"b', "N=a\nb", "B=a\\b", "P=50%"):
        with pytest.raises(SystemExit):
            td.parse_keys([bad])


def test_the_drop_in_quotes_every_key_for_systemd():
    text = td.dropin_text({"ROBOT_MODE": "hardware", "ROBOT_LIDAR_SELF_BOX_CM": "-7.1,3.2"})
    assert "[Service]" in text
    assert 'Environment="ROBOT_MODE=hardware"' in text
    assert 'Environment="ROBOT_LIDAR_SELF_BOX_CM=-7.1,3.2"' in text


def test_the_kit_sets_only_keys_whose_code_is_in_the_revision(monkeypatch):
    keys, notes = td.kit_keys(None, board=True)
    assert keys.get("ROBOT_DEPTH") == "oakd"          # robot/factory.py reads it today
    for k in td.KIT:          # each kit key is set exactly when its code is here
        assert (k.name in keys) == td.code_has(None, k.probe_path, k.name), k.name
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: False)
    keys, notes = td.kit_keys("deadbeef", board=True)
    assert keys == {}
    assert any("ROBOT_DEPTH: SKIPPED" in n for n in notes)


def test_a_board_only_key_never_reaches_the_rehearsal():
    keys, notes = td.kit_keys(None, board=False)
    assert "ROBOT_DEPTH" not in keys
    assert any("board only" in n for n in notes)


def test_code_has_reads_a_revision_through_git():
    assert td.code_has("HEAD", "robot/factory.py", "ROBOT_DEPTH")
    assert not td.code_has("HEAD", "robot/factory.py", "NO_SUCH_KEY_3240")
    assert not td.code_has("HEAD", "no/such/file.py", "ROBOT_DEPTH")
    assert td.code_has("HEAD", "robot", "ROBOT_DEPTH")                  # a directory
    assert not td.code_has("HEAD", "robot", "ROBOT_CAMERA_TILT")         # a word, not a prefix
    assert td.code_has(None, "robot", "ROBOT_DEPTH")                    # the working tree
    assert td.code_has("HEAD", "brain robot", "ROBOT_DEPTH")            # several paths


def test_the_rehearsal_drops_device_keys_and_forces_the_fakes(tmp_path):
    ports = {"PICAR_ROBOT_PORT": 1, "PICAR_BRAIN_PORT": 2, "PICAR_BODY_PORT": 3,
             "PICAR_SENSOR_PORT": 4, "PICAR_SENSOR2_PORT": 5, "PICAR_BRIDGE_PORT": 6}
    env = td.rehearsal_env(dict(td.BASE_KEYS, EXTRA_KEY="1"), ports, str(tmp_path), "s" * 32)
    for k in td.DEVICE_KEYS:
        assert env.get(k) != td.BASE_KEYS[k]
    assert env["SIM_MOTOR_BOARD"] == "fake" and env["SIM_LIDAR"] == "fake"
    assert env["ROBOT_MODE"] == "hardware" and env["EXTRA_KEY"] == "1"
    assert (env["ROBOT_DRIVE"], env["WORLD_MODE"]) == ("direct", "none")
    ros = td.rehearsal_env(td.BASE_KEYS, ports, str(tmp_path), "s" * 32, ros=True)
    assert (ros["ROBOT_DRIVE"], ros["WORLD_MODE"]) == ("ros", "ros")
    assert ros["ROS_BRIDGE_URL"].endswith(":6")


def test_health_line_finds_the_nested_revision():
    line = td.health_line(json.dumps({"status": "ok", "mode": "hardware",
                                      "identity": {"git_revision": "abc1234"}}))
    assert "revision=abc1234" in line and "mode=hardware" in line
    assert td.health_line("not json") == "no answer"


# ---------- the board ----------

def test_check_changes_nothing_and_reports_problems(locks, capsys):
    b = FakeBoard(dry=True, devices_missing=("/dev/picar-lidar",), sudo=False)
    rc = td.board_check(b, "origin/dev", dict(td.BASE_KEYS), [], "vision-picar-ros:plan-3.221")
    out = capsys.readouterr().out
    assert rc == 1
    assert b.changes() == []
    assert "missing /dev/picar-lidar" in out and "sudo -n is refused" in out
    assert locks == ["status"]


def test_check_passes_on_a_ready_board(locks, capsys):
    b = FakeBoard(dry=True)
    assert td.board_check(b, "origin/dev", dict(td.BASE_KEYS), [], "vision-picar-ros:plan-3.221") == 0
    assert b.changes() == []
    assert "OK: nothing changed" in capsys.readouterr().out


def test_check_refuses_an_image_the_board_does_not_have(locks, capsys):
    b = FakeBoard(dry=True)
    assert td.board_check(b, "origin/dev", dict(td.BASE_KEYS), [], "vision-picar-ros:nope") == 1


def test_the_routine_runs_in_order_and_ends_up(locks, no_bundle, capsys):
    sha = "abc1234" + "0" * 33
    b = FakeBoard(rev="abc1234")
    assert td.board_run(b, "origin/dev", sha, dict(td.BASE_KEYS), "vision-picar-ros:plan-3.221") == 0
    ch = b.changes()
    first = lambda needle: next(i for i, s in enumerate(ch) if needle in s)   # noqa: E731
    assert locks[0] == "hold" and "release" not in locks       # held for the day
    assert first(td.STATE) < first("scp") < first("checkout") < first(td.DROPIN) < first("docker run")
    assert b.state["service_head"] == "1" * 40 and b.state["units"]["picar-ngrok"] == "active"
    dropin = ch[first(td.DROPIN)]
    assert 'Environment="ROBOT_MODE=hardware"' in dropin and "/run/systemd" in dropin
    out = capsys.readouterr().out
    assert td.TWIN_URL in out and "example.ngrok.app/brain" in out


def test_a_failure_puts_the_board_back_and_releases(locks, no_bundle, capsys):
    sha = "abc1234" + "0" * 33
    b = FakeBoard(fail_on="docker run")
    assert td.board_run(b, "origin/dev", sha, dict(td.BASE_KEYS), "vision-picar-ros:plan-3.221") == 1
    ch = b.changes()
    tail = ch[next(i for i, s in enumerate(ch) if "docker run" in s):]
    assert any(f"rm -f {td.DROPIN}" in s for s in tail)
    assert any(f"checkout -q --detach {'1' * 40}" in s for s in tail)    # the old revision
    assert any("systemctl restart picar-stack" in s for s in tail)
    assert locks[-1] == "release"
    assert "back as found" in capsys.readouterr().out


def test_a_server_at_the_wrong_revision_fails_the_routine(locks, no_bundle):
    b = FakeBoard(rev="9999999")
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, dict(td.BASE_KEYS),
                        "vision-picar-ros:plan-3.221") == 1
    assert locks[-1] == "release"


def test_a_board_already_set_up_is_refused_before_any_change(locks, no_bundle):
    b = FakeBoard(dropin=True)
    assert td.board_run(b, "origin/dev", "a" * 40, dict(td.BASE_KEYS), "img") == 1
    assert b.changes() == [] and locks == ["hold", "release"]


def test_a_busy_board_is_refused(monkeypatch, capsys):
    class Busy:
        returncode, stdout, stderr = 75, "held by s-other", ""
    monkeypatch.setattr(td, "lock", lambda cmd, *e: Busy())
    b = FakeBoard()
    assert td.board_run(b, "origin/dev", "a" * 40, dict(td.BASE_KEYS), "img") == 75
    assert b.log == []
    assert "REFUSED" in capsys.readouterr().out


def test_putback_keeps_the_code_when_asked(locks):
    b = FakeBoard(state={"service_head": "1" * 40, "units": {"picar-ngrok": "active"}})
    assert td.putback(b, keep_code=True) == 0
    ch = b.changes()
    assert not any("checkout" in s for s in ch)
    assert any("systemctl start picar-ngrok" in s for s in ch)
    assert locks == ["hold", "release"]


def test_a_robot_server_not_in_hardware_mode_fails_the_routine(locks, no_bundle):
    b = FakeBoard(mode="sim")
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, dict(td.BASE_KEYS),
                        "vision-picar-ros:plan-3.221") == 1
    assert locks[-1] == "release"


def test_another_running_ros_container_is_refused(locks, no_bundle, capsys):
    up = "picar-ros-3228c Up 3 hours\npicar-ros-old Exited (0) 2 days ago"
    b = FakeBoard(dry=True, containers=up)
    assert td.board_check(b, "origin/dev", dict(td.BASE_KEYS), [], "vision-picar-ros:plan-3.221") == 1
    out = capsys.readouterr().out
    assert "picar-ros-3228c is running" in out and "container picar-ros-old" not in out
    b = FakeBoard(containers=up)
    assert td.board_run(b, "origin/dev", "a" * 40, dict(td.BASE_KEYS), "img") == 1
    assert b.changes() == [] and locks[-1] == "release"


def test_putback_alone_takes_the_lock_and_a_busy_board_refuses_it(monkeypatch, capsys):
    calls = []

    class Busy:
        returncode, stdout, stderr = 75, "held by s-other", ""
    monkeypatch.setattr(td, "lock", lambda cmd, *e: calls.append(cmd) or Busy())
    b = FakeBoard(state={"service_head": "1" * 40, "units": {}})
    assert td.putback(b, keep_code=False) == 75
    assert calls == ["hold"] and b.log == []


def test_a_failing_putback_still_releases_the_lock(locks, no_bundle, monkeypatch, capsys):
    def broken(*a, **k):
        raise td.BoardError("ssh dropped")
    monkeypatch.setattr(td, "putback", broken)
    b = FakeBoard(fail_on="docker run")
    assert td.board_run(b, "origin/dev", "a" * 40, dict(td.BASE_KEYS), "img") == 1
    assert locks[-1] == "release"
    assert "PUTBACK FAILED" in capsys.readouterr().out


def test_the_board_already_holding_the_revision_gets_no_bundle(locks, monkeypatch):
    sent = []
    monkeypatch.setattr(td, "send_bundle", lambda *a: sent.append(a))

    class Has(FakeBoard):
        def sh(self, script, change=True, check=True, timeout=300):
            if "cat-file -e" in script:
                self.log.append(("read", script))
                return "yes"
            return super().sh(script, change, check, timeout)
    b = Has()
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, dict(td.BASE_KEYS),
                        "vision-picar-ros:plan-3.221") == 0
    assert sent == []


# ---------- the bundle, in a scratch repository ----------

def _repo(tmp_path):
    import subprocess
    r = tmp_path / "repo"
    r.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=r, check=True, capture_output=True,  # noqa: E731
                                    text=True).stdout.strip()
    run("init", "-q")
    shas = []
    for i in range(3):
        (r / "f").write_text(str(i))
        run("add", "f")
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", str(i))
        shas.append(run("rev-parse", "HEAD"))
    return r, run, shas


class Catcher(td.Board):
    def __init__(self, dest):
        super().__init__(ssh="ssh fake")
        self.dest = dest

    def scp(self, local, remote):
        import shutil
        shutil.copy(local, self.dest)

    def sh(self, script, change=True, check=True, timeout=300):
        self.log.append(script)
        return ""


@pytest.mark.parametrize("old_index, incremental", [(0, True), (2, False), (None, False)])
def test_send_bundle_carries_a_bare_commit(tmp_path, monkeypatch, old_index, incremental):
    """A bare commit (not a ref) bundles; incremental only from an ancestor
    of it: a descendant (the board ahead) or an unknown commit sends it all."""
    r, run, shas = _repo(tmp_path)
    monkeypatch.setattr(td, "ROOT", str(r))
    old = shas[old_index] if old_index is not None else "f" * 40
    b = Catcher(tmp_path / "out.bundle")
    td.send_bundle(b, shas[1], old)
    heads = run("bundle", "list-heads", str(tmp_path / "out.bundle"))
    assert heads.split()[0] == shas[1] and td.FETCHED_REF in heads
    needs = run("bundle", "verify", str(tmp_path / "out.bundle"))
    assert (shas[0] in needs) == incremental
    assert run("for-each-ref", td.FETCHED_REF) == ""          # the local ref is gone again
    assert any(f"+{td.FETCHED_REF}:{td.FETCHED_REF}" in s for s in b.log)


# ---------- --attended (3.222 amendment 8; the user, 2026-11-29) ----------

def test_attended_adds_the_drop_off_key_only_with_the_oakd_kit(monkeypatch):
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: True)
    assert td.attended_keys("x", {"ROBOT_DEPTH": "oakd"}, {}, True, True) == {"ROBOT_DEPTH_DROP": "off"}
    assert td.attended_keys("x", {"ROBOT_DEPTH": "oakd"}, {}, False, True) == {}
    with pytest.raises(SystemExit, match="--with-kit"):
        td.attended_keys("x", {}, {}, True, False)
    with pytest.raises(SystemExit, match="ROBOT_DEPTH=oakd"):
        td.attended_keys("x", {}, {}, True, True)        # the kit skipped ROBOT_DEPTH


def test_attended_is_refused_at_a_revision_without_the_key(monkeypatch):
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: name != "ROBOT_DEPTH_DROP")
    with pytest.raises(SystemExit, match="not read at this revision"):
        td.attended_keys("x", {"ROBOT_DEPTH": "oakd"}, {}, True, True)


def test_the_drop_off_key_never_goes_through_key():
    with pytest.raises(SystemExit, match="only by --attended"):
        td.attended_keys("x", {"ROBOT_DEPTH": "oakd"}, {"ROBOT_DEPTH_DROP": "off"}, True, True)
    with pytest.raises(SystemExit, match="only by --attended"):
        td.main(["rehearse", "--key", "ROBOT_DEPTH_DROP=off"])


def test_attended_needs_with_kit_on_the_command_line(monkeypatch):
    monkeypatch.setattr(td, "resolve", lambda rev: "a" * 40)
    with pytest.raises(SystemExit, match="--with-kit"):
        td.main(["board", "--check", "--attended"])


def test_the_board_says_loudly_the_run_must_be_attended(locks, no_bundle, capsys):
    keys = {**td.BASE_KEYS, "ROBOT_DEPTH": "oakd", "ROBOT_DEPTH_DROP": "off"}
    td.board_check(FakeBoard(dry=True), "origin/dev", keys, [], "vision-picar-ros:plan-3.221")
    out = capsys.readouterr().out
    assert out.startswith("!! THE DROP GUARD IS OFF") and "ATTENDED" in out
    sha = "abc1234" + "0" * 33
    b = FakeBoard(rev="abc1234", drop="off")
    assert td.board_run(b, "origin/dev", sha, keys, "vision-picar-ros:plan-3.221") == 0
    out = capsys.readouterr().out
    assert out.startswith("!! THE DROP GUARD IS OFF") and out.rstrip().endswith("the guard off.")
    assert 'Environment="ROBOT_DEPTH_DROP=off"' in b.changes()[[i for i, c in enumerate(b.changes())
                                                                   if td.DROPIN in c][0]]
    td.board_check(FakeBoard(dry=True), "origin/dev", dict(td.BASE_KEYS), [],
                   "vision-picar-ros:plan-3.221")
    assert "DROP GUARD" not in capsys.readouterr().out


def test_a_key_that_drops_the_depth_driver_refuses_attended(monkeypatch):
    """Review: the depth driver as sent, after --key, not as the kit had it."""
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: True)
    with pytest.raises(SystemExit, match="ROBOT_DEPTH=oakd"):
        td.attended_keys("x", {"ROBOT_DEPTH": "oakd"}, {"ROBOT_DEPTH": ""}, True, True)


@pytest.mark.parametrize("sent,reported", [("off", "on"), (None, "off")])
def test_the_board_must_report_the_drop_guard_as_sent(locks, no_bundle, sent, reported, capsys):
    """Review: the guard's state as /health reports it, both ways; a
    mismatch fails the routine and puts the board back."""
    keys = {**td.BASE_KEYS, "ROBOT_DEPTH": "oakd", **({"ROBOT_DEPTH_DROP": sent} if sent else {})}
    b = FakeBoard(rev="abc1234", drop=reported)
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, keys,
                        "vision-picar-ros:plan-3.221") == 1
    assert "drop block" in capsys.readouterr().out


# ---------- --tilt-record (3.331.G; the user, 2026-12-04) ----------

KIT_KEYS = {**td.BASE_KEYS, "ROBOT_DEPTH": "oakd"}     # the drop guard armed (the kit's driver)
RECORDING = {"state": "watching", "unusable": False, "record": True, "would_trips": 0, "imu_axes_measured": True,
             "hard_drop_cm": 2.0, "record_refused": None}


@pytest.fixture
def can_record(monkeypatch):
    monkeypatch.setattr(td, "have_commit", lambda sha: True)          # 3.390's restart
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: True)
    monkeypatch.setattr(td, "axes_measured", lambda rev: True)


def test_tilt_record_adds_a_fresh_one_shot_token(can_record):
    a = td.tilt_record_keys("x", {}, True, False, KIT_KEYS)
    b = td.tilt_record_keys("x", {}, True, False, KIT_KEYS)
    assert set(a) == {"ROBOT_TILT_RECORD"} and a != b
    assert len(a["ROBOT_TILT_RECORD"]) == 32 and int(a["ROBOT_TILT_RECORD"], 16) >= 0
    assert td.tilt_record_keys("x", {}, False, False, KIT_KEYS) == {}


def test_tilt_record_never_goes_through_key(can_record, monkeypatch):
    # The refusal is the subject, not this checkout's refs: a bundle checkout
    # has no origin/dev (3.385.E fix11).
    monkeypatch.setattr(td, "resolve", lambda rev: "a" * 40)
    for cmd in (["board", "--check"], ["rehearse"]):
        with pytest.raises(SystemExit, match="only by --tilt-record"):
            td.main(cmd + ["--key", "ROBOT_TILT_RECORD=abc"])


def test_tilt_record_is_refused_with_attended(can_record):
    with pytest.raises(SystemExit, match="refused with --attended"):
        td.tilt_record_keys("x", {}, True, True, KIT_KEYS)


def test_tilt_record_is_refused_outside_hardware_mode(can_record):
    with pytest.raises(SystemExit, match="hardware only"):
        td.tilt_record_keys("x", {}, True, False, {**KIT_KEYS, "ROBOT_MODE": "sim"})


def test_tilt_record_is_refused_unless_the_axes_are_measured(monkeypatch):
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: True)
    monkeypatch.setattr(td, "axes_measured", lambda rev: False)
    with pytest.raises(SystemExit, match="axes are not measured"):
        td.tilt_record_keys("x", {}, True, False, KIT_KEYS)


def test_tilt_record_is_refused_at_a_revision_without_the_key(monkeypatch):
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: name != "ROBOT_TILT_RECORD")
    monkeypatch.setattr(td, "axes_measured", lambda rev: True)
    with pytest.raises(SystemExit, match="not read at this revision"):
        td.tilt_record_keys("x", {}, True, False, KIT_KEYS)


def test_axes_measured_reads_the_revision():
    from robot import attitude
    assert td.axes_measured("HEAD") is attitude.IMU_AXES_MEASURED is True   # since 3.247.B (2026-12-08)
    assert td.axes_measured("no-such-revision") is False


def test_the_imu_axis_map_is_the_measured_one():
    """3.247.B (2026-11-30, 2026-12-08): nose down moved ax negative, left up ay
    positive, level read +1 g on z. A later edit of the map must fail here."""
    from robot import attitude
    assert attitude.IMU_AXES == {"forward": ("x", 1.0), "left": ("y", 1.0), "up": ("z", 1.0)}
    assert attitude.IMU_AXES_MEASURED is True


def test_the_token_and_key_are_the_servers():
    from robot import tilt_guard
    assert td.TILT_RECORD == tilt_guard.RECORD_KEY
    assert td.TILT_TOKEN == tilt_guard.RECORD_TOKEN_PATH


def test_the_board_says_recording_and_writes_the_token_before_the_start(locks, no_bundle, capsys,
                                                                        can_record):
    keys = {**KIT_KEYS, **td.tilt_record_keys("x", {}, True, False, KIT_KEYS)}
    token = keys["ROBOT_TILT_RECORD"]
    td.board_check(FakeBoard(dry=True), "origin/dev", keys, [], "vision-picar-ros:plan-3.221")
    assert capsys.readouterr().out.startswith("!! THE TILT GUARD IS RECORDING")
    b = FakeBoard(rev="abc1234", tilt=dict(RECORDING), drop="on")
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, keys, "vision-picar-ros:plan-3.221") == 0
    out = capsys.readouterr().out
    assert out.startswith("!! THE TILT GUARD IS RECORDING") and out.rstrip().endswith("putback.")
    assert "tilt=RECORDING (would_trips 0)" in out
    waits = [s for kind, s in b.log if "'watching'" in s and "fresh" in s]   # review: polled
    assert waits and "echo up || echo down" in waits[0]
    start = next(c for c in b.changes() if td.DROPIN in c and "systemctl start picar-stack" in c)
    assert f'Environment="ROBOT_TILT_RECORD={token}"' in start
    assert start.index(f"> {td.TILT_TOKEN}") < start.index("systemctl start picar-stack")
    assert token in start.split(f"> {td.TILT_TOKEN}")[0].rsplit("printf %s", 1)[1]


def test_without_tilt_record_a_stale_token_is_removed_and_nothing_records(locks, no_bundle, capsys):
    b = FakeBoard(rev="abc1234")
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, dict(td.BASE_KEYS),
                        "vision-picar-ros:plan-3.221") == 0
    start = next(c for c in b.changes() if "systemctl start picar-stack" in c)
    assert f"rm -f {td.TILT_TOKEN}" in start and "ROBOT_TILT_RECORD" not in start
    assert "RECORDING" not in capsys.readouterr().out


@pytest.mark.parametrize("reported", [
    {**RECORDING, "record": False, "record_refused": "ROBOT_TILT_RECORD: no token"},
    {**RECORDING, "imu_axes_measured": False},
    None,                                                  # a server that predates G
    {**RECORDING, "state": "no_imu"},                      # review: no IMU reading, nothing trips
    {**RECORDING, "unusable": True},
])
def test_a_board_not_reporting_recording_is_put_back(locks, no_bundle, capsys, can_record, reported):
    keys = {**KIT_KEYS, **td.tilt_record_keys("x", {}, True, False, KIT_KEYS)}
    b = FakeBoard(rev="abc1234", tilt=reported, drop="on")
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, keys, "vision-picar-ros:plan-3.221") == 1
    out = capsys.readouterr().out
    assert ("not recording the tilt guard" in out or "not watching" in out) and "back as found" in out
    assert any(f"rm -f {td.TILT_TOKEN}" in c for c in b.changes())
    assert locks[-1] == "release"


def test_a_board_recording_unasked_fails_the_routine(locks, no_bundle, capsys):
    b = FakeBoard(rev="abc1234", tilt=dict(RECORDING))
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, dict(td.BASE_KEYS),
                        "vision-picar-ros:plan-3.221") == 1
    assert "--tilt-record was not given" in capsys.readouterr().out


def test_putback_spends_the_token_before_the_restart(locks):
    b = FakeBoard(state={"service_head": "1" * 40, "units": {}})
    assert td.putback(b, keep_code=True) == 0
    ch = b.changes()
    first = lambda needle: next(i for i, s in enumerate(ch) if needle in s)   # noqa: E731
    assert first(f"rm -f {td.TILT_TOKEN}") < first("systemctl restart picar-stack")


def test_putback_says_if_the_board_still_records(locks, capsys):
    b = FakeBoard(state={"service_head": "1" * 40, "units": {}}, tilt=dict(RECORDING))
    assert td.putback(b, keep_code=True) == 1                      # review: never reads as OK
    out = capsys.readouterr().out
    assert "PROBLEM: the robot server still reports the tilt guard recording" in out
    assert "\nOK: the board is back" not in out


def test_health_line_says_recording_and_why_not():
    assert "tilt=RECORDING (would_trips 2)" in td.health_line(
        json.dumps({"status": "ok", "tilt": {**RECORDING, "would_trips": 2}}))
    assert "not recording (no token)" in td.health_line(
        json.dumps({"status": "ok", "tilt": {"record": False, "record_refused": "no token"}}))
    assert "tilt=" not in td.health_line(json.dumps({"status": "ok", "tilt": {"record": False}}))


@pytest.mark.parametrize("keys", [
    td.BASE_KEYS,                                                 # no --with-kit: no drop guard
    {**KIT_KEYS, "ROBOT_DEPTH": ""},                              # a --key dropped the driver
    {**KIT_KEYS, "ROBOT_DEPTH_DROP": "off"},
    {**KIT_KEYS, "ROBOT_DEPTH_DROP": "evidence"},
])
def test_tilt_record_is_refused_unless_the_drop_guard_is_armed(can_record, keys):
    """The user, 2026-12-04: "Require the drop guard"."""
    with pytest.raises(SystemExit, match="drop guard armed"):
        td.tilt_record_keys("x", {}, True, False, dict(keys))


def test_tilt_record_without_with_kit_is_refused_on_the_command_line(can_record, monkeypatch):
    monkeypatch.setattr(td, "resolve", lambda rev: "a" * 40)
    with pytest.raises(SystemExit, match="drop guard armed"):
        td.main(["board", "--check", "--tilt-record"])


@pytest.mark.parametrize("reported", ["off", "evidence", None])
def test_a_board_recording_without_an_armed_drop_guard_is_put_back(locks, no_bundle, capsys,
                                                                   can_record, reported):
    keys = {**KIT_KEYS, **td.tilt_record_keys("x", {}, True, False, KIT_KEYS)}
    b = FakeBoard(rev="abc1234", tilt=dict(RECORDING), drop=reported)
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, keys, "vision-picar-ros:plan-3.221") == 1
    out = capsys.readouterr().out
    assert ("drop" in out) and "back as found" in out


def test_a_recording_board_whose_oakd_sees_nothing_is_put_back(locks, no_bundle, capsys, can_record):
    """Review: depth.drop "on" is the drop block's mode; record mode needs
    the camera's frames fresh too."""
    keys = {**KIT_KEYS, **td.tilt_record_keys("x", {}, True, False, KIT_KEYS)}
    b = FakeBoard(rev="abc1234", tilt=dict(RECORDING), drop="on", fresh=False)
    assert td.board_run(b, "origin/dev", "abc1234" + "0" * 33, keys, "vision-picar-ros:plan-3.221") == 1
    out = capsys.readouterr().out
    assert "the OAK-D is not seeing" in out and "back as found" in out


def test_the_live_probe_reads_both_guards():
    import subprocess
    import sys
    run = lambda h: subprocess.run([sys.executable, "-c", td.LIVE_PROBE], input=json.dumps(h),  # noqa: E731
                                   text=True).returncode
    assert run({"tilt": {"state": "watching"}, "depth": {"fresh": True}}) == 0
    assert run({"tilt": {"state": "no_imu"}, "depth": {"fresh": True}}) == 1
    assert run({"tilt": {"state": "watching"}, "depth": {"fresh": False}}) == 1
    assert run({"tilt": {"state": "watching"}}) == 1


# ---------- 3.390: restart [--tilt-record] ----------

SHA = "abc1234" + "0" * 33


class StartingBoard(FakeBoard):
    """3.390: a board whose picar-stack start is the real thing for record
    mode -- `robot.tilt_guard.record_at_start()` on the drop-in's keys and
    the token file (in `tmp`), and `/health`'s `tilt` from a real
    `TiltGuard` -- so the one-shot token's rule is the server's own, not a
    copy. The guard is shown watching (no IMU here; the board tests read
    the live guards elsewhere). `bare_restart()` is a restart of the unit
    with no command, as on 2026-12-10."""

    def __init__(self, tmp, keys, **kw):
        super().__init__(rev="abc1234", drop="on",
                         state={"sha": SHA, "service_head": "1" * 40, "units": {}}, **kw)
        self.token_path = str(tmp / "picar-tilt-record")
        self.dropin_text = td.dropin_text(keys)
        self.starts = 0
        self.bare_restart()

    def bare_restart(self):
        from robot.tilt_guard import TiltGuard, record_at_start
        keys = td.dropin_keys(self.dropin_text)
        record, refused = record_at_start(keys.get("ROBOT_MODE", "sim"), environ=keys,
                                          token_path=self.token_path)
        guard = TiltGuard(object(), record=record)
        guard.record_refused = refused
        self.tilt = {**guard.status(), "state": "watching"}
        self.starts += 1

    def sh(self, script, change=True, check=True, timeout=300):
        import os
        import re
        if not change and f"cat {td.DROPIN}" in script:
            self.log.append(("read", script))
            return self.dropin_text
        out = super().sh(script, change, check, timeout)
        if change and not self.dry and "systemctl start picar-stack" in script:
            m = re.search(r"printf %s '(.*?)' \| sudo -n tee", script, re.S)
            self.dropin_text = m.group(1)
            t = re.search(rf"printf %s (\S+) > {re.escape(td.TILT_TOKEN)}", script)
            if t:
                with open(self.token_path, "w") as f:
                    f.write(t.group(1))
            elif f"rm -f {td.TILT_TOKEN}" in script and os.path.exists(self.token_path):
                os.remove(self.token_path)
            self.bare_restart()
        return out


def test_restart_sets_record_mode_only_when_asked_and_the_token_stays_one_shot(
        locks, can_record, tmp_path, capsys):
    """C1: twice, the second time without the flag; then a bare restart."""
    import os
    b = StartingBoard(tmp_path, KIT_KEYS)
    assert b.tilt["record"] is False
    assert td.restart(b, True) == 0
    assert b.tilt["record"] is True and b.tilt["record_active"] is True
    assert "ROBOT_TILT_RECORD=" in b.dropin_text
    assert not os.path.exists(b.token_path)                 # spent by the start
    out = capsys.readouterr().out
    assert out.startswith("!! THE TILT GUARD IS RECORDING") and "tilt=RECORDING" in out
    b.bare_restart()                                        # 2026-12-10: the unit restarted
    assert b.tilt["record"] is False and "no token" in b.tilt["record_refused"]
    assert td.restart(b, True) == 0 and b.tilt["record"] is True
    assert td.restart(b, False) == 0                        # the second, without the flag
    assert b.tilt["record"] is False and b.tilt["record_refused"] is None
    assert "ROBOT_TILT_RECORD" not in b.dropin_text and not os.path.exists(b.token_path)
    assert "RECORDING" not in capsys.readouterr().out.split("== picar-stack restarted")[-1]
    b.bare_restart()
    assert b.tilt["record"] is False
    assert "release" not in locks                           # the test day keeps the board


def test_restart_keeps_every_other_key_as_the_test_day_set_it(locks, can_record, tmp_path):
    keys = {**KIT_KEYS, "EXPLORE_HAZARDS": "both"}
    b = StartingBoard(tmp_path, keys)
    assert td.restart(b, True) == 0
    got = td.dropin_keys(b.dropin_text)
    assert {k: v for k, v in got.items() if k != "ROBOT_TILT_RECORD"} == keys


def test_a_bare_restart_after_board_tilt_record_comes_up_not_recording(
        locks, no_bundle, can_record, tmp_path):
    """C1: the token `board` writes is spent by its start, so a later restart
    of the unit, with the same drop-in, does not record."""
    keys = {**KIT_KEYS, **td.tilt_record_keys("x", {}, True, False, KIT_KEYS)}
    b = StartingBoard(tmp_path, KIT_KEYS)
    b.state = None                                         # board sets up from nothing
    assert td.board_run(b, "origin/dev", SHA, keys, "vision-picar-ros:plan-3.221") == 0
    assert b.tilt["record"] is True
    b.bare_restart()
    assert b.tilt["record"] is False


@pytest.mark.parametrize("keys, match", [
    ({**KIT_KEYS, "ROBOT_DEPTH_DROP": "off"}, "refused with --attended"),   # an --attended day
    (dict(td.BASE_KEYS), "drop guard armed"),                               # board without --with-kit
    ({**KIT_KEYS, "ROBOT_DEPTH_DROP": "evidence"}, "drop guard armed"),
    ({**KIT_KEYS, "ROBOT_MODE": "sim"}, "hardware only"),
])
def test_restart_refuses_tilt_record_as_board_does(locks, can_record, tmp_path, keys, match):
    """C2: on the drop-in's keys, before the lock and any change."""
    b = StartingBoard(tmp_path, keys)
    with pytest.raises(SystemExit, match=match):
        td.restart(b, True)
    assert b.changes() == [] and locks == [] and b.starts == 1


@pytest.mark.parametrize("has, axes, match", [
    (False, True, "not read at this revision"),
    (True, False, "axes are not measured"),
])
def test_restart_refuses_at_a_revision_that_cannot_record(locks, tmp_path, monkeypatch,
                                                          has, axes, match):
    seen = []
    monkeypatch.setattr(td, "have_commit", lambda sha: True)
    monkeypatch.setattr(td, "code_has", lambda rev, path, name: seen.append(rev) or has)
    monkeypatch.setattr(td, "axes_measured", lambda rev: seen.append(rev) or axes)
    b = StartingBoard(tmp_path, KIT_KEYS)
    with pytest.raises(SystemExit, match=match):
        td.restart(b, True)
    assert seen and set(seen) == {SHA}                     # the revision the board runs
    assert b.changes() == [] and locks == []


def test_restart_without_a_test_day_is_refused(locks, tmp_path):
    b = FakeBoard()
    with pytest.raises(SystemExit, match="no test day is set up"):
        td.restart(b, False)
    assert b.changes() == [] and locks == []


@pytest.mark.parametrize("flag", [["--key", "ROBOT_TILT_RECORD=abc"], ["--with-kit"], ["--attended"],
                                  ["--key", "ROBOT_DEPTH_DROP=off"]])
def test_restart_takes_no_key_kit_or_attended(flag, capsys):
    with pytest.raises(SystemExit) as e:
        td.main(["restart", "--tilt-record", *flag])
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err


def test_restart_on_a_busy_board_changes_nothing(monkeypatch, can_record, tmp_path, capsys):
    class Busy:
        returncode, stdout, stderr = 75, "board busy: another session", ""
    monkeypatch.setattr(td, "lock", lambda cmd, *e: Busy())
    b = StartingBoard(tmp_path, KIT_KEYS)
    assert td.restart(b, True) == 75
    out = capsys.readouterr().out
    assert b.changes() == [] and "nothing changed" in out
    assert "RECORDING" not in out                          # review: no banner unless it runs


def test_restart_whose_server_does_not_record_puts_the_board_back(locks, can_record, tmp_path,
                                                                  capsys):
    """C2: /health must agree after the start."""
    class Spent(StartingBoard):
        def bare_restart(self):                            # the token gone before the start
            import os
            if os.path.exists(self.token_path):
                os.remove(self.token_path)
            super().bare_restart()
    b = Spent(tmp_path, KIT_KEYS)
    assert td.restart(b, True) == 1
    out = capsys.readouterr().out
    assert "not recording the tilt guard" in out and "back as found" in out
    assert locks[-1] == "release"


def test_restart_whose_server_records_unasked_puts_the_board_back(locks, can_record, tmp_path,
                                                                  capsys):
    class Sticky(StartingBoard):
        def bare_restart(self):
            super().bare_restart()
            if self.starts > 1:
                self.tilt = dict(RECORDING)
    b = Sticky(tmp_path, KIT_KEYS)
    assert td.restart(b, False) == 1
    assert "--tilt-record was not given" in capsys.readouterr().out


def test_dropin_keys_reads_what_dropin_text_writes():
    keys = {**KIT_KEYS, "ROBOT_TILT_RECORD": "ab" * 16}
    assert td.dropin_keys(td.dropin_text(keys)) == keys
    assert td.dropin_keys("") == {}


def test_restart_refuses_a_revision_this_checkout_lacks(locks, can_record, tmp_path, monkeypatch):
    """Review: refused for the right reason, not as a revision without the key."""
    monkeypatch.setattr(td, "have_commit", lambda sha: False)
    b = StartingBoard(tmp_path, KIT_KEYS)
    with pytest.raises(SystemExit, match="does not have"):
        td.restart(b, True)
    assert b.changes() == [] and locks == []


def test_restart_under_ros_drive_waits_for_the_bridge(locks, can_record, tmp_path):
    b = StartingBoard(tmp_path, {**KIT_KEYS, "ROBOT_DRIVE": "ros"})
    assert td.restart(b, True) == 0
    assert any("localhost:8090/health" in s for _, s in b.log)
    assert not any("docker" in s for s in b.changes())     # the container is left running


def test_have_commit_reads_this_checkout():
    assert td.have_commit("HEAD") is True
    assert td.have_commit("0" * 40) is False


def test_3403_the_rehearsal_names_its_own_level(monkeypatch):
    # Thermos 2026-12-22: rehearse() took the desktop lock with no level, so
    # with no PICAR_LOCK_PRIORITY it was refused before it started.
    import contextlib
    monkeypatch.syspath_prepend(os.path.join(td.ROOT, "tools"))
    import desktop_lock
    seen = {}

    @contextlib.contextmanager
    def held(mode, why="", **kw):
        seen.update(kw, mode=mode)
        yield None
    monkeypatch.setattr(desktop_lock, "held", held)
    monkeypatch.setattr(td, "_rehearse", lambda *a, **k: 0)
    monkeypatch.delenv("PICAR_LOCK_PRIORITY", raising=False)
    assert td.rehearse({}, [], 1.0, "explore") == 0
    assert seen == {"mode": "shared", "default": "normal"}
