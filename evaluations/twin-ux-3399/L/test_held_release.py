# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.L: the hang in the tests' own `Held`, 2026-12-24, made certain.

    timeout 90 python -m pytest evaluations/twin-ux-3399/L/test_held_release.py -q -k before
    timeout 90 python -m pytest evaluations/twin-ux-3399/L/test_held_release.py -q -k now

A request whose answer is still being read from its server when release()
starts. Under load that is a matter of luck; here the read ends 200 ms after
the release began, and the page's word on the first answer comes 500 ms after.
`before` (the helper as it hung) adds the late one to the list it is waiting
through, unanswered, and waits for it with no limit: `timeout` ends it (124).
`now` passes, and so does the last test: the wait it has now fails with a message.
"""
import pytest
from playwright import sync_api

from tests.test_ui import browser, twin_server  # noqa: F401
from tests.test_ui_twin_stuck_3399 import Held, home, quiet, servers, start_search  # noqa: F401
import time  # noqa: E402


class HeldBefore:
    """Requests to `url` kept unanswered once `on`, until release() or drop().
    The server's own answer, if it gives one, is read before it is held;
    `patch(body)` changes it."""

    def __init__(self, page, url, *, on=True, ask=True, patch=None):
        self.page, self.on, self.ask, self.patch, self.kept = page, on, ask, patch, []
        page.route(url, quiet(self._meet))

    def _meet(self, route):
        if not self.on:
            route.continue_()
            return
        answer = None
        if self.ask:
            r = route.fetch()
            body = r.json()
            if self.patch:
                self.patch(body)
            answer = {"response": r, "json": body}
        self.kept.append((route, answer))

    def wait(self, timeout=15):
        end = time.monotonic() + timeout
        while not self.kept:
            assert time.monotonic() < end, "nothing to hold"
            self.page.wait_for_timeout(50)

    def _end(self, last):
        self.on = False
        for route, answer in self.kept:
            quiet(last)(route) if last else quiet(lambda r, a=answer: r.fulfill(**a))(route)
        if not last:
            for route, _ in self.kept:             # in the page, whole
                r = route.request.response()
                if r:                              # None: the page gave it up
                    r.finished()
        self.kept = []
        self.page.wait_for_timeout(500)            # and read by it

    def release(self):
        self._end(None)

    def drop(self):
        self._end(lambda route: route.abort())


class SlowRead:
    """A route whose fetch ends 200 ms after its holder was released."""

    def __init__(self, route, held):
        self._route, self._held = route, held

    def __getattr__(self, name):
        return getattr(self._route, name)

    def fetch(self):
        r = self._route.fetch()
        while self._held.on:
            self._held.page.wait_for_timeout(20)
        self._held.page.wait_for_timeout(200)
        return r


@pytest.mark.parametrize("helper", [HeldBefore, Held], ids=["before", "now"])
def test_a_request_still_being_read_at_the_release(home, servers, helper, monkeypatch):  # noqa: F811
    robot, brain, _ = servers
    slow = []

    class Racing(helper):
        def _meet(self, route):
            if self.on and self.kept:
                slow.append(route)
                route = SlowRead(route, self)
            super()._meet(route)
    real = sync_api.Request.response

    def later(self):
        frame.page.wait_for_timeout(500)
        return real(self)
    monkeypatch.setattr(sync_api.Request, "response", later)
    page = home((robot, brain))
    start_search(page, "unicorn")
    frame = Racing(page, robot + "/frame")
    frame.wait()
    end = time.monotonic() + 10
    while not slow and time.monotonic() < end:
        page.wait_for_timeout(50)
    assert slow, "no second frame asked for"
    print("released with", len(slow), "still being read", flush=True)
    frame.release()


def test_an_answer_that_never_reaches_the_page_is_said(home, servers):  # noqa: F811
    """The same wait, with nothing to end it: it fails, with the address."""
    robot, brain, _ = servers

    class Mute(Held):
        def _answer(self, route, answer):
            pass
    page = home((robot, brain))
    start_search(page, "unicorn")
    frame = Mute(page, robot + "/frame")
    frame.wait()
    with pytest.raises(AssertionError, match="never in the page: .*/frame"):
        frame._end(None, timeout=2)
