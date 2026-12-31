# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/rover/test_day.py

3.240: the Rover test day in one command, run from the DESKTOP (it reaches
the Jetson over ssh, as `tools/jetson/board_lock.py` does).

    python -m tools.rover.test_day board --check            # read-only: what it finds, what it would do
    python -m tools.rover.test_day board [--with-kit [--attended]] [--tilt-record] [--key K=V ...]
    python -m tools.rover.test_day restart [--tilt-record]  # picar-stack again, same keys (3.390)
    python -m tools.rover.test_day putback [--keep-code]    # the board back as found
    python -m tools.rover.test_day rehearse [--with-kit]    # the same keys, locally, on the fakes

`board` is the routine 3.218.B, 3.229.B and 3.228.C did by hand: the board
lock, `origin/dev` to the service checkout by git bundle (the board has no
GitHub access, and the claim hook refuses a push to its stale `dev`), a
temporary `/run` drop-in on `picar-stack` with the hardware keys (gone at a
reboot, so a reboot alone puts the board back in sim mode), the ROS
container, then both servers' `/health` at the bundled revision, and the
twin's URL. What it found is written on the board (`STATE`) before anything
changes, and `putback` restores exactly that: the drop-in and container
removed, the checkout back at its old revision (unless `--keep-code`),
`picar-stack` restarted in sim mode, the lock released. A failure after the
first change puts the board back by itself.

`rehearse` starts the same stack here, hardware-shaped on the simulator
(`SIM_MOTOR_BOARD=fake`, `SIM_LIDAR=fake`, the sim body's floor band and
camera), on this section's ports, with the same keys, and runs one mission
through the brain's HTTP API to a terminal outcome. A smoke test that the
stack starts and the keys parse together, not a navigation result.

`--with-kit` adds the test-day keys (`KIT`). A key whose code is not in the
revision being run (its build has not landed on `dev`) is skipped and said
so, never sent: an unknown variable would be silently ignored on the board.

`--attended` (the user, 2026-11-29: glossy floor in daylight, where the
OAK-D cannot see the floor) adds `ROBOT_DEPTH_DROP=off`, the drop guard off
(3.222 amendment 8). Only on `board`, only with `--with-kit` sending
`ROBOT_DEPTH=oakd`, only at a revision that reads the key; never through
`--key`. Every board line then says the run must be attended: the user
beside the Rover with the STOP bar, stairs out of reach.

`--tilt-record` (3.331.G, the user 2026-12-04: "Record below 2 cm hard
limit"; "Require the drop guard") needs `--with-kit` with the OAK-D drop
guard armed (`ROBOT_DEPTH=oakd`, `ROBOT_DEPTH_DROP` on), and puts the tilt guard in record mode for D's attended edge, shag and
board runs: a dip under 2.0 cm is logged as a would-be trip, not acted on;
at or over it the guard trips as always. Only on `board`, never with
`--attended`, never through `--key`, only in mode hardware, and only at a
revision whose IMU axes are measured (3.247.B) and that reads the key. The
key carries a one-shot token written beside the drop-in and spent by the
robot server's start, so record mode ends at any restart of picar-stack,
at a reboot and at putback. After the start, `/health` must report
`tilt.record` true with the axes measured, or the board is put back. Every
board line then says the tilt guard is recording.

`restart [--tilt-record]` (3.390, after 2026-12-10's restart dropped record
mode unseen) restarts picar-stack on a board `board` set up, with the
drop-in's keys unchanged, and sets record mode again only when
`--tilt-record` is given, refused exactly as `board`'s is on those keys
(an `--attended` or kit-less test day cannot record). Without the flag the
key and any token go, so the server comes up not recording; the token
stays one-shot, so any later restart of picar-stack comes up not
recording too. It takes no `--key`, `--with-kit` or `--attended`. After the
start `/health` must agree, or the board is put back.
"""

import argparse
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SSH = ("ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "
       "-o ServerAliveCountMax=4 picar-jetson")          # board_lock.py's own
SERVICE = "~/vision-picar-service"     # the units' checkout (tools/jetson/README.md section 5)
REPO = "~/vision-picar"                # the repository the service worktree belongs to
STATE = "~/.picar-testday.json"
DROPIN_DIR = "/run/systemd/system/picar-stack.service.d"
DROPIN = f"{DROPIN_DIR}/3240-test-day.conf"
BUNDLE = "/tmp/picar-testday.bundle"
FETCHED_REF = "refs/picar/testday"
CONTAINER = "picar-ros-testday"
SECRETS = "~/.vision-picar-local-secrets"
TWIN_URL = "https://d114x92g7i4syl.cloudfront.net/"
UNITS = ("picar-stack", "picar-ngrok", "picar-local-vlm")

# 3.228.C's drop-in, the last hardware run's (2026-11-28). The command URL
# is the Wi-Fi route (3.217): this unit's board does not hear serial.
BASE_KEYS = {
    "ROBOT_MODE": "hardware",
    "ROBOT_SERIAL": "/dev/picar-board",
    "ROBOT_COMMAND_URL": "http://192.168.86.42",
    "ROBOT_LIDAR": "/dev/picar-lidar",
    "ROBOT_LIDAR_SELF_BOX_CM": "-7.1,3.2,-10.7,8.5",
    "ROBOT_DRIVE": "ros",
    "WORLD_MODE": "ros",
    "ROBOT_GIMBAL": "0",               # 3.223: stays off
    "ROBOT_CAMERA": "/dev/video0",
    "PICAR_LOG_LEVEL": "INFO",
}
# Device keys the rehearsal leaves out: the fakes stand in for them.
DEVICE_KEYS = ("ROBOT_SERIAL", "ROBOT_COMMAND_URL", "ROBOT_LIDAR", "ROBOT_CAMERA",
               "ROBOT_LIDAR_SELF_BOX_CM")


@dataclass
class KitKey:
    """A test-day key and the code that must read it. `board_only`: a
    device driver the simulator has no device for (the fake body supplies
    its floor band instead)."""
    name: str
    value: str
    probe_path: str          # files or directories (space-separated) that must read `name`
    why: str
    board_only: bool = False


# The two builds of 2026-11-29. 3.222 (the OAK-D depth driver) reads
# ROBOT_DEPTH, on dev since its first half; its K7 fix changes no key.
# 3.239 (depth and camera hazards into explore and the trip home): key names
# from its session via the orchestrator, 2026-11-29; each is skipped until the
# code reading it is on the revision run.
KIT = [
    KitKey("ROBOT_DEPTH", "oakd", "robot/factory.py",
           "3.222: the OAK-D Lite's floor band and drop block", board_only=True),
    KitKey("ROBOT_CAMERA_TILT_DEG", "-15", "robot",
           "3.239: the pan-tilt camera's tilt for its floor hazards (negative = down)",
           board_only=True),
    KitKey("EXPLORE_HAZARDS", "both", "brain control",
           "3.239: depth and camera hazards into explore and the trip home"),
]
PENDING: list = []


# ---------------------------------------------------------------- keys

def parse_keys(pairs) -> dict:
    out = {}
    for p in pairs or ():
        name, sep, value = p.partition("=")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            raise SystemExit(f"--key wants NAME=VALUE with an upper-case name, got {p!r}")
        if any(c in value for c in '\n"\\%'):
            raise SystemExit(f"--key {name}: no newline, quote, backslash or % in a value "
                             "(systemd reads % as a specifier)")
        out[name] = value
    return out


def code_has(rev, path: str, name: str) -> bool:
    """Does a .py file under `path` (files or directories) at `rev` (None: the
    working tree) mention `name`? A word match, so ROBOT_CAMERA does not
    count as ROBOT_CAMERA_TILT_DEG."""
    specs = [p if p.endswith(".py") else f"{p}/*.py" for p in path.split()]
    out = subprocess.run(["git", "grep", "-q", "-w", "-F", *([] if rev else ["--untracked"]),
                          "-e", name, *([rev] if rev else []),
                          "--", *specs],
                         cwd=ROOT, capture_output=True, text=True)
    return out.returncode == 0


def kit_keys(rev, board: bool) -> tuple:
    """(keys to set, notes): the kit's keys whose code is in `rev`."""
    keys, notes = {}, []
    for k in KIT:
        if k.board_only and not board:
            notes.append(f"kit {k.name}: board only ({k.why}); the sim body supplies it here")
        elif code_has(rev, k.probe_path, k.name):
            keys[k.name] = k.value
            notes.append(f"kit {k.name}={k.value}: {k.why}")
        else:
            notes.append(f"kit {k.name}: SKIPPED, not in {k.probe_path} at this revision ({k.why})")
    notes += [f"kit: SKIPPED {p}" for p in PENDING]
    return keys, notes


ATTENDED = "ROBOT_DEPTH_DROP"


def attended_keys(rev, kit: dict, extra: dict, attended: bool, with_kit: bool) -> dict:
    """`--attended`'s one key, or a refusal (3.222 amendment 8): the drop
    guard goes off only when asked for by name, with the depth driver on,
    at a revision that reads the key."""
    if ATTENDED in extra:
        raise SystemExit(f"{ATTENDED} is set only by --attended, never by --key")
    if not attended:
        return {}
    # The depth driver as it will be sent: a --key after the kit wins (review).
    if not with_kit or extra.get("ROBOT_DEPTH", kit.get("ROBOT_DEPTH")) != "oakd":
        raise SystemExit("--attended needs --with-kit sending ROBOT_DEPTH=oakd "
                         "(the drop guard it switches off is the OAK-D's)")
    if not (code_has(rev, "robot/factory.py", ATTENDED)
            and code_has(rev, "robot/oakd_depth.py robot/hardware_robot.py", "drop")):
        raise SystemExit(f"--attended: {ATTENDED} is not read at this revision "
                         "(3.222 amendment 8 is not in it)")
    return {ATTENDED: "off"}


def attended_banner(keys: dict) -> str:
    if keys.get(ATTENDED) != "off":
        return ""
    return ("!! THE DROP GUARD IS OFF (ROBOT_DEPTH_DROP=off, --attended): an ATTENDED run only --\n"
            "!! the user beside the Rover with the STOP bar, stairs gated or out of reach; keep to\n"
            "!! 0.2 m/s (nothing here caps it). End with putback: until then every restart of\n"
            "!! picar-stack comes back with the guard off.\n")


TILT_RECORD = "ROBOT_TILT_RECORD"
TILT_TOKEN = "~/.picar-tilt-record"      # robot/tilt_guard.py RECORD_TOKEN_PATH


def axes_measured(rev) -> bool:
    """Is `IMU_AXES_MEASURED = True` in robot/attitude.py at `rev`? (3.247.B
    flips it in the commit that writes the board's axis map.)"""
    out = subprocess.run(["git", "show", f"{rev or 'HEAD'}:robot/attitude.py"], cwd=ROOT,
                         capture_output=True, text=True)
    return out.returncode == 0 and re.search(r"^IMU_AXES_MEASURED\s*=\s*True\b", out.stdout,
                                              re.M) is not None


def tilt_record_keys(rev, extra: dict, tilt_record: bool, attended: bool, keys: dict) -> dict:
    """`--tilt-record`'s one key with a fresh one-shot token, or a refusal
    (3.331.G): attended edge runs only, the OAK-D drop guard armed (the
    user, 2026-12-04: "Require the drop guard"), hardware mode, measured
    IMU axes, a revision that reads the key. `keys`: as they will be sent."""
    if TILT_RECORD in extra:
        raise SystemExit(f"{TILT_RECORD} is set only by --tilt-record, never by --key")
    if not tilt_record:
        return {}
    if attended:
        raise SystemExit("--tilt-record is refused with --attended: the drop guard is never "
                         "off while the tilt guard records (3.331.G)")
    mode = keys.get("ROBOT_MODE", "sim")
    if mode != "hardware":
        raise SystemExit(f"--tilt-record: honoured in mode hardware only (the keys send {mode!r})")
    drop = (keys.get("ROBOT_DEPTH_DROP") or "on").strip().lower()
    if keys.get("ROBOT_DEPTH") != "oakd" or drop != "on":
        raise SystemExit("--tilt-record needs the OAK-D drop guard armed: --with-kit sending "
                         f"ROBOT_DEPTH=oakd with ROBOT_DEPTH_DROP on (the keys send ROBOT_DEPTH="
                         f"{keys.get('ROBOT_DEPTH')!r}, drop {drop!r}); record mode protects "
                         "nothing at a drop (3.331.G)")
    if not code_has(rev, "robot/tilt_guard.py", TILT_RECORD):
        raise SystemExit(f"--tilt-record: {TILT_RECORD} is not read at this revision "
                         "(3.331.G is not in it)")
    if not axes_measured(rev):
        raise SystemExit("--tilt-record: the IMU's axes are not measured at this revision "
                         "(robot/attitude.py IMU_AXES_MEASURED; 3.247.B): a wrong axis map "
                         "could put a real drop's dip under the hard limit's reach")
    return {TILT_RECORD: secrets.token_hex(16)}


# Both guards live for record mode: the tilt guard watching, the OAK-D fresh.
LIVE_PROBE = ("import json,sys; h=json.load(sys.stdin); t=h.get('tilt') or {}; "
              "d=h.get('depth') or {}; "
              "sys.exit(0 if t.get('state')=='watching' and d.get('fresh') is True else 1)")


def tilt_banner(keys: dict) -> str:
    if not keys.get(TILT_RECORD):
        return ""
    return ("!! THE TILT GUARD IS RECORDING (--tilt-record, 3.331.G): a dip under 2.0 cm is logged\n"
            "!! as a would-be trip, NOT acted on; at 2.0 cm it trips as always. ATTENDED edge,\n"
            "!! shag and board runs only: the user beside the Rover with the STOP bar, no edge\n"
            "!! over 2 cm, every station 1.5 m from a stair top. Ends at the next restart of\n"
            "!! picar-stack, a reboot, and putback.\n")


def banners(keys: dict) -> str:
    return attended_banner(keys) + tilt_banner(keys)


def dropin_text(keys: dict) -> str:
    lines = ["# 3.240 test day (tools/rover/test_day.py); /run: gone at reboot", "[Service]"]
    lines += [f'Environment="{k}={v}"' for k, v in keys.items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the board

class BoardError(RuntimeError):
    pass


@dataclass
class Board:
    """ssh to the board. `dry`: every changing command is printed, not run."""
    ssh: str = field(default_factory=lambda: os.environ.get("PICAR_BOARD_SSH", SSH))
    dry: bool = False
    log: list = field(default_factory=list)

    def sh(self, script: str, change: bool = True, check: bool = True, timeout: float = 300) -> str:
        self.log.append(("change" if change else "read", script))
        if change and self.dry:
            print(f"  would run: {script}")
            return ""
        cmd = shlex.split(self.ssh) + [f"bash -c {shlex.quote(script)}"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if check and out.returncode != 0:
            raise BoardError(f"on the board: {script}\n  exit {out.returncode}: "
                             f"{(out.stderr or out.stdout).strip()[-800:]}")
        return out.stdout.strip()

    def scp(self, local: str, remote: str):
        self.log.append(("change", f"scp {local} -> {remote}"))
        if self.dry:
            print(f"  would copy {local} to the board's {remote}")
            return
        parts = shlex.split(self.ssh)
        host, opts = parts[-1], parts[1:-1]
        subprocess.run(["scp", "-q", *opts, local, f"{host}:{remote}"], check=True, timeout=600)


def lock(cmd: str, *extra) -> subprocess.CompletedProcess:
    # 3.403: the board lock has no default level; a test day is a planned
    # live session, normal, and PICAR_LOCK_PRIORITY overrides it.
    if cmd in ("hold", "run"):
        extra = ("--priority", os.environ.get("PICAR_LOCK_PRIORITY") or "normal", *extra)
    return subprocess.run([sys.executable, os.path.join(ROOT, "tools/jetson/board_lock.py"),
                           cmd, *extra], capture_output=True, text=True, timeout=120)


def other_ros(found: dict) -> list:
    """Running ROS containers other than ours: on host networking each holds
    :8090, so a new bridge could not bind and the old one would answer."""
    return [line.split()[0] for line in found["containers"].splitlines()
            if line.split() and line.split()[0] != CONTAINER and " Up " in f" {line} "]


def survey(b: Board) -> dict:
    """What the board is now: read-only."""
    units = {u: b.sh(f"systemctl is-active {u} || true", change=False) for u in UNITS}
    head = b.sh(f"git -C {SERVICE} rev-parse HEAD", change=False)
    found = {
        "units": units,
        "service_head": head,
        "dropin": b.sh(f"test -e {DROPIN} && echo yes || echo no", change=False) == "yes",
        "state": b.sh(f"test -e {STATE} && echo yes || echo no", change=False) == "yes",
        "containers": b.sh("docker ps -a --format '{{.Names}} {{.Status}}' | grep picar-ros || true",
                           change=False),
        "images": b.sh("docker images --format '{{.Repository}}:{{.Tag}}' | grep vision-picar-ros || true",
                       change=False),
        "devices": b.sh("for d in /dev/picar-board /dev/picar-lidar /dev/video0 /dev/ttyTHS1; do "
                        "test -e $d && echo \"$d yes\" || echo \"$d no\"; done", change=False),
        "sudo": b.sh("sudo -n true 2>/dev/null && echo yes || echo no", change=False) == "yes",
        "ngrok_domain": b.sh("grep -hoE '(domain|hostname|url): *[^ ]+' ~/.config/ngrok/ngrok.yml "
                             "2>/dev/null | head -1 | sed -E 's/^[a-z]+: *//' || true", change=False),
        "robot_health": b.sh(f"curl -s -m 5 localhost:8000/health | head -c 4000 || true",
                             change=False),
    }
    return found


def revision(h: dict) -> str:
    """A server's revision from its /health (both servers nest it in identity)."""
    return h.get("git_revision") or (h.get("identity") or {}).get("git_revision") or ""


def health_line(raw: str) -> str:
    try:
        h = json.loads(raw)
    except (ValueError, TypeError):
        return "no answer"
    if not isinstance(h, dict):
        return raw[:200]
    out = [f"revision={revision(h) or '?'}"]
    out += [f"{k}={h[k]}" for k in ("status", "mode", "sim_map") if k in h]
    tilt = h.get("tilt") if isinstance(h.get("tilt"), dict) else {}
    if tilt.get("record") is True and tilt.get("record_active") is False:
        out.append(f"tilt=RECORDING SUSPENDED ({tilt.get('record_suspended')}; trips as always)")
    elif tilt.get("record") is True:
        out.append(f"tilt=RECORDING (would_trips {tilt.get('would_trips', '?')})")   # 3.331.G
    elif tilt.get("record_refused"):
        out.append(f"tilt=not recording ({tilt['record_refused']})")
    return ", ".join(out)


def board_check(b: Board, rev: str, keys: dict, notes: list, image: str):
    print(banners(keys), end="")
    print("== the board now (read-only)")
    try:
        found = survey(b)
    except (BoardError, subprocess.SubprocessError, OSError) as e:
        print(f"  board unreachable: {e}")
        return 1
    st = lock("status")
    print(f"  lock: {(st.stdout or st.stderr).strip() or 'free'}")
    for k, v in found.items():
        if k == "robot_health":
            v = health_line(v)
        print(f"  {k}: {v}")
    problems = []
    if not found["sudo"]:
        problems.append("sudo -n is refused: the drop-in and the unit restart need it")
    if found["dropin"] or found["state"]:
        problems.append(f"a test day is already set up here ({DROPIN} / {STATE}): run putback first")
    for name in other_ros(found):
        problems.append(f"container {name} is running and holds :8090 (docker rm -f {name})")
    if image not in found["images"].split():
        problems.append(f"no image {image} on the board (--image picks one of the above)")
    for line in found["devices"].splitlines():
        if line.endswith(" no") and not line.startswith("/dev/ttyTHS1"):
            problems.append(f"missing {line[:-3]} (Rover powered and plugged in?)")
    print(f"== would run {rev} with:")
    for k, v in keys.items():
        print(f"  {k}={v}")
    for n in notes:
        print(f"  {n}")
    for p in problems:
        print(f"  PROBLEM: {p}")
    print("OK: nothing changed" + ("" if not problems else f"; {len(problems)} problem(s) above"))
    return 1 if problems else 0


def wait_for(b: Board, probe: str, what: str, seconds: float):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if b.sh(f"{probe} && echo up || echo down", change=False, check=False) == "up":
            return
        time.sleep(2)
    raise BoardError(f"{what} not up in {seconds:.0f} s")


SECRET_ENV = f'set -a; source {SECRETS}; set +a; export APP_SHARED_SECRET="$LOCAL_SECRET"'


def board_run(b: Board, rev: str, sha: str, keys: dict, image: str) -> int:
    print(banners(keys), end="")
    held = lock("hold", "--why", "3.240 Rover test day", "--max", str(8 * 3600))
    if held.returncode != 0:
        print((held.stdout + held.stderr).strip())
        print("REFUSED: another session holds the board" if held.returncode == 75
              else "could not take the board lock")
        return held.returncode or 1
    try:
        found = survey(b)
        if found["dropin"] or found["state"]:
            raise BoardError(f"a test day is already set up ({DROPIN} / {STATE}): run putback first")
        if not found["sudo"]:
            raise BoardError("sudo -n is refused on the board")
        if other_ros(found):
            raise BoardError(f"ROS container(s) {', '.join(other_ros(found))} running: "
                             "they hold :8090 (docker rm -f them first)")
    except BoardError as e:
        lock("release")
        print(f"REFUSED: {e}")
        return 1
    except BaseException:
        lock("release")
        raise
    state = {"service_head": found["service_head"], "units": found["units"], "sha": sha,
             "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        b.sh(f"printf %s {shlex.quote(json.dumps(state))} > {STATE}")
        _bring_up(b, rev, sha, keys, image, found)
    except BaseException as e:     # noqa: BLE001 -- includes Ctrl-C: the board goes back
        print(f"FAILED: {e}\nputting the board back as found")
        try:
            putback(b, keep_code=False, locked=True)
        except BaseException as e2:  # noqa: BLE001
            print(f"PUTBACK FAILED: {e2}\n  the board may be half set up; the lock is released. "
                  "Run `python -m tools.rover.test_day putback` again.")
            lock("release")
        return 1
    return 0


def send_bundle(b: Board, sha: str, old: str):
    """`sha` to the board's repository under FETCHED_REF. Bundled from a
    local ref at `sha` (a bundle needs a ref; `--rev` may be a bare commit),
    incremental from the board's revision only when that is an ancestor
    (otherwise the bundle could be empty, or need what the board lacks)."""
    git = lambda *a, **k: subprocess.run(["git", *a], cwd=ROOT, capture_output=True,  # noqa: E731
                                         text=True, **k)
    incremental = git("merge-base", "--is-ancestor", old, sha).returncode == 0 and old != sha
    git("update-ref", FETCHED_REF, sha, check=True)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "testday.bundle")
            git("bundle", "create", "-q", path, FETCHED_REF, *([f"^{old}"] if incremental else []),
                check=True)
            b.scp(path, BUNDLE)
    finally:
        git("update-ref", "-d", FETCHED_REF)
    b.sh(f"git -C {REPO} fetch -q {BUNDLE} +{FETCHED_REF}:{FETCHED_REF} && rm -f {BUNDLE}")


def _bring_up(b: Board, rev: str, sha: str, keys: dict, image: str, found: dict):
    old = found["service_head"]
    print(f"== code: {old[:8]} -> {sha[:8]} ({rev}) by git bundle")
    on_board = b.sh(f"git -C {REPO} cat-file -e {sha}^{{commit}} 2>/dev/null && echo yes || echo no",
                    change=False, check=False) == "yes"
    if on_board:
        print("  the board already has it: no bundle")
    else:
        send_bundle(b, sha, old)
    b.sh(f"cd {SERVICE} && git checkout -q --detach {sha} && "
         f"(git diff --quiet {old} {sha} -- requirements.txt || .venv/bin/pip install -q -r requirements.txt)",
         timeout=1200)
    print("== picar-stack in hardware mode (a /run drop-in)")
    start_stack(b, keys)
    if keys.get("ROBOT_DRIVE") == "ros":
        print(f"== the ROS container ({image})")
        b.sh(f"docker rm -f {CONTAINER} >/dev/null 2>&1; {SECRET_ENV}; "
             f"docker run -d --name {CONTAINER} --network host -v picar-maps:/maps "
             "-e APP_SHARED_SECRET -e ROBOT_URL=http://127.0.0.1:8000 "
             f"-e BRAIN_URL=http://127.0.0.1:8001/brain {shlex.quote(image)} "
             "ros2 launch picar_bringup picar.launch.py >/dev/null")
        wait_for(b, "curl -sf -m 3 localhost:8090/health >/dev/null", "the ROS bridge", 180)
    check_servers(b, sha, keys)
    domain = found.get("ngrok_domain") or "<the ngrok domain>"
    print(f"""
OK: the Rover is up at {sha[:8]} in {keys.get("ROBOT_MODE", "sim")} mode.
  Twin:     {TWIN_URL}
  Settings: robot https://{domain.removeprefix('https://')}   brain https://{domain.removeprefix('https://')}/brain
  Put back: python -m tools.rover.test_day putback""")
    print(banners(keys), end="")


def start_stack(b: Board, keys: dict):
    """picar-stack stopped, the drop-in written with `keys`, then started;
    returns once the robot server answers and the motor board reports.
    3.331.G: record mode's one-shot token is written beside the drop-in,
    before the start that spends it; none without --tilt-record (a stale
    one goes). `board` and `restart` (3.390) share it."""
    token = keys.get(TILT_RECORD)
    write_token = (f"(umask 077; printf %s {shlex.quote(token)} > {TILT_TOKEN})" if token
                   else f"rm -f {TILT_TOKEN}")
    b.sh(f"sudo -n systemctl stop picar-stack && sudo -n mkdir -p {DROPIN_DIR} && "
         f"printf %s {shlex.quote(dropin_text(keys))} | sudo -n tee {DROPIN} >/dev/null && "
         f"{write_token} && "
         "sudo -n systemctl daemon-reload && sudo -n systemctl start picar-stack")
    wait_for(b, "curl -sf -m 3 localhost:8000/health >/dev/null", "the robot server", 120)
    wait_for(b, f'{SECRET_ENV}; curl -s -m 3 -H "x-app-secret: $LOCAL_SECRET" localhost:8000/wheels '
                "| grep -q '\"usable\": *true'", "the motor board's feedback (/wheels usable)", 60)


def check_servers(b: Board, sha: str, keys: dict):
    """Both servers' /health against what was sent: the revision, the mode,
    the drop guard and the tilt guard's record mode as the board reports
    them. A BoardError names the first mismatch. `board` and `restart`
    (3.390) share it."""
    print("== health")
    robot = b.sh("curl -s -m 5 localhost:8000/health", change=False, check=False)
    brain = b.sh("curl -s -m 5 localhost:8001/brain/health", change=False, check=False)
    for name, raw in (("robot", robot), ("brain", brain)):
        print(f"  {name}: {health_line(raw)}")
        if b.dry:
            continue
        try:
            rev_seen = revision(json.loads(raw))
        except (ValueError, AttributeError):
            raise BoardError(f"the {name} server's /health is not JSON: {raw[:200]}")
        if not rev_seen or not sha.startswith(rev_seen[:7]):
            raise BoardError(f"the {name} server reports {rev_seen!r}, not {sha[:8]}")
        mode = json.loads(raw).get("mode")
        want = keys.get("ROBOT_MODE", "sim")        # run.sh's own default
        if name == "robot" and mode != want:
            raise BoardError(f"the robot server is in mode {mode!r}, not {want!r}")
        if name == "robot" and keys.get("ROBOT_DEPTH") == "oakd":
            # The drop guard as the board reports it, not as sent (review).
            drop = (json.loads(raw).get("depth") or {}).get("drop", "on")
            want_drop = "off" if keys.get(ATTENDED) == "off" else "on"
            if drop != want_drop:
                raise BoardError(f"the robot server reports the drop block {drop!r}, "
                                 f"not {want_drop!r}")
        if name == "robot":
            # 3.331.G: record mode as the board reports it, not as sent.
            tilt = json.loads(raw).get("tilt") or {}
            recording = tilt.get("record") is True
            if keys.get(TILT_RECORD) and not (recording and tilt.get("imu_axes_measured") is True):
                raise BoardError("the robot server is not recording the tilt guard "
                                 f"(record {tilt.get('record')!r}, imu_axes_measured "
                                 f"{tilt.get('imu_axes_measured')!r}: {tilt.get('record_refused')})")
            if recording and not keys.get(TILT_RECORD):
                raise BoardError("the robot server reports the tilt guard recording, "
                                 "but --tilt-record was not given")
            if recording and (json.loads(raw).get("depth") or {}).get("drop") != "on":
                # The user, 2026-12-04: the drop guard armed, as reported.
                raise BoardError("the tilt guard records but /health reports no armed drop "
                                 f"guard (depth {json.loads(raw).get('depth')!r})")
            if recording:
                # Reviews: both guards live, not only configured -- the tilt
                # guard leaves no_imu on its first IMU reading, and depth.drop
                # is the drop block's mode, not a camera seeing. After the
                # checks above, so their own messages come first.
                wait_for(b, f"curl -s -m 3 localhost:8000/health | python3 -c {shlex.quote(LIVE_PROBE)}",
                         "the tilt guard watching and the OAK-D's frames fresh", 30)
                h = json.loads(b.sh("curl -s -m 5 localhost:8000/health", change=False, check=False))
                tilt, depth = h.get("tilt") or {}, h.get("depth") or {}
                if tilt.get("state") != "watching" or tilt.get("unusable") is not False:
                    raise BoardError(f"the tilt guard records but is not watching (state "
                                     f"{tilt.get('state')!r}, unusable {tilt.get('unusable')!r}): "
                                     "no IMU reading, so no hard limit either")
                if depth.get("fresh") is not True:
                    raise BoardError(f"the drop guard is armed but the OAK-D is not seeing "
                                     f"(fresh {depth.get('fresh')!r}, frames {depth.get('frames')!r}, "
                                     f"last_error {depth.get('last_error')!r})")


def putback(b: Board, keep_code: bool, locked: bool = False) -> int:
    if not locked and not b.dry:
        held = lock("hold", "--why", "3.240 test day put-back", "--max", "1800")
        if held.returncode != 0:
            print((held.stdout + held.stderr).strip())
            print("REFUSED: another session holds the board; nothing changed")
            return held.returncode or 1
    raw = b.sh(f"cat {STATE} 2>/dev/null || true", change=False)
    try:
        state = json.loads(raw) if raw else {}
    except ValueError:
        state = {}
    print("== putting the board back")
    b.sh(f"docker rm -f {CONTAINER} >/dev/null 2>&1 || true")
    b.sh(f"sudo -n rm -f {DROPIN} && sudo -n systemctl daemon-reload")
    b.sh(f"rm -f {TILT_TOKEN}")                 # 3.331.G: no record token outlives putback
    old = state.get("service_head")
    if old and not keep_code:
        b.sh(f"cd {SERVICE} && cur=$(git rev-parse HEAD) && git checkout -q --detach {old} && "
             f"(git diff --quiet $cur {old} -- requirements.txt || .venv/bin/pip install -q -r requirements.txt)",
             timeout=1200)
    b.sh("sudo -n systemctl restart picar-stack")
    for unit, was in (state.get("units") or {}).items():
        if was == "active" and unit != "picar-stack":
            b.sh(f"systemctl is-active -q {unit} || sudo -n systemctl start {unit}")
    if not b.dry:
        wait_for(b, "curl -sf -m 3 localhost:8000/health >/dev/null", "the robot server (sim mode)", 120)
    line = health_line(b.sh('curl -s -m 5 localhost:8000/health', change=False, check=False))
    print(f"  robot: {line}")
    still = "RECORDING" in line
    if still:
        print("  PROBLEM: the robot server still reports the tilt guard recording after putback")
    b.sh(f"rm -f {STATE} {BUNDLE}; git -C {REPO} update-ref -d {FETCHED_REF} 2>/dev/null || true")
    rel = lock("release") if not b.dry else None
    if rel is not None:
        print(f"  lock: {(rel.stdout + rel.stderr).strip() or 'released'}")
    if still:
        print("NOT OK: the board is back but still recording; restart picar-stack and check /health")
        return 1
    print("OK: the board is back as found" + (" (code kept)" if keep_code else ""))
    return 0


def dropin_keys(text: str) -> dict:
    """The keys of a drop-in `dropin_text()` wrote (3.390)."""
    keys = {}
    for line in (text or "").splitlines():
        m = re.fullmatch(r'Environment="([A-Z][A-Z0-9_]*)=([^"]*)"', line.strip())
        if m:
            keys[m.group(1)] = m.group(2)
    return keys


def have_commit(sha: str) -> bool:
    """Is `sha` a commit in this checkout? (3.390: `restart` reads the key and
    the axes at the board's revision, here.)"""
    return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT,
                          capture_output=True).returncode == 0


def restart(b: Board, tilt_record: bool) -> int:
    """3.390: picar-stack restarted on a board `board` set up, with the
    drop-in's keys as they are, and record mode's key and a fresh one-shot
    token only with `tilt_record` (refused as `board --tilt-record` refuses
    it, on the drop-in's keys and the revision the board runs). Without it
    the key leaves the drop-in and any token goes, so the server comes up
    with record mode off. Every refusal reads only, before the lock; a
    failure after the first change puts the board back, as `board` does.
    The lock stays held on success (the test day goes on; putback frees it).
    A hold this worktree already has keeps its own deadline: `restart` does
    not extend it (re-hold as the run-book says on a long day). Under
    `ROBOT_DRIVE=ros` the ROS container is left running and its bridge must
    answer after the start."""
    raw = b.sh(f"cat {STATE} 2>/dev/null || true", change=False)
    try:
        state = json.loads(raw) if raw else {}
    except ValueError:
        state = {}
    keys = dropin_keys(b.sh(f"cat {DROPIN} 2>/dev/null || true", change=False))
    sha = state.get("sha") if isinstance(state, dict) else None
    if not sha or not keys:
        raise SystemExit(f"restart: no test day is set up on the board ({STATE} / {DROPIN}): "
                         "run `test_day board` first")
    if tilt_record and not have_commit(sha):
        raise SystemExit(f"restart --tilt-record: the board runs {sha[:8]}, which this checkout "
                         "does not have (git fetch origin first?); its key and axes cannot be read")
    keys.pop(TILT_RECORD, None)
    keys.update(tilt_record_keys(sha, {}, tilt_record, keys.get(ATTENDED) == "off", keys))
    held = lock("hold", "--why", "3.390 test day restart", "--max", str(8 * 3600))
    if held.returncode != 0:
        print((held.stdout + held.stderr).strip())
        print("REFUSED: another session holds the board; nothing changed" if held.returncode == 75
              else "could not take the board lock; nothing changed")
        return held.returncode or 1
    print(banners(keys), end="")                 # review: only once the board is ours
    print(f"== picar-stack restarted at {sha[:8]} with the test day's keys"
          + (" and a fresh record token" if keys.get(TILT_RECORD) else "; record mode off"))
    try:
        start_stack(b, keys)
        if keys.get("ROBOT_DRIVE") == "ros":
            # Review: the container is left running (it reaches the robot
            # server over HTTP); its bridge must still answer.
            wait_for(b, "curl -sf -m 3 localhost:8090/health >/dev/null", "the ROS bridge", 180)
        check_servers(b, sha, keys)
    except BaseException as e:     # noqa: BLE001 -- includes Ctrl-C: the board goes back
        print(f"FAILED: {e}\nputting the board back as found")
        try:
            putback(b, keep_code=False, locked=True)
        except BaseException as e2:  # noqa: BLE001
            print(f"PUTBACK FAILED: {e2}\n  the board may be half set up; the lock is released. "
                  "Run `python -m tools.rover.test_day putback` again.")
            lock("release")
        return 1
    print(f"OK: picar-stack restarted at {sha[:8]}; the tilt guard is "
          + ("RECORDING until its next restart" if keys.get(TILT_RECORD) else "not recording"))
    print(banners(keys), end="")
    return 0


# ---------------------------------------------------------------- the rehearsal

def section_ports() -> dict:
    out = subprocess.run([sys.executable, os.path.join(ROOT, "tools/plan_section.py"), "env"],
                         cwd=ROOT, capture_output=True, text=True)
    found = dict(re.findall(r"export (PICAR_\w+_PORT|PICAR_ROS_CONTAINER|ROS_DOMAIN_ID)=(\S+)", out.stdout))
    base = {"PICAR_ROBOT_PORT": "8000", "PICAR_BRAIN_PORT": "8001", "PICAR_BODY_PORT": "8002",
            "PICAR_SENSOR_PORT": "8003", "PICAR_SENSOR2_PORT": "8004", "PICAR_BRIDGE_PORT": "8090"}
    ports = {k: int(os.environ.get(k) or found.get(k) or v) for k, v in base.items()}
    # This section's own container and ROS domain, as for every live run
    # (CLAUDE.md 3c): never a shared name another session's run would remove.
    ports["PICAR_ROS_CONTAINER"] = (os.environ.get("PICAR_ROS_CONTAINER") or found.get("PICAR_ROS_CONTAINER")
                                    or f"picar-ros-rehearse-{os.getpid()}")
    ports["ROS_DOMAIN_ID"] = os.environ.get("ROS_DOMAIN_ID") or found.get("ROS_DOMAIN_ID") or "0"
    return ports


def rehearsal_env(keys: dict, ports: dict, run_dir: str, secret: str, ros: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SIM_", "ROBOT_", "WORLD_"))}
    env.update({k: v for k, v in keys.items() if k not in DEVICE_KEYS})
    env.update({
        "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake", "SIM_LIDAR": "fake",
        "SIM_BOARD_FIRMWARE": "fork", "SIM_MAP": env.get("REHEARSE_MAP", "starter_house"),
        "SIM_BODY_URL": f"http://127.0.0.1:{ports['PICAR_BODY_PORT']}",
        "SIM_SENSORS_URL": f"http://127.0.0.1:{ports['PICAR_SENSOR_PORT']},"
                           f"http://127.0.0.1:{ports['PICAR_SENSOR2_PORT']}",
        "SIM_BODY_SHM": f"picar_rehearse_{os.getpid()}",
        "ROBOT_LIDAR": os.path.join(run_dir, "lidar"),
        # Without --ros the robot drives directly and has no world model.
        "ROBOT_DRIVE": "ros" if ros else "direct", "WORLD_MODE": "ros" if ros else "none",
        "APP_SHARED_SECRET": secret, "ROBOT_SHARED_SECRET": secret,
        "EXPLORE_LOGDIR": run_dir,
        "ROBOT_STOP_FILE": "off",       # 3.448.B: never the checkout's own, a real stack's
    })
    if ros:
        env["ROS_BRIDGE_URL"] = f"http://127.0.0.1:{ports['PICAR_BRIDGE_PORT']}"
    return env


def rehearse(keys: dict, notes: list, seconds: float, policy: str, ros_image=None) -> int:
    """Under the desktop lock, shared (CLAUDE.md 3c): six processes, no timing
    measured. Passes through under a parent that holds it (`ready --full`)."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import desktop_lock

    with desktop_lock.held("shared", "3.240 rehearsal", default="normal"):   # 3.403
        return _rehearse(keys, notes, seconds, policy, ros_image)


def _rehearse(keys: dict, notes: list, seconds: float, policy: str, ros_image=None) -> int:
    import httpx

    ports = section_ports()
    run_dir = tempfile.mkdtemp(prefix="picar-rehearse-")
    secret = secrets.token_hex(16)
    env = rehearsal_env(keys, ports, run_dir, secret, ros=bool(ros_image))
    container, domain = ports["PICAR_ROS_CONTAINER"], ports["ROS_DOMAIN_ID"]
    print(f"== rehearsal in {run_dir} (ports {ports['PICAR_ROBOT_PORT']}/{ports['PICAR_BRAIN_PORT']})")
    for k in sorted(set(keys) - set(DEVICE_KEYS)):
        note = "" if ros_image or k not in ("ROBOT_DRIVE", "WORLD_MODE") else "  (no --ros: direct, no world)"
        print(f"  {k}={env[k]}{note}")
    for n in notes:
        print(f"  {n}")
    procs, logs = [], []

    def start(name, args, extra=None):
        log = open(os.path.join(run_dir, f"{name}.log"), "w")
        logs.append(log)
        procs.append(subprocess.Popen([sys.executable, *args], cwd=ROOT, env=dict(env, **(extra or {})),
                                      stdout=log, stderr=subprocess.STDOUT, start_new_session=True))
        return procs[-1]

    def uv(app, port, extra=None, name=None):
        return start(name or app.split(":")[0].split(".")[-1],
                     ["-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                      "--log-level", "warning"], extra)

    def up(url, what, timeout=60, headers=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for p in procs:
                if p.poll() is not None:
                    raise RuntimeError(f"a process exited early ({p.args[-7:]}); logs in {run_dir}")
            try:
                if httpx.get(url, timeout=2, headers=headers).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise RuntimeError(f"{what} not up in {timeout} s; logs in {run_dir}")

    hdr = {"x-app-secret": secret}
    try:
        uv("sim.body_server:app", ports["PICAR_BODY_PORT"], name="body")
        up(f"{env['SIM_BODY_URL']}/health", "the sim body")
        for i, key in enumerate(("PICAR_SENSOR_PORT", "PICAR_SENSOR2_PORT")):
            uv("sim.sensor_server:app", ports[key], name=f"sensors{i}")
            up(f"http://127.0.0.1:{ports[key]}/health", "a sensor program")
        start("lidar", ["-m", "sim.fake_lidar", "--link", env["ROBOT_LIDAR"]])
        deadline = time.monotonic() + 10
        while not os.path.exists(env["ROBOT_LIDAR"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        robot = f"http://127.0.0.1:{ports['PICAR_ROBOT_PORT']}"
        uv("robot.server:app", ports["PICAR_ROBOT_PORT"], name="robot")
        up(f"{robot}/health", "the robot server", timeout=90)
        brain = f"http://127.0.0.1:{ports['PICAR_BRAIN_PORT']}/brain"
        uv("control.brain_server:app", ports["PICAR_BRAIN_PORT"],
           {"ROUTE_PREFIX": "/brain", "ROBOT_URL": robot}, name="brain")
        up(f"{brain}/health", "the brain", timeout=90)
        deadline = time.monotonic() + 30
        while not httpx.get(f"{robot}/wheels", headers=hdr, timeout=3).json().get("usable"):
            if time.monotonic() > deadline:
                raise RuntimeError("the fake board's wheels never reported usable")
            time.sleep(0.3)
        if ros_image:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
            subprocess.run(["docker", "run", "-d", "--name", container, "--network", "host",
                            "-e", f"BRIDGE_PORT={ports['PICAR_BRIDGE_PORT']}", "-e", "BRIDGE_HOST=127.0.0.1",
                            "-e", f"ROBOT_URL={robot}", "-e", f"BRAIN_URL={brain}",
                            "-e", f"ROS_DOMAIN_ID={domain}",
                            "-e", f"APP_SHARED_SECRET={secret}", ros_image,
                            "ros2", "launch", "picar_bringup", "picar.launch.py"],
                           capture_output=True, check=True)
            deadline = time.monotonic() + 180
            while True:
                try:
                    h = httpx.get(f"{robot}/health", timeout=5).json()
                    ros_up = (h.get("drive") or {}).get("ros_up")
                    if ros_up and httpx.get(f"{robot}/world/map", headers=hdr, timeout=5).json().get("usable"):
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    raise RuntimeError(f"the ROS container never came up (docker logs {container})")
                time.sleep(2)
        h = httpx.get(f"{robot}/health", timeout=5).json()
        print(f"  robot: {health_line(json.dumps(h))}; lidar {json.dumps(h.get('lidar'))[:120]}")
        print(f"  brain: {health_line(httpx.get(f'{brain}/health', timeout=5).text)}")
        start0 = httpx.get(f"{robot}/odometry", headers=hdr, timeout=5).json()
        r = httpx.post(f"{brain}/mission/start", headers=hdr, timeout=30,
                       json={"policy": policy, "target_object": "red backpack",
                             **({"mission_time_limit_s": min(seconds - 30, 240)} if ros_image
                                else {"max_steps": 40})})
        if r.status_code != 200:
            raise RuntimeError(f"/mission/start answered {r.status_code}: {r.text[:300]}")
        deadline, status = time.monotonic() + seconds, {}
        while time.monotonic() < deadline:
            status = httpx.get(f"{brain}/mission/status", headers=hdr, timeout=10).json()
            if not status.get("running") and status.get("outcome"):
                break
            time.sleep(1)
        else:
            httpx.post(f"{brain}/mission/stop", headers=hdr, timeout=10)
            raise RuntimeError(f"the mission did not end in {seconds:.0f} s: {json.dumps(status)[:300]}")
        end = httpx.get(f"{robot}/odometry", headers=hdr, timeout=5).json()
        moved = (end.get("distance_m") or 0) - (start0.get("distance_m") or 0)
        print(f"  mission: outcome={status.get('outcome')} end_reason={status.get('end_reason')} "
              f"wheels travelled {moved:.2f} m")
        if moved <= 0:
            raise RuntimeError("the mission ended but the robot never moved")
        print("OK: the stack started, the keys parsed, a mission ran to its end")
        return 0
    except Exception as e:  # noqa: BLE001 -- the report is the product
        print(f"FAILED: {e}")
        return 1
    finally:
        if ros_image:
            subprocess.run(["docker", "rm", "-f", container], capture_output=True)
        for p in reversed(procs):
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=15)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for log in logs:
            log.close()


# ---------------------------------------------------------------- main

def resolve(rev: str) -> str:
    out = subprocess.run(["git", "rev-parse", "--verify", f"{rev}^{{commit}}"], cwd=ROOT,
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"no such revision {rev!r} here (git fetch origin first?)")
    return out.stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("board", "rehearse"):
        s = sub.add_parser(name)
        s.add_argument("--with-kit", action="store_true", help="the test-day keys (KIT) too")
        s.add_argument("--key", action="append", default=[], metavar="NAME=VALUE",
                       help="one more key (repeatable); '' as a value drops a base key")
    board = sub.choices["board"]
    board.add_argument("--check", action="store_true", help="read-only: survey and plan, change nothing")
    board.add_argument("--attended", action="store_true",
                       help="the drop guard off (ROBOT_DEPTH_DROP=off): glossy floor in daylight, "
                            "the user present, stairs out of reach; needs --with-kit")
    board.add_argument("--tilt-record", action="store_true",
                       help="3.331.G: the tilt guard records dips under 2.0 cm instead of "
                            "tripping (trips at 2.0 cm as always); attended edge runs only; "
                            "never with --attended; needs measured IMU axes")
    board.add_argument("--rev", default="origin/dev")
    board.add_argument("--image", default="vision-picar-ros:plan-3.221",
                       help="the ROS image on the board (3.228.C's)")
    reh = sub.choices["rehearse"]
    reh.add_argument("--seconds", type=float, default=300)
    reh.add_argument("--ros", metavar="IMAGE", default=None,
                     help="with the ROS container from IMAGE (needs docker): drive ros, world ros")
    reh.add_argument("--policy", default=None,
                     help="default frontier, or explore with --ros (explore needs nav2)")
    rs = sub.add_parser("restart", help="3.390: picar-stack restarted with the test day's keys")
    rs.add_argument("--tilt-record", action="store_true",
                    help="record mode again, with a fresh one-shot token (refused as board's is); "
                         "without it the server comes up with record mode off")
    pb = sub.add_parser("putback")
    pb.add_argument("--keep-code", action="store_true", help="leave the checkout at the new revision")
    a = ap.parse_args(argv)

    if a.cmd == "putback":
        return putback(Board(), a.keep_code)
    if a.cmd == "restart":
        return restart(Board(), a.tilt_record)
    extra = parse_keys(a.key)
    if a.cmd == "board":
        sha = resolve(a.rev)
        kit, notes = kit_keys(sha, board=True) if a.with_kit else ({}, [])
        kit.update(attended_keys(sha, kit, extra, a.attended, a.with_kit))
    else:
        kit, notes = kit_keys(None, board=False) if a.with_kit else ({}, [])
        attended_keys(None, kit, extra, False, a.with_kit)      # refuses it through --key
    keys = {k: v for k, v in {**BASE_KEYS, **kit, **extra}.items() if v != ""}
    # 3.331.G: on the keys as they will be sent (a --key may change the mode).
    keys.update(tilt_record_keys(sha if a.cmd == "board" else None, extra,
                                 a.cmd == "board" and a.tilt_record,
                                 a.cmd == "board" and a.attended, keys))
    if a.cmd == "rehearse":
        if a.ros and a.seconds < 90:
            raise SystemExit("--ros wants --seconds 90 or more (nav2's start-up, then a mission)")
        policy = a.policy or ("explore" if a.ros else "frontier")
        return rehearse(keys, notes, a.seconds, policy, a.ros)
    b = Board(dry=a.check)
    if a.check:
        return board_check(b, a.rev, keys, notes, a.image)
    return board_run(b, a.rev, sha, keys, a.image)


if __name__ == "__main__":
    sys.exit(main())
