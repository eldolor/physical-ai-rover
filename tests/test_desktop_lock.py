# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/desktop_lock.py -- 3.128's shared/exclusive desktop lock, on real
flock(2) between real processes, in a temporary lock directory."""

import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock as dl  # noqa: E402

TOOL = os.path.join(ROOT, "tools", "desktop_lock.py")
pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="flock needs POSIX")

WORKER = """
import os, sys, time
log, name, go = sys.argv[1:4]
def w(s):
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, (s + "\\n").encode())
    os.close(fd)
w(name + " start")
while go != "-" and not os.path.exists(go):
    time.sleep(0.02)
w(name + " end")
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A lock directory of its own, and an environment that holds nothing:
    the suite itself runs under `ready`'s shared hold."""
    d = tmp_path / "git"
    d.mkdir()
    monkeypatch.setenv("PICAR_DESKTOP_LOCK_DIR", str(d))
    monkeypatch.delenv(dl.ENV, raising=False)
    monkeypatch.delenv("PICAR_HEAVY_LOCK", raising=False)
    (tmp_path / "worker.py").write_text(WORKER)
    return tmp_path


def env():
    return dict(os.environ)


def start(box, mode, name, go="-", extra=()):
    """`desktop_lock.py <mode> -- worker`, logging `name start/end`; the
    worker waits for the file `go` unless it is "-"."""
    gate = str(box / go) if go != "-" else "-"
    return subprocess.Popen([sys.executable, TOOL, mode, *extra, "--why", name, "--",
                             sys.executable, str(box / "worker.py"), str(box / "log"),
                             name, gate], env=env(), stderr=subprocess.PIPE, text=True)


def log(box):
    p = box / "log"
    return p.read_text().split("\n")[:-1] if p.exists() else []


def until(pred, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


def release(box, go):
    (box / go).write_text("")


def finish(*procs):
    for p in procs:
        assert p.wait(timeout=20) == 0, p.stderr.read()


def test_shared_holders_run_together_and_exclusive_runs_alone(box):
    s1, s2 = start(box, "shared", "S1", "g1"), start(box, "shared", "S2", "g2")
    until(lambda: {"S1 start", "S2 start"} <= set(log(box)))
    e = start(box, "exclusive", "E", "gE")
    time.sleep(0.5)
    assert "E start" not in log(box), "exclusive ran beside shared holders"
    release(box, "g1")
    release(box, "g2")
    until(lambda: "E start" in log(box))
    s3 = start(box, "shared", "S3")
    time.sleep(0.5)
    assert "S3 start" not in log(box), "shared ran beside an exclusive holder"
    release(box, "gE")
    finish(s1, s2, e, s3)
    L = log(box)
    assert L.index("E start") > max(L.index("S1 end"), L.index("S2 end"))
    assert L.index("S3 start") > L.index("E end")


def test_a_waiting_exclusive_is_not_starved_by_later_shared_jobs(box):
    s1 = start(box, "shared", "S1", "g1")
    until(lambda: "S1 start" in log(box))
    e = start(box, "exclusive", "E")
    until(lambda: dl.gate_waiting(str(box / "git")))
    s2 = start(box, "shared", "S2")
    time.sleep(0.5)
    assert "S2 start" not in log(box), "a later shared job passed the queued exclusive"
    release(box, "g1")
    finish(s1, e, s2)
    L = log(box)
    assert L.index("E start") < L.index("E end") < L.index("S2 start")


OLD_STYLE = """
import fcntl, os, sys, time
path, log, go = sys.argv[1:4]
f = open(path, "a+")
fcntl.flock(f, fcntl.LOCK_EX)
fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
os.write(fd, b"OLD start\\n")
while go != "-" and not os.path.exists(go):
    time.sleep(0.02)
os.write(fd, b"OLD end\\n")
"""


def old_style(box, go="-"):
    return subprocess.Popen([sys.executable, "-c", OLD_STYLE, str(box / "git" / dl.LOCK),
                             str(box / "log"), str(box / go) if go != "-" else "-"],
                            env=env(), stderr=subprocess.PIPE, text=True)


def test_a_holder_that_predates_the_tool_still_excludes_and_is_excluded(box):
    old = old_style(box, "gO")
    until(lambda: "OLD start" in log(box))
    s, e = start(box, "shared", "S"), start(box, "exclusive", "E")
    time.sleep(0.5)
    assert not {"S start", "E start"} & set(log(box))
    release(box, "gO")
    finish(old, s, e)
    (box / "log").unlink()
    s = start(box, "shared", "S", "gS")
    until(lambda: "S start" in log(box))
    old = old_style(box)
    time.sleep(0.5)
    assert "OLD start" not in log(box), "an old-style exclusive ran beside a shared holder"
    release(box, "gS")
    finish(s, old)
    L = log(box)
    assert L.index("OLD start") > L.index("S end")


def nested(box, outer, inner):
    return subprocess.run([sys.executable, TOOL, outer, "--", sys.executable, TOOL, inner,
                           "--", sys.executable, "-c", "pass"],
                          env=env(), capture_output=True, text=True, timeout=20)


def test_requests_under_a_holder_pass_through_or_fail_at_once(box):
    assert nested(box, "exclusive", "exclusive").returncode == 0
    assert nested(box, "exclusive", "shared").returncode == 0
    assert nested(box, "shared", "shared").returncode == 0
    r = nested(box, "shared", "exclusive")
    assert r.returncode == 1 and "under a shared one" in r.stderr


def test_a_token_whose_holder_is_gone_or_holds_nothing_is_not_trusted(box):
    """A PICAR_DESKTOP_LOCK that outlived its hold (a daemon or tmux started
    under it) must not let a later job past a live holder."""
    e = start(box, "exclusive", "E", "gE")
    until(lambda: "E start" in log(box))
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    for token in (f"exclusive:{dead.pid}", f"exclusive:{os.getpid()}", "exclusive"):
        r = subprocess.run([sys.executable, TOOL, "shared", "--no-wait", "--", "true"],
                           env={**env(), dl.ENV: token}, capture_output=True, text=True,
                           timeout=20)
        assert r.returncode == dl.BUSY, (token, r.stderr)
    release(box, "gE")
    finish(e)


@pytest.mark.skipif(not shutil.which("flock") or not os.path.exists("/proc/locks"),
                    reason="flock(1) and /proc/locks are Linux's")
def test_a_shell_flock_around_the_tool_is_seen_not_deadlocked(box):
    lock = str(box / "git" / dl.LOCK)
    open(lock, "a").close()
    inner = f"{sys.executable} {TOOL} shared -- {sys.executable} -c pass"
    # flock(1) as the parent, then a descriptor the shell holds.
    for cmd in ([shutil.which("flock"), lock, "sh", "-c", inner],
                ["bash", "-c", f"exec 9>>{lock}; flock 9; {inner}"]):
        r = subprocess.run(cmd, env=env(), capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr


def test_no_wait_says_busy_and_status_names_the_holders(box):
    e = start(box, "exclusive", "the-live-run", "gE")
    until(lambda: "the-live-run start" in log(box))
    r = subprocess.run([sys.executable, TOOL, "shared", "--no-wait", "--", "true"],
                       env=env(), capture_output=True, text=True, timeout=20)
    assert r.returncode == dl.BUSY and "the-live-run" in r.stderr
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (box / "git" / dl.NOTES / f"{dead.pid}.1").write_text("shared pid gone\n")
    out = subprocess.run([sys.executable, TOOL, "status"], env=env(),
                         capture_output=True, text=True, timeout=20).stdout
    assert out.startswith("EXCLUSIVE") and "exclusive pid" in out and "the-live-run" in out
    assert "gone" not in out and not (box / "git" / dl.NOTES / f"{dead.pid}.1").exists()
    release(box, "gE")
    finish(e)
    assert subprocess.run([sys.executable, TOOL, "status"], env=env(), capture_output=True,
                          text=True, timeout=20).stdout.strip() == "FREE"


HEAVY = """
import os, sys
sys.path.insert(0, sys.argv[1])
import tests.demo_explore as de
de.heavy_lock()
de.heavy_lock()                 # a second call in one process is a no-op
print(os.environ.get("PICAR_DESKTOP_LOCK"))
"""


def test_heavy_lock_is_the_exclusive_hold_and_keeps_its_line(box):
    s = start(box, "shared", "S", "gS")
    until(lambda: "S start" in log(box))
    p = subprocess.Popen([sys.executable, "-c", HEAVY, ROOT], cwd=ROOT, env=env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    until(lambda: dl.gate_waiting(str(box / "git")))
    release(box, "gS")
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, err
    assert out.strip() == f"exclusive:{p.pid}" and dl.WAIT_LINE in err and "shared pid" in err
    finish(s)
    assert not os.listdir(box / "git" / dl.NOTES), "a finished run left its note"
    assert (box / "git" / dl.LOCK).read_text() == ""
    # PICAR_HEAVY_LOCK=0 skips it, even beside an exclusive holder.
    e = start(box, "exclusive", "E", "gE")
    until(lambda: "E start" in log(box))
    r = subprocess.run([sys.executable, "-c", HEAVY, ROOT], cwd=ROOT, timeout=60,
                       env={**env(), "PICAR_HEAVY_LOCK": "0"}, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "None"
    release(box, "gE")
    finish(e)


UNQUEUED = """
import os, sys
sys.path.insert(0, sys.argv[1])
import desktop_lock as dl
log, name = sys.argv[2:4]
def w(s):
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, (s + "\\n").encode())
    os.close(fd)
with dl.held("shared", name, queue=False):
    w(name + " start")
    w(name + " end")
"""


def unqueued(box, name):
    return subprocess.Popen([sys.executable, "-c", UNQUEUED, os.path.join(ROOT, "tools"),
                             str(box / "log"), name], env=env(), stderr=subprocess.PIPE,
                            text=True)


def test_an_unqueued_shared_job_passes_a_queued_exclusive_but_never_runs_beside_one(box):
    """3.129: the push gate's fast tier does not wait behind a queued live
    run (which waits behind someone's training), and still never runs
    beside a live run that holds the lock."""
    s1 = start(box, "shared", "S1", "g1")
    until(lambda: "S1 start" in log(box))
    e = start(box, "exclusive", "E", "gE")
    until(lambda: dl.gate_waiting(str(box / "git")))
    u = unqueued(box, "PUSH")
    finish(u)                                  # passed the queue while S1 still holds
    assert "E start" not in log(box)
    release(box, "g1")
    until(lambda: "E start" in log(box))
    u2 = unqueued(box, "PUSH2")
    time.sleep(0.5)
    assert "PUSH2 start" not in log(box), "an unqueued job ran beside an exclusive holder"
    release(box, "gE")
    finish(s1, e, u2)
    L = log(box)
    assert L.index("PUSH start") < L.index("E start") and L.index("PUSH2 start") > L.index("E end")


TRAINER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import desktop_lock as dl
log, go = sys.argv[2:4]
def w(s):
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, (s + "\\n").encode())
    os.close(fd)
dl.hold_for_life("shared", "a trainer")
w("T start")
while not os.path.exists(go):
    if dl.step_aside():
        w("T back")
    time.sleep(0.05)
w("T end")
"""


def test_a_long_shared_job_steps_aside_for_a_queued_exclusive(box):
    """3.129: a training loop calling step_aside() between iterations lets
    a queued live run go first, then carries on."""
    t = subprocess.Popen([sys.executable, "-c", TRAINER, os.path.join(ROOT, "tools"),
                          str(box / "log"), str(box / "gT")], env=env(),
                         stderr=subprocess.PIPE, text=True)
    until(lambda: "T start" in log(box))
    time.sleep(0.5)
    assert "T back" not in log(box), "stepped aside with nothing queued"
    for _ in range(2):                 # a --no-wait grab holds the gate <= GRACE_S
        r = subprocess.run([sys.executable, TOOL, "exclusive", "--no-wait", "--", "true"],
                           env=env(), capture_output=True, timeout=20)
        assert r.returncode == dl.BUSY
    assert "T back" not in log(box), "stepped aside for a job that was not waiting"
    e = start(box, "exclusive", "E", "gE")
    until(lambda: "E start" in log(box))
    time.sleep(0.3)
    assert "T back" not in log(box), "took the lock back while the exclusive job ran"
    release(box, "gE")
    until(lambda: "T back" in log(box))
    release(box, "gT")
    finish(e, t)
    L = log(box)
    assert L.index("E end") < L.index("T back")
    assert "stepping aside" in t.stderr.read()


def test_step_aside_is_a_no_op_without_a_hold_of_its_own(box):
    """Under a wrapper the parent holds the lock; the child cannot let it go."""
    r = subprocess.run([sys.executable, TOOL, "shared", "--", sys.executable, "-c",
                        f"import sys; sys.path.insert(0, {os.path.join(ROOT, 'tools')!r}); "
                        "import desktop_lock as dl; dl.hold_for_life('shared'); "
                        "print(dl.step_aside())"],
                       env=env(), capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and r.stdout.strip() == "False", r.stderr


# ---------- 3.326: suite slots, the free-memory gate, OOM order ----------

SLOT_HOLDER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import desktop_lock as dl
log, name, go = sys.argv[2:5]
def w(s):
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, (s + "\\n").encode())
    os.close(fd)
with dl.suite_slot(name, poll_s=0.05):
    w(name + " start")
    while not os.path.exists(go):
        time.sleep(0.02)
    w(name + " end")
"""


@pytest.fixture
def slots(box, monkeypatch):
    monkeypatch.delenv(dl.SLOT_ENV, raising=False)
    monkeypatch.setenv("PICAR_SUITE_SLOTS", "2")
    monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", "0")
    monkeypatch.setenv("PICAR_SUITE_SWAP_SHARE", "0")   # 3.391: the host's swap stays out
    (box / "slot.py").write_text(SLOT_HOLDER)
    return box


def _slot_proc(box, name):
    return subprocess.Popen([sys.executable, str(box / "slot.py"), os.path.join(ROOT, "tools"),
                             str(box / "log"), name, str(box / f"go-{name}")],
                            env=env(), stderr=subprocess.PIPE, text=True)


def _log(box):
    p = box / "log"
    return p.read_text().split("\n")[:-1] if p.exists() else []


def _until(cond, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_one_suite_at_a_time_by_default(slots, monkeypatch):
    """3.326, amended 2026-12-17: with no override, a second suite waits for
    the first."""
    monkeypatch.delenv("PICAR_SUITE_SLOTS")
    a = _slot_proc(slots, "a")
    b = None
    try:
        assert _until(lambda: _log(slots) == ["a start"])
        (slots / "go-b").touch()
        b = _slot_proc(slots, "b")
        assert not _until(lambda: len(_log(slots)) > 1, timeout=3.0)
        (slots / "go-a").touch()
        assert _until(lambda: _log(slots) == ["a start", "a end", "b start", "b end"])
        assert dl.SLOT_WAIT_LINE in b.communicate(timeout=20)[1]
    finally:
        for p in (a, b):
            if p is not None:
                p.kill()
                p.communicate()


def test_a_third_suite_waits_for_one_of_two_slots(slots):
    """3.326 criterion 1: two suite slots; a third request waits until one
    of the first two lets go, then runs."""
    a, b = _slot_proc(slots, "a"), _slot_proc(slots, "b")
    procs = [a, b]
    try:
        assert _until(lambda: {"a start", "b start"} <= set(_log(slots)))
        c = _slot_proc(slots, "c")
        procs.append(c)
        time.sleep(0.6)
        assert "c start" not in _log(slots)          # both slots taken
        (slots / "go-a").touch()
        assert _until(lambda: "c start" in _log(slots))
        log = _log(slots)
        assert log.index("a end") < log.index("c start")
        (slots / "go-b").touch()
        (slots / "go-c").touch()
        for p in procs:
            assert p.wait(timeout=20) == 0
        assert dl.SLOT_WAIT_LINE in c.stderr.read()
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()


def test_a_slot_holders_child_passes_through_and_a_stale_one_does_not(slots, monkeypatch):
    """3.326 criterion 2: PICAR_SUITE_SLOT naming a live holder passes at
    once (a suite under `ready`); a dead pid's value takes a slot."""
    monkeypatch.setenv("PICAR_SUITE_SLOTS", "1")
    with dl.suite_slot("parent") as mine:
        assert mine == str(os.getpid())
        monkeypatch.setenv(dl.SLOT_ENV, mine)
        with dl.suite_slot("child") as child:          # would deadlock if it waited
            assert child == mine
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        # a dead pid, and a live process that is not an ancestor (a reused pid)
        for pid in (dead.pid, stranger.pid):
            monkeypatch.setenv(dl.SLOT_ENV, str(pid))
            with dl.suite_slot("not a holder of ours") as got:
                assert got == str(os.getpid())
    finally:
        stranger.kill()
        stranger.wait()


def test_the_memory_gate_waits_below_the_floor(slots, monkeypatch, capsys):
    """3.326 criterion 3: below the floor the holder waits and says so;
    at or above it, or with no floor, or no /proc/meminfo, it does not."""
    readings = iter([1000, 2000, 5000])
    monkeypatch.setattr(dl, "mem_available_mb", lambda: next(readings))
    monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", "4096")
    with dl.suite_slot("low", out=sys.stdout, poll_s=0.01):
        pass
    out = capsys.readouterr().out
    assert out.count(dl.MEM_WAIT_LINE) == 1 and "1000 MB available" in out
    with pytest.raises(StopIteration):
        next(readings)                                   # it read until 5000
    for floor, reading in (("4096", 9000), ("0", 10), ("4096", None)):
        monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", floor)
        monkeypatch.setattr(dl, "mem_available_mb", lambda r=reading: r)
        with dl.suite_slot("free", out=sys.stdout, poll_s=0.01):
            pass
        assert dl.MEM_WAIT_LINE not in capsys.readouterr().out


def test_the_memory_gate_gives_up_and_lets_the_slot_go(slots, monkeypatch):
    """3.326 (review): memory that never frees fails the fast tier after
    PICAR_SUITE_MEM_WAIT_S, saying why, instead of holding a slot for ever."""
    monkeypatch.setenv("PICAR_SUITE_SLOTS", "1")
    monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", "4096")
    monkeypatch.setenv("PICAR_SUITE_MEM_WAIT_S", "0")
    monkeypatch.setattr(dl, "mem_available_mb", lambda: 100)
    with pytest.raises(dl.Busy, match="100 MB"):
        with dl.suite_slot("starved", poll_s=0.01):
            pytest.fail("ran without the memory")
    monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", "0")
    with dl.suite_slot("next", poll_s=0.01) as got:     # the one slot was let go
        assert got == str(os.getpid())


def _own_score() -> int:
    return int(open("/proc/self/oom_score_adj").read())


@pytest.mark.skipif(not os.path.exists("/proc/self/oom_score_adj"), reason="Linux only")
def test_commands_the_tool_runs_die_first(box, monkeypatch):
    """3.326 criterion 4: a command run by `desktop_lock.py shared` starts
    with oom_score_adj 1000, so the kernel kills it before the app. Under
    `ready` this process is at 1000 already and a child inherits it, so the
    real probe proves nothing there; the call is checked directly too."""
    if _own_score() < dl.OOM_SCORE:
        out = subprocess.run([sys.executable, TOOL, "shared", "--why", "oom", "--",
                              "cat", "/proc/self/oom_score_adj"],
                             env=env(), capture_output=True, text=True, timeout=30)
        assert out.returncode == 0 and out.stdout.strip() == str(dl.OOM_SCORE)
    seen = {}

    class P:
        def __init__(self, cmd, env=None, preexec_fn=None):
            seen.update(cmd=cmd, preexec_fn=preexec_fn)

        def wait(self):
            return 0
    monkeypatch.setattr(dl, "_SCOPE", [False])      # no systemd-run probe through the fake
    monkeypatch.setattr(dl.subprocess, "Popen", P)
    monkeypatch.setattr(dl.signal, "signal", lambda *a: None)
    assert dl.cmd_run("shared", "oom", ["true"], True) == 0
    assert seen["preexec_fn"] is dl.oom_first and seen["cmd"][-1] == "true"


def test_own_scope_is_off_on_request_and_wraps_in_place(monkeypatch):
    """3.326 (review): PICAR_OWN_SCOPE=0 leaves the command alone; with a
    scope the command is the last thing systemd-run is given, after `--`."""
    monkeypatch.setenv("PICAR_OWN_SCOPE", "0")
    assert dl.own_scope(["pytest", "-q"]) == ["pytest", "-q"]
    monkeypatch.delenv("PICAR_OWN_SCOPE")
    monkeypatch.setattr(dl, "_SCOPE", [True])
    assert dl.own_scope(["pytest", "-q"])[-3:] == ["--", "pytest", "-q"]
    monkeypatch.setattr(dl, "_SCOPE", [False])
    assert dl.own_scope(["pytest", "-q"]) == ["pytest", "-q"]


def test_a_scoped_command_leaves_its_parents_cgroup(monkeypatch):
    """3.326 (review): where systemd-run works, the command runs in a cgroup
    of its own, so systemd-oomd killing it does not kill its parent (the
    Claude app on 2026-12-02)."""
    monkeypatch.delenv("PICAR_OWN_SCOPE", raising=False)
    monkeypatch.setattr(dl, "_SCOPE", [])
    cmd = dl.own_scope(["cat", "/proc/self/cgroup"])
    if cmd[0] != "systemd-run":
        pytest.skip("no systemd user scope here")
    mine = open("/proc/self/cgroup").read()
    theirs = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    assert theirs.strip() and theirs != mine and ".scope" in theirs


def test_the_memory_floor_scales_down_on_a_smaller_host(monkeypatch):
    """3.326 (Thermos): the floor is 6 GB on the 15 GB desktop and 40% of
    RAM on a smaller host, so the 8 GB Jetson's pushes are not refused; an
    explicit PICAR_SUITE_MIN_FREE_MB wins."""
    monkeypatch.delenv("PICAR_SUITE_MIN_FREE_MB", raising=False)
    for total, floor in ((15214, 6085), (7620, 3048), (65536, dl.SUITE_MIN_FREE_MB)):
        monkeypatch.setattr(dl, "_meminfo_mb", lambda key, t=total: t)
        assert dl.mem_floor_mb() == floor
    monkeypatch.setattr(dl, "_meminfo_mb", lambda key: None)
    assert dl.mem_floor_mb() == dl.SUITE_MIN_FREE_MB
    monkeypatch.setenv("PICAR_SUITE_MIN_FREE_MB", "0")
    assert dl.mem_floor_mb() == 0


def _meminfo(**mb):
    return lambda key: mb.get(key)


def test_swap_in_use_takes_from_the_room(slots, monkeypatch):
    """3.391 criterion 1: the room is MemAvailable less half the swap
    headroom missing (free swap short of 4 GB, or of all the swap there is).
    2026-12-19 21:00 (sar): 6410 MB available, 3757 of 4096 MB swap used;
    the 3.326 gate let a fast tier start, the 3.391 gate holds it."""
    monkeypatch.delenv("PICAR_SUITE_SWAP_SHARE")
    monkeypatch.delenv("PICAR_SUITE_MIN_FREE_MB")
    dec19 = _meminfo(MemTotal=15214, MemAvailable=6410, SwapTotal=4096, SwapFree=339)
    monkeypatch.setattr(dl, "_meminfo_mb", dec19)
    assert dl.mem_floor_mb() == 6085 and dl.mem_room_mb() == 4531   # 6410 - 3757 / 2
    monkeypatch.setenv("PICAR_SUITE_MEM_WAIT_S", "0")
    with pytest.raises(dl.Busy, match="swap"):
        with dl.suite_slot("dec19", poll_s=0.01):
            pytest.fail("started into a full swap")
    # The same MemAvailable with swap nearly empty starts at once.
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemTotal=15214, MemAvailable=6410,
                                                    SwapTotal=4096, SwapFree=4000))
    with dl.suite_slot("swap free", poll_s=0.01) as got:
        assert got == str(os.getpid())
    # Share 0 is the 3.326 gate; no swap (a container) or no SwapFree line counts none.
    monkeypatch.setattr(dl, "_meminfo_mb", dec19)
    monkeypatch.setenv("PICAR_SUITE_SWAP_SHARE", "0")
    assert dl.mem_room_mb() == 6410
    monkeypatch.delenv("PICAR_SUITE_SWAP_SHARE")
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemAvailable=6410, SwapTotal=0, SwapFree=0))
    assert dl.mem_room_mb() == 6410
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemAvailable=6410))
    assert dl.mem_room_mb() == 6410
    # 16 GB of swap (2026-12-20): 4 GB of it in use costs nothing; only free
    # swap short of 4 GB counts. A reserve of 0 counts no swap.
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemAvailable=6410, SwapTotal=16384,
                                                    SwapFree=12000))
    assert dl.mem_room_mb() == 6410
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemAvailable=6410, SwapTotal=16384,
                                                    SwapFree=339))
    assert dl.mem_room_mb() == 4531
    monkeypatch.setenv("PICAR_SUITE_SWAP_RESERVE_MB", "0")
    assert dl.mem_room_mb() == 6410
    monkeypatch.delenv("PICAR_SUITE_SWAP_RESERVE_MB")
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo())
    assert dl.mem_room_mb() is None


def test_the_suite_scope_carries_the_memory_cap(monkeypatch):
    """3.391 criterion 2: the fast tier's scope gets MemoryMax 8G,
    MemorySwapMax 1G, OOMPolicy=stop and oomd's watch at 20% pressure, as -p
    properties before `--`; 0 turns a limit off, and with no memory limit
    there is no OOMPolicy either."""
    for env in ("PICAR_SUITE_MEMORY_MAX", "PICAR_SUITE_MEMORY_SWAP_MAX", "PICAR_OWN_SCOPE",
                "PICAR_SUITE_OOMD_LIMIT"):
        monkeypatch.delenv(env, raising=False)
    oomd = ["ManagedOOMMemoryPressure=kill", "ManagedOOMMemoryPressureLimit=20%"]
    assert dl.suite_limits() == ["MemoryMax=8G", "MemorySwapMax=1G", *oomd, "OOMPolicy=stop"]
    monkeypatch.setattr(dl, "_SCOPE", [True])
    monkeypatch.setattr(dl, "_PROPS_OK", {tuple(dl.suite_limits()): True})
    cmd = dl.own_scope(["pytest", "-q"], dl.suite_limits(), "picar-suite-1")
    tail = cmd[cmd.index("--"):]
    head = cmd[:cmd.index("--")]
    assert tail == ["--", "pytest", "-q"]
    assert head[-12:] == ["-p", "MemoryMax=8G", "-p", "MemorySwapMax=1G",
                          "-p", oomd[0], "-p", oomd[1], "-p", "OOMPolicy=stop",
                          "--unit", "picar-suite-1"]
    monkeypatch.setenv("PICAR_SUITE_MEMORY_MAX", "6G")
    monkeypatch.setenv("PICAR_SUITE_MEMORY_SWAP_MAX", "0")
    assert dl.suite_limits() == ["MemoryMax=6G", *oomd, "OOMPolicy=stop"]
    monkeypatch.setenv("PICAR_SUITE_MEMORY_MAX", "0")
    assert dl.suite_limits() == [*oomd, "OOMPolicy=stop"]
    for off in ("0%", "0", "0.0%", "00%", "100%", "inf"):
        monkeypatch.setenv("PICAR_SUITE_OOMD_LIMIT", off)
        assert dl.suite_limits() == [], off
    for v in ("35%", "35", "35.0%"):
        monkeypatch.setenv("PICAR_SUITE_OOMD_LIMIT", v)
        assert dl.suite_limits() == [oomd[0], "ManagedOOMMemoryPressureLimit=35%",
                                     "OOMPolicy=stop"], v
    monkeypatch.setenv("PICAR_SUITE_OOMD_LIMIT", "lots")                # not a number
    assert dl.suite_limits() == [*oomd, "OOMPolicy=stop"]
    monkeypatch.setattr(dl, "_SCOPE", [False])        # no systemd: the command alone
    assert dl.own_scope(["pytest"], ["MemoryMax=1G"], "u") == ["pytest"]


def test_a_systemd_that_refuses_the_cap_still_gives_a_scope(monkeypatch, capsys):
    """3.391 (review): the properties are probed once with `true`; refused
    (an older systemd, a typo in PICAR_SUITE_MEMORY_MAX), the command still
    runs in a scope of its own, without them, and says so."""
    monkeypatch.delenv("PICAR_OWN_SCOPE", raising=False)
    monkeypatch.setattr(dl, "_SCOPE", [True])
    monkeypatch.setattr(dl, "_PROPS_OK", {})
    probes = []

    def run(cmd, **kw):
        probes.append(cmd)
        return type("R", (), {"returncode": 1 if any("ManagedOOM" in a or "8GB" in a
                                                     for a in cmd) else 0})()
    monkeypatch.setattr(dl.subprocess, "run", run)
    for _ in range(2):
        cmd = dl.own_scope(["pytest"], ["MemoryMax=8GB"], "u1")
        assert cmd[0] == "systemd-run" and "-p" not in cmd and cmd[-2:] == ["--", "pytest"]
    assert len(probes) == 1 and "MemoryMax=8GB" in probes[0] and probes[0][-1] == "true"
    assert capsys.readouterr().err.count("refused MemoryMax=8GB") == 1
    # A systemd without oomd's properties keeps the memory cap.
    full = ["MemoryMax=8G", "ManagedOOMMemoryPressure=kill", "OOMPolicy=stop"]
    for _ in range(2):
        cmd = dl.own_scope(["pytest"], full, "u2")
        assert "MemoryMax=8G" in cmd and "OOMPolicy=stop" in cmd
        assert not any("ManagedOOM" in a for a in cmd)
    assert capsys.readouterr().err.count("refused oomd's properties") == 1


def test_the_swap_share_is_held_to_zero_to_one(monkeypatch):
    """3.391 (review): a share outside 0..1, not a number, or not finite
    cannot crash the gate or turn swap into room."""
    monkeypatch.setattr(dl, "_meminfo_mb", _meminfo(MemAvailable=6000, SwapTotal=4000,
                                                    SwapFree=2000))
    for v, room in (("inf", 5000), ("nan", 5000), ("x", 5000), ("-1", 6000), ("3", 4000),
                    ("1", 4000), ("0.25", 5500)):
        monkeypatch.setenv("PICAR_SUITE_SWAP_SHARE", v)
        assert dl.mem_room_mb() == room, v


# 3.391: a test that ends a unit in an OOM kill puts GNOME's "memory is
# nearly full" alert on the user's screen (2026-12-20: 19 alerts in 21
# minutes from these two). By hand only, with the desktop lock free.
LIVE_OOM = pytest.mark.skipif(os.environ.get("PICAR_OOM_LIVE_TEST") != "1",
                              reason="a real OOM kill: opt-in, by hand (PICAR_OOM_LIVE_TEST=1)")


@LIVE_OOM
def test_a_capped_scope_is_killed_at_its_cap_and_the_journal_says_so(monkeypatch):
    """3.391 criterion 3: a real scope with a 64 MB cap and no swap, whose
    command asks for 256 MB, is killed by the kernel inside its own cgroup,
    and `scope_oom_kill` reads that from the journal. A scope that ends
    on its own is not reported as killed."""
    monkeypatch.delenv("PICAR_OWN_SCOPE", raising=False)
    monkeypatch.setattr(dl, "_SCOPE", [])
    unit = f"picar-captest-{os.getpid()}-{time.time_ns()}"
    props = ["MemoryMax=64M", "MemorySwapMax=0", "OOMPolicy=stop"]
    cmd = dl.own_scope([sys.executable, "-c", "b = bytearray(256 * 2**20)"], props, unit)
    if cmd[0] != "systemd-run":
        pytest.skip("no systemd user scope here")
    uid = os.getuid()
    base = f"/sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service"
    for d in (base, base + "/app.slice"):      # where `systemd-run --user --scope` puts it
        ctl = d + "/cgroup.subtree_control"
        if not os.path.exists(ctl) or "memory" not in open(ctl).read().split():
            pytest.skip("this host's user manager does not hand scopes a memory controller")
    assert "-p" in cmd, "this systemd refused the cap"
    rc = subprocess.run(cmd, capture_output=True, timeout=60).returncode
    who, peak = dl.scope_oom_kill(unit, wait_s=10)
    assert rc != 0 and who == "kernel", (rc, who, peak)     # a short scope may log no peak
    fine = unit + "-ok"
    assert subprocess.run(dl.own_scope(["true"], props, fine), timeout=60).returncode == 0
    assert dl.scope_oom_kill(fine, wait_s=1) == ("", "")


@LIVE_OOM
@pytest.mark.timing      # oomd's polling decides it: serially, the desktop otherwise quiet
def test_oomd_takes_a_suite_scope_past_its_own_pressure_limit(monkeypatch):
    """3.391 criterion 3b: systemd-oomd watches the suite's scope on its own
    limit and kills that scope, not a sibling. A real scope throttled at a
    40 MB MemoryHigh with no swap stalls on memory at once; with a 1%
    limit held for 1 s, oomd kills it, and `scope_oom_kill` names oomd.
    The process ends itself after 5 s if oomd never acts (well inside the
    session's own 20 s window). Opt-in and by hand only: each kill puts
    GNOME's "memory is nearly full" alert on the screen, and the pressure
    must not land beside a timed run. Run it once, with the desktop lock
    free, and record the result in 3.391's file."""
    import shutil
    if not shutil.which("oomctl") or subprocess.run(
            ["systemctl", "is-active", "--quiet", "systemd-oomd"]).returncode:
        pytest.skip("no systemd-oomd here")
    monkeypatch.delenv("PICAR_OWN_SCOPE", raising=False)
    monkeypatch.setattr(dl, "_SCOPE", [])
    monkeypatch.setattr(dl, "_PROPS_OK", {})
    unit = f"picar-oomdtest-{os.getpid()}-{time.time_ns()}"
    props = ["MemoryHigh=40M", "MemorySwapMax=0", "ManagedOOMMemoryPressure=kill",
             "ManagedOOMMemoryPressureLimit=1%", "ManagedOOMMemoryPressureDurationSec=1s"]
    churn = ("import time\nb, t = [], time.time()\nwhile time.time() - t < 5:\n"
             "    b = (b + [bytearray(8 * 2**20)])[-12:]\n"
             "    for x in b:\n        x[::4096] = bytes(len(x[::4096]))\n")
    cmd = dl.own_scope([sys.executable, "-c", churn], props, unit)
    if cmd[0] != "systemd-run" or "-p" not in cmd:
        pytest.skip("no systemd user scope that takes oomd's properties here")
    rc = subprocess.run(cmd, capture_output=True, timeout=60).returncode
    who, _ = dl.scope_oom_kill(unit, wait_s=10)
    assert rc != 0 and who == "systemd-oomd", (rc, who)


# ---------- 3.403: the priority queue ----------

def queued(box, n):
    """`n` live tickets in the queue."""
    import lock_queue
    return len(lock_queue.waiters(str(box / "git" / dl.QUEUE))) == n


def test_3403_waiters_are_served_high_normal_low(box):
    """Criterion 1: queued low, normal, high behind a holder, served high,
    normal, low; same level, first come first served."""
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    procs = []
    for i, (name, level) in enumerate([("L", "low"), ("N1", "normal"), ("H", "high"),
                                       ("N2", "normal")], 1):
        procs.append(start(box, "exclusive", name, extra=("--priority", level)))
        until(lambda i=i: queued(box, i))
    release(box, "g0")
    finish(e0, *procs)
    starts = [x.split()[0] for x in log(box) if x.endswith(" start")]
    assert starts == ["E0", "H", "N1", "N2", "L"], starts


def test_3403_a_low_waiter_moves_up_as_it_waits(box, monkeypatch):
    """Criterion 2: after one aging step a low waiter ranks as normal and
    goes before a normal waiter that came after it."""
    monkeypatch.setenv("PICAR_LOCK_AGE_S", "1.0")
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    lo = start(box, "exclusive", "L", extra=("--priority", "low"))
    until(lambda: queued(box, 1))
    time.sleep(1.3)
    n = start(box, "exclusive", "N", extra=("--priority", "normal"))
    until(lambda: queued(box, 2))
    release(box, "g0")
    finish(e0, lo, n)
    starts = [x.split()[0] for x in log(box) if x.endswith(" start")]
    assert starts == ["E0", "L", "N"], starts


def test_3403_a_higher_shared_job_passes_a_queued_exclusive_and_a_lower_one_does_not(box):
    """Criterion 3: no shared job passes a queued exclusive one of the same
    or lower priority; a higher one goes first."""
    s1 = start(box, "shared", "S1", "g1")
    until(lambda: "S1 start" in log(box))
    e = start(box, "exclusive", "E", extra=("--priority", "normal"))
    until(lambda: queued(box, 1))
    lo = start(box, "shared", "SL", extra=("--priority", "low"))
    hi = start(box, "shared", "SH", extra=("--priority", "high"))
    until(lambda: "SH start" in log(box))
    time.sleep(0.5)
    assert "SL start" not in log(box), "a low shared job passed a queued normal exclusive"
    release(box, "g1")
    finish(s1, e, lo, hi)
    L = log(box)
    assert L.index("SH start") < L.index("E start") < L.index("E end") < L.index("SL start")


def test_3403_a_killed_waiter_leaves_the_queue(box):
    """Criterion 3: a waiter killed with SIGKILL blocks no one."""
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    k = start(box, "exclusive", "K", extra=("--priority", "high"))
    until(lambda: queued(box, 1))
    n = start(box, "exclusive", "N", extra=("--priority", "low"))
    until(lambda: queued(box, 2))
    k.kill()
    k.wait(timeout=10)
    until(lambda: queued(box, 1))
    release(box, "g0")
    finish(e0, n)
    assert "K start" not in log(box) and "N start" in log(box)


def test_3403_no_wait_is_busy_behind_a_queue_and_leaves_no_ticket(box):
    """Criterion 3: `--no-wait` exits 75 while jobs wait, and never queues."""
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    r = subprocess.run([sys.executable, TOOL, "shared", "--no-wait", "--priority", "high",
                        "--", "true"], env=env(), capture_output=True, timeout=20)
    assert r.returncode == dl.BUSY
    assert queued(box, 0)
    release(box, "g0")
    finish(e0)


def test_3403_status_lists_the_queue_in_serving_order(box):
    """Criterion 5."""
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    lo = start(box, "shared", "slow-sweep", extra=("--priority", "low"))
    until(lambda: queued(box, 1))
    hi = start(box, "exclusive", "live-run", extra=("--priority", "high"))
    until(lambda: queued(box, 2))
    out = subprocess.run([sys.executable, TOOL, "status"], env=env(), capture_output=True,
                         text=True, timeout=20).stdout
    assert out.index("1. high: exclusive") < out.index("live-run") < out.index("2. low: shared")
    assert out.index("2. low: shared") < out.index("slow-sweep")
    assert "waiting" in out
    release(box, "g0")
    finish(e0, lo, hi)


def test_3403_a_bad_priority_is_refused(box):
    r = subprocess.run([sys.executable, TOOL, "shared", "--priority", "urgent", "--", "true"],
                       env=env(), capture_output=True, text=True, timeout=20)
    assert r.returncode != 0 and "priority" in r.stderr


def test_3403_the_order_never_flips_as_tickets_age():
    """Bug pass: a low ticket and a later normal one keep one order at
    every moment (the rank is a virtual arrival, not a level that ages)."""
    import lock_queue
    lo = lock_queue.rank("low", 0, 60.0)
    no = lock_queue.rank("normal", 30 * 10**9, 60.0)
    hi = lock_queue.rank("high", 125 * 10**9, 60.0)
    assert no < lo < hi
    assert lock_queue.rank("normal", 0, 60.0) < lock_queue.rank("normal", 1, 60.0)
    assert [lock_queue.effective("low", 0, s, 60.0) for s in (0, 59, 60, 120, 999)] == [2, 2, 1, 0, 0]


def test_3403_a_hold_passes_its_level_to_the_command(box):
    """Bug pass: a board lock taken under a high desktop hold waits at high."""
    r = subprocess.run([sys.executable, TOOL, "exclusive", "--priority", "high", "--",
                        sys.executable, "-c",
                        "import os; print(os.environ['PICAR_LOCK_PRIORITY'])"],
                       env=env(), capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and r.stdout.strip() == "high", r.stderr


@pytest.mark.parametrize("mode", ["shared", "exclusive"])
def test_3403_a_job_with_no_priority_is_refused_with_the_guide(box, monkeypatch, mode):
    """The user, 2026-12-22: no default; an agent names the level, and the
    refusal says how to pick one."""
    monkeypatch.delenv("PICAR_LOCK_PRIORITY", raising=False)
    r = subprocess.run([sys.executable, TOOL, mode, "--", "true"], env=env(),
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 2, r.stderr
    assert "no priority given" in r.stderr and "low = long background" in r.stderr
    q = box / "git" / dl.QUEUE
    assert not q.exists() or not os.listdir(q), "a refused job left a ticket"


def test_3403_a_code_callers_own_level_and_the_override(box, monkeypatch):
    """`ready`, the push gate, the nightly and live runs name their own level
    in code (`default=`); PICAR_LOCK_PRIORITY overrides it; with neither,
    `acquire` refuses."""
    monkeypatch.delenv("PICAR_LOCK_PRIORITY", raising=False)
    with pytest.raises(dl.lock_queue.NoPriority):
        dl.acquire("shared", "no level")
    h = dl.acquire("shared", "the nightly's own", default="low")
    assert h.level == "low"
    h.release()
    monkeypatch.setenv("PICAR_LOCK_PRIORITY", "high")
    h = dl.acquire("shared", "overridden", default="low")
    assert h.level == "high"
    h.release()
    h = dl.acquire("shared", "the caller's word", priority="normal", default="low")
    assert h.level == "normal"
    h.release()


def test_3403_a_high_job_squeezes_in_ahead_of_normal_exclusive_jobs(box):
    """The user, 2026-12-22: two exclusive jobs at normal wait; a high one
    asked for after them goes first."""
    e0 = start(box, "exclusive", "E0", "g0")
    until(lambda: "E0 start" in log(box))
    a = start(box, "exclusive", "A")
    until(lambda: queued(box, 1))
    b = start(box, "exclusive", "B")
    until(lambda: queued(box, 2))
    h = start(box, "exclusive", "H", extra=("--priority", "high"))
    until(lambda: queued(box, 3))
    release(box, "g0")
    finish(e0, a, b, h)
    starts = [x.split()[0] for x in log(box) if x.endswith(" start")]
    assert starts == ["E0", "H", "A", "B"], starts


def test_3403_a_bad_priority_in_the_environment(box, monkeypatch, capsys):
    """Bug pass: a stray PICAR_LOCK_PRIORITY never stops the nightly or
    `ready` (code callers fall back on their own level, with a warning);
    an agent's command with nothing sound to fall back on is refused."""
    monkeypatch.setenv("PICAR_LOCK_PRIORITY", "urgent")
    r = subprocess.run([sys.executable, TOOL, "shared", "--", "true"], env=env(),
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 2 and "not 'urgent'" in r.stderr, r.stderr
    h = dl.acquire("shared", "the nightly", default="low", out=sys.stderr)
    assert h.level == "low" and "is not a level" in capsys.readouterr().err
    h.release()
