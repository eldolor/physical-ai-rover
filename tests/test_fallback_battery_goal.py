# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tests/test_fallback_battery_goal.py

`PLAN-ros-alignment.md` 3.456. (a) A tap that waited on the `drive: ros` fallback asks the battery ladder
again as it is carried out. (b) A person's move ends a goal that the server had before it, also one still on
its way to the bridge.

The orders are forced with events (tests/test_stop_outlives.py's rig), not timed. A goal is held at one of
four places: `door` (its thread, before the route's first line), `lock` (at `goal_stop_lock`), `before` (its
post is at the bridge and nav2 has no goal yet) and `after` (nav2 has it, the server has no answer).
"""

import inspect
import json
import math
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import robot.server as server
from robot.battery_ladder import POWEROFF, RESERVE
from robot.interface import WheelFeedbackLost
from robot.safety import SafetyController, SafetyViolation
from tests.test_person_wheels_ends_goal import CountingBridge
from tests.test_stop_outlives import LEFT, ME, SPIN, WAIT_S, ZERO, Hold, Rig, SpyLock

AT = {"x_m": 2.0, "y_m": 1.0}
LOCAL = {"x-driver": "twin-local-brain"}
BRAIN = {"x-driver": "brain", "x-lease-id": "one"}
TAP, PRESS = ("/action", LEFT), ("/wheels", SPIN)


class GoalPost(CountingBridge):
    """The bridge with its next goal post held `before` or `after` nav2 has it. While `keeps`, nav2 goes on
    with a goal it was told to cancel."""
    before = after = None
    keeps = False
    posts = 0

    def handler(self, request):
        if request.url.path == "/goal" and request.method == "DELETE" and self.keeps:
            kept = self.goal
            answer = super().handler(request)
            self.goal = kept
            return answer
        if (request.url.path, request.method) != ("/goal", "POST"):
            return super().handler(request)
        self.posts += 1
        before, self.before = self.before, None
        after, self.after = self.after, None
        if before:
            before.here()
        answer = super().handler(request)
        if after:
            after.here()
        return answer


@pytest.fixture
def rig(monkeypatch):
    made, real = [], server.require_secret

    def make(drive="direct", goals=True):
        made.append(Rig(monkeypatch, drive, goals, bridge=GoalPost))
        # The routes keep the rig's gate. The heartbeat calls this one itself, on the event loop.
        monkeypatch.setattr(server, "require_secret", real)
        return made[-1]
    yield make
    for r in made:
        r.close()


def goal_held(r, place, **headers):
    """A goal sent and waiting at `place`. Returns (the request, how to let it on)."""
    if place == "door":
        return r.send("/world/goal", AT, hold="goal", **headers), r.door["goal"].go.set
    if place == "lock":
        spy = r.cells["goal_stop_lock"].cell_contents = SpyLock()
        spy.lock.acquire()
        asked = r.send("/world/goal", AT, **headers)
        r.wait_for(lambda: spy.waiting == 1, "the goal never waited for the lock")
        return asked, spy.lock.release
    hold = Hold()
    setattr(r.bridge, place, hold)
    asked = r.send("/world/goal", AT, **headers)
    assert hold.reached.wait(WAIT_S), "the goal never reached the bridge"
    return asked, hold.go.set


def do(r, move, **headers):
    return r.client.post(move[0], json=move[1], headers={**ME, **headers}).json()


def state_of(r):
    return dict(r.cell("goal_stop"))


def settled(r):
    """The goal is over, its loop done and nav2's hold let go."""
    r.wait_for(lambda: r.bridge.goal is None, "the goal outlived the person's move")
    r.wait_for(lambda: not r.cell("goal_stop")["hold"], "nav2's hold was never let go")


def not_kept(answer):
    assert answer["accepted"] is False and answer["reason"] == "stopped", answer
    assert "a person drove" in answer["detail"] and "stop" not in answer["detail"], answer


def kept(r, answer):
    assert answer.get("accepted") is True, answer
    time.sleep(3 * server.GOAL_STOP_POLL_S)         # a loop that ended it would have by now
    assert r.bridge.goal is not None and not r.cell("goal_stop")["hold"]


# ---------- (b) a goal sent before a person's move ----------

@pytest.mark.parametrize("place", ["door", "lock", "before"])
@pytest.mark.parametrize("drive,move", [("direct", TAP), ("direct", PRESS), ("ros", TAP), ("fallback", TAP)])
def test_a_goal_that_has_not_landed_does_not_outlive_a_move(rig, drive, move, place):
    r = rig(drive)
    asked, let_go = goal_held(r, place)
    stops = state_of(r)["stops"]
    assert do(r, move)["executed"]
    let_go()
    not_kept(asked.answer())
    assert state_of(r)["stops"] == stops, "it counted a stop, which would refuse a goal sent after the move"
    assert r.bridge.posts == (1 if place == "before" else 0), "a goal already overtaken was sent"
    settled(r)
    kept(r, r.goal())                               # one sent after the move


@pytest.mark.parametrize("move", [TAP, PRESS])
def test_a_goal_nav2_has_and_the_server_does_not_know_yet_is_ended_too(rig, move):
    r = rig()
    asked, let_go = goal_held(r, "after")
    assert do(r, move)["executed"]                  # its read finds the goal
    let_go()
    assert asked.answer()["reason"] == "stopped"
    settled(r)


@pytest.mark.parametrize("by", ["brain", ""])
def test_whoever_sent_the_goal(rig, by):
    r = rig()
    asked, let_go = goal_held(r, "before", **{"x-driver": by})
    assert do(r, TAP)["executed"]
    let_go()
    not_kept(asked.answer())
    settled(r)


@pytest.mark.parametrize("by", ["teleop-operator", ""])
def test_whoever_the_person_is(rig, by):
    r = rig()
    asked, let_go = goal_held(r, "before")
    assert do(r, PRESS, **{"x-driver": by})["executed"]
    let_go()
    not_kept(asked.answer())


@pytest.mark.parametrize("move,error,reason", [
    (PRESS, WheelFeedbackLost("test"), "no_feedback"), (TAP, SafetyViolation("test"), "safety_distance")])
def test_a_move_that_the_safety_refuses_counts(rig, monkeypatch, move, error, reason):
    """3.97: the press is the take-over."""
    r = rig()

    def refuses(*_a, **_kw):
        raise error
    monkeypatch.setattr(SafetyController, "vet_wheel_velocity" if move is PRESS else "check_and_execute", refuses)
    asked, let_go = goal_held(r, "before")
    assert do(r, move)["reason"] == reason
    let_go()
    not_kept(asked.answer())


@pytest.mark.parametrize("move,by", [
    (("/wheels", ZERO), "twin-dpad"), (("/action", {"action": "LOOK_LEFT"}), "twin-dpad"),
    (TAP, "brain"), (PRESS, "brain"), (PRESS, "ros"), (("/stop", {}), "brain")])
def test_what_is_no_persons_move_leaves_the_goal(rig, move, by):
    r = rig()
    asked, let_go = goal_held(r, "before")
    do(r, move, **{"x-driver": by})
    let_go()
    kept(r, asked.answer())


def test_the_recorded_case_a_stops_loop_owns_the_older_goal(rig):
    """3.454: the press finds the goal that the STOP is ending, and counts nothing for it."""
    r = rig()
    assert r.goal()["accepted"]
    r.bridge.keeps = True
    r.stop()
    asked, let_go = goal_held(r, "before")
    stops = state_of(r)["stops"]
    for body in (SPIN, ZERO):
        assert do(r, ("/wheels", body))["executed"]
    assert state_of(r)["stops"] == stops, "the press counted a stop: this is not the recorded case"
    let_go()
    not_kept(asked.answer())
    assert state_of(r)["hold"], "nav2 may drive while its goal is being ended"
    r.bridge.keeps = False
    settled(r)


def test_a_stop_after_the_goal_is_still_answered_as_a_stop(rig):
    r = rig()
    asked, let_go = goal_held(r, "before")
    assert do(r, TAP)["executed"]
    r.stop()
    let_go()
    answer = asked.answer()
    assert answer["reason"] == "stopped" and "a stop was pressed" in answer["detail"], answer
    settled(r)


# ---------- (b) the goal lands while the move runs ----------

def verb_held(r, when):
    """The next verb held `during` (before its motion) or `ending` (after its last twist)."""
    controller, hold = r.cell("safety"), Hold()
    real = controller.check_and_execute

    def run(*a, **kw):
        controller.check_and_execute = real
        if when == "during":
            hold.here()
        got = real(*a, **kw)
        if when == "ending":
            hold.here()
        return got
    controller.check_and_execute = run
    return hold


@pytest.mark.parametrize("when", ["during", "ending"])
@pytest.mark.parametrize("drive", ["direct", "ros"])
def test_a_goal_that_lands_while_a_tap_turns_is_ended_and_the_tap_turns_on(rig, drive, when):
    r = rig(drive)
    r.bridge.keeps = True                           # nav2 has the goal until the verb is over
    asked, land = goal_held(r, "before")
    verb, before = verb_held(r, when), r.pose()[2]
    tap = r.send(*TAP)
    assert verb.reached.wait(WAIT_S), "the tap never got there"
    try:
        land()
        not_kept(asked.answer())
        if drive == "ros":
            assert not state_of(r)["hold"], "the turning tap's own twists would be held at zero"
    finally:
        verb.go.set()
    answer = tap.answer()
    assert answer["executed"], answer
    turned = math.degrees(math.remainder(r.pose()[2] - before, math.tau))
    assert abs(turned) == pytest.approx(90, abs=12), "the tap did not turn on"
    assert state_of(r)["hold"], "nav2 drives the goal once the tap is over"
    r.bridge.keeps = False
    settled(r)


# ---------- (b) the number ----------

def test_the_number_only_rises(rig):
    r = rig()
    late = r.send(*TAP, hold="old")
    asked, let_go = goal_held(r, "before")
    assert do(r, TAP)["executed"]
    high = state_of(r)["moved"]
    r.door["old"].go.set()
    assert late.answer()["executed"]
    assert state_of(r)["moved"] == high
    let_go()
    not_kept(asked.answer())


def test_a_move_sent_before_the_goal_leaves_it(rig):
    """The older move runs while the goal is at the bridge. It ends no goal sent after it."""
    r = rig()
    old = r.send(*TAP, hold="old")
    asked, let_go = goal_held(r, "before")
    r.door["old"].go.set()
    assert old.answer()["executed"]
    let_go()
    kept(r, asked.answer())


def test_the_shutdowns_own_goal_end_is_no_persons_move(rig):
    r = rig()
    was = state_of(r)["moved"]
    r.cell("begin_goal_end")(time.monotonic())
    assert state_of(r)["moved"] == was


def test_a_goal_with_no_number_is_never_ended_by_a_move(rig):
    r = rig()
    assert do(r, TAP)["executed"] and state_of(r)["moved"] > 0
    route = next(x.endpoint for x in r.app.routes
                 if getattr(x, "path", "") == "/world/goal" and "POST" in x.methods)
    body = inspect.signature(route, eval_str=True).parameters["req"].annotation
    kept(r, route(body(**AT), x_driver="twin-dpad", x_lease_id=""))


# ---------- (b) the brain's goal and its lease ----------

def test_a_brains_goal_ended_by_a_move_leaves_its_lease_clean_and_its_next_goal_is_taken(rig):
    r = rig()
    over = threading.Event()

    def beat():
        while not over.is_set():
            r.client.post("/autonomy/heartbeat", headers=BRAIN)
            over.wait(0.1)
    r.client.post("/autonomy/heartbeat", headers=BRAIN)
    beating = threading.Thread(target=beat, daemon=True)
    beating.start()
    try:
        asked, let_go = goal_held(r, "before", **BRAIN)
        assert do(r, TAP)["executed"]
        let_go()
        not_kept(asked.answer())
        assert r.goal(**BRAIN).get("reason") == "preempted", "the person's claim should still hold"
        lease = r.cell("lease")
        assert (lease["owner"], lease["posting"], lease["post_hold"], lease["lapses"]) == (None, None, None, 0)
        settled(r)
        health = r.client.get("/health").json()
        assert health["autonomy_latch"] is None, "a move latches nothing"
        r.wait_for(lambda: r.cell("authority_holder")(time.monotonic()) is None, "the claim never lapsed")
        taken = r.goal(**BRAIN)
        assert taken["leased"] is True
        kept(r, taken)
        r.client.delete("/autonomy/heartbeat", headers=BRAIN)
        settled(r)
    finally:
        over.set()
        beating.join(WAIT_S)


# ---------- (a) the battery while a tap waits ----------

def waiting(r, body=LEFT, **headers):
    """A tap that waits behind a running one. Returns (the request, how to let it on)."""
    spy = r.cells["motion_lock"].cell_contents = SpyLock()
    spy.lock.acquire()
    asked = r.send("/action", body, **headers)
    r.wait_for(lambda: spy.waiting == 1, "it never waited for the running verb")
    return asked, spy.lock.release


@pytest.mark.parametrize("drive", ["fallback", "direct"])
@pytest.mark.parametrize("who,level,check,reason", [
    (ME, POWEROFF, None, "battery_poweroff"), (LOCAL, POWEROFF, None, "battery_poweroff"),
    (LOCAL, RESERVE, None, "battery_reserve"), (LOCAL, None, RESERVE, "battery_check"),
    (ME, RESERVE, None, None), (ME, None, RESERVE, None), (ME, None, None, None), (LOCAL, None, None, None)])
def test_a_tap_that_waited_asks_the_ladder_again(rig, drive, who, level, check, reason):
    r = rig(drive, goals=False)
    asked, let_go = waiting(r, **who)
    ladder, before = r.app.state.battery["ladder"], r.pose()
    if level:
        ladder.level = level
    ladder.check_level, ladder.check_at = check, time.monotonic()
    let_go()
    answer = asked.answer()
    if reason:
        assert answer["executed"] is False and answer["reason"] == reason, answer
        assert r.pose() == before, "it moved"
    else:
        assert answer["executed"], answer
        assert r.pose() != before


@pytest.mark.parametrize("drive", ["fallback", "direct"])
def test_a_check_does_not_refuse_a_camera_step_that_waited(rig, drive):
    r = rig(drive, goals=False)
    asked, let_go = waiting(r, {"action": "LOOK_LEFT"}, **LOCAL)
    ladder = r.app.state.battery["ladder"]
    ladder.check_level, ladder.check_at = RESERVE, time.monotonic()
    let_go()
    assert asked.answer()["executed"]


@pytest.mark.parametrize("drive", ["fallback", "direct"])
def test_a_tap_that_waited_as_a_shutdown_was_asked_for(rig, drive):
    r = rig(drive, goals=False)
    r.cells["power_off"].cell_contents = lambda *a, **kw: None
    asked, let_go = waiting(r)
    before = r.pose()
    assert r.client.post("/power/shutdown", headers=ME).json()["started"]
    let_go()
    answer = asked.answer()
    assert answer["reason"] == "shutting_down" and r.pose() == before, answer


@pytest.mark.parametrize("drive", ["fallback", "direct"])
def test_a_level_latched_after_the_check_ends_the_verb_unmoved(rig, drive):
    """`enter_reserve()` latches the level and then stops the robot: past the baseline, so no gap is left."""
    r = rig(drive, goals=False)
    controller = r.cell("fallback_safety" if drive == "fallback" else "safety")
    real = controller.check_and_execute

    def late(*a, **kw):
        r.cell("enter_reserve")(10.1)
        return real(*a, **kw)
    controller.check_and_execute = late
    before = r.pose()
    do(r, TAP)
    assert r.pose() == before


# ---------- the count's judge ----------

ROWS = Path(__file__).resolve().parents[1] / "evaluations" / "fallback-battery-goal-3456"


def test_the_judge_sees_what_each_bar_is_for():
    p = subprocess.run([sys.executable, str(ROWS / "bars_check.py")], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and " 0 wrong" in p.stdout, p.stdout + p.stderr


def test_the_counted_rows_meet_all_ten_bars():
    """December 31, 2026: simulator, fake motor board, stub bridge, cloud container. 327 runs, 9 void."""
    p = subprocess.run([sys.executable, str(ROWS / "counted.py"), "judge", str(ROWS / "counted.jsonl")],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.count(": PASS\n") == 10, p.stdout + p.stderr
    rows = [json.loads(x) for x in (ROWS / "counted.jsonl").read_text().splitlines()]
    runs = [r for r in rows if not r["voided"]]
    assert (len(rows), len(runs)) == (336, 327)

    def of(arm, *cells):
        return [r for r in runs if r["arm"] == arm and r["cell"] in cells]

    def last(r):        # ms after Power-off latched
        return max(b for _, b in [*r["left"], *r["right"]])
    queues = ("a-queue2", "a-queue8")
    assert sum(last(r) > 5 for r in of("dev", *queues)) == 15 and len(of("dev", *queues)) == 16
    assert max(last(r) for r in of("branch", *queues)) == 1.0 and len(of("branch", *queues)) == 32
    on_its_way = ("b-wheels-stop", "b-wheels", "b-tap", "b-tap-direct", "b-brain-tap", "b-mid-direct")
    assert [r["live"] is not None for r in of("dev", *on_its_way)] == [True] * 48
    assert [r["live"] is not None for r in of("branch", *on_its_way)] == [False] * 96
    assert [r["live"] is not None for r in of("branch", "b-after-wheels", "b-after-tap")] == [True] * 20
