# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_goal_lease_end_3452.py

`PLAN-ros-alignment.md` 3.452: a mission's nav2 goal ends with its mission, whatever the
ROS bridge does. The brain releases its goal's lease first; the robot server ends the goal
in that request and retires the lease id. A brain that falls silent with its goal post on
the way has lapsed (bar 10).

The robot server in process over 3.82's fake bridge, as tests/test_goal_lease.py; the
brain's gate and navigator over a scripted client.
"""

import logging
import threading
import time

import httpx
import pytest

from control import remote_navigator
from control.mission_runner import _GatedNavigator
from control.remote_navigator import RemoteNavigator
from robot.interface import AUTONOMY_LAPSED
from tests.test_goal_lease import (LEASE_S, _active, _beat, _goal, _lease, _watch,  # noqa: F401
                                   live)
from tests.test_person_stop import _nav2, _nav2_for, ros_goals  # noqa: F401

OLD = {"x-driver": "brain", "x-lease-id": "old"}
NEW = {"x-driver": "brain", "x-lease-id": "new"}
AT = {"x_m": 2.0, "y_m": 1.0}


def _release(client, headers=OLD):
    r = client.delete("/autonomy/heartbeat", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _until(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    return cond()


def _latch(client):
    return client.get("/health").json()["autonomy_latch"]


def _post_in_flight(client, bridge, headers):
    """A goal post held inside the bridge; (its reply, a function that lets it go)."""
    bridge.post_gate, bridge.post_entered = threading.Event(), threading.Event()
    reply = {}
    t = threading.Thread(target=lambda: reply.update(
        client.post("/world/goal", json=AT, headers=headers).json()), daemon=True)
    t.start()
    assert bridge.post_entered.wait(5), "the goal never reached the bridge"

    def let_go():
        bridge.post_gate.set()
        t.join(5)
        assert reply, "the goal post was never answered"
        return reply
    return let_go


# ---------- the robot server ----------


def test_a_release_ends_the_goal_in_the_same_request(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    tick, speed = _nav2(client, bridge)
    tick()
    assert speed() > 0.0, "the fake nav2 never drove -- the test proves nothing"
    bridge.cancel_fails = True                  # the bridge cannot help
    r = _release(client)
    assert r["released"] is True and r["retired"] is True, r
    tick()
    assert speed() == 0.0, "nav2's next post still drove"
    bridge.cancel_fails = False
    assert _until(lambda: not _active(bridge)), "the ending loop never cancelled it"
    assert _lease(client)["lapses"] == 0 and _latch(client) is None


def test_a_release_never_waits_on_the_bridge(live):  # noqa: F811
    """`goal_stop_lock` is held across a hung goal post: the release is answered all the same."""
    client, bridge = live
    _beat(client, OLD)
    let_go = _post_in_flight(client, bridge, {"x-driver": "ros-script"})
    try:
        t = time.monotonic()
        _release(client)
        took = time.monotonic() - t
    finally:
        let_go()
    assert took < remote_navigator.HEARTBEAT_TIMEOUT_S, took


def test_a_release_after_the_goal_was_already_ended_holds_nothing_again(live):  # noqa: F811
    """A person's Stop ended the goal and its hold is over: another driver's wheels are free."""
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    client.post("/stop", headers={"x-driver": "ros-script"})
    assert _until(lambda: not _active(bridge))
    time.sleep(1.2)                             # the ending loop's settle, and its hold
    _release(client)
    client.post("/wheels", json={"left_rad_s": 3.0, "right_rad_s": 3.0}, headers={"x-driver": "ros"})
    w = client.get("/wheels").json()
    assert abs(w["left"]["velocity_rad_s"]) > 0.0, "the release held the wheels again"


def test_a_second_release_says_the_same_and_ends_nothing(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    assert _release(client)["retired"] is True
    assert _until(lambda: not _active(bridge))
    _beat(client, NEW)
    _goal(client, bridge, NEW)
    r = _release(client)
    assert r["retired"] is True and r["released"] is False, r
    stop = threading.Event()
    beats = threading.Thread(target=lambda: [_beat(client, NEW) for _ in iter(lambda: stop.wait(0.2), True)],
                             daemon=True)
    beats.start()
    try:
        assert _watch(client, bridge, 1.0) is None, "the old release ended the next mission's goal"
    finally:
        stop.set()
        beats.join()


@pytest.mark.parametrize("first", [True, False], ids=["first goal", "after another"])
def test_a_goal_in_flight_at_the_release_is_ended_as_it_lands(live, caplog, first):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    if not first:
        _goal(client, bridge, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    assert _release(client)["retired"] is not first     # nothing taken yet: nothing to cancel
    with caplog.at_level(logging.WARNING):
        reply = let_go()
    assert reply["accepted"] is False and reply["reason"] == "mission_ended", reply
    assert _until(lambda: not _active(bridge)), "the orphan drove on"
    assert _lease(client)["lapses"] == 0 and _latch(client) is None
    assert "its lease was released" in caplog.text


def test_a_goal_of_a_retired_id_is_refused_before_the_bridge(live, caplog):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _release(client)
    posted = len(bridge.posted)
    with caplog.at_level(logging.WARNING):
        r = client.post("/world/goal", json=AT, headers=OLD).json()
    assert r["accepted"] is False and r["reason"] == "mission_ended", r
    assert len(bridge.posted) == posted and "refused: its lease was released" in caplog.text


def test_a_late_beat_after_the_release_revives_nothing(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    _release(client)
    _beat(client, OLD)                          # it was on its way
    assert _lease(client)["owner"] is None
    assert _until(lambda: not _active(bridge))
    assert client.post("/world/goal", json=AT, headers=OLD).json()["reason"] == "mission_ended"
    assert _lease(client)["lapses"] == 0


def test_a_live_goal_taken_without_a_lease_is_ended_by_its_release(live):  # noqa: F811
    client, bridge = live
    _goal(client, bridge, OLD)                  # its beats were never heard
    assert _lease(client)["owner"] is None
    r = _release(client)
    assert r["released"] is False and r["retired"] is True, r
    assert _until(lambda: not _active(bridge)), "the unleased goal drove on"


def test_a_persons_goal_taken_just_before_the_end_survives_the_release(live):  # noqa: F811
    client, bridge = live
    person = {"x-driver": "twin-dpad"}
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    _goal(client, bridge, person)
    cancelled = bridge.cancelled
    r = _release(client)
    assert r["released"] is False and r["retired"] is True, r
    assert client.get("/health").json()["authority_holder"] == "twin-dpad"
    time.sleep(LEASE_S + 0.3)                   # past the claim, which holds nav2's posts out
    assert _watch(client, bridge, 0.5) is None, "the release ended a person's goal"
    assert bridge.cancelled == cancelled


def test_a_persons_stop_in_the_same_moment_keeps_its_latch_and_count(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    mark = client.post("/stop", headers={"x-driver": "twin-dpad"}).json()["stop_mark"]
    _release(client)
    h = client.get("/health").json()
    assert h["autonomy_latch"] == {"by": "twin-dpad", "lapsed": False}, h["autonomy_latch"]
    assert h["stop_mark"] == mark and h["goal_lease"]["lapses"] == 0
    assert _until(lambda: not _active(bridge))
    v = client.post("/action", json={"action": "LOOK_LEFT"}, headers=NEW).json()
    assert v["reason"] == "person_stop", v


# ---------- M146: the mission's first goal, its post still out at the bridge ----------

PERSON = {"x-driver": "twin-dpad"}
REFUSED = (409, {"error": "the SLAM session changed", "session": "other"})


@pytest.fixture
def two_goals(live):  # noqa: F811
    """A person's goal live, their claim lapsed; then the brain's first goal post, held
    inside the bridge, and its release. `let_go(refuse)` ends the post."""
    client, bridge = live
    _goal(client, bridge, PERSON)
    time.sleep(LEASE_S + 0.2)
    _beat(client, OLD)
    let = _post_in_flight(client, bridge, OLD)

    def let_go(refuse):
        bridge.refuse_post = refuse
        return let()
    yield client, bridge, let_go
    bridge.refuse_post = None
    bridge.post_gate.set()


def _driven(client, bridge):
    tick, speed = _nav2(client, bridge)
    tick()
    return speed() > 0.0


def test_a_goal_the_bridge_has_is_held_before_its_answer_comes(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    bridge.goal = {**AT, "state": "active"}     # the bridge has it, and has not said so
    assert _driven(client, bridge)
    _release(client)
    assert not _driven(client, bridge), "nav2 drove on until the answer came"
    assert let_go()["reason"] == "mission_ended"
    assert not _active(bridge) or not _driven(client, bridge)
    assert _until(lambda: not _active(bridge))


def test_a_plain_refusal_gives_a_persons_goal_its_wheels_back(two_goals):
    client, bridge, let_go = two_goals
    _release(client)
    assert not _driven(client, bridge)
    assert let_go(REFUSED)["accepted"] is False
    assert _driven(client, bridge), "the release's hold was never lifted"
    assert _watch(client, bridge, 1.0) is None and _active(bridge)


def test_no_clear_answer_ends_whatever_goal_is_live(two_goals, caplog):
    client, bridge, let_go = two_goals
    _release(client)
    with caplog.at_level(logging.WARNING):
        assert let_go("transport")["accepted"] is False
    assert not _driven(client, bridge)
    assert _until(lambda: not _active(bridge)), "a goal the bridge may have was left live"
    assert "a person's too" in caplog.text


def test_a_persons_stop_before_a_plain_refusal_keeps_its_hold(two_goals):
    client, bridge, let_go = two_goals
    _release(client)
    bridge.cancel_fails = True                  # the Stop's loop is still at work
    mark = client.post("/stop", headers=PERSON).json()["stop_mark"]
    let_go(REFUSED)
    time.sleep(LEASE_S + 0.2)
    assert _active(bridge) and not _driven(client, bridge), "the refusal lifted the Stop's hold"
    h = client.get("/health").json()
    assert h["autonomy_latch"] == {"by": "twin-dpad", "lapsed": False} and h["stop_mark"] == mark
    bridge.cancel_fails = False
    assert _until(lambda: not _active(bridge))


def test_after_a_post_that_raised_a_release_holds_nothing(two_goals):
    client, bridge, let_go = two_goals
    let_go("transport")
    _release(client)
    assert _driven(client, bridge) and _active(bridge), "the note of the post outlived it"


def test_a_persons_new_goal_that_waits_on_the_post_is_taken_and_driven(two_goals):
    client, bridge, let_go = two_goals
    _release(client)
    got = {}
    t = threading.Thread(target=lambda: got.update(client.post(
        "/world/goal", json={"x_m": 1.0, "y_m": 2.0}, headers=PERSON).json()), daemon=True)
    t.start()
    time.sleep(0.2)
    bridge.refuse_post = None
    let_go(None)                                # the brain's is taken, and ended as it lands
    t.join(5)
    assert got.get("accepted") is True, got
    time.sleep(LEASE_S + 0.3)
    assert _active(bridge) and _driven(client, bridge), "the brain's ending loop took the person's goal"


def test_a_dpad_drives_through_the_releases_hold(two_goals):
    client, bridge, let_go = two_goals
    _release(client)
    got = client.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0}, headers=PERSON).json()
    assert got["executed"] is True and got["applied"]["right_rad_s"] > 0.0, got
    let_go(REFUSED)


# ---------- the reviews' cases ----------


def _behind_a_hung_post(client, bridge, headers):
    """A script's goal post hangs at the bridge; `headers`' post waits behind it on
    `goal_stop_lock`. (Its reply, a function that lets both go)."""
    let_script = _post_in_flight(client, bridge, {"x-driver": "ros"})
    reply = {}
    t = threading.Thread(target=lambda: reply.update(
        client.post("/world/goal", json=AT, headers=headers).json()), daemon=True)
    t.start()
    time.sleep(0.3)
    assert not reply, "it did not wait"

    def let_go():
        let_script()
        t.join(5)
        assert reply, "the goal post was never answered"
        return reply
    return let_go


def test_a_late_event_loop_is_not_read_as_a_silent_brain(live):  # noqa: F811
    """The brain's beats wait in the held event loop while its post gets the lock."""
    client, bridge = live
    _beat(client, OLD)
    let_go = _behind_a_hung_post(client, bridge, OLD)
    _beat(client, OLD)
    loop = threading.Thread(target=lambda: client.portal.call(time.sleep, LEASE_S + 0.6), daemon=True)
    loop.start()
    time.sleep(LEASE_S + 0.3)
    beat = threading.Thread(target=lambda: _beat(client, OLD), daemon=True)
    beat.start()                                # alive: it waits in the loop
    bridge.post_gate.set()                      # the post gets the lock, the loop still held
    loop.join(5)
    beat.join(5)
    r = let_go()
    assert _latch(client) is None and _lease(client)["lapses"] == 0, "a living brain read as dead"
    assert r["accepted"] is True and r["leased"] is True, r


@pytest.mark.parametrize("where", ["waiting", "at the bridge"])
def test_a_dead_brains_late_goal_never_latches_the_next_mission_out(live, where):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    let_go = (_behind_a_hung_post if where == "waiting" else _post_in_flight)(client, bridge, OLD)
    time.sleep(LEASE_S + 0.2)
    assert client.post("/autonomy/resume", headers=NEW).json()["mission_id"] is not None
    _beat(client, NEW)
    r = let_go()
    if where == "waiting":
        assert r["reason"] == "mission_ended", r
        assert len(bridge.posted) == 1, "it reached the bridge"
    else:
        assert _until(lambda: not _active(bridge)), "the dead brain's goal drove on"
    time.sleep(0.3)
    assert _latch(client) is None and _lease(client)["lapses"] == 0, "the new mission is latched out"


def test_a_server_that_never_took_the_goal_does_not_call_off_the_cancel(live):  # noqa: F811
    """Restarted mid-mission, it hears the beats and knows no goal: nav2 may still have it."""
    client, bridge = live
    bridge.goal = {**AT, "state": "active"}
    _beat(client, OLD)
    assert [_release(client)["retired"] for _ in range(2)] == [False, False]
    r = client.post("/world/goal", json=AT, headers=OLD).json()
    assert r["reason"] == "mission_ended", r    # the id is retired all the same


def test_a_goal_with_no_clear_answer_and_no_lease_is_left_to_the_brains_cancel(live):  # noqa: F811
    """Goal 1 taken, ended by a person's press; goal 2, at the same place, taken by the bridge
    with its post timed out. No lease covers goal 2: the release must not call off the cancel."""
    client, bridge = live
    running = [True]
    gate = _GatedNavigator(RemoteNavigator("http://robot.test", client=client), lambda: running[0])
    assert gate.set_goal(**AT)["accepted"] is True
    place = dict(bridge.goal)
    client.post("/action", json={"action": "LEFT"}, headers=PERSON)
    assert _until(lambda: not _active(bridge)), "the press did not end goal 1"
    time.sleep(LEASE_S + 0.4)                   # the person's claim, and the loop's settle
    bridge.refuse_post = "transport"
    assert gate.set_goal(**AT)["accepted"] is False
    bridge.goal = {**place, "state": "active"}  # the bridge has it all the same
    assert _driven(client, bridge)
    running[0] = False
    gate.end()
    assert _until(lambda: not _active(bridge)), "nav2 drives goal 2 on"


def test_a_release_that_ended_the_goal_needs_no_cancel_after_an_unclear_post(live):  # noqa: F811
    """Goal 1 is live with its lease; goal 2's post times out. The release ends what is live."""
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    bridge.refuse_post = "transport"
    assert client.post("/world/goal", json=AT, headers=OLD).json()["accepted"] is False
    assert [_release(client)["retired"] for _ in range(2)] == [True, True]
    assert _until(lambda: not _active(bridge))


def test_no_clear_answer_under_a_settling_loop_still_ends_the_goal(live):  # noqa: F811
    """An earlier goal's ending loop has seen it over and only waits out its hold: it reads
    no goal again, so the release's post needs a loop of its own."""
    client, bridge = live
    _goal(client, bridge, {"x-driver": "ros"})
    client.post("/stop", headers={"x-driver": "ros"})
    assert _until(lambda: not _active(bridge))
    time.sleep(0.25)                            # the loop's next read: over, and settling
    _beat(client, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    _release(client)
    time.sleep(0.8)                             # past the settle
    bridge.goal, bridge.refuse_post = {**AT, "state": "active"}, "transport"
    let_go()
    assert _until(lambda: not _active(bridge)), "the orphan goal drove on"
    assert not _driven(client, bridge)


def test_a_persons_verb_gives_the_releases_hold_back(ros_goals):  # noqa: F811
    """Under `drive: ros` a verb lifts the hold for its own twists, then it returns."""
    stack, bridge = ros_goals
    _beat(stack.client, OLD)
    let_go = _post_in_flight(stack.client, bridge, OLD)
    try:
        _release(stack.client)
        r = stack.act("LEFT", angle=20)
        assert r["executed"] is True, r
        assert _nav2_for(stack, 0.4) == 0.0, "nav2 drives the ended mission's goal again"
    finally:
        let_go()


# ---------- bar 10: a brain that fell silent with its goal on the way ----------


def test_a_silent_brains_goal_is_a_lapse_as_it_lands(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    time.sleep(LEASE_S + 0.2)
    let_go()
    held = _watch(client, bridge, 2.0)
    assert held is not None, "a dead brain's goal drove on"
    assert _until(lambda: not _active(bridge))
    assert _lease(client)["lapses"] == 1 and _latch(client) == {"by": "brain", "lapsed": True}


def test_a_silent_brains_goal_is_a_lapse_before_the_bridge(live):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    time.sleep(LEASE_S + 0.2)
    r = client.post("/world/goal", json=AT, headers=OLD).json()
    assert r["accepted"] is False and r["reason"] == AUTONOMY_LAPSED, r
    assert not bridge.posted and _lease(client)["lapses"] == 1
    assert _latch(client) == {"by": "brain", "lapsed": True}


# ---------- the brain ----------


class Server:
    """A scripted robot server: `release` answers the DELETE, one entry a try."""

    def __init__(self, release=(), beat=200):
        self.calls, self.release, self.beat = [], list(release), beat
        self.goal = {"state": "active", "x_m": 1.0, "y_m": 2.0}

    def __call__(self, request):
        call = f"{request.method} {request.url.path}"
        self.calls.append(call)
        if call == "DELETE /autonomy/heartbeat":
            a = self.release.pop(0) if self.release else {"released": True, "retired": True}
            if a is None:
                raise httpx.ReadTimeout("lost", request=request)
            return httpx.Response(200, json=a)
        if call == "POST /autonomy/heartbeat":
            return httpx.Response(self.beat, json={})
        if call == "GET /world/goal":
            return httpx.Response(200, json={"goal": self.goal})
        return httpx.Response(200, json={"accepted": True, "goal_id": "g", "leased": True,
                                         "cancelled": True})

    def ended(self):
        return [c for c in self.calls if c != "POST /autonomy/heartbeat"]


def _gate(server):
    running = [True]
    nav = RemoteNavigator("http://robot", client=httpx.Client(
        base_url="http://robot", transport=httpx.MockTransport(server)))
    return _GatedNavigator(nav, lambda: running[0]), running


def test_the_end_releases_first_and_sends_no_cancel_once_retired():
    server = Server()
    gate, running = _gate(server)
    gate.set_goal(1.0, 2.0)
    running[0] = False
    gate.end()
    assert server.ended() == ["POST /world/goal", "DELETE /autonomy/heartbeat", "DELETE /world/keepout"]
    snap = gate.cancels_snapshot()
    assert snap["goal_end_done"] is True
    (n, gid, _t, taken), = snap["cancels"]      # 3.136.B: the release is what ended it
    assert (n, gid, taken) == (1, "g", True)


def test_an_older_robot_server_still_gets_the_cancel():
    server = Server(release=[{"released": True}])
    gate, running = _gate(server)
    gate.set_goal(1.0, 2.0)
    running[0] = False
    gate.end()
    assert server.ended()[1:] == ["DELETE /autonomy/heartbeat", "GET /world/goal",
                                  "DELETE /world/goal", "DELETE /world/keepout"]


def test_a_robot_server_with_no_lease_at_all_still_takes_goals():
    """Older than 3.145: its 404 ends the beats, not the goals."""
    server = Server(beat=404)
    gate, _running = _gate(server)
    assert gate.set_goal(1.0, 2.0)["accepted"] is True
    assert gate.set_goal(1.0, 2.0)["accepted"] is True


def test_a_release_whose_answer_was_lost_is_repeated_and_still_spares_the_cancel():
    """The first was handled, so the second frees no lease: `retired` is what counts."""
    server = Server(release=[None, {"released": False, "retired": True}])
    gate, running = _gate(server)
    gate.set_goal(1.0, 2.0)
    running[0] = False
    gate.end()
    assert server.ended().count("DELETE /autonomy/heartbeat") == 2
    assert "DELETE /world/goal" not in server.calls


def test_a_release_that_got_no_answer_is_logged_and_the_cancel_goes(caplog):
    server = Server(release=[None] * 3)
    gate, running = _gate(server)
    gate.set_goal(1.0, 2.0)
    running[0] = False
    with caplog.at_level(logging.WARNING):
        t = time.monotonic()
        gate.end()
        took = time.monotonic() - t
    assert server.ended().count("DELETE /autonomy/heartbeat") == 3
    assert "DELETE /world/goal" in server.calls and "was not answered in 3 tries" in caplog.text
    assert took < LEASE_S


def test_a_goal_answered_after_the_end_sends_no_cancel():
    """`set_goal()`'s own late cancel: the next mission's goal can stand at that place by then."""
    server = Server()
    gate, running = _gate(server)
    entered, release = threading.Event(), threading.Event()
    inner = gate._nav._send_goal

    def slow(x, y):
        got = inner(x, y)
        entered.set()
        release.wait(5)
        return got
    gate._nav._send_goal = slow
    t = threading.Thread(target=gate.set_goal, args=(1.0, 2.0), daemon=True)
    t.start()
    assert entered.wait(5)
    running[0] = False
    gate.end()
    release.set()
    t.join(5)
    assert not t.is_alive() and gate.done.is_set()
    assert "GET /world/goal" not in server.calls and "DELETE /world/goal" not in server.calls
    assert server.calls.count("DELETE /autonomy/heartbeat") == 1


def test_no_goal_is_sent_once_the_navigator_is_released():
    server = Server()
    nav = _gate(server)[0]._nav
    nav.stop_heartbeat()
    assert nav.set_goal(1.0, 2.0) == {"accepted": False, "reason": "mission_ended"}
    assert server.calls == []
