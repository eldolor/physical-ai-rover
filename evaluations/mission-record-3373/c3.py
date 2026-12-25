# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.C criterion C3: a finished record reaches the store whole with one
command; one cut by a restart is marked unfinished, never lost.

    python evaluations/mission-record-3373/c3.py desktop --work DIR [--house H]
    python evaluations/mission-record-3373/c3.py board --profile P [--wait S]

Run `desktop` under `tools/desktop_lock.py shared`. It runs the two missions on this machine (robot server, brain and the
stand-in local VLM of tests/demo_local_tier.py; the cloud at a dead address:
no paid call), both servers logging to one file as on the board, SIGKILLs
both servers in the second, starts them again, and collects into a directory.

`board` does the same on the Jetson's own picar-stack with a simulated body,
into the walks bucket. A /run drop-in points the cloud at a dead address (no
paid call) and is taken away at the end, whatever happened. It takes the
board's lock itself (`board_lock.py hold`) and lets it go only when the board
was not touched, or reads exactly as it did before (`Jetson.state`, the
other records); else the lock stays, up to its `--max`, and it says what differs.
The listings it
compares are `find` on the board and `aws s3 ls`, both apart from the
collector. Both parts add counts only to c3.json: no frame, scan or map.
"""

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import demo_local_tier as lt          # noqa: E402
from tools.rover.mission_collect import bucket_name          # noqa: E402
from tools.rover.test_day import Board          # noqa: E402

OUT = Path(__file__).with_name("c3.json")
TOOL = str(ROOT / "tools/rover/mission_collect.py")
BOARD_LOCK = str(ROOT / "tools/jetson/board_lock.py")
HOLD_S = 4 * 3600       # a hold that outlives a bad put-back; a good one releases in minutes
LIMIT_S = 300
# Each server's own logger names, as the lines carry them.
LOGGERS = {"robot": ("server", "safety"), "brain": ("brain_server", "mission_runner", "vision_agent")}
# No house has one, so the second mission is still searching when it is cut
# (run 1 found its refrigerator in 3 s).
NOWHERE = "piano"
# A made-up judge's file (3.373.E writes them beside a record), on the desktop.
JUDGE = "judge-made-up.json"


def listing(d: Path) -> dict:
    """What `find` sees, not the collector."""
    out = subprocess.run(["find", str(d), "-type", "f", "-printf", "%s %P\n"],
                         capture_output=True, text=True, check=True).stdout
    return {rel: int(size) for size, rel in (x.split(" ", 1) for x in out.splitlines())}


def verdict(source: dict, store: dict, manifest: dict) -> dict:
    """Count and bytes: the record against the source, all of it against the
    manifest. `collected.json` is the collector's own and not counted."""
    held = {k: v for k, v in store.items() if k != "collected.json"}
    record = {k: v for k, v in held.items() if not k.startswith(("logs/", "what-i-saw/"))}
    return {"source_files": len(source), "source_bytes": sum(source.values()),
            "store_record_files": len(record), "store_record_bytes": sum(record.values()),
            "store_files": len(held), "store_bytes": sum(held.values()),
            "manifest_files": manifest["files"], "manifest_bytes": manifest["bytes"],
            "state": manifest["state"], "unfinished": manifest["unfinished"], "why": manifest["why"],
            "equal": record == source and len(held) == manifest["files"]
            and sum(held.values()) == manifest["bytes"]}


def sent_none(said: str) -> int:
    """How many records the collector says it sent nothing for."""
    return len(re.findall(r"\b0 files sent", said))


def log_servers(text: str) -> dict:
    names = [x.split(" ", 3)[2] for x in text.splitlines() if " mission=" in x]
    return {who: sum(n in LOGGERS[who] for n in names) for who in LOGGERS}


class Stack:
    def __init__(self, house, records, log):
        self.robot_p, self.brain_p, self.vlm_p = lt.free_port(), lt.free_port(), lt.free_port()
        self.log = log
        self.env = {k: v for k, v in os.environ.items() if k not in
                    ("APP_SHARED_SECRET", "LOCAL_SECRET", "LOCAL_VLM_SECRET", "MISSION_RECORD")}
        self.env.update(SIM_MAP=house, PICAR_LOG_LEVEL="INFO", METRICS_URL="", INVENTORY_BUCKET="",
                        MISSION_RECORD_DIR=str(records), WHAT_I_SAW_DIR=str(records.parent / "what-i-saw"),
                        VISION_URL=lt.DEAD_URL, ROBOT_URL=f"http://127.0.0.1:{self.robot_p}",
                        LOCAL_VLM_URL=f"http://127.0.0.1:{self.vlm_p}")
        self.vlm = self._start("-c", lt.SERVICE, str(self.vlm_p), "yes", "no")
        self.servers = []

    def _start(self, *args):
        with open(self.log, "a") as f:
            return subprocess.Popen([lt.PY, *args], cwd=lt.ROOT, env=self.env, stdout=f,
                                    stderr=subprocess.STDOUT)

    def up(self):
        self.servers = [self._start("-m", "uvicorn", app, "--port", str(port), "--host", "127.0.0.1",
                                    "--log-level", "warning")
                        for app, port in (("robot.server:app", self.robot_p),
                                          ("control.brain_server:app", self.brain_p))]
        lt.wait(f"http://127.0.0.1:{self.vlm_p}", ok=lambda r: r.json().get("ready"))
        lt.wait(f"http://127.0.0.1:{self.robot_p}")
        lt.wait(f"http://127.0.0.1:{self.brain_p}")
        return httpx.Client(base_url=f"http://127.0.0.1:{self.brain_p}", timeout=60)

    def down(self, sig=signal.SIGTERM, all_=False):
        for p in self.servers + ([self.vlm] if all_ else []):
            p.send_signal(sig)
        for p in self.servers + ([self.vlm] if all_ else []):
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()


def start(brain, target) -> str:
    r = brain.post("/mission/start", json={"target_object": target, "policy": "tiered",
                                           "mission_time_limit_s": LIMIT_S})
    r.raise_for_status()
    for _ in range(50):
        rec = brain.get("/mission/status").json().get("record") or {}
        if rec.get("dir"):
            return Path(rec["dir"]).name
        time.sleep(0.1)
    raise RuntimeError("the mission has no record")


def desktop(args) -> dict:
    work = Path(args.work).resolve()
    records, store, log = work / "recordings" / "missions", work / "store", work / "stack.log"
    records.mkdir(parents=True)

    def collect(*ids):
        r = subprocess.run([sys.executable, TOOL, "collect", *[x for i in ids for x in ("--id", i)],
                            "--source", str(records), "--log", str(log), "--to", str(store),
                            "--staging", str(work / "staging")], capture_output=True, text=True)
        print(r.stdout + r.stderr, flush=True)
        return r
    out = {"house": args.house, "revision": subprocess.run(
        ["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()}
    stack = Stack(args.house, records, log)
    try:
        brain = stack.up()
        whole = start(brain, "red backpack")
        while brain.get("/mission/status").json().get("running"):
            time.sleep(0.5)
        out["whole_outcome"] = brain.get("/mission/status").json().get("outcome")
        (records / whole / JUDGE).write_text('{"score": 1}')
        time.sleep(62)                                  # the settle
        source = listing(records / whole)
        beside = source.pop(JUDGE, None) is not None
        r = collect(whole)
        out["1_whole"] = {"exit": r.returncode, **verdict(
            source, listing(store / whole), json.loads((store / whole / "collected.json").read_text())),
            "log_lines": log_servers((store / whole / "logs/process.log").read_text())}

        cut = start(brain, NOWHERE)
        time.sleep(4)
        running = brain.get("/mission/status").json().get("running")
        r = collect(cut)
        out["3_running"] = {"was_running": running, "exit": r.returncode, "said": "running" in r.stdout,
                            "sent": len(listing(store / cut)) if (store / cut).is_dir() else 0,
                            "still_running": brain.get("/mission/status").json().get("running")}
        stack.down(signal.SIGKILL)
        stack.up()
        time.sleep(122)                                 # the quiet
        source = listing(records / cut)
        rows = (records / cut / "trace.jsonl").read_text()
        r = collect(cut)
        out["2_cut"] = {"exit": r.returncode, "end_rows": rows.count('"kind": "end"'), **verdict(
            source, listing(store / cut), json.loads((store / cut / "collected.json").read_text())),
            "source_kept": listing(records / cut) == source}
        out["6_judge"] = {"beside_the_source": beside, "sent": (store / whole / JUDGE).exists(),
                          "named": json.loads((store / whole / "collected.json").read_text())["skipped"] == [JUDGE]}
        own = '{"score": 71, "by": "the store"}'
        (store / whole / JUDGE).write_text(own)
        before = listing(store)
        r = collect(whole, cut)
        out["6_judge"]["the_stores_own_kept"] = (store / whole / JUDGE).read_text() == own
        out["4_again"] = {"exit": r.returncode, "said_0_sent": sent_none(r.stdout),
                          "store_same": listing(store) == before}
    finally:
        stack.down(all_=True)
    out["met"] = met(out) and out["6_judge"] == {"beside_the_source": True, "sent": False, "named": True,
                                                 "the_stores_own_kept": True}
    return out


def met(out) -> bool:
    a, b, c, d = (out[k] for k in ("1_whole", "2_cut", "3_running", "4_again"))
    return bool(
        a["exit"] == 0 and a["equal"] and not a["unfinished"] and all(a["log_lines"].values())
        and b["exit"] == 0 and b["equal"] and b["unfinished"] and b["end_rows"] == 0 and b["source_kept"]
        and c["was_running"] and c["still_running"] and c["sent"] == 0 and c["said"]
        and d["exit"] == 0 and d["said_0_sent"] == 2 and d["store_same"])


SERVICE = "~/vision-picar-service"
DROPIN = "/run/systemd/system/picar-stack.service.d/c3-3373.conf"
KEYS = {"VISION_URL": "http://127.0.0.1:9", "INVENTORY_BUCKET": "", "ROBOT_MODE": "sim",
        "SIM_MAP": "scaled_house"}
UNITS = ("picar-stack", "picar-ngrok", "picar-local-vlm", "picar-backup", "picar-metrics")
CGROUP = "/sys/fs/cgroup"


class Jetson:
    def __init__(self):
        self.board = Board()

    def api(self, method, path, body=None) -> dict:
        data = f" -H 'content-type: application/json' -d '{json.dumps(body)}'" if body is not None else ""
        # The secret stays on the board: read there, never printed.
        return json.loads(self.board.sh(
            f"set -a; . ~/.vision-picar-local-secrets; set +a; curl -sS -m 60 -X {method} "
            f"-H \"x-app-secret: $LOCAL_SECRET\"{data} http://127.0.0.1:{path}", change=False))

    def brain(self, method, path, body=None):
        return self.api(method, "8001/brain" + path, body)

    def up(self, limit=120):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            try:
                robot = self.api("GET", "8000/health")
                if self.brain("GET", "/health") and robot:
                    return robot
            except Exception:  # noqa: BLE001 -- not up yet
                pass
            time.sleep(2)
        raise RuntimeError("the board's servers did not come up")

    def listing(self, name) -> dict:
        out = self.board.sh(f"find {SERVICE}/recordings/missions/{name} -type f -printf '%s %P\\n'", change=False)
        return {rel: int(size) for size, rel in (x.split(" ", 1) for x in out.splitlines())}

    def others(self, *mine) -> dict:
        """Every record already there, by name: [files, bytes]."""
        out = self.board.sh(f"cd {SERVICE}/recordings/missions 2>/dev/null && "
                            "find . -mindepth 2 -type f -printf '%s %P\\n' || true", change=False)
        got = {}
        for size, rel in (x.split(" ", 1) for x in out.splitlines()):
            n = got.setdefault(rel.split("/")[0], [0, 0])
            n[0] += 1
            n[1] += int(size)
        return {k: v for k, v in got.items() if k not in mine and k != "_none"}

    def health(self, path) -> tuple:
        """The status code (0: no answer) and the body of an open health route."""
        said = self.board.sh(f"curl -s -m 20 -w '\\n%{{http_code}}' http://127.0.0.1:{path} || true", change=False)
        text, _, code = said.rpartition("\n")
        try:
            return int(code), json.loads(text)
        except ValueError:
            return int(code) if code.isdigit() else 0, {}

    def pids(self, app) -> str:
        """Shell: the pids in picar-stack's own cgroup that serve `app`."""
        return (f"$(for p in $(cat {CGROUP}$(systemctl show -P ControlGroup picar-stack)/cgroup.procs); do "
                f"tr '\\0' ' ' < /proc/$p/cmdline | grep -qE '({app}):app' && echo $p; done)")

    def kill_servers(self) -> int:
        """Both in one kill, before run.sh sees one gone and sends the other a TERM."""
        return int(self.board.sh(
            f"set -- {self.pids('robot.server|control.brain_server')}; kill -9 $@ && echo $#"))

    def address(self) -> str:
        """A hash of the cloud address the running brain has, "" for none.
        Compared in memory; neither it nor the address is printed or kept."""
        return self.board.sh(f"for p in {self.pids('control.brain_server')}; do "
                             "a=$(tr '\\0' '\\n' < /proc/$p/environ | sed -n 's/^VISION_URL=//p'); "
                             "[ -n \"$a\" ] && printf %s \"$a\" | sha256sum | cut -d' ' -f1; break; done; true",
                             change=False)

    def state(self) -> dict:
        """What must be the same after the put-back, read only."""
        units = self.board.sh(f"systemctl is-active {' '.join(UNITS)} || true", change=False).split()
        robot_code, robot = self.health("8000/health")
        brain_code, brain = self.health("8001/brain/health")
        return {"units": dict(zip(UNITS, units)), "robot_health": robot_code, "brain_health": brain_code,
                "mode": robot.get("mode"), "house": robot.get("sim_map"),
                "installed": self.board.sh(f"git -C {SERVICE} rev-parse HEAD", change=False),
                "robot_revision": (robot.get("identity") or {}).get("git_revision"),
                "brain_revision": (brain.get("identity") or {}).get("git_revision"),
                "mission_running": brain.get("mission_running"),
                "dropin": self.board.sh(f"test -e {DROPIN} && echo yes || echo no", change=False) == "yes",
                "sudo": self.board.sh("sudo -n true 2>/dev/null && echo yes || echo no", change=False) == "yes",
                "address": self.address()}


def unhealthy(state) -> list:
    """Why this is no board to start on, or to call put back."""
    bad = [f"{u} is {state['units'].get(u)}" for u in UNITS[:2] if state["units"].get(u) != "active"]
    bad += [f"{k} is {state[k]}" for k in ("robot_health", "brain_health") if state[k] != 200]
    bad += [f"no {k}" for k in ("mode", "installed", "sudo", "address") if not state[k]]
    # Else a restart brings up another build than the one found running.
    bad += [f"{k} {state[k]} is not the installed one" for k in ("robot_revision", "brain_revision")
            if not state[k] or not state["installed"].startswith(state[k])]
    bad += ["a mission is running"] if state["mission_running"] is not False else []
    return bad + (["the drop-in is there"] if state["dropin"] else [])


def shown(state) -> dict:
    return {k: v for k, v in state.items() if k != "address"}


def missions(j, bucket, out, mine):
    """C3's four checks on the board, its stack already under the drop-in."""
    env = {**os.environ, "RECORDING_BUCKET": bucket}

    def collect(*ids):
        r = subprocess.run([sys.executable, TOOL, "collect", *[x for i in ids for x in ("--id", i)]],
                           capture_output=True, text=True, env=env)
        print(r.stdout + r.stderr, flush=True)
        return r

    def in_bucket(name) -> dict:
        r = subprocess.run(["aws", "s3", "ls", "--recursive", f"s3://{bucket}/missions/{name}/"],
                           capture_output=True, text=True, env=env)
        if r.returncode and r.stderr.strip():           # an empty prefix also exits 1, and says nothing
            raise RuntimeError("the bucket could not be listed")
        rows = [x.split(None, 3) for x in r.stdout.splitlines()]
        return {key.split(f"missions/{name}/", 1)[1]: int(size) for _, _, size, key in rows}

    def fetch(name, rel) -> str:
        r = subprocess.run(["aws", "s3", "cp", f"s3://{bucket}/missions/{name}/{rel}", "-"],
                           capture_output=True, text=True, env=env)
        if r.returncode:                                # never the command: it names the bucket
            raise RuntimeError(f"{rel} could not be read from the bucket")
        return r.stdout

    def begin(target) -> str:
        had = (j.brain("GET", "/mission/status").get("record") or {}).get("dir")
        r = j.brain("POST", "/mission/start", {"target_object": target, "policy": "tiered",
                                               "mission_time_limit_s": 120})
        for _ in range(30):
            rec = j.brain("GET", "/mission/status").get("record") or {}
            if rec.get("dir") and rec["dir"] != had:
                return Path(rec["dir"]).name
            time.sleep(0.5)
        raise RuntimeError(f"the mission has no record: {str(r)[:300]}")

    def running():
        return j.brain("GET", "/mission/status").get("running")

    health = j.up()
    if health.get("mode") != "sim":
        raise RuntimeError(f"the body is {health.get('mode')!r}, not simulated: nothing was started")
    # What the brain runs with, past any other drop-in or the secrets file.
    if j.address() != hashlib.sha256(KEYS["VISION_URL"].encode()).hexdigest():
        raise RuntimeError("the brain's cloud address is not the dead one: nothing was started")
    out["revision"] = j.board.sh(f"git -C {SERVICE} rev-parse --short=9 HEAD", change=False)
    whole = begin("red backpack")
    mine.append(whole)
    end = time.monotonic() + 240
    while running():
        if time.monotonic() > end:
            raise RuntimeError("the first mission did not end in 240 s")
        time.sleep(2)
    out["whole_outcome"] = j.brain("GET", "/mission/status").get("outcome")
    time.sleep(62)                                  # the settle
    source = j.listing(whole)
    r = collect(whole)
    out["1_whole"] = {"exit": r.returncode, **verdict(source, in_bucket(whole),
                                                      json.loads(fetch(whole, "collected.json"))),
                      "log_lines": log_servers(fetch(whole, "logs/process.log")),
                      "robot_rows_beside_the_brains": "sensors/scan.jsonl" in source}

    cut = begin(NOWHERE)
    mine.append(cut)
    time.sleep(4)
    was = running()
    r = collect(cut)
    out["3_running"] = {"was_running": was, "exit": r.returncode, "said": "running" in r.stdout,
                        "sent": len(in_bucket(cut)), "still_running": running()}
    if not holding():
        raise RuntimeError("the board's lock was lost")
    out["killed"] = j.kill_servers()
    if out["killed"] < 2:
        raise RuntimeError("both servers were not killed")
    time.sleep(8)                                   # run.sh ends, systemd starts it again
    j.up()
    time.sleep(122)                                 # the quiet
    source = j.listing(cut)
    ends = j.board.sh(f"grep -c '\"kind\": \"end\"' {SERVICE}/recordings/missions/{cut}/trace.jsonl || true",
                      change=False)
    r = collect(cut)
    out["2_cut"] = {"exit": r.returncode, "end_rows": int(ends),
                    **verdict(source, in_bucket(cut), json.loads(fetch(cut, "collected.json"))),
                    "source_kept": j.listing(cut) == source}
    held = {n: in_bucket(n) for n in mine}
    r = collect(whole, cut)
    out["4_again"] = {"exit": r.returncode, "said_0_sent": sent_none(r.stdout),
                      "store_same": {n: in_bucket(n) for n in mine} == held}


def on_signals(do):
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, do)


def stop(signum, _frame):
    on_signals(signal.SIG_IGN)                          # one is enough; the put-back is not cut short
    raise SystemExit(f"signal {signum}")                # so that the board is put back


def on_board(j, bucket, out):
    """Fills `out`. `touched` is set before the first change; `put_back` is
    True only when the board then reads as it did before."""
    before, others, mine = j.state(), j.others(), []
    out.update(at=time.strftime("%Y-%m-%dT%H:%M:%S%z"), before=shown(before), touched=False,
               other_records=len(others), other_bytes=sum(v[1] for v in others.values()))
    out["unhealthy_before"] = unhealthy(before)
    if out["unhealthy_before"]:
        return
    text = "[Service]\n" + "".join(f'Environment="{k}={v}"\n' for k, v in KEYS.items())
    try:
        out.update(touched=True, put_back=False)
        j.board.sh(f"sudo mkdir -p {os.path.dirname(DROPIN)} && printf '%s' '{text}' | sudo tee {DROPIN} "
                   ">/dev/null && sudo systemctl daemon-reload && sudo systemctl restart picar-stack")
        missions(j, bucket, out, mine)
    finally:
        # As found, whatever happened above; a second signal does not cut this short.
        on_signals(signal.SIG_IGN)
        differs = out["differs"] = []
        try:
            if not holding():       # lost on the way: never restart the stack under another session's work
                out["lock_lost"] = True
                if take().returncode:
                    raise RuntimeError("the lock was lost and could not be taken again, so nothing was put back")
            j.board.sh(f"sudo rm -f {DROPIN} && {{ sudo rmdir {os.path.dirname(DROPIN)} 2>/dev/null || true; }} "
                       "&& sudo systemctl daemon-reload && sudo systemctl restart picar-stack")
            j.up()
        except Exception as e:  # noqa: BLE001 -- a failed or lost command is a bad put-back
            print(f"the put-back failed: {e}", flush=True)
            differs.append(f"the put-back command or the start after it failed ({type(e).__name__})")
        # Reads only, from here on.
        try:
            after = j.state()
            out["after"] = shown(after)
            differs += [f"{k}: {before[k]} before, {after[k]} after" if k != "address" else
                        "the brain's cloud address is not the one it had"
                        for k in before if after[k] != before[k]]
            differs += [f"after: {x}" for x in unhealthy(after)]
            out["5_others_same"] = j.others(*mine) == others
            if not out["5_others_same"]:
                differs.append("the other records are not the same")
        except Exception as e:  # noqa: BLE001
            print(f"the board could not be read after the put-back: {e}", flush=True)
            differs.append(f"the board could not be read after the put-back ({type(e).__name__})")
        out["put_back"] = not differs


def lock(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, BOARD_LOCK, *args], capture_output=True, text=True)


def holding() -> bool:
    return lock("env").returncode == 0


def take(wait=0.0) -> subprocess.CompletedProcess:
    return lock("hold", "--priority", "normal", "--why", "3.373.C C3", "--wait", str(wait), "--max", str(HOLD_S))


def board(args) -> dict:
    """The lock around `on_board`: let go only when the board was never
    touched or is put back."""
    if holding():
        raise SystemExit("this worktree already holds the board: a put-back that was not good, or another "
                         "job. Look at the board first; nothing was started")
    out = {}
    on_signals(stop)
    try:
        got = take(args.wait)
        print(got.stderr.strip(), flush=True)
        token = lock("env").stdout.strip().rpartition("=")[2]
        if got.returncode or not token:
            raise RuntimeError("the board's lock was not taken")
        os.environ["PICAR_BOARD_TOKEN"] = token
        on_board(Jetson(), bucket_name(), out)
    except BaseException as e:  # noqa: BLE001 -- filed and shown; the lock is decided below
        # An AWS error can name the account: its kind is enough.
        said = e if isinstance(e, (RuntimeError, SystemExit)) else ""
        print(f"C3 stopped: {type(e).__name__} {said}", flush=True)
        out["stopped"] = type(e).__name__
    finally:
        on_signals(signal.SIG_IGN)
        out["lock_held"] = holding()
        if not out.get("touched") or out.get("put_back"):
            out["lock_released"] = lock("release").returncode == 0
        else:
            out["lock_released"] = False
            print("THE BOARD IS NOT AS IT WAS FOUND. "
                  + (f"Its lock stays held, at most {HOLD_S // 3600} h from the start." if out["lock_held"] else
                     "Its lock was LOST on the way: another session can take the board.")
                  + " What differs:\n  " + "\n  ".join(out.get("differs") or ["not known"]), flush=True)
    out["met"] = bool("stopped" not in out and out.get("put_back") and out["lock_held"] and "lock_lost" not in out
                      and met(out) and out["1_whole"]["robot_rows_beside_the_brains"])
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="verb", required=True)
    d = sub.add_parser("desktop")
    d.add_argument("--work", required=True)
    d.add_argument("--house", default="scaled_house")
    b = sub.add_parser("board")
    b.add_argument("--profile", required=True)
    b.add_argument("--wait", type=float, default=0.0, help="seconds to wait for a busy board")
    args = ap.parse_args()
    if args.verb == "board":
        os.environ["AWS_PROFILE"] = args.profile
    got = desktop(args) if args.verb == "desktop" else board(args)
    print(json.dumps(got, indent=1), flush=True)
    if args.verb == "board" and not got.get("touched"):
        raise SystemExit("nothing was started")         # no run, so no row
    both = json.loads(OUT.read_text()) if OUT.exists() else {}
    both.setdefault(args.verb, []).append(got)
    OUT.write_text(json.dumps(both, indent=1) + "\n")
    if args.verb == "board" and not got["put_back"]:
        raise SystemExit(3)


if __name__ == "__main__":
    main()
