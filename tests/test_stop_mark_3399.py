# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R, in process: the robot server's Stop mark, and the brain's starts
under it (docs/plans/ros-alignment/3.399-twin-ux.md, "3.399.R's bars" and their
amendment; `A1` and the rest below are its items). The page's half is
tests/test_ui_stop_mark_3399.py. The simulated house, no model, no network."""

import threading
import time
import types

import httpx
import pytest

from control.mission_runner import CANCELLED
from robot import server
from tests import test_goal_lease as goal_lease, test_schedule as ts
from tests.test_goal_lease import live  # noqa: F401
from tests.test_person_stop import quiet_robot_client

BRAIN = {"x-driver": "brain"}
DPAD = {"x-driver": "twin-dpad"}
FIND = {"target_object": "unicorn", "policy": "frontier"}


@pytest.fixture
def robot(monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    with quiet_robot_client(server.create_app()) as client:
        yield client


def health(client):
    return client.get("/health").json()


def mark(client):
    return health(client).get("stop_mark")


def latch(client):
    return health(client)["autonomy_latch"]


def stop(client, tap=None, headers=DPAD, ends=None):
    extra = {**({"x-stop-tap": tap} if tap else {}), **({"x-stop-ends": ends} if ends else {})}
    r = client.post("/stop", headers={**headers, **extra}).json()
    assert r["executed"] is True, r
    return r


def resume(client, **body):
    return client.post("/autonomy/resume", json=body, headers=BRAIN).json()


def tap(n):
    return f"tap-{n:08d}"


# ---------- the robot server: which starts a mark lets through ----------

def test_a_start_that_saw_every_stop_lifts_the_latch(robot):
    stop(robot, tap(1))
    r = resume(robot, mark=mark(robot))
    assert r["resumed"] is True and r["stopped_by"] == "twin-dpad" and "refused" not in r
    assert latch(robot) is None and r["mission_id"] is not None


def test_a_start_tapped_before_a_stop_is_refused_and_changes_nothing(robot):
    held = mark(robot)
    stop(robot, tap(1))
    before = health(robot)
    for body in ({}, {"start_id": "start-0001"}):
        r = resume(robot, mark=held, **body)
        assert r["refused"] == "stopped_since" and r["resumed"] is False and r["mission_id"] is None
        assert r["stop_mark"] == {"run": held["run"], "count": held["count"] + 1}
    after = health(robot)
    for key in ("autonomy_latch", "stop_mark", "watchdog", "authority_holder"):
        assert after.get(key) == before.get(key), key
    assert latch(robot) == {"by": "twin-dpad", "lapsed": False}


def test_a_stop_counts_when_its_latch_is_gone(robot):
    held = mark(robot)
    stop(robot, tap(1))
    assert resume(robot, mark=mark(robot))["resumed"] is True       # another person's start
    assert latch(robot) is None
    assert resume(robot, mark=held)["refused"] == "stopped_since"


@pytest.mark.parametrize("order", ["own first", "own last"])
def test_every_stop_since_the_mark_is_read(robot, order):
    """Not the newest alone: another phone's hides behind neither side of ours."""
    held = mark(robot)
    for who in (["mine", "theirs"] if order == "own first" else ["theirs", "mine"]):
        stop(robot, f"{who}-0001")
    assert resume(robot, mark=held, stops=["mine-0001"])["refused"] == "stopped_since"
    assert resume(robot, mark=held, stops=["mine-0001", "theirs-0001"])["resumed"] is True


def test_the_starts_own_earlier_stops_do_not_refuse_it(robot):
    held = mark(robot)
    stop(robot, tap(1))
    stop(robot, tap(2))
    assert resume(robot, mark=held, stops=[tap(1), tap(2)])["resumed"] is True


def test_a_stop_no_longer_kept_counts_as_one_not_listed(robot, monkeypatch):
    monkeypatch.setattr(server, "STOPS_KEPT", 3)
    with quiet_robot_client(server.create_app()) as client:
        held = mark(client)
        ids = [tap(i) for i in range(4)]
        for i in ids[:3]:
            stop(client, i)
        assert resume(client, mark=held, stops=ids)["resumed"] is True
        stop(client, ids[3])
        assert resume(client, mark=held, stops=ids)["refused"] == "stopped_since"


def test_a_mark_of_an_earlier_run_is_refused_whatever_its_count(robot):
    with quiet_robot_client(server.create_app()) as other:
        old = mark(other)
    assert old["run"] != mark(robot)["run"]
    stop(robot, tap(1))
    for count in (0, 1, 7):
        r = resume(robot, mark={"run": old["run"], "count": count}, stops=[tap(1)])
        assert r["refused"] == "restarted" and r["stop_mark"] == mark(robot), count
    ahead = {"run": mark(robot)["run"], "count": 9}         # a count this run never gave
    assert resume(robot, mark=ahead)["refused"] == "restarted"


def test_the_check_and_the_lift_are_one_step(monkeypatch):
    """A Stop pressed while a start is being checked waits, and then holds: the
    latch is lifted in the same hold of the lock as the check was made in."""
    holds = []                                      # every lock the server makes

    class Traced:
        def __init__(self):
            self.lock, self.taken, self.held = threading.Lock(), 0, False
            holds.append(self)

        def acquire(self, *a, **kw):
            got = self.lock.acquire(*a, **kw)
            if got:
                self.taken, self.held = self.taken + 1, True
            return got

        def release(self):
            self.held = False
            self.lock.release()

        def locked(self):
            return self.lock.locked()

        def __enter__(self):
            return self.acquire()

        def __exit__(self, *_):
            self.release()

    def now():
        return {(i, x.taken) for i, x in enumerate(holds) if x.held}

    monkeypatch.setattr(server, "threading", types.SimpleNamespace(**{**vars(threading), "Lock": Traced}))
    marks, seen, stops = server.StopMarks, {}, []
    check, keep = marks.refusal, marks.keep
    with quiet_robot_client(server.create_app()) as client:
        stop(client, tap(1))

        def checked(self, *a):
            seen["check"] = now()
            pressed = threading.Thread(target=lambda: stops.append(stop(client, tap(2))), daemon=True)
            pressed.start()
            pressed.join(0.5)
            seen["waited"] = pressed.is_alive() and self.count == 1
            seen["thread"] = pressed
            return check(self, *a)

        def kept(self, *a, **kw):                   # right after the lift
            seen["lift"] = now()
            return keep(self, *a, **kw)
        monkeypatch.setattr(marks, "refusal", checked)
        monkeypatch.setattr(marks, "keep", kept)
        r = resume(client, mark=mark(client))
        seen["thread"].join(10)
        assert seen["waited"], "a Stop got in while the start was checked"
        assert seen["check"] & seen["lift"], ("the lock was let go in between", seen["check"], seen["lift"])
        assert r["resumed"] is True and stops[0]["stop_mark"]["count"] == 2
        assert latch(client) == {"by": "twin-dpad", "lapsed": False}


def a_lapse(client, bridge):
    """A brain's goal, and then its silence: autonomy latched by no person."""
    goal_lease._beat(client)
    goal_lease._goal(client, bridge, BRAIN)
    assert goal_lease._watch(client, bridge, 3.0) is not None
    wait(lambda: (latch(client) or {}).get("lapsed") is True)


def test_a_refused_start_leaves_a_trip_as_it_was(live):  # noqa: F811
    """The watchdog's last trip is the last mission's until a start goes."""
    client, bridge = live
    held = mark(client)
    a_lapse(client, bridge)
    stop(client, tap(1))
    trip = health(client)["watchdog"]["trip"]
    assert trip["how"] == "lease", trip
    for body in ({"mark": held}, {}):
        assert resume(client, **body)["refused"] in ("stopped_since", "no_mark")
        assert (health(client)["watchdog"]["trip"] or {}).get("how") == "lease", body
    assert resume(client, mark=mark(client))["resumed"] is True
    assert health(client)["watchdog"]["trip"] is None


# ---------- bar 7: no mark ----------

def test_a_start_with_no_mark_lifts_no_persons_stop(robot):
    first = resume(robot)
    assert first["resumed"] is False and first["mission_id"] is not None     # none latched: as before
    stop(robot, tap(1))
    before = health(robot)["watchdog"]
    r = resume(robot)
    assert r["refused"] == "no_mark" and r["mission_id"] is None
    assert latch(robot)["by"] == "twin-dpad" and health(robot)["watchdog"] == before
    moved = robot.post("/action", json={"action": "FORWARD"}, headers=BRAIN).json()
    assert moved["executed"] is False and moved["reason"] == "person_stop"
    r = resume(robot, lift=False)
    assert r["refused"] == "person_stop" and latch(robot)["by"] == "twin-dpad"


# ---------- A5: a tap, not a request ----------

@pytest.mark.parametrize("marked", [True, False])
def test_a_lapse_is_no_persons_stop(live, marked):  # noqa: F811
    """Bar 7: a silent brain's latch adds nothing to the count, and a Start
    lifts it with a mark or without."""
    client, bridge = live
    seen = mark(client)
    goal_lease._beat(client)
    goal_lease._goal(client, bridge, BRAIN)
    assert goal_lease._watch(client, bridge, 3.0) is not None
    wait(lambda: latch(client) is not None)
    assert latch(client)["lapsed"] is True and mark(client) == seen
    r = resume(client, **({"mark": seen, "stops": []} if marked else {}))
    assert r["resumed"] is True and not r.get("refused") and latch(client) is None, r


def test_one_tap_counts_once_however_many_requests_carry_it(robot):
    held = mark(robot)
    for _ in range(3):
        assert stop(robot, tap(1))["stop_mark"]["count"] == held["count"] + 1
    assert resume(robot, mark=held, stops=[tap(1)])["resumed"] is True


@pytest.mark.parametrize("header", [None, "short", "bad id with spaces", "x" * 65])
def test_a_persons_stop_with_no_id_counts_and_cannot_be_listed(robot, header):
    held = mark(robot)
    stop(robot, header)
    assert mark(robot)["count"] == held["count"] + 1
    assert latch(robot)["by"] == "twin-dpad"
    assert resume(robot, mark=held)["refused"] == "stopped_since"
    assert resume(robot, mark=mark(robot))["resumed"] is True


def test_a_stop_that_is_no_tap_latches_and_is_not_counted(robot):
    held = mark(robot)
    stop(robot, "none")
    assert mark(robot) == held and latch(robot)["by"] == "twin-dpad"
    assert resume(robot, mark=held)["resumed"] is True


def test_the_brains_own_stop_is_no_persons(robot):
    held = mark(robot)
    stop(robot, headers=BRAIN)
    assert mark(robot) == held and latch(robot) is None


# ---------- A1: undoing a start ----------

def test_a_start_voided_before_it_lands_is_refused(robot):
    stop(robot, tap(1))
    void = robot.post("/autonomy/void", json={"start_id": "start-0001"}, headers=BRAIN).json()
    assert void["undone"] is False
    r = resume(robot, mark=mark(robot), start_id="start-0001")
    assert r["refused"] == "voided" and latch(robot)["by"] == "twin-dpad"


def undo(client, start_id, route="void"):
    body = {"start_id": start_id, **({"by": "twin-dpad"} if route == "relatch" else {})}
    return client.post(f"/autonomy/{route}", json=body, headers=BRAIN).json()


@pytest.mark.parametrize("route", ["void", "relatch"])
def test_a_start_undone_puts_back_only_what_it_lifted(robot, route):
    stop(robot, tap(1))
    seen = mark(robot)
    assert resume(robot, mark=seen, start_id="start-0001")["resumed"] is True
    assert undo(robot, "start-0001", route)["latched"] is True
    assert latch(robot) == {"by": "twin-dpad", "lapsed": False} and mark(robot) == seen
    # Undone once: again, after a person's next start, it changes nothing.
    assert resume(robot, mark=seen, start_id="start-0002")["resumed"] is True
    assert undo(robot, "start-0001", route)["latched"] is False
    assert latch(robot) is None


@pytest.mark.parametrize("route", ["void", "relatch"])
def test_a_start_that_lifted_nothing_puts_nothing_back(robot, route):
    assert resume(robot, mark=mark(robot), start_id="start-0001")["resumed"] is False
    assert undo(robot, "start-0001", route)["latched"] is False
    assert latch(robot) is None


@pytest.mark.parametrize("route", ["void", "relatch"])
def test_an_undo_after_a_later_start_or_stop_touches_neither(robot, route):
    stop(robot, tap(1))
    resume(robot, mark=mark(robot), start_id="start-0001")
    later = resume(robot, mark=mark(robot), start_id="start-0002")
    assert undo(robot, "start-0001", route)["latched"] is False and latch(robot) is None
    assert robot.post("/autonomy/mission-closed", json={"mission_id": later["mission_id"]},
                      headers=BRAIN).json()["closed"] is True       # the later one's was left open
    stop(robot, tap(2))
    resume(robot, mark=mark(robot), start_id="start-0003")
    robot.post("/stop", headers={**DPAD, "x-stop-tap": tap(3)})
    assert undo(robot, "start-0003", route)["latched"] is False
    assert latch(robot)["by"] == "twin-dpad"


@pytest.mark.parametrize("route", ["void", "relatch"])
def test_a_start_undone_closes_its_mission(robot, route):
    stop(robot, tap(1))
    made = resume(robot, mark=mark(robot), start_id="start-0001")["mission_id"]
    undo(robot, "start-0001", route)
    assert robot.post("/autonomy/mission-closed", json={"mission_id": made},
                      headers=BRAIN).json()["closed"] is False, "it was still open"


@pytest.mark.parametrize("route", ["void", "relatch"])
def test_an_undo_puts_a_persons_stop_back_over_a_later_lapse(live, route):  # noqa: F811
    client, bridge = live
    stop(client, tap(1))
    assert resume(client, mark=mark(client), start_id="start-0001")["resumed"] is True
    a_lapse(client, bridge)
    assert undo(client, "start-0001", route)["latched"] is True
    assert latch(client) == {"by": "twin-dpad", "lapsed": False}


def test_a_void_met_by_a_new_run_of_the_robot_server_changes_nothing(robot):
    stop(robot, tap(1))
    resume(robot, mark=mark(robot), start_id="start-0001")
    with quiet_robot_client(server.create_app()) as again:
        assert undo(again, "start-0001") == {"undone": False, "latched": False, "driver": "brain"}
        assert latch(again) is None and mark(again)["count"] == 0


def test_the_same_resume_delivered_twice_is_one_start(robot):
    stop(robot, tap(1))
    body = dict(mark=mark(robot), start_id="start-0001")
    first = resume(robot, **body)
    assert resume(robot, **body) == first and first["resumed"] is True


def test_the_relatch_of_an_older_brain_works_as_it_did(robot):
    stop(robot, tap(1))
    resume(robot, mark=mark(robot))
    r = robot.post("/autonomy/relatch", json={"by": "twin-dpad"}, headers=BRAIN).json()
    assert r["latched"] is True and latch(robot)["by"] == "twin-dpad"


# ---------- the brain, over a link that can lose things ----------

class Link:
    """The brain's client to the robot server. `lose[path]` is "answer" (the
    server ran it, the brain hears nothing), "request" (it never got there),
    "late" (as "request", and `deliver()` hands it over later), or an HTTP
    status some proxy answered instead. It holds until `mend()`."""

    def __init__(self, client):
        self.client, self.lose, self.held, self.sent, self.met = client, {}, [], [], []

    def request(self, method, url, **kw):
        path = httpx.URL(url).path
        self.sent.append((path, kw.get("json")))
        how = self.lose.get(path)
        kw.pop("timeout", None)
        if how in (None, "answer"):
            r = self.client.request(method, url, **kw)
            self.met.append(path)                  # the server has run it
            if how is None:
                return r
        elif how == "late":
            self.held.append((method, url, kw))
        elif isinstance(how, int):
            return httpx.Response(how, text="<html>tunnel</html>", request=httpx.Request(method, url))
        raise httpx.ReadTimeout(f"lost: {path}")

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def deliver(self):
        return [self.client.request(m, u, **kw).json() for m, u, kw in self.held]

    def mend(self):
        self.lose = {}

    def bodies(self, path):
        return [b for p, b in self.sent if p == path]

    def __getattr__(self, name):
        return getattr(self.client, name)


@pytest.fixture
def link(robot):
    return Link(robot)


@pytest.fixture
def brain(tmp_path, link):
    b = ts.Brain(tmp_path, link)
    yield b
    link.mend()
    b.client.post("/mission/stop")
    b.close()


def start(brain, held=None, own=(), **more):
    body = {**FIND, **more}
    if held is not None:
        body.update(stop_mark=held, own_stops=list(own))
    return brain.client.post("/mission/start", json=body)


def wait(what, seconds=10.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it never came"
        time.sleep(0.02)


def nothing_runs(brain):
    st = brain.status()
    assert st.get("running") is not True and st.get("mission_id") is None, st


def test_a_refused_start_answers_with_why_and_the_mark(brain, robot):
    held = mark(robot)
    stop(robot, tap(1))
    r = start(brain, held)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    body = r.json()
    assert body["refused"] == "stopped_since" and body["stop_mark"] == mark(robot)
    assert body["detail"] == "A Stop came after this Start. Tap Start again."      # an old page reads this
    nothing_runs(brain)
    assert latch(robot)["by"] == "twin-dpad"
    assert start(brain, body["stop_mark"]).status_code == 200


def test_a_start_with_no_mark_under_a_persons_stop_is_refused(brain, robot):
    stop(robot, tap(1))
    r = start(brain)
    assert r.status_code == 409, f"the start was accepted: {r.text}"
    assert r.json()["refused"] == "no_mark" and "Reload the page" in r.json()["detail"]
    nothing_runs(brain)
    assert latch(robot)["by"] == "twin-dpad"


def test_the_brain_says_it_knows_the_mark(brain):
    assert brain.client.get("/health").json()["stop_mark"] is True


@pytest.mark.parametrize("how", ["answer", "request", 502])
def test_a_resume_with_no_answer_starts_nothing_and_the_stop_holds(brain, robot, link, how):
    """A1 and bar 9. On the code before, the search started with the Stop lifted."""
    stop(robot, tap(1))
    seen = mark(robot)
    link.lose = {"/autonomy/resume": how}
    r = start(brain, seen)
    assert r.status_code == 503, f"the start was accepted: {r.text}"
    assert r.json()["refused"] == "no_answer"
    nothing_runs(brain)
    link.mend()
    wait(lambda: link.bodies("/autonomy/void"))
    wait(lambda: latch(robot))
    assert latch(robot) == {"by": "twin-dpad", "lapsed": False} and mark(robot) == seen
    wait(lambda: start(brain, seen).status_code == 200)


def test_a_resume_the_robot_server_refused_outright_says_so_and_holds_nothing_up(brain, robot, link):
    """Review: a wrong access code read as "did not answer, tap again" for ever."""
    stop(robot, tap(1))
    link.lose = {"/autonomy/resume": 401}
    r = start(brain, mark(robot), [tap(1)])
    assert r.status_code == 503 and "refused" not in r.json(), r.text
    assert "HTTP 401" in r.json()["detail"], r.text
    nothing_runs(brain)
    assert latch(robot)["by"] == "twin-dpad" and link.bodies("/autonomy/void") == []
    link.mend()
    assert start(brain, mark(robot), [tap(1)]).status_code == 200


def test_a_schedule_stays_held_after_a_stop_on_the_search_until_the_next_start(brain, robot):
    """A3: Home's Stop, and Record's Stop and Close, latch as the STOP bar does."""
    assert start(brain).status_code == 200
    stop(robot, tap(1), ends="search")
    wait(lambda: brain.status().get("running") is False)
    assert robot.post("/autonomy/resume", json={"lift": False}).json()["refused"] == "person_stop"
    assert start(brain, mark(robot)).status_code == 200
    wait(lambda: health(robot)["stop_owed"] is False)       # 3.448.B: its first command
    brain.client.post("/mission/stop")
    wait(lambda: brain.status().get("running") is False)
    assert robot.post("/autonomy/resume", json={"lift": False}).json().get("refused") is None


def test_a_resume_that_lands_after_its_void_is_refused(brain, robot, link):
    stop(robot, tap(1))
    link.lose = {"/autonomy/resume": "late"}
    assert start(brain, mark(robot)).status_code == 503
    wait(lambda: "/autonomy/void" in link.met)
    [late] = link.deliver()
    assert late["refused"] == "voided" and latch(robot)["by"] == "twin-dpad"


def test_no_start_goes_while_a_void_is_out(brain, robot, link):
    """A1: a schedule due in the gap, and a person's start B in it."""
    link_down = {"/autonomy/resume": "answer", "/autonomy/void": "request"}
    stop(robot, tap(1))
    seen = mark(robot)
    brain.set(ts.FIND)
    link.lose = link_down
    assert start(brain, seen).status_code == 503
    assert latch(robot) is None                         # lifted, and the brain does not know
    opened = len(link.bodies("/autonomy/resume"))
    link.lose = {"/autonomy/void": "request"}           # a resume would be answered now
    b = start(brain, seen)
    assert b.status_code == 503 and b.json()["refused"] == "waiting", b.text
    ts.skipped_with(brain, ts.sch.ROBOT_UNREACHABLE)
    assert len(link.bodies("/autonomy/resume")) == opened
    link.mend()
    wait(lambda: latch(robot))
    wait(lambda: start(brain, seen).status_code == 200)


def test_a_schedules_own_lost_answer_is_voided_too(brain, robot, link):
    brain.set(ts.FIND)
    link.lose = {"/autonomy/resume": "answer"}
    lines = brain.tick(ts.MON_9 + ts.timedelta(seconds=5))
    assert [x["outcome"] for x in lines] == [ts.sch.SKIPPED], lines
    nothing_runs(brain)
    [sent] = link.bodies("/autonomy/resume")
    wait(lambda: link.bodies("/autonomy/void"))
    assert link.bodies("/autonomy/void")[0] == {"start_id": sent["start_id"]}


def test_a_proxys_404_is_no_answer_to_a_void(link):
    from control.remote_robot import RemoteRobot
    from tests.conftest import ASGI_BASE_URL
    r = RemoteRobot(ASGI_BASE_URL, client=link)
    for status in (404, 502):
        link.lose = {"/autonomy/void": status}
        assert r.void_start("start-0001") is False, status
    link.mend()
    assert r.void_start("start-0001") is True
    old = httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(404, json={"detail": "Not Found"})))
    assert RemoteRobot("http://old", client=old).void_start("start-0001") is True


def test_a_start_that_fails_after_its_lift_puts_back_only_that(brain, robot):
    stop(robot, tap(1))
    seen = mark(robot)
    r = start(brain, seen, policy="no-such-policy")
    assert r.status_code == 400, r.text
    assert latch(robot) == {"by": "twin-dpad", "lapsed": False} and mark(robot) == seen
    nothing_runs(brain)


@pytest.mark.parametrize("state", ["pending", "in flight"])
def test_the_shutdown_hook_voids_a_start_with_no_answer(tmp_path, robot, link, state):
    """A1: the brain stops with a resume out, or with its void out."""
    b = ts.Brain(tmp_path, link)
    stop(robot, tap(1))
    seen = mark(robot)
    entered, go, answers = threading.Event(), threading.Event(), []
    if state == "pending":
        link.lose = {"/autonomy/resume": "answer", "/autonomy/void": "request"}
        assert start(b, seen).status_code == 503
        link.mend()
    else:
        real = link.request

        def slow(method, url, **kw):
            if url.endswith("/autonomy/resume"):
                r = real(method, url, **kw)
                entered.set()
                go.wait(30)
                return r
            return real(method, url, **kw)
        link.request = slow
        starting = threading.Thread(target=lambda: answers.append(start(b, seen)), daemon=True)
        starting.start()
        assert entered.wait(10)
    assert latch(robot) is None
    stopping = b.app.state.stopping
    stopping.begin("a test")
    assert stopping.put_back_lifted(4.0) is True
    assert latch(robot) == {"by": "twin-dpad", "lapsed": False}
    go.set()
    if state == "in flight":
        starting.join(20)
        assert [r.status_code for r in answers] == [503]        # the brain is shutting down
    b.close()
    assert latch(robot)["by"] == "twin-dpad"


# ---------- A3: Home's Stop reaches both, and reads the same ----------

@pytest.mark.parametrize("first", ["robot", "brain"])
def test_the_end_reads_the_same_whichever_the_stop_reaches_first(brain, robot, first):
    assert start(brain).status_code == 200
    wait(lambda: brain.status()["step"] > 1)
    if first == "robot":
        stop(robot, tap(1), ends="search")
        brain.wait_end()
        brain.client.post("/mission/stop")
    else:
        brain.client.post("/mission/stop")
        stop(robot, tap(1), ends="search")
    st = brain.wait_end()
    assert (st["outcome"], st["cancelled_by"], st["end_via"], st["end_reason"]) == (
        CANCELLED, "stop", "brain_stop", "mission loop cancelled"), st
    assert latch(robot)["by"] == "twin-dpad"


def test_the_stop_bar_still_ends_a_search_as_the_robots_stop(brain, robot):
    assert start(brain).status_code == 200
    wait(lambda: brain.status()["step"] > 1)
    stop(robot, tap(1))
    st = brain.wait_end()
    assert st["end_via"] == "robot_stop" and st["end_reason"].startswith("stopped by a person"), st
