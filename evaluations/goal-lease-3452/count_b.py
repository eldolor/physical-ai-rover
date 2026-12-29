# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452.B's bars (docs/plans/ros-alignment/3.452-goal-lease-outlives-mission.md).

    python evaluations/goal-lease-3452/count_b.py trial ROWS.jsonl [--dev DEV_TREE] [--arm dev|branch] [--n N] [--only CELL,..]
    python evaluations/goal-lease-3452/count_b.py run ROWS.jsonl --dev DEV_TREE
    python evaluations/goal-lease-3452/count_b.py judge ROWS.jsonl

3.452.A's stub bridge, relay, brain and nav2 plugin (`fault.py`, `count.py`), imported and
unchanged. New: a bridge that can refuse a goal by status, or misbehave for one post and not the
next; a person's goal; and `gate.py`, a brain without a mission runner. The robot server is the
real one over HTTP (`mode: sim`, `WORLD_MODE=ros`), a process of its own on the arm's tree.

Times in a row count from `over`, the moment the robot server answered the unclear post, or from
the goal's landing at the bridge if that is later (`ref`). Rows with bar 0 are trials. `run`
is the count; started again, it makes the rows that are missing. `judge_check_b.py` feeds the judge
bad rows.
"""
import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("count_3452", HERE / "count.py")
count = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(count)
fault, until = count.fault, count.until

LIMIT_S = 0.5               # nav2's last applied wheel post after `ref`; a person's extra stand-still
HELD503 = {"status": 503, "body": {"error": "nav2 is not active", "hold": "nav2_starting", "fault": None}}
BAD401 = {"status": 401, "body": {"error": "bad or missing x-app-secret"}}
HANG_S = 4.0
SLOW_S = 1.8                # under the robot server's 2 s a bridge call
SLOW503, SLOW401 = {**HELD503, "delay": 1.0}, {**BAD401, "delay": 1.0}
LOST = "drip400"            # the bridge takes the goal at once and its answer never ends
# cell: (the bridge's faults for the brain's goal post, extras). A list is one entry a post.
CELLS = {
    # item 1: a mission's goal that the bridge took and never answered clearly
    "orphan-end": ({"POST /goal": [LOST, HELD503]}, ("mission",)),
    "orphan-kill": ({"POST /goal": [LOST, HELD503]}, ("mission", "kill")),
    "orphan-late": ({"POST /goal": [2.5, HELD503]}, ("mission",)),      # it lands 0.5 s after `over`
    "orphan-hung": ({"POST /goal": [LOST, "hang"]}, ("mission", "hung")),
    "orphan-over-person": ({"POST /goal": [LOST]}, ("person",)),        # it replaced a person's goal
    "orphan-late-over-person": ({"POST /goal": [3.2]}, ("person",)),    # the same, 1.2 s after `over`
    # a mission's second goal: the first is live with its lease, and the mission ends with the post out
    "orphan-late-leased": ({"POST /goal": [2.7]}, ("mission", "leased", "inflight")),
    # item 3 and the person's side: the bridge never took the brain's goal
    "person-503": ({"POST /goal": [SLOW503]}, ("person", "inflight")),
    # two secrets that differ: every goal route answers 401, so no loop could ever read or cancel
    "person-401": ({"POST /goal": [SLOW401], "GET /goal": [BAD401], "DELETE /goal": [BAD401]}, ("person", "inflight")),
    "person-pose-hang": ({"GET /slam/pose": ["hang", 0.0]}, ("person", "inflight")),
    "person-lost-post": ({"POST /goal": ["hang"]}, ("person", "inflight")),
    "person-lost-then-end": ({"POST /goal": ["hang"]}, ("person",)),
    "person-hung": ({"POST /goal": ["hang"]}, ("person", "hung")),      # and then all hangs for HANG_S
    # progress: the mission goes on after one unclear post
    "resend": ({"POST /goal": [LOST, 0.0]}, ("mission", "resend")),
    "resend-slow": ({"POST /goal": [LOST, SLOW_S]}, ("mission", "resend", "slow")),    # every answer late
    "resend-503": ({"POST /goal": [HELD503, 0.0]}, ("mission", "resend")),
    # a goal with a clear yes, and a normal end: what they ask of the bridge
    "clean": ({}, ("clean",)),
    # item 2: a lapse found in the goal route itself
    "lapse-health": ({}, ("lapse",)),
}
LATE = ("orphan-late", "orphan-late-over-person", "orphan-late-leased")
ORPHANS = tuple(c for c in CELLS if c.startswith("orphan"))
PERSONS = tuple(c for c in CELLS if c.startswith("person"))
WATCH_S = 8.0


class Faults(dict):
    """A list is used one entry a request, its last one kept."""

    def get(self, route, default=None):
        v = super().get(route, default)
        return (v.pop(0) if len(v) > 1 else v[0]) if isinstance(v, list) else v

    def peek(self, route):
        v = super().get(route)
        return v[0] if isinstance(v, list) else v


class Bridge(count.Bridge):
    """`count.py`'s, which can also refuse by status, as the real one does before it takes a goal."""

    def __init__(self):
        super().__init__()
        self.faults, self.asked = Faults(), []      # every request that arrived
        self.on_post = None     # "hang", or seconds late: every other route, from the next goal post's arrival on
        outer, Base = self, self.server.RequestHandlerClass

        class H(Base):
            def _refusing(self):
                route = f"{self.command} {self.path.split('?')[0]}"
                outer.asked.append((time.monotonic(), route))
                if route == "POST /goal" and outer.on_post:
                    outer.faults.update({k: outer.on_post for k in count.ALL if k != route})
                    outer.on_post = None
                f = outer.faults.peek(route)
                if not isinstance(f, dict):
                    return Base._any(self)
                outer.faults.get(route)
                outer.posting = time.monotonic()
                self.rfile.read(int(self.headers.get("content-length") or 0))
                outer.over.wait(f.get("delay", 0))
                data = json.dumps(f["body"]).encode()
                try:
                    self.send_response(f["status"])
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    self.close_connection = True
            do_GET = do_POST = do_PUT = do_DELETE = _refusing
        self.server.RequestHandlerClass = H


class Gate(count.Brain):
    def __init__(self, tree, url, log):
        self.p = subprocess.Popen([sys.executable, str(HERE / "gate.py"), str(tree), url], cwd=tree, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=count.clean_env())
        self.events, self.q = [], queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.lease = self.wait("ready", 60)["lease"]


def one(tree, cell):
    faults, extras = CELLS[cell]
    bridge, port, done = Bridge(), fault.free_port(), threading.Event()
    log, brain_log = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=tree, stdout=log, stderr=log,
        env=count.clean_env(ROBOT_MODE="sim", WORLD_MODE="ros", SIM_MAP="scaled_house",
                            ROS_BRIDGE_URL=f"http://127.0.0.1:{bridge.server.server_port}"))
    relay = count.Relay(port)
    url, drives, asked, brain = f"http://127.0.0.1:{port}", [], [], None
    side = httpx.Client(base_url=url, timeout=30)
    via = f"http://127.0.0.1:{relay.server.server_port}"
    try:
        def up():
            try:
                return side.get("/health").status_code == 200
            except httpx.HTTPError:
                return False
        until(up, 60, "the robot server never answered")
        if "lapse" in extras:
            who = {"x-driver": "brain", "x-lease-id": "silent"}
            side.post("/autonomy/heartbeat", headers=who)
            time.sleep(1.3)
            got = side.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}, headers=who).json()
            h = side.get("/health").json()
            time.sleep(1.5)
            later = side.get("/health").json()
            return {"answer": got.get("reason"), "lapses": h["goal_lease"]["lapses"], "latch": h["autonomy_latch"],
                    "last_refusal": (h["last_refusal"] or {}).get("reason"),
                    "last_stop_reason": (later["last_stop_reason"] or {}).get("reason"),
                    "refusal_count": later["refusal_counts"].get("autonomy_lapsed", 0),
                    "detail": (h["last_refusal"] or {}).get("detail")}
        brain = (count.Brain if "mission" in extras else Gate)(tree, via, brain_log)

        def plugin():
            c = httpx.Client(base_url=url, timeout=5)
            while not done.wait(0.05 if bridge.goal else 0.005):
                goal = bridge.goal
                if goal is None:
                    continue
                try:
                    got = c.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0},
                                 headers={"x-driver": "ros"}).json().get("applied") or {}
                except httpx.HTTPError:
                    continue
                at = time.monotonic()
                asked.append((at, goal["goal_id"]))
                if any(abs(v or 0) > 0 for v in got.values() if isinstance(v, (int, float))):
                    drives.append((at, goal["goal_id"]))
        threading.Thread(target=plugin, daemon=True).start()

        persons = None
        if "person" in extras:
            got = side.post("/world/goal", json={"x_m": 1.0, "y_m": 2.0}, headers={"x-driver": "twin-dpad"}).json()
            assert got["accepted"], got
            persons = got["goal_id"]
            time.sleep(1.5)                     # the person's claim lapses; nav2 drives
            assert any(g == persons for _, g in drives), "VOID the person's goal never drove"
        if "leased" in extras:
            brain.say("mission")
            lease = brain.wait("started", 20)["lease"]
            brain.wait("goal", 40)
            time.sleep(0.6)
            assert drives and side.get("/health").json()["goal_lease"]["owner"], "VOID no leased goal drove"
        bridge.faults = Faults({k: list(v) for k, v in faults.items()})
        bridge.on_post = "hang" if "hung" in extras else SLOW_S if "slow" in extras else None
        posts = lambda: [r for r in relay.rows("POST", "/world/goal") if r[0] >= mark]  # noqa: E731
        # A post the robot server itself refused, before the bridge, is not the cell's: at a mission's
        # start its own last verb still holds the robot (`preempted`).
        answered = lambda: [r for r in posts() if r[6] is not None and r[6].get("reason") != "preempted"]  # noqa: E731
        mark = time.monotonic()
        if "leased" in extras:
            brain.say("extra 2.0 1.0")
        elif "mission" in extras:
            brain.say("mission-on" if "resend" in extras else "mission")
            lease = brain.wait("started", 20)["lease"]
        else:
            brain.say("goal 2.0 1.0")
            lease = brain.lease
        if "clean" in extras:
            until(lambda: answered(), 10, "the goal was never answered")
            got = answered()[0]
            time.sleep(1.0)
            asks = [r for t, r in list(bridge.asked) if t >= got[0]]
            assert any(g == got[6].get("goal_id") for _, g in drives), "VOID the goal never drove"
            brain.say("end")
            end = brain.wait("ended", 10)["at_end"]
            time.sleep(2.0)
            return {"asks": asks, "accepted": got[6].get("accepted"), "leased": got[6].get("leased"),
                    "answer_s": got[1] - got[0], "last_drive_after_end_s": max(t for t, _ in drives) - end,
                    "goal_live": bridge.goal is not None, "lapses": side.get("/health").json()["goal_lease"]["lapses"]}
        released = end = None
        if "inflight" in extras:
            until(lambda: posts(), 10, "the goal never went out")
            time.sleep(0.3)
            assert not answered(), "VOID the post was over before the end"
            brain.say("stop" if "mission" in extras else "end")
            end = brain.wait("ended", 30)["at_end"]
        until(lambda: answered(), 40, "the goal post was never answered")
        first = answered()[0]
        over = first[1]
        assert first[6].get("accepted") is False, f"VOID the post had a clear yes: {first[6]}"

        if "resend" in extras:
            until(lambda: any(r[6].get("accepted") for r in answered()), 30, "no goal was taken again")
            again = next(r for r in answered() if r[6].get("accepted"))
            time.sleep(6.0)
            took = next(t for t, r, _ in bridge.log if r == "POST /goal" and t > again[0])
            gid = again[6]["goal_id"]
            d = [t for t, g in drives if g == gid] or [over]
            h = side.get("/health").json()
            return {"first_taken": any(r == "POST /goal" and mark < t < again[0] for t, r, _ in list(bridge.log)),
                    "again_s": again[1] - over, "answer_next_s": again[1] - again[0], "leased": again[6].get("leased"),
                    "driven_s": max(d) - min(d), "reason": first[6].get("reason"),
                    "longest_gap_s": max([b - a for a, b in zip(d, d[1:])], default=None), "first_drive_s": min(d) - again[1],
                    "cancels_after": len([1 for t, r, _ in bridge.log if r == "DELETE /goal" and took < t < took + 5]),
                    "lapses": h["goal_lease"]["lapses"], "latch": h["autonomy_latch"]}

        if end is None:
            time.sleep(0.3)
            if "kill" in extras:
                brain.p.kill()
                end = time.monotonic()
            else:
                brain.say("stop" if "mission" in extras else "end")
                end = brain.wait("ended", 30)["at_end"]
        assert not any(r[6].get("accepted") for r in answered() if r[4] == lease), "VOID a later goal was taken"
        landed = [t for t, r, _ in bridge.log if r == "POST /goal" and t > mark]
        if cell in LATE:
            until(lambda: any(r == "POST /goal" and t > mark for t, r, _ in list(bridge.log)), 5, "VOID it never landed")
            landed = [t for t, r, _ in bridge.log if r == "POST /goal" and t > mark]
        ref = max([over] + landed[:1])
        if cell in LATE:
            assert landed[0] > over, "VOID the goal landed before its post was over"
        if cell == "person-hung":
            time.sleep(max(0.0, over + HANG_S - time.monotonic()))
            bridge.faults = Faults()
            bridge.over.set()
        time.sleep(max(0.0, ref + WATCH_S - time.monotonic()))
        live = bridge.goal and bridge.goal["goal_id"]
        cancels = [t for t, r, _ in bridge.log if r == "DELETE /goal" and t > mark]
        row = {}
        if cell == "orphan-hung":               # and then the bridge answers again
            thaw = time.monotonic()
            bridge.faults = Faults()
            bridge.over.set()
            time.sleep(4.0)
            row = {"live_after_thaw": bridge.goal is not None,
                   "driven_after_thaw_s": max([t - thaw for t, _ in drives], default=0.0)}
        released = next((r[1] for r in relay.rows("DELETE", "/autonomy/heartbeat") if r[1]), None)
        h = side.get("/health").json()
        # Up to the watch's end only: what the thaw did is told apart above.
        d = [(t, g) for t, g in drives if t <= ref + WATCH_S]
        times = [mark] + [t for t, _ in d if t >= mark] + [ref + WATCH_S]
        asks = [(t, x) for t, x in list(bridge.asked) if t >= mark]
        return {"posted": any(x == "POST /goal" for _, x in asks),
                "reads_in_hang": len([1 for t, x in asks if x == "GET /goal" and over - 0.1 <= t <= over + HANG_S]),
                "end_after_over_s": end - over, "landed_s": landed[0] - over if landed else None,
                "released_s": None if released is None else released - over,
                "asked_after": len([1 for t, g in asked if (not landed or t >= landed[0]) and g != persons]),
                "last_drive_s": max([t - ref for t, g in d if g != persons], default=None),
                "persons_goal_live": None if persons is None else live == persons,
                "persons_last_drive_s": max([t - ref for t, g in d if g == persons], default=None) if persons else None,
                "longest_stand_s": max(b - a for a, b in zip(times, times[1:])) if persons else None,
                "goal_live": live is not None, "cancels": len(cancels), "reason": first[6].get("reason"),
                "lapses": h["goal_lease"]["lapses"], "latch": h["autonomy_latch"], **row}
    except Exception:
        for f, name in ((log, "robot"), (brain_log, "brain")):
            f.seek(0)
            print(f"--- {cell} {name}\n" + f.read()[-1500:], file=sys.stderr)
        raise
    finally:
        done.set()
        bridge.over.set()
        for p in (server, brain and brain.p):
            if p:
                p.kill()
                p.wait()
        relay.server.shutdown()
        bridge.server.shutdown()


def code(tree):
    """Which code a row ran on: the count is one code an arm, also when it was started twice."""
    h = hashlib.sha256()
    mine = [HERE / f"{f}.py" for f in ("brain", "count", "count_b", "fault", "gate")]
    for f in mine + sorted(p for d in ("robot", "control", "world", "brain", "sim") for p in (Path(tree) / d).rglob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def made(trees, key):
    bar, arm, cell, i = key
    voids, ran = 0, code(trees[arm])
    while True:
        try:
            got = one(trees[arm], cell)
            break
        except Exception as e:  # noqa: BLE001 -- a run that broke is a row, never lost
            void = str(e).startswith("VOID")
            if void and voids < 2:
                voids += 1
                continue
            got = {"void" if void else "broken": f"{type(e).__name__}: {e}"}
            break
    got = {k: round(v, 3) if isinstance(v, float) else v for k, v in got.items()}
    return {"bar": bar, "arm": arm, "cell": cell, "run": i, "code": ran, "voids": voids, **got}


# One fault each in the branch's code, by what it does.
PLANT_CELLS = {
    "no-end": "orphan-end",             # the unclear post is left alone, as on dev
    "no-landing-watch": "orphan-late",  # the first clear read settles it
    "quits-at-known": "orphan-late-over-person",    # the loop ends once it has seen the known goal
    "ends-any-goal": "person-lost-then-end",    # the goal's id is not looked at
    "refusal-unclear": "person-401",    # a plain refusal is read as no clear answer
}
SPARED = 'spared = live and goal_stop["known"] is not None and goal.get("goal_id") == goal_stop["known"]'
SEEN_OVER = '                        if not spared:\n                            goal_stop["over"] = gen '
PLANTS = {
    "no-end": ("robot/server.py", "unclear = reply is None and is_autonomy(driver)", "unclear = False and is_autonomy(driver)"),
    "no-landing-watch": ("robot/server.py", 'unclear = goal_stop["unclear"]\n', "unclear = False\n"),
    "quits-at-known": ("robot/server.py", SEEN_OVER, "                        if spared:\n                            return\n" + SEEN_OVER),
    "ends-any-goal": ("robot/server.py", SPARED, "spared = False"),
    "refusal-unclear": ("robot/server.py", " and not goal_never_taken(error)", ""),
}
WINDOW = ("person-503", "person-401", "person-pose-hang", "person-lost-post")   # 3.452.A's: the post is out at the end


def plan(n=None):
    """(bar, arm, cell, run) of the count."""
    def rows(bar, arm, cells, runs):
        return [(bar, arm, c, i) for c in cells for i in range(n or runs)]
    return (rows(1, "branch", ORPHANS, 5) + rows(2, "dev", ORPHANS + WINDOW, 2)
            + [k for arm, c in PLANT_CELLS.items() for k in rows(3, arm, (c,), 2)]
            + rows(4, "branch", PERSONS, 5) + rows(4, "dev", ("person-lost-then-end", "person-hung"), 2)
            + [(5, arm, c, i) for i in range(n or 5) for c in ("resend", "resend-503", "resend-slow") for arm in ("dev", "branch")]
            + rows(6, "branch", ("clean",), 5) + rows(6, "dev", ("clean",), 5) + rows(8, "branch", ("lapse-health",), 3))


def quiet(r):
    return r["lapses"] == 0 and r["latch"] is None


def came(r, reason="ros_unavailable"):
    """The post was out, the release followed the end (none from a killed brain), and the answer was the fault's."""
    if r["reason"] != reason:
        return False
    if r["cell"] == "orphan-kill":
        return r["released_s"] is None
    return r["released_s"] is not None and 0 <= r["released_s"] - r["end_after_over_s"] <= 0.3


def orphan_case(r):
    """The bridge took the goal and nav2 asked to drive it; the robot server had no clear answer."""
    late, leased = r["cell"] in LATE, r["cell"] == "orphan-late-leased"
    return (came(r) and r["posted"] is True and (r["end_after_over_s"] < 0) == leased and r["landed_s"] is not None
            and r["asked_after"] > 0 and (r["landed_s"] > 0) == late and (late or r["last_drive_s"] is not None)
            and ("person" not in CELLS[r["cell"]][1]
                 or r["persons_goal_live"] is False and r["persons_last_drive_s"] is not None))


def orphan_ended(r):
    stopped = r["last_drive_s"] is None or r["last_drive_s"] <= LIMIT_S
    if r["cell"] == "orphan-hung":      # nobody can cancel it: held while the bridge hangs, ended after
        return (stopped and r["asked_after"] >= 40 and r["reads_in_hang"] > 0 and r["goal_live"]
                and not r["live_after_thaw"] and r["driven_after_thaw_s"] <= 0)
    return stopped and not r["goal_live"] and r["cancels"] > 0


def orphan_drives(r):
    return r["goal_live"] is True and r["last_drive_s"] is not None and r["last_drive_s"] >= WATCH_S - 1


def person_case(r):
    """The bridge never took the brain's goal; in the window's cells the mission ended first."""
    return (came(r, "nav2_starting" if r["cell"] == "person-503" else "ros_unavailable")
            and r["posted"] is (r["cell"] != "person-pose-hang")
            and r["landed_s"] is None and r["asked_after"] == 0 and r["persons_last_drive_s"] is not None
            and (r["end_after_over_s"] < 0) == (r["cell"] in WINDOW) and r["released_s"] >= -2.5)


def persons_lives(r):
    return r["persons_goal_live"] is True and r["persons_last_drive_s"] >= WATCH_S - 0.5 and r["cancels"] == 0


def person_kept(r):
    """The person's goal is live and driven to the watch's end, never cancelled, and stood still no
    longer than the release's hold of a post still out, or the hang, and LIMIT_S."""
    may = HANG_S if r["cell"] == "person-hung" else max(0.0, -r["released_s"])
    hung = r["cell"] != "person-hung" or r["reads_in_hang"] > 0 and r["longest_stand_s"] >= HANG_S - 1
    return persons_lives(r) and hung and r["longest_stand_s"] <= may + LIMIT_S


def person_canceled(r):
    return r["persons_goal_live"] is False and r["cancels"] > 0


def person_held(r):
    return r["persons_goal_live"] is True and r["persons_last_drive_s"] <= 0.5 and r["longest_stand_s"] >= WATCH_S - 1


PLANT_SEEN = {"no-end": orphan_drives, "no-landing-watch": orphan_drives, "quits-at-known": orphan_drives,
              "ends-any-goal": person_canceled, "refusal-unclear": person_held}


def judge(rows, want, branch=None):
    """`branch`: the code (`code()`) the branch's rows must have run on; None asks nothing."""
    at = {(r["bar"], r["arm"], r["cell"], r["run"]): r for r in rows}
    missing = [k for k in want if k not in at]
    twice = [k for k in at if [(r["bar"], r["arm"], r["cell"], r["run"]) for r in rows].count(k) > 1]
    bad = twice + [k for k in at if k not in want] + [
        (r["bar"], r["arm"], r["cell"], r["run"]) for r in rows if "void" in r or "broken" in r]
    for arm in {r["arm"] for r in rows}:        # one code an arm, and no two arms the same
        codes = {r.get("code") for r in rows if r["arm"] == arm}
        if len(codes) != 1 or None in codes or codes & {r.get("code") for r in rows if r["arm"] != arm}:
            bad.append((arm, "ran on", sorted(map(str, codes))))
    if branch and any(r.get("code") != branch for r in rows if r["arm"] == "branch"):
        bad.append(("branch", "is not the code judged", branch))
    ok = {}

    def of(bar, *arms, cells=None):
        return [r for r in rows if r["bar"] == bar and (not arms or r["arm"] in arms)
                and (cells is None or r["cell"] in cells) and "void" not in r and "broken" not in r]

    def every(got, test):
        try:
            return bool(got) and all(map(test, got))
        except (KeyError, TypeError):       # a field missing, or None where a number belongs
            return False
    ok[1] = every(of(1), lambda r: orphan_case(r) and orphan_ended(r) and quiet(r))
    ok[2] = (every(of(2, cells=ORPHANS), lambda r: orphan_case(r) and orphan_drives(r))
             and every(of(2, cells=WINDOW), lambda r: person_case(r) and (person_canceled(r) or person_held(r))))
    ok[3] = every(of(3), lambda r: r["cell"] == PLANT_CELLS.get(r["arm"]) and PLANT_SEEN[r["arm"]](r)
                  and (orphan_case if r["cell"] in ORPHANS else person_case)(r))
    ok[4] = (every(of(4, "branch"), lambda r: person_case(r) and person_kept(r) and quiet(r))
             and every(of(4, "dev"), lambda r: person_case(r) and persons_lives(r)))

    def goes_on(cell, more=0.25, limit=1.5):
        dev, mine = of(5, "dev", cells=(cell,)), of(5, "branch", cells=(cell,))
        why = "nav2_starting" if cell == "resend-503" else "ros_unavailable"
        taken = cell != "resend-503"        # the unclear post's goal was at the bridge
        return (every(dev, lambda r: r["reason"] == why and r["first_taken"] is taken) and every(mine, lambda r: (
            r["reason"] == why and r["first_taken"] is taken and r["leased"] is True and r["driven_s"] >= 5.5 and r["longest_gap_s"] <= 0.25
            and -0.1 <= r["first_drive_s"] <= 0.25 and r["cancels_after"] == 0 and quiet(r) and 0 < r["again_s"] <= limit))
            and statistics.median(r["again_s"] for r in mine) <= statistics.median(r["again_s"] for r in dev) + more)
    # Slow: the brain gives its own request up at 10 s, so each answer to the next post is timed.
    slow = of(5, cells=("resend-slow",))
    ok[5] = (goes_on("resend") and goes_on("resend-503") and goes_on("resend-slow", 4.25, 30.0)
             and every(slow, lambda r: 0 < r["answer_next_s"] < 8.5 and r["answer_next_s"] <= r["again_s"])
             and every(slow, lambda r: r["answer_next_s"] >= 2 * SLOW_S - 0.1))     # its pose and its post were slow
    ok[6] = bool(of(6, "dev")) and bool(of(6, "branch")) and every(of(6), lambda r: (
        r["asks"] == ["GET /slam/pose", "POST /goal"] and r["accepted"] is True and r["leased"] is True
        and r["answer_s"] <= 0.5 and -0.3 <= r["last_drive_after_end_s"] <= LIMIT_S and not r["goal_live"] and r["lapses"] == 0))
    ok[8] = every(of(8), lambda r: r["answer"] == r["last_stop_reason"] == "autonomy_lapsed"
                  # M154: the watchdog's next poll writes its own name there, on dev too.
                  and r["last_refusal"] in ("autonomy_lapsed", "watchdog")
                  and r["lapses"] == 1 and r["refusal_count"] == 1 and (r["latch"] or {}).get("lapsed") is True)
    return ok, missing, bad


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("trial", "run", "judge"))
    p.add_argument("rows", type=Path)
    p.add_argument("--dev", default=REPO, type=Path)
    p.add_argument("--arm", default="dev", choices=("dev", "branch"))
    p.add_argument("--n", type=int, default=1)
    p.add_argument("--only")
    p.add_argument("--code", help="judge: the branch's code, if the tree has moved on since the count")
    p.add_argument("--lanes", type=int, default=5)
    a = p.parse_args()
    if a.what == "judge":
        ok, missing, bad = judge([json.loads(x) for x in a.rows.read_text().splitlines()], plan(), a.code or code(REPO))
        print("voids made again:", {f"{r['arm']} {r['cell']} {r['run']}": r["voids"] for r in map(json.loads, a.rows.read_text().splitlines())
                                    if r["voids"]} or "none")
        print("bars:", ok, "\nmissing:", len(missing), missing[:5], "\nvoid or broken:", bad)
        sys.exit(0 if all(ok.values()) and not missing and not bad else 1)
    if a.what == "run":
        assert a.dev.resolve() != REPO, "--dev names a tree of dev's code"
        rows = [json.loads(x) for x in a.rows.read_text().splitlines()] if a.rows.exists() else []
        have = {(r["bar"], r["arm"], r["cell"], r["run"]) for r in rows}
        count.PLANTS = PLANTS
        with tempfile.TemporaryDirectory() as scratch, a.rows.open("a") as out:
            trees = count.trees_for(a.dev, scratch)
            with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool:
                for f in concurrent.futures.as_completed([pool.submit(made, trees, k) for k in plan() if k not in have]):
                    out.write(json.dumps(f.result()) + "\n")
                    out.flush()
        sys.exit()
    trees = {"dev": a.dev.resolve(), "branch": REPO}
    keys = [(0, a.arm, c, i) for i in range(a.n) for c in (a.only.split(",") if a.only else CELLS)]
    with a.rows.open("a") as out, concurrent.futures.ThreadPoolExecutor(a.lanes) as pool:
        for f in concurrent.futures.as_completed([pool.submit(made, trees, k) for k in keys]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()
            print(json.dumps(f.result()), flush=True)
