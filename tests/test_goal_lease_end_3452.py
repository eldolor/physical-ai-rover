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

import json
import logging
import threading
import time

import httpx
import pytest

from control import health, remote_navigator
from control.mission_runner import _GatedNavigator
from control.remote_navigator import RemoteNavigator
from robot import server
from robot.interface import AUTONOMY_LAPSED
from tests import test_person_stop as person_stop
from tests import test_refused_goal_hold as refused_goals
from tests.test_battery_ladder import RESERVE, Pack
from tests.test_goal_lease import (LEASE_S, _active, _beat, _goal, _lease, _watch,  # noqa: F401
                                   live)
from tests.test_person_stop import _nav2, _nav2_for, ros_goals  # noqa: F401


class NamingBridge(refused_goals.RefusingBridge):
    """3.452.B: the bridge, naming its goals with `names` (as the real one since 3.136.G).
    `refuse_post = "lost"` is a post with no clear answer; `also_takes` says it took the goal."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.names, self.n, self.also_takes = False, 0, False
        self.get_status = None          # a (status, body) for GET and DELETE /goal
        self.pose_lost = False

    def handler(self, request):
        path, method = request.url.path, request.method
        if path == "/slam/pose" and self.pose_lost:
            raise httpx.ReadTimeout("no answer", request=request)
        if path == "/goal" and method in ("GET", "DELETE") and self.get_status is not None:
            return httpx.Response(self.get_status[0], json=self.get_status[1])
        if path == "/goal" and method == "POST":
            self.post_entered.set()
            if self.post_gate is not None:
                self.post_gate.wait(5.0)
            if self.refuse_post == "lost":
                if self.also_takes:
                    self.lands(json.loads(request.content))
                raise httpx.ReadTimeout("no answer", request=request)
        reply = super().handler(request)
        if path == "/goal" and method == "POST" and self.names and reply.status_code == 200:
            self.n += 1
            self.goal["goal_id"] = f"g{self.n}"
            return httpx.Response(200, json={**reply.json(), "goal_id": f"g{self.n}"})
        return reply

    def lands(self, body=None):
        """A goal whose sender was never told, in the bridge's own frame."""
        self.n += 1
        self.goal_session = self.session
        self.goal = {**(body or {"x_m": 0.5, "y_m": 0.5}), "yaw_rad": 0.0, "state": "active",
                     **({"goal_id": f"g{self.n}"} if self.names else {})}


@pytest.fixture(autouse=True)
def _naming_bridge(monkeypatch):
    monkeypatch.setattr(refused_goals, "RefusingBridge", NamingBridge)
    monkeypatch.setattr(person_stop, "RefusingBridge", NamingBridge)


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


def _held(client):
    return client.get("/health").json()["nav2_hold"]["held"]


def _check(monkeypatch, client):
    """`control/health.py`'s report of this robot server."""
    monkeypatch.setattr(health, "_get", lambda *a, **k: client.get("/health").json())
    return health.check_robot("http://stub")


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
def two_goals(live, request):  # noqa: F811
    """A person's goal live, their claim lapsed; then the brain's first goal post, held
    inside the bridge. `let_go(refuse)` ends the post. With the parameter True the bridge
    names its goals."""
    client, bridge = live
    bridge.names = getattr(request, "param", False)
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
        assert let_go("lost")["accepted"] is False
    assert not _driven(client, bridge)
    assert _until(lambda: not _active(bridge)), "a goal the bridge may have was left live"
    assert "whoever sent it" in caplog.text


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


named = pytest.mark.parametrize("two_goals", [True], indirect=True, ids=["named"])


@named
def test_after_a_post_that_raised_a_release_holds_nothing(two_goals):
    """M146. 3.452.B's loop holds nav2 until its first read shows the person's goal."""
    client, bridge, let_go = two_goals
    let_go("lost")
    assert _until(lambda: not _held(client))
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


def test_a_goal_with_no_clear_answer_and_no_lease_is_ended_by_the_server(live):  # noqa: F811
    """Goal 1 taken, ended by a person's press; goal 2, at the same place, taken by the bridge
    with its post timed out. No lease covers goal 2: the server ends it with the mission still
    running (3.452.B; it was left to the brain's cancel at the mission's end)."""
    client, bridge = live
    running = [True]
    gate = _GatedNavigator(RemoteNavigator("http://robot.test", client=client), lambda: running[0])
    assert gate.set_goal(**AT)["accepted"] is True
    client.post("/action", json={"action": "LEFT"}, headers=PERSON)
    assert _until(lambda: not _active(bridge)), "the press did not end goal 1"
    time.sleep(LEASE_S + 0.4)                   # the person's claim, and the loop's settle
    bridge.refuse_post, bridge.also_takes = "lost", True
    try:
        assert gate.set_goal(**AT)["accepted"] is False
        assert not _driven(client, bridge)
        assert _until(lambda: not _active(bridge)), "nav2 drives goal 2 on"
    finally:
        running[0] = False
        gate.end()


def test_a_release_that_ended_the_goal_needs_no_cancel_after_an_unclear_post(live):  # noqa: F811
    """Goal 1 is live with its lease; goal 2's post times out. The release ends what is live."""
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    bridge.refuse_post = "lost"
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
    bridge.goal, bridge.refuse_post = {**AT, "state": "active"}, "lost"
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


# ---------- 3.452.B (M152): a goal post with no clear answer ----------


def _post(client, headers=OLD):
    return client.post("/world/goal", json=AT, headers=headers).json()


def _lost(client, bridge, headers=OLD, takes=False):
    """A goal post that gets no clear answer; `takes`: the bridge has the goal all the same."""
    bridge.refuse_post, bridge.also_takes = "lost", takes
    r = _post(client, headers)
    assert r["accepted"] is False and r["reason"] == "ros_unavailable", r
    bridge.refuse_post = None


@pytest.fixture
def persons(live):  # noqa: F811
    """A person's goal live at a bridge that names its goals, their claim lapsed."""
    client, bridge = live
    bridge.names = True
    _goal(client, bridge, PERSON)
    time.sleep(LEASE_S + 0.2)
    yield client, bridge
    bridge.get_status, bridge.cancel_fails = None, False


@pytest.fixture
def beating(live):  # noqa: F811
    """`beating(headers)`: that brain's beats, until the test is over."""
    client, _ = live
    over, threads = threading.Event(), []

    def start(headers):
        def beats():
            while not over.wait(0.2):
                _beat(client, headers)
        _beat(client, headers)
        threads.append(threading.Thread(target=beats, daemon=True))
        threads[-1].start()
    start.over = over
    yield start
    over.set()
    for t in threads:
        t.join(5)


@pytest.mark.parametrize("names", [True, False], ids=["named", "nameless"])
def test_an_orphan_is_ended_with_no_release(live, names):  # noqa: F811
    client, bridge = live
    bridge.names = names
    _beat(client, OLD)
    _lost(client, bridge, takes=True)
    assert not _driven(client, bridge), "nav2 drives a goal its sender was told was refused"
    assert _until(lambda: not _active(bridge)), "the orphan was left live"
    assert _until(lambda: not _held(client)), "the hold has no end"
    assert _lease(client)["lapses"] == 0 and _latch(client) is None


def test_an_orphan_that_replaced_a_persons_goal_is_ended(persons):
    client, bridge = persons
    _lost(client, bridge, takes=True)
    assert not _driven(client, bridge)
    assert _until(lambda: not _active(bridge)), "the orphan was taken for the person's goal"


@pytest.mark.parametrize("over", ["nothing", "a person's goal"])
def test_a_goal_that_lands_late_is_ended(live, over):  # noqa: F811
    client, bridge = live
    bridge.names = True
    if over != "nothing":
        _goal(client, bridge, PERSON)
        time.sleep(LEASE_S + 0.2)
    _lost(client, bridge)
    time.sleep(0.9)                             # past the 0.6 s settle of a loop that saw it over
    assert (over == "nothing") == _held(client)
    bridge.lands()
    assert _until(lambda: not _active(bridge), 1.0), "it landed after the loop was gone"
    assert _until(lambda: not _held(client)), "the hold has no end"


def test_a_goal_that_lands_late_after_its_leased_missions_release_is_ended(live):  # noqa: F811
    """Goal 1 is live with its lease; the mission ends with goal 2's post out, and it lands
    after the release's loop has seen goal 1 over."""
    client, bridge = live
    bridge.names = True
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    _release(client)
    bridge.refuse_post = "lost"
    let_go()
    assert _until(lambda: not _active(bridge))
    time.sleep(0.9)
    bridge.lands()
    assert _until(lambda: not _active(bridge), 1.0), "the release's loop had stopped looking"


@pytest.mark.parametrize("mission", ["running", "ended"])
@named
def test_a_persons_known_goal_survives_an_unclear_post(two_goals, mission):
    client, bridge, let_go = two_goals
    if mission == "ended":
        _release(client)
        assert not _driven(client, bridge)
    let_go("lost")
    assert _until(lambda: not _held(client), 1.0), "the person's goal stands still"
    assert _watch(client, bridge, 2.0) is None and _active(bridge), "the person's goal was ended"
    assert bridge.cancelled == 0 and _lease(client)["lapses"] == 0


ERROR = {"error": "nav2 is not active", "hold": "nav2_starting", "fault": None}
NOT_TAKEN = {"pose": "pose", "refused connection": "transport", "409": REFUSED, "401": (401, {"error": "secret"}),
             "404": (404, {"error": "no such route"}), "503": (503, ERROR)}
OPEN = {"lost": "lost", "page": "html", "302": (302, {}), "403": (403, {"error": "no"}), "500": (500, ERROR),
        "502": (502, {}), "504": (504, ERROR), "503 of a proxy": (503, {"message": "x"}), "503 list": (503, ["error"])}


@pytest.mark.parametrize("answer", [*NOT_TAKEN, *OPEN])
def test_the_table_of_answers(live, answer):  # noqa: F811
    """A bridge that names no goals: a person's live goal is lost to an open answer alone."""
    client, bridge = live
    _goal(client, bridge, PERSON)
    time.sleep(LEASE_S + 0.2)
    how = {**NOT_TAKEN, **OPEN}[answer]
    bridge.pose_lost, bridge.refuse_post = how == "pose", None if how == "pose" else how
    assert _post(client).get("accepted") is not True
    if answer in NOT_TAKEN:
        assert not _held(client) and _driven(client, bridge)
        time.sleep(0.6)
        assert _active(bridge) and bridge.cancelled == 0, "a plain refusal cost a person their goal"
    else:
        assert not _driven(client, bridge)
        assert _until(lambda: not _active(bridge)), "it may have been the brain's"


def test_an_error_that_names_no_request_is_open():
    assert server.goal_never_taken(httpx.ReadTimeout("x")) is False
    assert server.goal_never_taken(None) is False


def test_a_persons_stop_during_the_loop_is_a_stop(persons):
    client, bridge = persons
    bridge.get_status = (403, {})               # the loop cannot read
    _lost(client, bridge)
    mark = client.post("/stop", headers=PERSON).json()["stop_mark"]
    bridge.get_status = None
    assert _until(lambda: not _active(bridge)), "the Stop spared the known goal"
    h = client.get("/health").json()
    assert h["autonomy_latch"] == {"by": "twin-dpad", "lapsed": False} and h["stop_mark"] == mark


def test_a_persons_new_goal_during_the_loop_is_driven(live):  # noqa: F811
    client, bridge = live
    bridge.names = True
    _lost(client, bridge, takes=True)
    _goal(client, bridge, PERSON)
    cancelled = bridge.cancelled
    time.sleep(LEASE_S + 0.2)
    assert _watch(client, bridge, 1.5) is None and _active(bridge), "the loop took the new goal"
    assert bridge.cancelled == cancelled and not _held(client)


def test_a_dpad_drives_during_the_loop(live):  # noqa: F811
    client, bridge = live
    bridge.cancel_fails = True
    _lost(client, bridge, takes=True)
    got = client.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0}, headers=PERSON).json()
    assert _held(client) and got["executed"] is True and got["applied"]["right_rad_s"] > 0.0, got
    bridge.cancel_fails = False


@pytest.mark.parametrize("sender", [OLD, NEW], ids=["its own", "another navigator's"])
def test_a_leased_goal_keeps_its_lease_after_an_unclear_post(live, beating, sender):  # noqa: F811
    client, bridge = live
    bridge.names = True
    beating(OLD)
    _goal(client, bridge, OLD)
    _lost(client, bridge, sender)
    assert _watch(client, bridge, 1.0) is None and _active(bridge), "a leased goal was held or ended"
    assert _lease(client)["owner"] == "brain" and bridge.cancelled == 0
    beating.over.set()
    assert _until(lambda: _lease(client)["lapses"] == 1), "the lease was dropped"
    assert _until(lambda: not _active(bridge))


def test_a_goal_whose_beats_were_never_heard_is_left_by_its_own_unclear_post(live):  # noqa: F811
    client, bridge = live
    _goal(client, bridge, OLD)
    _lost(client, bridge)
    assert _lease(client)["owner"] is None
    assert _watch(client, bridge, 1.0) is None and _active(bridge), "a mission's own goal was ended"
    _release(client)
    assert _until(lambda: not _active(bridge))


def test_an_unclear_post_under_a_settling_loop_needs_no_release(live):  # noqa: F811
    client, bridge = live
    bridge.names = True
    _goal(client, bridge, {"x-driver": "ros"})
    client.post("/stop", headers={"x-driver": "ros"})
    assert _until(lambda: not _active(bridge))
    time.sleep(0.5)                             # the loop's next read: over, and settling
    _lost(client, bridge)
    time.sleep(1.3)                             # past 1.5 s of that loop, not of a new one
    bridge.lands()
    assert _until(lambda: not _active(bridge), 1.0), "the settling loop looked no more"


@pytest.mark.parametrize("known", [False, True], ids=["no goal", "a person's goal"])
def test_a_verb_during_the_loop_leaves_nothing_held(ros_goals, known):  # noqa: F811
    stack, bridge = ros_goals
    bridge.names = True
    if known:
        _goal(stack.client, bridge, {"x-driver": "ros"})
    _lost(stack.client, bridge)
    if known:                                   # the spared goal arrives, and the brain turns
        assert _until(lambda: not _held(stack.client))
        bridge.goal = None
        r = stack.client.post("/action", json={"action": "LEFT", "angle": 5}, headers=OLD).json()
        assert r["executed"] is True, r
        assert not _held(stack.client), "the verb's end set the hold again"
    else:
        time.sleep(0.4)                         # past the first read
        assert stack.act("LEFT", angle=20)["executed"] is True
    assert _until(lambda: not _held(stack.client), 2.5), "the verb's end left the hold behind"
    time.sleep(0.5)
    assert not _held(stack.client)


def test_a_verb_already_turning_as_the_post_fails_turns_on(ros_goals):  # noqa: F811
    """Review: a person began to turn with the brain's post still out at the bridge."""
    stack, bridge = ros_goals
    let_go = _post_in_flight(stack.client, bridge, OLD)
    bridge.cancel_fails, bridge.refuse_post, bridge.also_takes = True, "lost", True
    threading.Timer(0.3, let_go).start()
    r = stack.act("LEFT", angle=45)
    assert r["executed"] is True and abs(r["result"]["turned_deg"]) > 30, r
    assert not bridge.post_gate.is_set() or _held(stack.client), "nav2 may drive the orphan after the turn"
    bridge.cancel_fails = False
    assert _until(lambda: not _active(bridge) and not _held(stack.client), 4.0)


def test_a_shutdown_during_the_loop_ends_the_spared_goal(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    client, bridge = refused_goals._server_over(monkeypatch, None)
    bridge.names = True
    with client:
        _goal(client, bridge, PERSON)
        time.sleep(LEASE_S + 0.2)
        bridge.get_gate = threading.Event()     # the loop is at its first read
        _lost(client, bridge)
        assert bridge.get_entered.wait(2)
        threading.Timer(0.3, bridge.get_gate.set).start()
    assert not _active(bridge), "the shutdown took a spared goal for an ended one"


@pytest.mark.parametrize("how", ["reads fail", "reads fail, a goal known", "landed late"])
def test_a_shutdown_waits_for_a_loop_that_still_ends_a_goal(monkeypatch, how):
    """Review: the loop with nobody's goal to spare was not waited for; nor one that had
    seen "no goal" before the goal landed."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    client, bridge = refused_goals._server_over(monkeypatch, None)
    bridge.names = True
    with client:
        if "known" in how:
            _goal(client, bridge, PERSON)
            time.sleep(LEASE_S + 0.2)
        if how == "landed late":
            _lost(client, bridge)
            time.sleep(0.5)
            bridge.cancel_delay_s = 0.7
            bridge.lands()
            time.sleep(0.35)                    # its cancel is on the way
        else:
            bridge.get_status = (502, {})
            _lost(client, bridge, takes=True)
            threading.Timer(0.4, lambda: setattr(bridge, "get_status", None)).start()
    assert not _active(bridge), "the server went down before the goal was ended"


def test_a_post_out_at_its_release_is_not_left_to_anothers_lease(live, beating):  # noqa: F811
    """Review: another navigator's goal is leased; this one's mission ends with its first post
    out, the bridge takes it and does not answer. Its sender sends no cancel: ended, as M146."""
    client, bridge = live
    bridge.names = True
    beating(NEW)
    _goal(client, bridge, NEW)
    _beat(client, OLD)
    let_go = _post_in_flight(client, bridge, OLD)
    _release(client)
    bridge.refuse_post, bridge.also_takes = "lost", True
    let_go()
    assert not _driven(client, bridge)
    assert _until(lambda: not _active(bridge)), "the ended mission's goal drives on"


def test_after_an_unclear_post_the_brain_is_told_to_cancel(live):  # noqa: F811
    """This server took a goal of that id, and then one whose fate it does not know."""
    client, bridge = live
    _goal(client, bridge, OLD)
    client.post("/action", json={"action": "LEFT"}, headers=PERSON)
    assert _until(lambda: not _active(bridge))
    time.sleep(LEASE_S + 0.4)
    _lost(client, bridge)
    assert _release(client)["retired"] is False


def test_a_goal_taken_without_an_id_forgets_the_last_one(live):  # noqa: F811
    client, bridge = live
    bridge.names = True
    _goal(client, bridge, PERSON)
    bridge.names = False
    _goal(client, bridge, PERSON)
    time.sleep(LEASE_S + 0.2)
    bridge.goal["goal_id"] = "g1"
    _lost(client, bridge)
    assert _until(lambda: not _active(bridge)), "an id the server had no right to trust was spared"


ENDS = {
    "a Stop": lambda c: c.post("/stop", headers={"x-driver": "ros-script"}),
    "a person's move": lambda c: c.post("/action", json={"action": "LEFT"}, headers=PERSON),
    "a person's wheels": lambda c: c.post("/wheels", json={"left_rad_s": -1.0, "right_rad_s": 1.0}, headers=PERSON),
    "a release": _release,
    "a lapse": lambda c: _until(lambda: _lease(c)["lapses"] == 1),
    "a cancel": lambda c: c.delete("/world/goal", headers=OLD),
}


@pytest.mark.parametrize("end", list(ENDS))
def test_a_goal_that_was_ended_is_never_spared(live, end):  # noqa: F811
    """Condition 1. The bridge is slow to say so: it reads "no goal" once, then the goal again."""
    client, bridge = live
    bridge.names = True
    if end != "a cancel":                       # its goal has no lease, whose lapse would clear the id too
        _beat(client, OLD)
    _goal(client, bridge, OLD)
    goal = dict(bridge.goal)
    ENDS[end](client)
    assert _until(lambda: not _active(bridge))
    time.sleep(LEASE_S + 0.9)                   # the loop is over, and a person's claim
    mark = client.get("/health").json()["stop_mark"]
    assert client.post("/autonomy/resume", json={"mark": mark}, headers=NEW).json()["mission_id"] is not None
    _beat(client, NEW)
    bridge.goal = goal
    _lost(client, bridge, NEW)
    assert _until(lambda: not _active(bridge)), "an ended goal was spared"


def test_a_goal_that_the_reserve_ended_is_never_spared(live):  # noqa: F811
    """Condition 1, the battery's Reserve. It takes no goal afterwards, so the post with no
    clear answer is the one that was out as the Reserve began."""
    client, bridge = live
    bridge.names = True
    bat = client.app.state.battery
    body = bat["robot"]
    body.battery = Pack(12.0)
    _goal(client, bridge, PERSON)
    time.sleep(LEASE_S + 0.2)
    let_go = _post_in_flight(client, bridge, OLD)
    for v in (10.15, 10.14):
        body.battery.v = v
        body.pass_time(0.6)
        bat["poll"](force=True)
    assert bat["ladder"].level == RESERVE
    assert client.get("/health").json()["nav2_hold"]["why"] == "battery"
    bridge.refuse_post = "lost"
    assert let_go()["accepted"] is False
    assert _until(lambda: not _active(bridge)), "the Reserve's loop spared a goal"


def test_a_known_goal_canceled_during_the_loop_is_not_spared(persons):
    """Review. The cancel does not reach the bridge: the loop goes on where it failed."""
    client, bridge = persons
    _lost(client, bridge)
    assert _until(lambda: not _held(client))
    bridge.cancel_fails = True
    client.delete("/world/goal", headers=PERSON)
    bridge.cancel_fails = False
    assert _until(lambda: not _active(bridge), 1.2), "a canceled goal was spared"


def test_nothing_is_spared_while_a_releases_loop_is_at_work(live):  # noqa: F811
    """Condition 1, as session management put it: the known goal is a mission's."""
    client, bridge = live
    bridge.names, bridge.cancel_fails = True, True
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    _release(client)
    _beat(client, NEW)
    _lost(client, bridge, NEW)
    time.sleep(0.6)
    assert _active(bridge) and not _driven(client, bridge), "the ended mission's goal was spared"
    bridge.cancel_fails = False
    assert _until(lambda: not _active(bridge))


def test_a_hold_with_no_end_can_be_read_on_health(live, monkeypatch):  # noqa: F811
    """Condition 2: every goal route answers 403 from the unclear post on."""
    client, bridge = live
    assert client.get("/health").json()["nav2_hold"] == {"held": False, "why": None, "held_s": None}
    bridge.refuse_post = bridge.get_status = (403, {"error": "no"})
    before = _check(monkeypatch, client)
    _post(client)
    time.sleep(2.0)                             # past every settle
    first = client.get("/health").json()["nav2_hold"]
    assert first["held"] is True and first["why"] == "unclear" and first["held_s"] >= 1.9, first
    time.sleep(0.4)
    after = _check(monkeypatch, client)
    assert after["description"]["nav2_hold"]["held_s"] > first["held_s"], after
    assert (after["status"], after["problems"]) == (before["status"], before["problems"])
    bridge.refuse_post = bridge.get_status = None
    assert _until(lambda: not _held(client))


@pytest.mark.parametrize("why, end", [("stop", "a Stop"), ("move", "a person's move"), ("release", "a release"),
                                      ("lapse", "a lapse")])
def test_health_says_what_holds_nav2(live, why, end):  # noqa: F811
    client, bridge = live
    _beat(client, OLD)
    _goal(client, bridge, OLD)
    bridge.cancel_fails = True
    ENDS[end](client)
    hold = client.get("/health").json()["nav2_hold"]
    assert hold["held"] is True and hold["why"] == why, hold
    bridge.cancel_fails = False


def test_a_lapse_found_in_the_goal_route_is_named_on_health(live):  # noqa: F811
    """`dev` does this already (the section's item 2): pinned, so that it stays true."""
    client, _ = live
    _beat(client, OLD)
    time.sleep(LEASE_S + 0.2)
    assert _post(client)["reason"] == AUTONOMY_LAPSED
    h = client.get("/health").json()
    # Not `last_refusal`: the watchdog's next poll, 0.1 s on, may write its own there.
    assert h["refusal_counts"][AUTONOMY_LAPSED] == 1, h
    assert h["last_stop_reason"]["reason"] == AUTONOMY_LAPSED and _lease(client)["lapses"] == 1, h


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
