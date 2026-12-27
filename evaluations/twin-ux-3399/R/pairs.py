# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R bar 8: every old and new pairing of page, autopilot and robot server.

The old code is a real one: a worktree of the commit before this step
(`git worktree add --detach <dir> 3910b0467`). A page is served by a robot
server of its own tree and talks to the pair's. For each of the eight:

  no stop   Start, with no Stop pressed
  late      Start held at the page's network, another phone's Stop, let go
  latched   another phone's Stop, 3 s, then Start

Written down before the first run: with a new robot server no case may move the
body 2 cm or 2 degrees after a Stop that its Start did not know of, and
"no stop" starts a search in all eight. An old robot server does as it did.

    OLD_TREE=<dir> PAIRS_OUT=<file.jsonl> python -m pytest -q evaluations/twin-ux-3399/R/pairs.py
"""
import json
import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from tests.test_ui import browser, free_port, twin_server  # noqa: F401
from tests.test_ui_stage3b import _live
from tests.test_ui_stop_mark_3399 import (Scene, another_phone_stops, health, latch, mark, models,  # noqa: F401
                                          moved, truth)
from tests.test_ui_twin_status_3399 import _env, home  # noqa: F401
from tests.test_ui_twin_stuck_3399 import _status

NEW = Path(__file__).resolve().parents[3]
OLD = Path(os.environ["OLD_TREE"])
PAIRS = [(p, b, r) for p in ("new", "old") for b in ("new", "old") for r in ("new", "old")]


def served(tree, module, port, cwd, robot_port, models):  # noqa: F811
    env = {**_env(cwd, robot_port), "PYTHONPATH": str(tree),
           "VISION_URL": f"http://127.0.0.1:{models.server_port}"}
    return _live(module, port, env, cwd)


@pytest.fixture(params=PAIRS, ids=["page-%s-brain-%s-robot-%s" % p for p in PAIRS])
def pair(request, tmp_path, models):  # noqa: F811
    page, brain, robot = request.param
    tree = {"new": NEW, "old": OLD}
    rp, bp, pp = free_port(), free_port(), free_port()
    with served(tree[robot], "robot.server:app", rp, tmp_path, rp, models) as r:
        with served(tree[brain], "control.brain_server:app", bp, tmp_path, rp, models) as b:
            with served(tree[page], "robot.server:app", pp, tmp_path, rp, models) as p:
                yield request.param, r, b, p
                httpx.post(b + "/mission/stop", headers={"x-app-secret": "dummy-code-1234"}, timeout=10)


def watch(page, robot, since, for_s=8.0):
    worst, end = [0.0, 0.0], time.monotonic() + for_s
    while time.monotonic() < end:
        cm, deg = moved(since, truth(robot))
        worst = [max(worst[0], cm), max(worst[1], deg)]
        page.wait_for_timeout(100)
    return [round(worst[0], 1), round(worst[1], 1)]


SAID = """() => { window.__said = [];
  new MutationObserver(() => document.querySelectorAll('.toast, #brain-start-error').forEach(e => {
    const w = e.innerText.replace(/\\s+/g, ' ').trim();
    if (w && e.checkVisibility() && window.__said.indexOf(w) < 0) window.__said.push(w); }))
    .observe(document.body, { childList: true, subtree: true, characterData: true }); }"""


@pytest.mark.parametrize("case", ["no stop", "late", "latched"])
def test_pair(pair, home, case):  # noqa: F811
    who, robot, brain, page_from = pair

    def open_(stack, **kw):
        return home(stack, page_from=page_from, **kw)
    s = Scene(open_, (robot, brain, None), hold=case == "late")
    assert ("stop_mark" in health(robot), "stop_mark" in health(brain)) == (who[2] == "new", who[1] == "new")
    if case == "latched":
        another_phone_stops(robot)
        s.page.wait_for_timeout(3000)
    at = truth(robot)
    s.page.evaluate(SAID)
    s.tap_start(wait=case == "late")
    if case == "late":
        another_phone_stops(robot)
        at = truth(robot)
        s.let_go()
    worst = watch(s.page, robot, at)
    st = _status(brain)
    says = s.page.evaluate("() => window.__said")
    row = {"page": who[0], "brain": who[1], "robot": who[2], "case": case,
           "answer": s.answers[-1][0] if s.answers else None, "running": st["running"], "outcome": st["outcome"],
           "moved_cm_deg": worst, "latch": latch(robot), "page_says": says}
    with open(os.environ["PAIRS_OUT"], "a") as out:
        out.write(json.dumps(row) + "\n")
    if case == "no stop":
        assert st["running"] is True, row
    elif who[2] == "new" and not (case == "latched" and who[:2] == ("new", "new")):
        assert worst[0] < 2.0 and worst[1] < 2.0 and st["running"] is False, row
        assert latch(robot)["by"] == "twin-dpad", row
    elif case == "latched":
        assert st["running"] is True, row


def test_the_old_tree_is_the_commit_before_this_step():
    head = subprocess.run(["git", "-C", str(OLD), "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True)
    assert head.stdout.strip() == "3910b0467"
