# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.392.C criteria 4, 5 and 6, on the desktop: the twin in a real browser
against the Jetson, over the tailnet and (criterion 4's STOP) over ngrok.

    export PICAR_BOARD=<ssh name of the board>
    eval "$(python tools/jetson/board_lock.py env)"     # under this session's own hold
    python twin_link.py setup  --tailnet URL --ngrok URL --profile DIR
    python twin_link.py stop   --tailnet URL --ngrok URL --profile DIR --out DIR
    python twin_link.py hold   --tailnet URL --profile DIR --out DIR
    python twin_link.py cost   --tailnet URL --profile DIR --out DIR   # beside the headroom run
    python twin_link.py reboot --tailnet URL --out DIR --yes-reboot

`setup` opens a window; the person types the access code in Settings on each
address and connects. This script never reads or prints it. The profile holds
it afterwards: delete the directory when the runs are done. No address or host
name is written to `--out`.

The page is driven in Engineer mode on the arrow buttons, because criterion 4
names the D-pad and 3.398.B left the operator's Drive tab the joystick alone.
Both controls post the same held command (`holdPost()`, 250 ms).

STOP latency is the press (the browser's own pointerdown time) to the robot
server's stop record, on two machines' clocks. The offset between them is
measured over ssh before every block (the exchange with the shortest round
trip of 40), and its uncertainty is half that round trip.

PICAR_392_LOCAL=1 is the smoke test: the robot server on this machine, no ssh.
It takes PICAR_392_HEALTH (that server's /health), PICAR_392_BRAIN (the brain's
address), PICAR_392_LOG (the server's log), PICAR_392_REBOOT (a command that restarts the
servers) and PICAR_392_BOOT (one whose output changes when they restart). Its numbers say the harness works and nothing else.
"""
import argparse
import json
import math
import os
import pathlib
import re
import shlex
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

PHONE = {"width": 390, "height": 844}
SAMPLER = "/tmp/picar-392-sampler.py"
LOCAL = os.environ.get("PICAR_392_LOCAL") == "1"
BOARD = os.environ.get("PICAR_BOARD", "")
SSH = ["ssh", "-o", "ConnectTimeout=10", BOARD]
HEALTH = os.environ.get("PICAR_392_HEALTH", "http://127.0.0.1:8000/health") if LOCAL \
    else "http://127.0.0.1:8000/health"
LOG = os.environ.get("PICAR_392_LOG", "/dev/null") if LOCAL else "~/.vision-picar-tunnel.log"
HERE = pathlib.Path(__file__).resolve().parent
RSS_BAR_KB = 50_000_000 / 1024      # criterion 5: 50 MB, and VmRSS is in KiB
CPU_BAR_PCT = 5.0
BACK_BAR_S = 180.0                  # criterion 6


def percentile(values, q):
    """Nearest rank. None (a press with no record) ranks slowest, never dropped."""
    v = sorted(math.inf if x is None else x for x in values)
    got = v[max(0, math.ceil(q * len(v)) - 1)]
    return None if got == math.inf else round(got, 1)


def remote(command, **kw):
    """A shell command on the board (here, under LOCAL)."""
    return subprocess.run(["bash", "-c", command] if LOCAL else [*SSH, command],
                          capture_output=True, text=True, **kw)


def refuse_without_the_board(owner_line, free):
    """3.93: only under this session's own live hold of the board."""
    token = os.environ.get("PICAR_BOARD_TOKEN", "")
    m = re.search(r"until (\S+), token (\S+)$", owner_line)
    if free or not token or not m or m.group(2) != token:
        raise SystemExit("take the board first: tools/jetson/board_lock.py hold, then eval its env")


def board_held():
    """The lock's owner line, and whether nobody holds the lock."""
    owner = remote("cat ~/.picar-board.owner")
    free = remote("flock -n ~/.picar-board.lock true").returncode
    if owner.returncode or free > 1:
        raise SystemExit("cannot read the board's lock")
    return owner.stdout.strip(), free == 0


def sampler(*args):
    cmd = ["python3", "-u", SAMPLER, *args]
    return subprocess.Popen(cmd if LOCAL else [*SSH, shlex.join(cmd)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)


def clock_offset(n=40):
    """(board clock - desktop clock, uncertainty), seconds."""
    p = sampler("--clock")
    best = None
    try:
        for _ in range(n):
            a = time.time()
            p.stdin.write("x\n")
            p.stdin.flush()
            board = float(p.stdout.readline())
            b = time.time()
            if best is None or b - a < best[1]:
                best = (board - (a + b) / 2, b - a)
    finally:
        p.stdin.close()
        p.wait(10)
    return best[0], best[1] / 2


def log_trips():
    """`note_hang()`'s lines in the robot server's log, so far."""
    r = remote(f"grep -c 'watchdog trip:' {LOG}")
    if r.returncode > 1:            # 1 is "none"
        raise SystemExit("cannot read the robot server's log")
    return int(r.stdout.strip())


class Sampler:
    """board_sampler.py's rows, as they arrive."""

    def __init__(self, path, *args):
        self.rows, self.file = [], open(path, "w")
        self.p = sampler("--health", HEALTH, *args)
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()
        end = time.time() + 15
        while not self.rows:
            if time.time() > end:
                self.close()
                raise SystemExit("the board's sampler sent nothing")
            time.sleep(0.1)

    def _read(self):
        for line in self.p.stdout:
            self.file.write(line)
            self.rows.append(json.loads(line))

    def last_stop(self):
        return next((r["stop"] for r in reversed(self.rows) if r.get("stop")), None)

    def close(self):
        self.p.terminate()
        self.p.wait(10)
        self.t.join(5)
        self.file.close()


def path_word(status, name):
    """direct, relay, idle or unknown, from `tailscale status`' row for `name`.
    Only the word is kept: the row holds addresses."""
    row = next((x for x in status.splitlines() if x.split()[1:2] == [name]), "")
    return "relay" if "relay" in row else "direct" if "direct" in row else "idle" if row else "unknown"


def path_kind(url):
    if LOCAL:
        return "local"
    out = subprocess.run(["tailscale", "status"], capture_output=True, text=True).stdout
    return path_word(out, urllib.parse.urlsplit(url).hostname.split(".")[0])


def browser(pw, a, headless):
    ctx = pw.chromium.launch_persistent_context(
        a.profile, headless=headless, channel="chromium", viewport=PHONE,
        # ngrok's free plan puts a warning page before the first document
        extra_http_headers={"ngrok-skip-browser-warning": "1"})
    seed = {"vp_debug_readouts": "1", "vp_drive_controls": "buttons"}
    if LOCAL:       # a page on a port guesses :8001, which may be another session's brain
        seed["vp_brain_url"] = os.environ["PICAR_392_BRAIN"]
    ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })();"
                        % json.dumps(seed))
    return ctx


def open_drive(ctx, url):
    page = ctx.new_page()
    page.goto(url, wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    # The wall time of the press itself, not of this listener.
    page.evaluate("() => { window.__press = []; document.addEventListener('pointerdown', e => {"
                  " window.__press.push(Date.now() - (performance.now() - e.timeStamp)); }, true); }")
    page.locator("#tab-btn-drive").click()
    page.locator("#btn-stop").wait_for(state="visible")
    page.wait_for_function("() => !document.getElementById('btn-stop').disabled", timeout=30000)
    return page


def setup(pw, a):
    ctx = browser(pw, a, headless=False)
    for url in (a.tailnet, a.ngrok):
        ctx.new_page().goto(url)
    print("type the access code on both tabs and connect, then close the window", flush=True)
    ctx.wait_for_event("close", timeout=0)


def press_stop(page, watch, off, err):
    """(press, record): the record is a person's stop the robot server had not
    reported before the press, stamped after it (a slower press's late record is
    not this one's), or None after 5 s."""
    page.wait_for_function("() => !document.getElementById('btn-stop').disabled")
    seen = (watch.last_stop() or {}).get("at")
    before = page.evaluate("() => window.__press.length")
    page.locator("#btn-stop").click()
    count, at = page.evaluate("() => [window.__press.length, window.__press[window.__press.length - 1]]")
    if count != before + 1:
        raise SystemExit(f"one click made {count - before} presses")
    end = time.time() + 5
    while time.time() < end:
        s = watch.last_stop()
        if s and s["at"] != seen and s["reason"] == "person_stop" \
                and s["wall"] - off >= at / 1000 - err - 0.005:
            return at / 1000, s["wall"]
        time.sleep(0.02)
    return at / 1000, None


def stop(pw, a, out):
    ctx = browser(pw, a, headless=True)
    urls = {"tailnet": a.tailnet, "ngrok": a.ngrok}
    presses, watch = [], None
    try:
        pages = {k: open_drive(ctx, u) for k, u in urls.items()}
        watch = Sampler(out / "stop-board.jsonl", "--hz", "5")
        for block in range(a.blocks):
            for arm, page in pages.items():
                page.bring_to_front()
                off, err = clock_offset()
                for _ in range(a.presses):
                    at, got = press_stop(page, watch, off, err)
                    presses.append({"arm": arm, "block": block, "press": at, "record": got,
                                    "offset_s": off, "offset_err_s": err,
                                    "latency_ms": None if got is None else (got - off - at) * 1000})
                    page.wait_for_timeout(250)
                kind = path_kind(a.tailnet) if arm == "tailnet" else "ngrok"
                for p in presses[-a.presses:]:
                    p["path"] = kind
                (out / "stop-presses.json").write_text(json.dumps(presses, indent=1))
                print(arm, block, "done", flush=True)
    finally:
        if watch:
            watch.close()
        ctx.close()
    summary = {}
    for arm in urls:
        rows = [p for p in presses if p["arm"] == arm]
        lat = [p["latency_ms"] for p in rows]
        summary[arm] = {"presses": len(rows), "missing": lat.count(None),
                        "p50_ms": percentile(lat, .5), "p90_ms": percentile(lat, .9),
                        "max_ms": percentile(lat, 1), "min_ms": percentile(lat, 0),
                        "worst_offset_err_ms": round(max(p["offset_err_s"] for p in rows) * 1000, 2),
                        "paths": sorted({p["path"] for p in rows})}
    mine, bar = summary["tailnet"]["p90_ms"], summary["ngrok"]["p90_ms"]
    summary["bar_ms"] = None if bar is None else round(bar + 50, 1)
    summary["met"] = mine is not None and bar is not None and mine <= bar + 50 \
        and all(summary[k]["presses"] >= 200 for k in urls)
    return "stop", summary


def in_window(rows, key, off, t0, t1):
    """The distinct records under `key` stamped between two desktop times."""
    return {r[key]["at"] for r in rows if r.get(key) and t0 <= r[key]["wall"] - off <= t1}


def longest_gap(stamps, t0, t1):
    """The longest stretch of a window with nothing in it, its ends included."""
    marks = [t0, *(t for t in stamps if t0 <= t <= t1), t1]
    return round(max(b - a for a, b in zip(marks, marks[1:])), 3)


def sampling(rows):
    good = [r for r in rows if "error" not in r]
    if len(good) < 2:
        raise SystemExit("the sampler has no two good rows in the window")
    return good, {"samples": len(good), "sample_errors": len(rows) - len(good),
                  "moving_ticks": good[-1]["wheel"]["moving_ticks"] - good[0]["wheel"]["moving_ticks"],
                  "late_ticks": good[-1]["wheel"]["late_ticks"] - good[0]["wheel"]["late_ticks"],
                  "revision": good[-1]["revision"]}


def hold(pw, a, out):
    ctx = browser(pw, a, headless=True)
    posts, watch = [], None
    try:
        page = open_drive(ctx, a.tailnet)
        page.on("response", lambda r: posts.append((time.time(), r.status))
                if r.url.endswith("/wheels") and r.request.method == "POST" else None)
        trips0 = log_trips()
        off, err = clock_offset()
        watch = Sampler(out / "hold-board.jsonl", "--hz", "5")
        button = page.locator(f"#btn-{a.button}")
        button.scroll_into_view_if_needed()
        b = button.bounding_box()
        page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        t0 = time.time()
        page.mouse.down()
        page.wait_for_timeout(1500)       # HOLD_START_MS, the geometry, the first post
        holding = page.locator(f"#btn-{a.button}.holding")
        if not holding.count():
            raise SystemExit("the press never became a hold")
        held, begun = True, time.time()
        while held and time.time() - begun < a.seconds:
            page.wait_for_timeout(500)
            held = holding.count() == 1
        t1 = time.time()
        kind = path_kind(a.tailnet)
        page.screenshot(path=str(out / "hold.png"))
        page.mouse.up()
        page.wait_for_timeout(2500)
    finally:
        if watch:
            watch.close()
        ctx.close()
    trips = log_trips() - trips0
    _, counts = sampling([r for r in watch.rows if t0 <= r["t"] - off <= t1])
    stamps = [t for t, _ in posts if t0 <= t <= t1]
    fired = in_window(watch.rows, "fired", off, t0, t1)
    hung = in_window(watch.rows, "trip", off, t0, t1)
    held_s = t1 - begun
    summary = {"path": kind, "button": a.button, "seconds": round(held_s, 1), "held_throughout": held,
               "longest_sample_gap_s": longest_gap([r["t"] - off for r in watch.rows if "error" not in r], t0, t1),
               "watchdog_firings": len(fired), "mission_trips": len(hung), "log_trips": trips, **counts,
               "wheel_posts": len(stamps), "bad_posts": sum(s != 200 for _, s in posts),
               "longest_post_gap_s": longest_gap(stamps, t0, t1),
               "clock_err_ms": round(err * 1000, 2)}
    # Watched to the end, and the wheels really turned: 20 ticks a second.
    summary["met"] = held and held_s >= 300 and not (fired or hung or trips) \
        and summary["longest_sample_gap_s"] <= 1.0 \
        and counts["moving_ticks"] >= 0.9 * 20 * held_s
    return "hold", summary


def cost(pw, a, out):
    """Criterion 5, beside the headroom run: the twin open over the tailnet."""
    ctx = browser(pw, a, headless=True)
    watch, asked = None, []
    try:
        page = open_drive(ctx, a.tailnet)
        # the robot server's own polled route: the brain's answers say nothing of the robot's link
        page.on("response", lambda r: asked.append(time.time())
                if r.status == 200 and r.url == a.tailnet + "/health" else None)
        watch = Sampler(out / "cost-board.jsonl", "--hz", "1", "--tailscaled")
        t0 = time.time()
        page.wait_for_timeout(a.seconds * 1000)
        t1 = time.time()
        kind = path_kind(a.tailnet)
    finally:
        if watch:
            watch.close()
        ctx.close()
    rows, counts = sampling(watch.rows)
    ts = [r["tailscaled"] for r in rows if r.get("tailscaled")]
    if not ts:
        raise SystemExit("tailscaled is not running on the board")
    seconds = rows[-1]["t"] - rows[0]["t"]
    one = len(ts) == len(rows) and len({t["pid"] for t in ts}) == 1
    cpu = 100 * (ts[-1]["cpu_s"] - ts[0]["cpu_s"]) / seconds if one else None
    rss = [t["rss_kb"] for t in ts]
    summary = {"path": kind, "seconds": round(seconds, 1), "twin_health_answers": len(asked),
               "longest_twin_gap_s": longest_gap(asked, t0, t1),
               "tailscaled_same_process": one, "rss_max_mb": round(max(rss) * 1024 / 1e6, 1),
               "rss_first_mb": round(rss[0] * 1024 / 1e6, 1), "rss_last_mb": round(rss[-1] * 1024 / 1e6, 1),
               "cpu_pct_of_a_core": None if cpu is None else round(cpu, 2), **counts}
    summary["met"] = one and max(rss) <= RSS_BAR_KB and cpu <= CPU_BAR_PCT and seconds >= 598 \
        and counts["late_ticks"] == 0 and counts["moving_ticks"] > 0 and summary["longest_twin_gap_s"] <= 5
    return "cost", summary


def answers(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 -- down, resetting or half up: asked again
        return False


def boot_id():
    """The board's boot id, or "" while it does not answer."""
    try:
        return remote(os.environ["PICAR_392_BOOT"] if LOCAL else "cat /proc/sys/kernel/random/boot_id",
                      timeout=20).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def reboot(a):
    """Criterion 6: from the reboot command to the page and both servers
    answering over the tailnet name, on a new boot."""
    urls = {"page": a.tailnet + "/", "robot": a.tailnet + "/health",
            "brain": (os.environ["PICAR_392_BRAIN"] if LOCAL else a.tailnet + "/brain") + "/health"}
    before = boot_id()
    up = {k: answers(u) for k, u in urls.items()}
    if not before or not all(up.values()):
        raise SystemExit(f"not rebooting: the board's boot id or the twin did not answer first ({up})")
    t0, back, went_down, after = time.time(), {}, False, ""
    try:
        r = remote(os.environ["PICAR_392_REBOOT"] if LOCAL else "sudo -n systemctl reboot", timeout=20)
        if r.returncode not in (0, 255):        # 255: ssh cut off by the reboot itself
            raise SystemExit("the reboot command was refused")
    except subprocess.TimeoutExpired:           # ssh left hanging by the reboot
        pass
    while time.time() - t0 < 600:
        for k, u in urls.items():
            if not answers(u):
                went_down = True
                back.pop(k, None)               # it had answered on its way down
            elif went_down:
                back.setdefault(k, round(time.time() - t0, 1))
        if len(back) == len(urls):
            after = boot_id()
            if after == before:                 # one lost poll, not the reboot
                back, went_down = {}, False
            elif after:
                break
        time.sleep(1)
    all_back = max(back.values()) if len(back) == len(urls) else None
    summary = {"back_s": back, "all_back_s": all_back, "new_boot": bool(after) and after != before}
    summary["met"] = all_back is not None and all_back <= BACK_BAR_S and summary["new_boot"]
    return "reboot", summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["setup", "stop", "hold", "cost", "reboot"])
    ap.add_argument("--tailnet", required=True)
    ap.add_argument("--ngrok")
    ap.add_argument("--profile")
    ap.add_argument("--out", default=str(HERE / "raw"))
    ap.add_argument("--blocks", type=int, default=4)
    ap.add_argument("--presses", type=int, default=50)
    ap.add_argument("--button", default="left")       # a turn keeps the wheels moving
    ap.add_argument("--seconds", type=float, help="default 300 for hold, 605 for cost")
    ap.add_argument("--yes-reboot", action="store_true", help="`reboot` REBOOTS the board")
    a = ap.parse_args()
    a.tailnet = a.tailnet.rstrip("/")
    a.seconds = a.seconds or (605 if a.what == "cost" else 300)
    if a.what in ("setup", "stop") and not a.ngrok:
        ap.error("--ngrok is needed")
    if a.what != "reboot" and not a.profile:
        ap.error("--profile is needed")
    if a.what == "reboot" and not a.yes_reboot:
        ap.error("this reboots the board: pass --yes-reboot")
    if a.what != "setup" and not (LOCAL or BOARD):
        ap.error("set PICAR_BOARD to the board's ssh name")
    if a.what != "setup" and not LOCAL:
        refuse_without_the_board(*board_held())
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.what in ("stop", "hold", "cost"):
        dest = SAMPLER if LOCAL else f"{BOARD}:{SAMPLER}"
        subprocess.run(["cp" if LOCAL else "scp", str(HERE / "board_sampler.py"), dest], check=True)
    if a.what == "reboot":
        name, summary = reboot(a)
    else:
        with sync_playwright() as pw:
            if a.what == "setup":
                return setup(pw, a)
            name, summary = {"stop": stop, "hold": hold, "cost": cost}[a.what](pw, a, out)
    if LOCAL:
        summary = {"where": "SIMULATOR ON THE DESKTOP, not the board: the harness only", **summary, "met": None}
    (out / f"{name}-summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
