# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456, stage 1: the two gaps, shown (docs/plans/ros-alignment/3.456-fallback-battery-goal-in-flight.md).

    python evaluations/fallback-battery-goal-3456/gaps.py ROWS.jsonl [--only a-queue2,b-tap] [--runs 6]
                                                          [--repo CHECKOUT] [--lanes 3]

Trials, uncounted. The stack is 3.454's: the real robot server on the fake motor board, the body and its
sensors in programs of their own, a stub ROS bridge, and a stand-in for ROS's wheel plugin that posts every
50 ms, a person's twist over nav2's. Commands are HTTP posts named `twin-dpad`; what moved is the board's own
log of its setpoints. No server code is changed.

(a) `a-*`: the pack is at Reserve, whose timer runs out while one tap turns and others wait behind it.
(b) `b-*`: a goal's post takes POST_S to reach nav2, and a person's move begins and ends in that time.
    nav2 pivots RIGHT for the goal and a person's move is a pivot LEFT, so the board's log tells them apart.
"""
import argparse
import concurrent.futures
import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "stop-outlives-3454")]
import count  # noqa: E402
import show  # noqa: E402
from count import ME, merged, now, parsed, spans, turned  # noqa: E402

POST_S = 1.8            # the goal's post waits this long before nav2 has it (the server gives up at 2 s)
CANCEL_S = 0.5          # nav2 reports a cancelled goal as active this long
WATCH_S = 2.5           # the goal is watched this long after its answer; the watchdog's second is in it
RESERVE_S = 5           # Reserve's timer, 120 s on the robot
BATTERY = {"SIM_BATTERY_V": "10.19", "SIM_BATTERY_DRAIN_V_PER_S": "0.01", "BATTERY_RESERVE_MAX_S": str(RESERVE_S)}
CHECKED = {"SIM_BATTERY_V": "10.6", "SIM_BATTERY_DRAIN_V_PER_S": "0.05"}

# drive: `direct`, `ros` or `fallback` (`drive: ros`, the plugin silent). taps: how many LEFTs of 90 degrees.
# check: the driver is `twin-local-brain` and the pack crosses Reserve's line as it turns, so the ladder stops
# the robot to read the pack at rest and refuses autonomy meanwhile. stop: a first goal is live and a STOP is ending it as the goal is posted. move: `wheels` (a held press, 2 posts
# and its zero), `long` (the same, held until after the goal's answer), `tap` (one
# LEFT of 10 degrees. A FORWARD takes 2.4 s through the stub, longer than any goal post the server waits for). first:
# the move is over before the goal is sent. `turn`: a LEFT of 90 degrees, sent
# `late` seconds after the goal, which lands while it turns. by: who sends the goal (None: there is none).
CELLS = {
    "a-queue2": dict(drive="fallback", taps=2),
    "a-queue8": dict(drive="fallback", taps=8),
    "a-direct2": dict(drive="direct", taps=2),
    "a-direct8": dict(drive="direct", taps=8),
    "a-local": dict(drive="fallback", taps=4, check=True),
    "a-local-direct": dict(drive="direct", taps=4, check=True),
    "a-well": dict(drive="fallback", taps=2, well=True),
    "b-wheels-stop": dict(drive="direct", move="wheels", stop=True),
    "b-wheels": dict(drive="direct", move="wheels"),
    "b-tap-stop": dict(drive="ros", move="tap", stop=True),
    "b-tap": dict(drive="ros", move="tap"),
    "b-tap-direct": dict(drive="direct", move="tap"),
    "b-mid-direct": dict(drive="direct", move="turn", late=1.1),
    "b-mid-ros": dict(drive="ros", move="turn", late=1.1),
    "b-brain-tap": dict(drive="ros", move="tap", by="brain"),
    "b-none-wheels": dict(drive="direct", move="wheels", by=None),
    "b-none-tap": dict(drive="ros", move="tap", by=None),
    "b-long": dict(drive="direct", move="long"),
    "b-after-wheels": dict(drive="direct", move="wheels", first=True),
    "b-after-tap": dict(drive="ros", move="tap", first=True),
}


class Bridge(show.Bridge):
    """The stub, whose nav2 takes CANCEL_S to end a cancelled goal. As in the real bridge (`cmd_vel()`), a
    person's twist that is not zero cancels a goal that nav2 has."""
    ends_at = held = None
    own = threading.RLock()             # of `held` and `ends_at`; `lock` is the parent's, and is not re-entrant

    @property
    def goal(self):
        with self.own:
            if self.ends_at is not None and now() >= self.ends_at:
                self.held = self.ends_at = None
            return self.held

    @goal.setter
    def goal(self, g):
        with self.own:
            self.held, self.ends_at = g, None

    def cancel(self):
        with self.own:
            if self.goal is not None and self.ends_at is None:
                self.ends_at = now() + CANCEL_S

    def act(self, route, body):
        if route == "POST /cmd_vel":
            t = json.loads(body)
            if t.get("driver") == "twin-dpad" and (t.get("linear_m_s") or t.get("angular_rad_s")):
                self.cancel()
        if route == "DELETE /goal":
            live = self.goal is not None
            self.cancel()
            return {"cancelled": live}
        return super().act(route, body)

    def live(self):
        g = self.goal
        return g and g["goal_id"]


class Stack(count.Stack):
    def __init__(self, cell, repo):
        c, self.latched = CELLS[cell], []
        self.extra = CHECKED if c.get("check") else BATTERY if cell.startswith("a-") and not c.get("well") else {}
        show.HERE, show.Bridge = HERE, Bridge       # where uvicorn finds `told`, and nav2's slow cancel
        super().__init__(c["drive"], repo)
        if c["drive"] == "direct" and cell.startswith("b-"):        # the ROS side posts to a direct server too
            w = self.http.get(self.url + "/wheels").json()
            threading.Thread(target=self._actuator, args=(w["wheel_radius_m"], w["track_width_m"]), daemon=True).start()

    def _start(self, target, env, watched=False):
        return super()._start("told:app" if watched else target, {**env, **self.extra}, watched)

    def _read(self, lines):
        def rows():
            for x in lines:
                if x.startswith('{"latched"'):
                    self.latched.append(json.loads(x))
                else:
                    yield x
        super()._read(rows())

    def send(self, path, body, driver="twin-dpad"):
        t = threading.Thread(target=self.http.post, args=(self.url + path,), kwargs=dict(json=body, headers={"x-driver": driver}), daemon=True)
        t.start()
        return t


class Truth:
    """The simulated body's true heading, 20 Hz."""

    def __init__(self, stack):
        self.seen, self.over = [], threading.Event()

        def poll():
            while not self.over.is_set():
                self.seen.append((now(), stack.heading()))
                self.over.wait(0.05)
        self.thread = threading.Thread(target=poll, daemon=True)
        self.thread.start()

    def done(self):
        self.over.set()
        self.thread.join(5)
        return self.seen


def answers(rows, zero):
    out = []
    for r in sorted(rows, key=lambda r: r["t"]):
        ans = parsed(r["answer"])
        got = ans.get("result") if isinstance(ans.get("result"), dict) else {}
        out.append({"what": count.named(r["p"], parsed(r["body"])) if not r["p"].endswith("/stop") else "STOP",
                    "t": round(1000 * (r["t"] - zero)), "end": r["end"] and round(1000 * (r["end"] - zero)),
                    "ok": ans.get("executed", ans.get("accepted", ans.get("state"))), "reason": ans.get("reason"),
                    "via": got.get("via"), "status": r["status"]})
    return out


def battery(stack, c, i):
    """Times are ms from the moment Power-off latched (`a-local`: a check began; `a-well`: from the first tap)."""
    http, taps = stack.http, []
    who = "twin-local-brain" if c.get("check") else "twin-dpad"
    if c.get("check"):
        while (v := http.get(stack.url + "/battery").json().get("v") or 99) > 10.24:
            assert v > 10.2, "the pack crossed the line first"
            time.sleep(0.02)
    elif not c.get("well"):
        end = now() + 25
        while not stack.latched:
            assert now() < end, "Reserve never latched"
            time.sleep(0.01)
        # the ladder is polled every 0.5 s, so Power-off comes up to that much after the timer
        time.sleep(max(0.0, stack.latched[0]["at"] + RESERVE_S - 0.55 + 0.03 * (i % 8) - now()))
    truth, t0 = Truth(stack), now()
    for _ in range(c["taps"]):
        taps.append(stack.send("/action", show.LEFT, who))
        time.sleep(0.2 if c["taps"] == 2 else 0.05)
    for t in taps:
        t.join(30)
    time.sleep(1.0)
    level = http.get(stack.url + "/battery").json()["level"]
    seen, log = truth.done(), stack.setpoints()
    fired = next((x["at"] for x in stack.latched if x["latched"] == ("check" if c.get("check") else "poweroff")), None)
    zero = t0 if c.get("well") else fired
    if zero is None:
        return {"void": "the ladder never fired"}
    rows = [r for r in stack.rows if r["p"].endswith("/action")]
    left = merged([[round(1000 * (a - zero), 1), None if b is None else round(1000 * (b - zero), 1)] for a, b, _ in spans(log, -1)])
    read = round(1000 * (now() - zero), 1)              # a motion still on when the log was read ends here
    after = [(max(a, 0.0), read if b is None else b) for a, b in left if b is None or b > 0]
    how = next((x["how"] for x in stack.latched if x["latched"] == "poweroff"), None)
    waited = sum(1 for r in rows if r["t"] < zero and (r["end"] or 1e18) > zero) - 1
    turning = any(a <= 0 and (b is None or b >= 0) for a, b in left)
    if not c.get("well") and (waited < 1 or not turning or not (c.get("check") or how.startswith("reserve held"))):
        return {"void": f"no tap turned with one waiting as the ladder fired ({how})", "waited": waited}
    return {"level": level, "cmds": answers(rows, zero), "left": left,
            "waited": None if c.get("well") else waited,
            "drove_after_ms": round(sum(b - a for a, b in after), 1), "still_turning": any(b is None for _, b in left),
            "last_motion_ms": max((b for _, b in left if b is not None), default=None),
            "turned_deg": turned(seen, zero)[0]}


def move(stack, kind):
    if kind == "turn":
        return [stack.send("/action", show.LEFT)]
    if kind == "tap":
        return [stack.send("/action", {"action": "LEFT", "angle": 10})]
    out = []
    for _ in range(12 if kind == "long" else 2):
        out.append(stack.send("/wheels", {"left_rad_s": -2.0, "right_rad_s": 2.0}))
        time.sleep(0.25)
    return [*out, stack.send("/wheels", {"left_rad_s": 0.0, "right_rad_s": 0.0})]


def goal(stack, c, i):
    """Times are ms from the moment the server had the goal's post."""
    b = stack.bridge
    stack.nav2_side = 1
    if c.get("stop"):
        stack.http.post(stack.url + "/world/goal", json={"x_m": 1.0, "y_m": 1.0}, headers=ME)
        time.sleep(0.8)
    first = b.live()
    assert bool(first) == bool(c.get("stop")), f"the older goal: {first}"
    if c.get("first"):
        for t in move(stack, c["move"]):
            t.join(30)
    n = len(stack.rows)
    if c.get("stop"):
        stack.send("/stop", {})
        time.sleep(0.05)
    b.faults["POST /goal"] = POST_S
    seq = (stack.setpoints() or [{"seq": 0}])[-1]["seq"]
    by = c.get("by", "twin-dpad")
    sent = stack.send("/world/goal", {"x_m": 2.0, "y_m": 1.0}, by) if by else None
    time.sleep(c.get("late", 0.1) + 0.02 * (i % 6))
    moves = [] if c.get("first") else move(stack, c["move"])
    for t in moves:
        t.join(30)
    if sent:
        sent.join(30)
    b.faults.pop("POST /goal", None)
    time.sleep(WATCH_S)
    rows = [r for r in stack.rows[n:]]
    post = next(r for r in rows if r["p"].endswith("/goal" if by else ("/wheels", "/action")))
    zero, live = post["t"], b.live()
    lived = live is not None and live != first
    seen = now()
    log = stack.setpoints(seq)
    # does a STOP sent now end it?
    stack.http.post(stack.url + "/stop", json={}, headers=ME)
    stop_at, ended = now(), None
    while now() < stop_at + 4:
        if b.live() is None:
            ended = round(1000 * (now() - stop_at))
            break
        time.sleep(0.02)
    time.sleep(0.8)
    late = [s for s in spans(stack.setpoints(seq), 1) if s[1] is None or s[1] > stop_at + 0.1]
    right = merged([[round(1000 * (x - zero)), round(1000 * ((y or seen) - zero))] for x, y, _ in spans(log, 1)])
    left = merged([[round(1000 * (x - zero)), round(1000 * ((y or seen) - zero))] for x, y, _ in spans(log, -1)])
    cmds = answers(rows, zero)
    mine = [x for x in cmds if x["what"] in ("LEFT", "WHEELS", "ZERO")]
    silent = [x["what"] for x in cmds if x["end"] is None]
    done = [x["end"] for x in cmds if x["end"] is not None and x["what"] != "STOP"]
    end = max(done, default=0)          # the goal's answer and the move's end: before it a RIGHT may be the tap's own correction
    answered = next((x["end"] for x in cmds if x["what"] == "GOAL"), None)
    return {"cmds": cmds, "goal_lived": lived, "nav2_drove_ms": sum(y - x for x, y in right),
            "unanswered": silent, "nav2_after_both_ms": sum(y - max(x, end) for x, y in right if y > end),
            "moved_ms": sum(y - x for x, y in left), "right": right, "person": left,
            "first_motion_ms": min((x for x, _ in left), default=9e9) - mine[0]["t"] if mine else None,
            "move_over_before_answer": bool(mine and answered) and all(x["end"] is not None and x["end"] < answered for x in mine),
            "later_stop_ended_goal": ended is not None if lived else None,
            "later_stop_ended_goal_ms": ended if lived else None, "drove_after_later_stop": bool(late)}


def job(cell, ids, repo, sha):
    """The runs `ids` of a cell. In (b) they share a stack; a latched pack is latched for good, so (a) has one a run."""
    stack = None
    try:
        for i in ids:
            row = {"cell": cell, "run": i, "stub": 6, "counted": False, "sha": sha}
            try:
                if stack is None:
                    stack = Stack(cell, repo)
                    time.sleep(0.0 if cell.startswith("a-") else 1.0)
                assert cell.startswith("a-") or stack.rested(), "the robot was not at rest before the run"
                yield {**row, **(battery if cell.startswith("a-") else goal)(stack, CELLS[cell], i)}
            except Exception as e:  # noqa: BLE001 -- a trial: the row says what broke
                yield {**row, "void": f"{type(e).__name__}: {e}"[:400]}
            if stack is not None and cell.startswith("a-"):
                stack.close()
                stack = None
    finally:
        if stack is not None:
            stack.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows", type=Path)
    ap.add_argument("--only", default=",".join(CELLS))
    ap.add_argument("--runs", type=int, default=4)
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--repo", type=Path, default=show.REPO)
    a = ap.parse_args()
    sha = count.sha(a.repo)
    lock, cells = threading.Lock(), a.only.split(",")
    # a stack of its own for a brain's goal too: the STOP that ends a run latches autonomy out
    block = {c: 1 if c.startswith("a-") or CELLS[c].get("by") == "brain" else 4 for c in cells}

    def lane(cell, ids):
        for r in job(cell, ids, a.repo, sha):
            keys = ("level", "waited", "drove_after_ms", "still_turning", "turned_deg", "goal_lived", "nav2_drove_ms", "moved_ms", "first_motion_ms",
                    "move_over_before_answer", "nav2_after_both_ms", "unanswered", "later_stop_ended_goal", "later_stop_ended_goal_ms", "drove_after_later_stop", "void")
            with lock, open(a.rows, "a") as f:
                f.write(json.dumps(r) + "\n")
                print(r["cell"], r["run"], {k: r[k] for k in keys if k in r},
                      [(c["what"], c["ok"], c["reason"]) for c in r.get("cmds", []) if c["what"] not in ("WHEELS", "ZERO")], flush=True)
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as x:
        jobs = [(at, c) for c in cells for at in range(0, a.runs, block[c])]
        for f in [x.submit(lane, c, range(at, min(at + block[c], a.runs))) for at, c in sorted(jobs)]:
            f.result()
