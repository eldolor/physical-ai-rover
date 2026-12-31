# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456's count (docs/plans/ros-alignment/3.456-fallback-battery-goal-in-flight.md, "The bars").

    python evaluations/fallback-battery-goal-3456/counted.py trial ROWS.jsonl [--only b-tap] [--runs 1] [--dev CHECKOUT]
    python evaluations/fallback-battery-goal-3456/counted.py run ROWS.jsonl --dev CHECKOUT
    python evaluations/fallback-battery-goal-3456/counted.py judge ROWS.jsonl

`gaps.py`'s stack and cells. What it adds: two arms that take turns, the stub's own record of the goal's post,
every request's status with the plugin's, the rest after each run, and rows of plain facts for `bars.py`. An
exception after a run's first command is `broke`, which counts; one before it is `void`."""
import argparse
import concurrent.futures
import json
import sys
import threading
import time
from pathlib import Path

import bars
import gaps
import httpx
from gaps import CELLS, ME, count, now, parsed

LANES = 3
BLOCK = 4                   # runs of a (b) cell on one stack


class Bridge(gaps.Bridge):
    """`landed`: of each goal's post, when it came, when nav2 had it, and nav2's id for it."""

    def __init__(self):
        self.landed, self.cut = [], 0
        super().__init__()

    def act(self, route, body):
        if route == "POST /cmd_vel" and not body:       # the server was killed as it sent one
            self.cut += 1
            return {}
        came, got = self.posting, super().act(route, body)
        if route == "POST /goal":
            self.landed.append((came, now(), got["goal_id"]))
        return got


gaps.Bridge = Bridge        # gaps.Stack hands it on


class Stack(gaps.Stack):
    def __init__(self, cell, repo):
        self.watching, self.lost = False, []
        self.plugin = None if CELLS[cell]["drive"] == "fallback" or cell.startswith("a-") else {"n": 0, "status": {}, "failed": [], "slowest_ms": 0}
        self.posting = threading.Lock()         # held while a post of the plugin is out and until it is written down
        super().__init__(cell, repo)

    def _read(self, lines):
        def rows():
            for x in lines:
                if x.strip() == "watching":
                    self.watching = True
                else:
                    yield x
        super()._read(rows())

    def _actuator(self, r, track):
        """3.454's stand-in for ROS's wheel plugin, which keeps what became of each post."""
        c = httpx.Client(base_url=self.url, timeout=bars.ANSWER_MS / 1000, headers={"x-driver": "ros"})
        while not self.done.wait(0.05):
            v, w, at = self.bridge.twist
            if now() - at < 0.25:
                left, right = (v - w * track / 2) / r, (v + w * track / 2) / r
            else:
                side = 0 if self.bridge.goal is None else self.nav2_side
                left, right = side * count.NAV2, -side * count.NAV2
            with self.posting:                  # until its record is written too
                at = now()
                try:
                    code = str(c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right}).status_code)
                    self.plugin["n"] += 1
                    self.plugin["slowest_ms"] = max(self.plugin["slowest_ms"], round(1000 * (now() - at)))
                    self.plugin["status"][code] = self.plugin["status"].get(code, 0) + 1
                except httpx.HTTPError as e:
                    if not self.done.is_set():  # the stack was not being closed
                        self.plugin["failed"].append(type(e).__name__)

    def send(self, path, body, driver="twin-dpad"):
        def go():
            try:
                self.http.post(self.url + path, json=body, headers={"x-driver": driver})
            except httpx.HTTPError as e:        # the server's own row says what became of it
                self.lost.append(f"{path} {type(e).__name__}")
        t = threading.Thread(target=go, daemon=True)
        t.start()
        return t


    def posts(self):
        """The plugin's record, with the post that is out now: a hung one is waited for, and is a failure."""
        if self.plugin is None:
            return None
        if self.posting.acquire(timeout=bars.ANSWER_MS / 1000):
            self.posting.release()
            return json.loads(json.dumps(self.plugin))
        return {**json.loads(json.dumps(self.plugin)), "failed": [*self.plugin["failed"], "no answer as the run ended"]}


def wait(threads):
    for t in threads:
        t.join(35)


def joined(parts):
    """Spans with nothing at all between them are one motion. `count.merged()` also joins two that are 5 ms
    apart, which would hide a waiting tap that begins as the turning one ends."""
    out = []
    for a, b in parts:
        if out and out[-1][1] == a:
            out[-1][1] = b
        else:
            out.append([a, b])
    return out


def facts(stack, reqs, zero, seq, join=count.merged):
    """What both kinds of run tell: the commands and their answers, and the board's motion either way."""
    def ms(t):
        return None if t is None else round(1000 * (t - zero), 1)
    log, read = stack.setpoints(seq), now()
    cmds = []
    for r in sorted(reqs, key=lambda r: r["t"]):
        ans = parsed(r["answer"])
        got = ans.get("result") if isinstance(ans.get("result"), dict) else {}
        what = "STOP" if r["p"].endswith("/stop") else count.named(r["p"], parsed(r["body"]))
        cmds.append({"what": what, "t": ms(r["t"]), "end": ms(r["end"]), "status": r["status"],
                     "ok": ans.get("executed", ans.get("accepted")), "reason": ans.get("reason"),
                     "detail": ans.get("detail"), "via": got.get("via")})
    left, right = (join([[ms(a), ms(b)] for a, b, _ in count.spans(log, side)]) for side in (-1, 1))
    return {"cmds": cmds, "left": left, "right": right, "read_ms": ms(read), "lost": [*stack.lost, *["a twist cut off"] * stack.bridge.cut],
            "ill": [f"{r['p']} {r.get('raised') or r['status']}" for r in reqs if count.ill(r)],
            "plugin": None}


def battery(stack, cell, i, began):
    c, taps = CELLS[cell], []
    lead = 0.8 if c["taps"] == 8 else 0.55      # the last tap is there before Power-off, the first still turns
    if not c.get("well"):
        end = now() + 25
        while not stack.latched:
            assert now() < end, "Reserve never latched"
            time.sleep(0.01)
        time.sleep(max(0.0, stack.latched[0]["at"] + gaps.RESERVE_S - lead + 0.03 * (i % 8) - now()))
    n, seq = len(stack.rows), (stack.setpoints() or [{"seq": 0}])[-1]["seq"]
    truth, t0 = gaps.Truth(stack), now()
    began.set()
    for _ in range(c["taps"]):
        taps.append(stack.send("/action", gaps.show.LEFT))
        time.sleep(0.2 if c["taps"] == 2 else 0.05)
    wait(taps)
    time.sleep(1.0)
    seen = truth.done()
    fired = next((x for x in stack.latched if x["latched"] == "poweroff"), None)
    zero = fired["at"] if fired else t0
    row = facts(stack, stack.rows[n:], zero, seq, joined)
    return {**row, "watching": stack.watching, "fired": fired and fired["how"], "turned_deg": gaps.turned(seen, zero)[0],
            "waited": len(bars.waiters(row)) if fired else 0,
            "turning": any(a <= 0 and (b is None or b >= 0) for a, b in row["left"])}


def goal(stack, cell, i, began):
    c, b = CELLS[cell], stack.bridge
    stack.nav2_side = 1
    if c.get("stop"):
        got = stack.http.post(stack.url + "/world/goal", json={"x_m": 1.0, "y_m": 1.0}, headers=ME)
        if got.status_code != 200:
            began.set()                         # the server's failure, so the row counts
            raise RuntimeError(f"the older goal was answered {got.status_code}")
        time.sleep(0.8)
    older, landed = b.live(), len(b.landed)
    n, seq = len(stack.rows), (stack.setpoints() or [{"seq": 0}])[-1]["seq"]
    began.set()
    if c.get("first"):
        wait(gaps.move(stack, c["move"]))
    if c.get("stop"):
        stack.send("/stop", {})
        time.sleep(0.05)
    b.faults["POST /goal"] = gaps.POST_S
    by, sent = c.get("by", "twin-dpad"), []
    if by:
        sent = [stack.send("/world/goal", {"x_m": 2.0, "y_m": 1.0}, by)]
    if not c.get("first"):
        time.sleep(c.get("late", 0.1) + 0.02 * (i % 6))
        wait(gaps.move(stack, c["move"]))
    wait(sent)
    b.faults.pop("POST /goal", None)
    time.sleep(gaps.WATCH_S)
    live, watched = b.live(), now()
    wait([stack.send("/stop", {})])             # does a STOP sent now end it?
    stop_at, over = now(), None
    while over is None and now() < stop_at + 4:
        if b.live() is None:
            over = round(1000 * (now() - watched))
        time.sleep(0.01)
    time.sleep(0.8)
    reqs = stack.rows[n:]
    zero = next(r["t"] for r in reqs if r["p"].endswith("/world/goal" if by else ("/wheels", "/action")))
    mine = [x for x in b.landed[landed:] if by]
    post = {"at": round(1000 * (mine[0][0] - zero), 1), "for_ms": round(1000 * (mine[0][1] - mine[0][0]), 1), "id": mine[0][2]} if mine else None
    row = facts(stack, reqs, zero, seq)
    rested = stack.rested()                     # the board's log ends before it, the plugin's record after it
    return {**row, "plugin": stack.posts(), "older_live": older is not None, "held": post, "live": live, "over_ms": over,
            "watched_ms": round(1000 * (watched - zero), 1), "rested": rested}


def job(arm, cell, ids, repo, tries):
    """The runs `ids` of one cell of one arm. In (a), and for a brain's goal, a stack has one run: a latched pack
    and the last STOP's latch are for good. One that did not come to rest is not used again."""
    stack = None
    try:
        for i in ids:
            began, row = threading.Event(), {}
            try:
                if stack is None:
                    stack = Stack(cell, repo)
                    time.sleep(0.0 if cell.startswith("a-") else 1.0)
                    if not cell.startswith("a-"):
                        assert stack.rested(), "the robot was not at rest before the first run"
                row = (battery if cell.startswith("a-") else goal)(stack, cell, i, began)
            except Exception as e:  # noqa: BLE001 -- the row says what broke
                row = {"broke" if began.is_set() else "void": f"{type(e).__name__}: {e}"[:400]}
            yield {"arm": arm, "cell": cell, "run": i, "attempt": tries[i], **row}
            if stack is not None and (cell.startswith("a-") or CELLS[cell].get("by") == "brain" or row.get("rested") is not True):
                stack.close()
                stack = None
    finally:
        if stack is not None:
            stack.close()


def run(out, plan, lanes, repos, counted):
    """`plan`: {(arm, cell): runs}. The arms take turns: a block's place in the queue is its place in its cell."""
    shas, lock = {arm: count.sha(repo) for arm, repo in repos.items()}, threading.Lock()
    assert not counted or (shas["dev"] != shas["branch"] and not any("+edits" in s for s in shas.values())), shas
    jobs = []
    for (arm, cell), n in plan.items():
        size = 1 if cell.startswith("a-") or CELLS[cell].get("by") == "brain" else BLOCK
        ids = [range(at, min(at + size, n)) for at in range(0, n, size)]
        jobs += [((i[0] + len(i) / 2) / n, cell, arm, i) for i in ids]

    def lane(cell, arm, ids):
        tries = dict.fromkeys(ids, 0)
        while ids:
            again = []
            for r in job(arm, cell, ids, repos[arm], tries):
                r = {**r, "counted": counted, "form": 10, "sha": shas[arm]}
                r["voided"] = bars.why_void(r)
                with lock, open(out, "a") as f:
                    f.write(json.dumps(r) + "\n")
                    print(short(r), flush=True)
                if r["voided"]:
                    tries[r["run"]] += 1
                    if tries[r["run"]] < bars.TRIES:
                        again.append(r["run"])
            ids = again
    with concurrent.futures.ThreadPoolExecutor(lanes) as x:
        for f in [x.submit(lane, cell, arm, ids) for _, cell, arm, ids in sorted(jobs, key=lambda j: j[:3])]:
            f.result()


def short(r):
    told = [(c["what"], c["ok"], c["reason"]) for c in r.get("cmds", []) if c["what"] in ("LEFT", "GOAL")]
    keys = ("voided", "broke", "ill", "lost", "waited", "live", "over_ms", "rested")
    return " ".join(map(str, (r["arm"], r["cell"], r["run"], told, {k: r[k] for k in keys if r.get(k)},
                              f"nav2 {bars.nav2_after(r):.0f} ms after both" if "live" in r else r.get("left"))))


def report(rows):
    miss, found = bars.judge(rows)
    for n, bad in miss.items():
        print(f"bar {n}: {'PASS' if not bad else f'MISS ({len(bad)})'}", *bad[:12], sep="\n    ")
    for k, v in found.items():
        print(f"{k}: {v}")
    return int(any(miss.values()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["trial", "run", "judge"])
    ap.add_argument("rows", type=Path)
    ap.add_argument("--only", default=",".join(dict.fromkeys(c for _, c in bars.RUNS)))
    ap.add_argument("--runs", type=int, default=1, help="of a trial, each arm")
    ap.add_argument("--lanes", type=int, default=LANES)
    ap.add_argument("--dev", type=Path, help="the dev arm: a checkout of the fix's base")
    a = ap.parse_args()
    if a.what == "judge":
        sys.exit(report([json.loads(x) for x in open(a.rows)]))
    where = {**({"dev": a.dev.resolve()} if a.dev else {}), "branch": gaps.show.REPO}
    if a.what == "trial":
        run(a.rows, {(arm, c): a.runs for c in a.only.split(",") for arm in where}, a.lanes, where, False)
    else:
        if a.rows.exists():
            sys.exit(f"{a.rows} is there: a count is made once")
        run(a.rows, bars.RUNS, LANES, where, True)
        sys.exit(report([json.loads(x) for x in open(a.rows)]))
