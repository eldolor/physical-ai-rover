# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.335.C bar 5: a person's `/wheels` ends a nav2 goal, as a person's
`/action` has since 3.97 (the user, 2026-10-24: a person's move ends a goal
under every drive, so the robot never sets off on its own once they let
go). 3.219's held press and 3.335.C's joystick drive through `/wheels`, and
until 3.335.C that route never started 3.97's goal end: under
`drive: direct` a held press won while it ran, then nav2 drove on once the
person's authority lapsed.

In process, against tests/test_ros_goals.py's fake bridge, as
tests/test_person_verb_ends_goal.py does for `/action`."""

import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import robot.server as server
from config.schema import load as load_robot_config
from robot.ros_drive import STOP_HOLD_S
from robot.safety import SafetyController
from robot.interface import WheelFeedbackLost
from tests.test_ros_goals import GoalBridge, world_with
from tests.test_ros_world import FakeTruth

FORWARD = {"left_rad_s": 3.0, "right_rad_s": 3.0}
ZERO = {"left_rad_s": 0.0, "right_rad_s": 0.0}


class CountingBridge(GoalBridge):
    """GoalBridge that counts the goal reads (`GET /goal`). The goal-ending
    loop's own reads (its thread, `stop-end-goal`) are passed through
    uncounted, undelayed and unfailed: the counts are the requests'."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.goal_reads = 0
        self.fail_reads = 0          # the next N goal reads answer 500
        self.read_delay_s = 0.0      # a slow (hung) bridge
        # 3.433: an Event the next goal read waits on, once, after it has
        # taken its answer; `read_out` is set while that read is out. A test
        # can then act during a read without racing a clock against it.
        self.hold_read = None
        self.read_out = threading.Event()
        self._hold_lock = threading.Lock()

    def handler(self, request):
        if (request.url.path == "/goal" and request.method == "GET"
                and threading.current_thread().name != "stop-end-goal"):
            self.goal_reads += 1
            if self.fail_reads > 0:
                self.fail_reads -= 1
                answer = httpx.Response(500, json={"detail": "bridge hiccup (test)"})
            else:
                answer = super().handler(request)      # what nav2 held when the read arrived
            with self._hold_lock:
                hold, self.hold_read = self.hold_read, None
            if hold is not None:
                self.read_out.set()
                assert hold.wait(10.0), "the test never let the held read go"
            if self.read_delay_s:
                time.sleep(self.read_delay_s)
            return answer
        return super().handler(request)


@pytest.fixture
def served(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    truth = FakeTruth(1.0, 1.0, 90.0)
    bridge = CountingBridge(start_truth={k: truth.pose[k] for k in ("x_m", "y_m", "heading_deg")})
    world, _ = world_with(truth=truth, bridge=bridge)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    client = TestClient(server.create_app())

    def nav2_tick():
        """What nav2 does each period: drive while it holds an active goal."""
        if bridge.goal and bridge.goal.get("state") == "active":
            client.post("/wheels", json=FORWARD, headers={"x-driver": "ros"})

    def wheel_speeds():
        w = client.get("/wheels").json()
        return w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]

    return client, bridge, nav2_tick, wheel_speeds


def _wait(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        time.sleep(0.01)
    return cond()


def _lapse():
    """Past the person's authority (watchdog_timeout_s, 1.0 s by default)
    and 3.84's hold, so nav2 would drive again if its goal were alive."""
    time.sleep(max(STOP_HOLD_S, 1.0) + 0.2)


@pytest.mark.parametrize("driver", ["twin-dpad", "teleop-operator", ""])
def test_a_persons_wheels_end_the_goal(served, driver):
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    nav2_tick()
    assert wheel_speeds() != (0.0, 0.0), "the fake nav2 never drove -- the test proves nothing"
    headers = {"x-driver": driver} if driver else {}
    r = client.post("/wheels", json=FORWARD, headers=headers).json()
    assert r.get("executed"), r
    client.post("/wheels", json=ZERO, headers=headers)            # the release
    assert _wait(lambda: bridge.goal is None), "the goal outlived a person's held drive"
    _lapse()
    nav2_tick()
    assert wheel_speeds() == (0.0, 0.0), "nav2 drove on after the person let go"


@pytest.mark.parametrize("driver", ["brain", "ros"])
def test_an_autonomous_drivers_wheels_leave_the_goal(served, driver):
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    client.post("/wheels", json=FORWARD, headers={"x-driver": driver})
    time.sleep(0.3)
    assert bridge.goal is not None and bridge.goal["state"] == "active"


def test_a_persons_zero_leaves_the_goal(served):
    """A zero is not driving (it never takes authority): no take-over."""
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    time.sleep(0.3)
    assert bridge.goal is not None and bridge.goal["state"] == "active"


def test_a_refused_press_still_ends_the_goal(served, monkeypatch):
    """3.97: any move counts, even one the safety layer then refuses -- a
    person's press is the take-over. Here the vet refuses every wheel
    command (no wheel feedback, 3.265), and the goal still ends."""
    client, bridge, nav2_tick, wheel_speeds = served

    def no_feedback(self, left, right):
        raise WheelFeedbackLost("no fresh wheel feedback (test)")

    client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0})
    monkeypatch.setattr(SafetyController, "vet_wheel_velocity", no_feedback)
    r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
    assert r.get("executed") is False and r.get("reason") == "no_feedback", r
    assert _wait(lambda: bridge.goal is None), "a refused press left the goal running"


def test_a_stream_reads_the_goal_once(served):
    """The goal read is a bridge request: a held press re-posts every
    250 ms (the joystick up to 10 a second), so a stream on a bridge that
    answers reads it at its start and never again, however long it lasts.
    No goal is running, so no ending loop reads it either."""
    client, bridge, nav2_tick, wheel_speeds = served
    before = bridge.goal_reads
    t0 = time.monotonic()
    for i in range(8):
        speed = 2.0 + 0.05 * i                                     # a joystick's changing command
        r = client.post("/wheels", json={"left_rad_s": speed, "right_rad_s": speed},
                        headers={"x-driver": "twin-dpad"}).json()
        assert r.get("executed"), r
        time.sleep(0.25)
    elapsed = time.monotonic() - t0
    reads = bridge.goal_reads - before
    print(f"\n[3.335.C bar 5] 8 posts over {elapsed:.2f} s: {reads} goal read(s)")
    assert reads == 1, f"{reads} goal reads for one stream"


def test_a_failed_first_read_is_tried_again_within_the_stream(served):
    """Review (code-review): a bridge read that fails answers "no goal". A
    stream must not take that as checked for good: the goal still ends
    while the person keeps driving."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.fail_reads = 1
    end = time.monotonic() + 2.0
    while time.monotonic() < end and bridge.goal is not None:
        client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
        time.sleep(0.25)
    assert bridge.goal is None, "one failed read left the goal running for the whole stream"


def test_a_goal_accepted_mid_stream_is_ended_by_the_next_post(served):
    """Review (code-review): the person holding the robot can send a goal
    (a tap with the other finger); their next non-zero post ends it, as a
    verb after a tap ends the tap's goal (3.97)."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()["executed"]
    time.sleep(0.1)                                                # the stream's first check
    r = client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                    headers={"x-driver": "twin-dpad"}).json()
    assert r["accepted"] is True, r
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None), "a goal sent mid-stream outlived the next post"


def _five_posts_on_a_slow_bridge(client, bridge):
    """One stream of five posts on a 0.4 s bridge: each post's time, the
    goal reads the stream made, and how many gaps between posts the server
    may have taken for a new stream (longer than `watchdog_timeout_s`)."""
    bridge.read_delay_s = 0.4
    before, took, spans = bridge.goal_reads, [], []
    for _ in range(5):
        t0 = time.monotonic()
        r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
        t1 = time.monotonic()
        took.append(t1 - t0)
        spans.append((t0, t1))
        assert r.get("executed"), r
    reads = bridge.goal_reads - before
    # The server's gap between two posts is at most from the earlier post's
    # start to the later one's end: only a gap that long can be a new stream.
    watchdog = load_robot_config(None).safety.watchdog_timeout_s
    new_streams = sum(1 for (a, _), (_, b) in zip(spans, spans[1:]) if b - a > watchdog)
    print(f"\n[3.335.C review] posts on a 0.4 s bridge: {[round(t * 1000) for t in took]} ms, "
          f"{reads} goal read(s), {new_streams} gap(s) over {watchdog} s")
    return took, reads, new_streams


def test_a_slow_bridge_holds_only_the_streams_first_post(served):
    """Review 2: the read stays in the request, as `/action`'s does (a count
    made off the request could refuse the person's own next verb). On a slow
    bridge the stream's first post waits for it; the rest do not.

    3.421: the rest are judged by the read count, not the clock. The posts
    run one after another, so a later post can wait on the bridge only by
    reading it, and the bridge's delay is in the read. A stall longer than
    `watchdog_timeout_s` between two posts starts a new stream, which reads
    again by design (load on the box can make one). The clock bar is the
    `timing` test below."""
    client, bridge, nav2_tick, wheel_speeds = served
    took, reads, new_streams = _five_posts_on_a_slow_bridge(client, bridge)
    assert took[0] >= 0.35, took                                   # the read is in the request
    assert 1 <= reads <= 1 + new_streams, (
        f"{reads} goal reads for one stream on a slow bridge "
        f"({new_streams} gap(s) long enough for a new stream): {took}")


@pytest.mark.timing
def test_a_slow_bridge_leaves_the_streams_later_posts_fast(served):
    """3.421: review 2's clock bar, in `ready`'s serial pass. It failed once
    beside xdist workers (December 24, 2026), then passed 24 of 24 alone."""
    client, bridge, nav2_tick, wheel_speeds = served
    took, reads, new_streams = _five_posts_on_a_slow_bridge(client, bridge)
    assert max(took[1:]) < 0.2, (took, reads)


def test_a_goal_accepted_during_the_streams_read_is_seen_by_the_next_post(served):
    """Review 3: the mark kept is the one from before the read, so a goal
    accepted while the first post's read was out is not stored as seen.

    3.433: the read is held until the goal is in, not timed. A 0.15 s sleep
    against a 0.4 s read failed under load: the first post reached the
    bridge after the sleep, read at once, took the robot, and the goal
    (naming no one, so ranked `ros`) was refused `preempted`, as 3.23
    says it must be while a person drives."""
    client, bridge, nav2_tick, wheel_speeds = served
    release = threading.Event()
    bridge.hold_read = release
    first = threading.Thread(target=lambda: client.post(
        "/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}))
    first.start()
    try:
        assert bridge.read_out.wait(10.0), "the first post never read the bridge"
        r = client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()  # its read: "no goal"
        assert r["accepted"] is True, r
    finally:
        release.set()
        first.join()
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None), "a goal accepted during the read was taken as seen"


def _posts_during_a_slow_read(client, bridge):
    """A goal, a first post whose read takes 0.5 s, and four posts while
    it is out: each of the four's time and the reads they made."""
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.read_delay_s = 0.5
    before = bridge.goal_reads
    first = threading.Thread(target=lambda: client.post(
        "/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}))
    first.start()
    time.sleep(0.1)
    took = []
    for _ in range(4):
        t0 = time.monotonic()
        client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
        took.append(time.monotonic() - t0)
        time.sleep(0.05)
    reads_by_posts = bridge.goal_reads - before      # the first post's read is still out
    first.join()
    bridge.read_delay_s = 0.0
    print(f"\n[3.335.C review 3] posts during a 0.5 s read: {[round(t * 1000) for t in took]} ms, "
          f"{reads_by_posts} read(s)")
    return took, reads_by_posts


def test_posts_during_a_slow_read_do_not_read_again(served):
    """Review 3: one read per driver at a time; the joystick's posts that
    arrive meanwhile go on without a read of their own, and count no stop.

    3.421: judged by the read count; the clock bar is the `timing` test
    below."""
    client, bridge, nav2_tick, wheel_speeds = served
    took, reads_by_posts = _posts_during_a_slow_read(client, bridge)
    assert _wait(lambda: bridge.goal is None)
    assert reads_by_posts == 1, f"{reads_by_posts} reads while the first was out: {took}"


@pytest.mark.timing
def test_posts_during_a_slow_read_are_not_held_by_it(served):
    """3.421: review 3's clock bar, in `ready`'s serial pass."""
    client, bridge, nav2_tick, wheel_speeds = served
    took, reads_by_posts = _posts_during_a_slow_read(client, bridge)
    assert max(took) < 0.3, (took, reads_by_posts)


def test_a_failed_read_is_retried_with_a_growing_wait(served):
    """Review 3: a hung bridge must not stall the drive once a second. A
    failed read is retried after 1 s, then 2 s, 4 s...: over 3.6 s of
    posts, at most 3 reads (at 0, ~1.0 and ~3.0 s)."""
    client, bridge, nav2_tick, wheel_speeds = served
    bridge.fail_reads = 100
    before = bridge.goal_reads
    t0 = time.monotonic()
    while time.monotonic() - t0 < 3.6:
        client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
        time.sleep(0.1)
    reads = bridge.goal_reads - before
    print(f"\n[3.335.C review 3] failed reads over 3.6 s of posts: {reads}")
    assert 2 <= reads <= 3, reads


def test_a_silence_restarts_the_stream(served):
    """Review 3: a person gone quiet past the watchdog (a page backgrounded
    without its zero) starts a new take-over, even for a goal that reached
    nav2 without this server moving `gen`."""
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    _lapse()
    bridge.goal = {"x_m": 1.0, "y_m": 0.0, "state": "active"}      # sent by another path
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None), "the stream did not restart after a silence"


def test_a_new_stream_after_a_release_reads_again(served):
    """A release ends the stream: the next press is a new take-over, and a
    goal sent in between is ended by it."""
    client, bridge, nav2_tick, wheel_speeds = served
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    _lapse()
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
    assert r.get("executed"), r
    assert _wait(lambda: bridge.goal is None), "the second press did not end the goal"


def test_a_post_overtaken_during_its_read_is_dropped(served):
    """Review 4: the post that reads waits on the bridge before
    arbitration. A newer post from the same driver (here the release, which
    a page-hide beacon or a second tab can send past the page's queue) must
    not be undone by it: the older command is dropped, never driven."""
    client, bridge, nav2_tick, wheel_speeds = served
    bridge.read_delay_s = 0.5
    answer = {}
    first = threading.Thread(target=lambda: answer.update(client.post(
        "/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()))
    first.start()
    time.sleep(0.15)
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})   # the release
    first.join()
    assert answer.get("ignored") is True, answer
    assert wheel_speeds() == (0.0, 0.0), "an older post drove after the person let go"


def test_a_new_press_reads_even_during_the_backoff(served):
    """Review 5: one read per press, as `/action` reads once per verb. A
    backoff left by a failed read must not let a later press skip its
    take-over: the goal ends."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.fail_reads = 1
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})   # the read fails
    client.post("/wheels", json=ZERO, headers={"x-driver": "twin-dpad"})
    assert bridge.goal is not None
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})   # a new press
    assert _wait(lambda: bridge.goal is None, 0.5), "a press in the backoff left the goal"


def test_a_goal_accepted_during_the_backoff_is_ended_by_the_next_post(served):
    """Review 5: an accepted goal moves `gen` and is read at the next post
    even while a failed read's backoff is pending (an accepted goal shows
    the bridge answers again)."""
    client, bridge, nav2_tick, wheel_speeds = served
    bridge.fail_reads = 1
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})   # the read fails
    r = client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0},
                    headers={"x-driver": "twin-dpad"}).json()
    assert r["accepted"] is True, r
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None, 0.5), "the backoff hid a goal accepted mid-stream"


def test_the_retry_wait_counts_from_the_reads_end(served):
    """Review 4: a failed read that took longer than the wait (a hung
    bridge's timeout) must not leave the next post due at once."""
    client, bridge, nav2_tick, wheel_speeds = served
    bridge.fail_reads = 100
    bridge.read_delay_s = 1.2                        # longer than the 1 s wait
    before = bridge.goal_reads
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    bridge.read_delay_s = 0.0
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert bridge.goal_reads - before == 1, bridge.goal_reads - before


def _count_loops(monkeypatch):
    """The goal-ending loops started from here on (their thread's name)."""
    loops = []
    real_thread = threading.Thread

    class Counting(real_thread):
        def __init__(self, *a, **kw):
            if kw.get("name") == "stop-end-goal":
                loops.append(time.monotonic())
            super().__init__(*a, **kw)

    monkeypatch.setattr(server.threading, "Thread", Counting)
    return loops, real_thread


def test_a_stop_during_the_read_leaves_one_reread(served, monkeypatch):
    """Review 4, 6 and 8: a Stop counted while the stream's read was out.
    Here nav2 cancels at once, so the Stop's loop sees the goal over during
    the read and only settles; the read's "active" may be the older answer
    or a new goal. 3.454: the post is older than the Stop, so it counts
    nothing and starts no loop, or it could end a goal sent after the Stop.
    Its answer is not used, so the stream's next post reads once more and
    finds no goal; the posts after it neither read nor count."""
    client, bridge, nav2_tick, wheel_speeds = served
    loops, real_thread = _count_loops(monkeypatch)
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.read_delay_s = 0.5
    before = bridge.goal_reads
    first = real_thread(target=lambda: client.post(
        "/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}))
    first.start()
    time.sleep(0.15)
    client.post("/stop", headers={"x-driver": "twin-dpad"})
    first.join()
    bridge.read_delay_s = 0.0
    after_read = len(loops)
    for _ in range(3):
        client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
        time.sleep(0.05)
    assert bridge.goal_reads - before == 2, (
        f"{bridge.goal_reads - before} reads (the overtaken post's, and the next post's)")
    assert after_read == 1, f"{after_read} loops (the Stop's alone)"
    assert len(loops) == after_read, "the stream's later posts started loops"


def test_two_people_driving_do_not_take_turns_ending_one_goal(monkeypatch):
    """Review 6: two person drivers holding presses while nav2 is slow to
    cancel. Each count moves the counters; were a goal found always counted,
    each stream would read and count in turn, restarting the loop at 4-10 Hz.
    The first press counts; the other driver's read finds that loop owning
    the goal and counts nothing."""
    from tests.test_stop_cancels_goal import SlowBridge  # noqa: F401 -- the rig's bridge
    from tests.test_refused_goal_hold import _server_over
    client, bridge = _server_over(monkeypatch, None)
    loops, _ = _count_loops(monkeypatch)
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    bridge.cancel_fails = True                        # nav2 slow to cancel
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.0:
        for driver in ("twin-dpad", "teleop-operator"):
            client.post("/wheels", json=FORWARD, headers={"x-driver": driver})
        time.sleep(0.1)
    bridge.cancel_fails = False
    print(f"\n[3.335.C review 6] loops started by two people over 1 s: {len(loops)}")
    assert len(loops) == 1, f"{len(loops)} goal-ending loops for one goal"


def test_a_press_during_a_lease_lapse_still_counts(monkeypatch):
    """Review 5 and 6: a lease's lapse ends the brain's goal without counting
    a stop (a brain's death overtakes nothing). A person's press while that
    loop runs still counts one, as a verb does under 3.97."""
    from tests.test_goal_lease import BRAIN, _beat, _goal, _lease
    from tests.test_refused_goal_hold import _server_over
    client, bridge = _server_over(monkeypatch, None)
    with client:
        _beat(client)
        _goal(client, bridge, BRAIN)
        bridge.cancel_fails = True                    # the lapse's loop cannot end it yet
        end = time.monotonic() + 3.0
        while time.monotonic() < end and _lease(client)["lapses"] == 0:
            time.sleep(0.05)
        assert _lease(client)["lapses"] == 1, _lease(client)
        loops, _ = _count_loops(monkeypatch)
        r = client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"}).json()
        bridge.cancel_fails = False
        assert r.get("executed"), r
        assert len(loops) == 1, f"{len(loops)} loops: the press during the lapse counted no stop"


def test_a_goal_found_while_a_stops_loop_settles_gets_a_loop(served):
    """Review 7: once a Stop's loop has seen its goal over it only settles
    (GOAL_STOP_SETTLE_S) and never cancels again. A goal nav2 reports in that
    window (sent by another path, `gen` unmoved) is ended by a press."""
    client, bridge, nav2_tick, wheel_speeds = served
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    client.post("/stop", headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None)
    time.sleep(0.3)                                    # the loop has seen it over
    bridge.goal = {"x_m": 1.0, "y_m": 0.0, "state": "active"}       # sent by another path
    client.post("/wheels", json=FORWARD, headers={"x-driver": "twin-dpad"})
    assert _wait(lambda: bridge.goal is None, 1.5), "the settling loop's goal outlived a press"
