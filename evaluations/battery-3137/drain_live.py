# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.137.D and 3.137.E: the Rover's pack, logged from the DESKTOP over ssh.

    python evaluations/battery-3137/drain_live.py log --out FILE [--hz 2] [--rail-hz 20]
                                                     [--esp32 http://192.168.86.42] [--duration S]
    python evaluations/battery-3137/drain_live.py mark --out FILE "burst 1: pivots left, start"
    python evaluations/battery-3137/drain_live.py summary FILE

`log` runs a small stdlib reader on the board (system python3, nothing
installed, nothing changed) through one ssh session and writes every line
it prints to FILE here, stamped with the desktop's clock (`t`; the board's
own is `tb`). The log lives on the desktop, so it survives the board
powering off. What the board sends:

* `hello`: its boot id and uptime, once per connection (a new boot id is a
  reboot; `summary` counts them).
* `battery`, at `--hz` (the robot server's ladder reads the board every
  0.5 s, so 2 Hz is its fastest): `GET /battery`'s `v`, `at_rest` (false =
  the wheels turned within 0.5 s: a motor burst marks itself), `level`, and
  the ladder's countdown, power-off reason, shutdown steps and request.
* `rail`, once a second: the Jetson module's VDD_IN rail (INA3221 hwmon,
  read at `--rail-hz`): min/max mV, mean mA and mW. The module's 5 V input,
  not the pack; a dip in it is a brownout in progress.
* `health`, every 30 s: `GET /health`'s HTTP status.
* `sigterm`: systemd stopped the reader, with `systemctl is-system-running`
  (`stopping` = an orderly shutdown). A stream that ends WITHOUT it is an
  abrupt loss of power (or of the network).

When the stream ends the desktop writes `stream_end`, then pings the board
every 5 s (`offline`/`online`) and reconnects when ssh answers. With
`--esp32`, and only while the Jetson does not answer ping (so nothing else
is talking to the motor board), it asks the motor board for one feedback
frame (`T:130`, no motion) every 5 s over its Wi-Fi route and logs its `v`
(`esp32`): the pack after the Jetson is off, which says whether the UPS cut.

`mark` appends a `mark` line to the same file (the run's own notes: a
burst's start and end, the plug moved). `summary` prints the report that
3.137.D and E ask for.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HOST = "picar-jetson"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            # A stream that stalls (power gone) is noticed in ~6 s.
            "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=3"]
SECRETS = "~/.vision-picar-local-secrets"
OFFLINE_POLL_S = 5.0
# A burst's sag is measured against a rest read at most this much older.
SAG_REST_S = 10.0

# The reader that runs on the board, from stdin, under its system python3.
REMOTE = r'''
import glob, json, os, signal, subprocess, sys, threading, time, urllib.request
SECRET = os.environ.get("LOCAL_SECRET", "")
HZ = float(os.environ.get("DRAIN_HZ", "2"))
RAIL_HZ = float(os.environ.get("DRAIN_RAIL_HZ", "20"))
out_lock = threading.Lock()

def emit(d):
    d["tb"] = round(time.time(), 3)
    line = json.dumps(d, separators=(",", ":"))
    with out_lock:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            os._exit(0)

def get(path):
    req = urllib.request.Request("http://127.0.0.1:8000" + path,
                                 headers={"x-app-secret": SECRET})
    try:
        with urllib.request.urlopen(req, timeout=2.0) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""

def on_term(signum, frame):
    # Never takes out_lock (the main thread may hold it, blocked on a
    # stalled pipe), and never outlives 2 s: a reader must not delay a
    # power-off.
    signal.alarm(2)
    try:
        state = subprocess.run(["systemctl", "is-system-running"], capture_output=True,
                               text=True, timeout=1.0).stdout.strip()
    except Exception as e:
        state = "unknown: %s" % e
    line = json.dumps({"kind": "sigterm", "signal": signum, "system_state": state,
                       "tb": round(time.time(), 3)}, separators=(",", ":"))
    try:
        os.write(1, ("\n" + line + "\n").encode())
    except OSError:
        pass
    os._exit(0)

signal.signal(signal.SIGTERM, on_term)
signal.signal(signal.SIGHUP, on_term)

def battery_loop():
    period = 1.0 / HZ
    nxt = time.monotonic()
    while True:
        try:
            status, body = get("/battery")
            d = json.loads(body) if status == 200 else {}
            lad = d.get("ladder") or {}
            req = lad.get("request") or {}
            emit({"kind": "battery", "status": status, "usable": d.get("usable"),
                  "v": d.get("v"), "at_rest": d.get("at_rest"), "level": d.get("level"),
                  "checking": lad.get("checking"), "poweroff_in_s": lad.get("poweroff_in_s"),
                  "poweroff_why": lad.get("poweroff_why"), "sags": lad.get("sags"),
                  "levels_v": lad.get("levels_v"), "shutdown": lad.get("shutdown"),
                  "request_phase": req.get("phase")})
        except Exception as e:
            emit({"kind": "battery", "error": str(e)[:120]})
        nxt += period
        time.sleep(max(0.0, nxt - time.monotonic()))
        if time.monotonic() - nxt > 5 * period:
            nxt = time.monotonic()

def rail_loop():
    hw = (glob.glob("/sys/bus/i2c/drivers/ina3221/*/hwmon/hwmon*") or [None])[0]
    if hw is None:
        emit({"kind": "rail", "error": "no ina3221 hwmon"})
        return
    period = 1.0 / RAIL_HZ
    while True:
        mv, ma, t0 = [], [], time.monotonic()
        while time.monotonic() - t0 < 1.0:
            try:
                with open(hw + "/in1_input") as f:
                    v = int(f.read())
                with open(hw + "/curr1_input") as f:
                    a = int(f.read())
                mv.append(v)
                ma.append(a)
            except Exception:
                pass
            time.sleep(period)
        if mv:
            n = len(mv)
            mw = sum(mv[i] * ma[i] for i in range(n)) / n / 1000.0
            emit({"kind": "rail", "n": n, "mv_min": min(mv), "mv_max": max(mv),
                  "ma_mean": round(sum(ma) / len(ma)), "mw_mean": round(mw)})

def health_loop():
    while True:
        try:
            status, _ = get("/health")
        except Exception as e:
            status = "error: %s" % str(e)[:80]
        emit({"kind": "health", "status": status})
        time.sleep(30.0)

with open("/proc/sys/kernel/random/boot_id") as f:
    boot = f.read().strip()
with open("/proc/uptime") as f:
    up = float(f.read().split()[0])
emit({"kind": "hello", "boot_id": boot, "uptime_s": up, "secret": bool(SECRET)})
for fn in (rail_loop, health_loop):
    threading.Thread(target=fn, daemon=True).start()
battery_loop()
'''


def now() -> float:
    return round(time.time(), 3)


class Log:
    def __init__(self, path: str):
        self.f = open(path, "a", buffering=1)

    def write(self, d: dict) -> None:
        d = {"t": now(), **d}
        self.f.write(json.dumps(d, separators=(",", ":")) + "\n")


def ssh_ip(host: str) -> str:
    out = subprocess.run(["ssh", "-G", host], capture_output=True, text=True).stdout
    m = re.search(r"^hostname (\S+)$", out, re.M)
    return m.group(1) if m else host


def pings(ip: str) -> bool:
    return subprocess.run(["ping", "-c", "1", "-W", "1", ip], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def esp32_v(url: str):
    """One feedback frame from the motor board over its web route (`T:130`,
    asks for feedback; moves nothing). Its `v` is the pack in centivolts."""
    q = urllib.parse.quote(json.dumps({"T": 130}, separators=(",", ":")))
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/js?json={q}", timeout=2.0) as r:
            body = r.read(4096).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001 -- a board that does not answer is a reading too
        return {"error": str(e)[:120]}
    try:
        v = json.loads(body).get("v")
    except (ValueError, AttributeError):
        return {"error": "not json", "body": body[:120]}
    return {"v": v / 100.0 if isinstance(v, (int, float)) else None}


def stream(args, log: Log, deadline, stop: dict):
    """One ssh session: the reader's lines into the log until it ends."""
    remote = (f"set -a; . {SECRETS}; set +a; DRAIN_HZ={args.hz} "
              f"DRAIN_RAIL_HZ={args.rail_hz} exec python3 -u -")
    # stderr to a file, never a pipe nobody reads (a full pipe stalls ssh).
    with tempfile.TemporaryFile("w+") as err_f:
        proc = subprocess.Popen(["ssh", *SSH_OPTS, args.host, remote], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=err_f, text=True)
        stop["proc"] = proc
        log.write({"kind": "stream_start", "pid": proc.pid})
        try:
            try:
                proc.stdin.write(REMOTE)
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass        # ssh already gone (sshd not up yet): the finally logs it
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    d = {"kind": "raw", "line": line[:200]}
                log.write(d)
                if stop["now"] or (deadline and time.time() >= deadline):
                    break
        finally:
            stop["proc"] = None
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            err_f.seek(0)
            err = err_f.read().strip()[-300:]
            log.write({"kind": "stream_end", "rc": proc.returncode, "stderr": err})


def cmd_log(args) -> None:
    log = Log(args.out)
    ip = ssh_ip(args.host)
    deadline = time.time() + args.duration if args.duration else None
    stop = {"now": False, "proc": None}

    def on_int(signum, frame):
        # No raise: a stream's cleanup is never cut short. Ending the ssh
        # child ends the stream's read loop.
        stop["now"] = True
        proc = stop["proc"]
        if proc is not None and proc.poll() is None:
            proc.terminate()

    signal.signal(signal.SIGINT, on_int)
    signal.signal(signal.SIGTERM, on_int)
    log.write({"kind": "start", "host": args.host, "ip": ip, "hz": args.hz,
               "rail_hz": args.rail_hz, "esp32": args.esp32})
    while not stop["now"] and not (deadline and time.time() >= deadline):
        stream(args, log, deadline, stop)
        if deadline and time.time() >= deadline:
            break
        online = None
        while not stop["now"] and not (deadline and time.time() >= deadline):
            up = pings(ip)
            if up != online:
                log.write({"kind": "online" if up else "offline"})
                online = up
            if up:
                break
            if args.esp32:
                log.write({"kind": "esp32", **esp32_v(args.esp32)})
            time.sleep(OFFLINE_POLL_S)
        if online and not stop["now"]:
            time.sleep(OFFLINE_POLL_S)   # ping answers before sshd: try once it may
    log.write({"kind": "stop"})


def cmd_mark(args) -> None:
    Log(args.out).write({"kind": "mark", "text": " ".join(args.text)})


def summarize(rows: list) -> dict:
    """What 3.137.D and E report, from one log."""
    bat = [r for r in rows if r.get("kind") == "battery" and isinstance(r.get("v"), (int, float))]
    rail = [r for r in rows if r.get("kind") == "rail" and "mv_min" in r]
    boots = []
    for r in rows:
        if r.get("kind") == "hello" and r.get("boot_id") not in boots:
            boots.append(r.get("boot_id"))
    out = {"rows": len(rows), "battery_reads": len(bat), "boots": len(boots),
           "reboots": max(0, len(boots) - 1)}
    if not bat:
        return out
    t0 = bat[0]["t"]
    rest = [r for r in bat if r.get("at_rest")]
    loaded = [r for r in bat if r.get("at_rest") is False]
    out["start"] = {"v": bat[0]["v"], "at_rest": bat[0].get("at_rest"), "t": t0}
    out["v_min_rest"] = min((r["v"] for r in rest), default=None)
    out["v_min_loaded"] = min((r["v"] for r in loaded), default=None)
    # The deepest sag: a loaded read against the last rest read before it.
    sag, last_rest = None, None
    hellos = [r["t"] for r in rows if r.get("kind") == "hello"]
    for r in bat:
        if last_rest is not None and any(last_rest["t"] < h <= r["t"] for h in hellos):
            last_rest = None                 # a new connection or boot between them
        if r.get("at_rest"):
            last_rest = r
        elif (r.get("at_rest") is False and last_rest is not None
              and r["t"] - last_rest["t"] <= SAG_REST_S):
            d = round(last_rest["v"] - r["v"], 2)
            if sag is None or d > sag["sag_v"]:
                sag = {"sag_v": d, "rest_v": last_rest["v"], "loaded_v": r["v"],
                       "min_from_start": round((r["t"] - t0) / 60, 1)}
    out["deepest_sag"] = sag
    levels, order = {}, ["low", "reserve", "poweroff"]
    for i, lv in enumerate(order):
        first = next((r for r in bat if r.get("level") in order[i:]), None)
        if first is None:
            continue
        nxt = next((r for r in bat if r["t"] > first["t"] and r.get("level") in order[i + 1:]),
                   None)
        window = [r for r in bat if first["t"] <= r["t"] < (nxt["t"] if nxt else float("inf"))]
        near = [r for r in rail if abs(r["t"] - first["t"]) <= 30]
        levels[lv] = {"v_at_crossing": first["v"], "at_rest": first.get("at_rest"),
                      "rest_v": next((r["v"] for r in window if r.get("at_rest")), None),
                      "min_from_start": round((first["t"] - t0) / 60, 1),
                      "loaded_min_v": min((r["v"] for r in window if r.get("at_rest") is False),
                                          default=None),
                      "vdd_in_mw": (round(sum(r["mw_mean"] for r in near) / len(near))
                                    if near else None)}
    out["levels"] = levels
    last = bat[-1]
    ends = [r for r in rows if r.get("kind") == "stream_end" and r["t"] >= last["t"]]
    sigterm = next((r for r in rows if r.get("kind") == "sigterm" and r["t"] >= last["t"] - 60),
                   None)
    orderly = sigterm is not None and sigterm.get("system_state") == "stopping"
    steps = next((r.get("shutdown") for r in reversed(bat) if r.get("shutdown")), None)
    # Stopped by hand: a `stop` after the last stream ended, with nothing
    # but online or mark lines between (a Ctrl-C in the reconnect sleep
    # lands up to 5 s late). Once the board went offline, it is the journal's call.
    after = [r for r in rows if ends and r["t"] >= ends[0]["t"]
             and r.get("kind") not in ("stream_end", "online", "mark")]
    stopped = bool(after) and after[0].get("kind") == "stop"
    # The reader's SIGTERM is a hint (sshd may die first); the verdict is the
    # board's journal after the next boot (the run-book's step).
    judged = ("orderly: systemd stopped the reader" if orderly else
              "a signal while the system ran: read the journal" if sigterm else
              "the logger was stopped" if stopped else
              "no SIGTERM seen: read the journal" if ends else "running")
    out["end"] = {"last_v": last["v"], "last_level": last.get("level"),
                  "last_at_rest": last.get("at_rest"),
                  "min_from_start": round((last["t"] - t0) / 60, 1),
                  "stream_end_after_s": round(ends[0]["t"] - last["t"], 1) if ends else None,
                  "sigterm": sigterm and {"signal": sigterm.get("signal"),
                                          "system_state": sigterm.get("system_state")},
                  "shutdown_steps": steps,
                  "judged": judged}
    if rail:
        out["vdd_in"] = {"mv_min": min(r["mv_min"] for r in rail),
                         "mw_mean": round(sum(r["mw_mean"] for r in rail) / len(rail)),
                         "mw_max_1s": max(r["mw_mean"] for r in rail)}
    esp = [r for r in rows if r.get("kind") == "esp32" and isinstance(r.get("v"), (int, float))]
    if esp:
        out["esp32_after_off"] = {"first_v": esp[0]["v"], "last_v": esp[-1]["v"], "n": len(esp)}
    out["marks"] = [{"min_from_start": round((r["t"] - t0) / 60, 1), "text": r.get("text")}
                    for r in rows if r.get("kind") == "mark"]
    return out


def cmd_summary(args) -> None:
    rows = []
    with open(args.file) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    print(json.dumps(summarize(rows), indent=2))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("log")
    s.add_argument("--out", required=True)
    s.add_argument("--host", default=HOST)
    s.add_argument("--hz", type=float, default=2.0)
    s.add_argument("--rail-hz", type=float, default=20.0)
    s.add_argument("--esp32", default=None,
                   help="the motor board's web route, polled only while the Jetson is off")
    s.add_argument("--duration", type=float, default=None, help="seconds, then stop")
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("mark")
    s.add_argument("--out", required=True)
    s.add_argument("text", nargs="+")
    s.set_defaults(fn=cmd_mark)
    s = sub.add_parser("summary")
    s.add_argument("file")
    s.set_defaults(fn=cmd_summary)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main(sys.argv[1:])
