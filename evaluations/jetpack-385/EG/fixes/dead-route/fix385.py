"""Observation-only pytest plugin for 3.385 fix (a)'s board runs (-p fix385).
Wraps three methods to record when things happen; each wrapper calls the
original and returns or raises exactly what it did. One JSON line per test to
$FIX385_OUT: the refusal time after the cut (the test's own origin: just after
refuse() returns), which path refused first, and the heartbeat gap from the
board's setpoint log."""
import json
import os
import time

import pytest

REC = {}


def _install():
    from robot import hardware_robot as hr
    from robot.interface import WheelFeedbackLost
    from sim import fake_esp32 as fe

    orig_refuse = fe.FakeEsp32Http.refuse
    orig_adv = hr.HardwareRobot.advance
    orig_zero = hr.HardwareRobot._zero_if_stale

    def refuse(self):
        out = orig_refuse(self)
        REC["cut"] = time.monotonic()
        REC["face"] = self
        return out

    def advance(self, dt):
        REC["robot"] = self
        try:
            return orig_adv(self, dt)
        except WheelFeedbackLost:
            if "cut" in REC and "first" not in REC:
                REC["first"] = ("advance", time.monotonic())
            raise

    def zero(self):
        before = self.stale_zeroed
        out = orig_zero(self)
        if "cut" in REC and self.stale_zeroed > before and "first" not in REC:
            REC["first"] = ("reader", time.monotonic())
        return out

    fe.FakeEsp32Http.refuse = refuse
    hr.HardwareRobot.advance = advance
    hr.HardwareRobot._zero_if_stale = zero


def pytest_configure(config):
    _install()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    REC.clear()
    outcome = yield
    row = {"test": item.nodeid.split("::")[-1], "passed": outcome.excinfo is None,
           "error": None if outcome.excinfo is None
           else str(outcome.excinfo[1]).splitlines()[0][:200]}
    cut = REC.get("cut")
    if cut is not None:
        first = REC.get("first")
        row["path"] = first[0] if first else None
        row["refusal_s"] = round(first[1] - cut, 4) if first else None
        face = REC.get("face")
        wc = face.wheel_commands()
        last = wc[-1][0] if wc else None
        row["last_delivered_s"] = round(last - cut, 4) if last else None
        board = getattr(face, "board", None) or getattr(face, "_board", None)
        beats = [t for _, t, sp, why in board.setpoint_history()
                 if why == "heartbeat" and last is not None and t >= last]
        row["heartbeat_gap_s"] = round(beats[0] - last, 4) if beats else None
        row["heartbeat_after_cut_s"] = round(beats[0] - cut, 4) if beats else None
        robot = REC.get("robot")
        if robot is not None:
            row["stale_zeroed"] = robot.stale_zeroed
            row["sender"] = {k: (robot.feedback_status()["command"] or {}).get(k)
                             for k in ("sent", "failed", "refused", "expired")}
    with open(os.environ.get("FIX385_OUT", "fix385.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")
