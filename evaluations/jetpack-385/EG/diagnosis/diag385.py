"""Observation-only pytest plugin for the 3.385 diagnosis (loaded with -p diag385).
It wraps three methods to record WHEN things happen; every wrapper calls the
original and returns or raises exactly what it did. One JSON line per test to
$DIAG385_OUT."""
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
    orig_svw = hr.HardwareRobot.set_wheel_velocity
    orig_zero = hr.HardwareRobot._zero_if_stale

    def refuse(self):
        REC["cut"] = time.monotonic()
        REC["face"] = self
        return orig_refuse(self)

    def svw(self, l, r):
        REC["robot"] = self
        try:
            return orig_svw(self, l, r)
        except WheelFeedbackLost as e:
            if "cut" in REC and "raise_at" not in REC:
                REC["raise_at"] = time.monotonic()
                REC["raise_msg"] = str(e)[:160]
            raise

    def zero(self):
        before = self.stale_zeroed
        out = orig_zero(self)
        if self.stale_zeroed > before and "zeroed_at" not in REC:
            REC["zeroed_at"] = time.monotonic()
        return out

    fe.FakeEsp32Http.refuse = refuse
    hr.HardwareRobot.set_wheel_velocity = svw
    hr.HardwareRobot._zero_if_stale = zero


def pytest_configure(config):
    _install()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    REC.clear()
    outcome = yield
    cut = REC.get("cut")
    row = {"test": item.nodeid.split("::")[-1], "passed": outcome.excinfo is None,
           "error": None if outcome.excinfo is None else str(outcome.excinfo[1]).splitlines()[0][:160]}
    if cut is not None:
        rel = lambda t: None if t is None else round(t - cut, 4)
        row["raise_s"] = rel(REC.get("raise_at"))
        row["raise_msg"] = REC.get("raise_msg")
        row["stale_zero_s"] = rel(REC.get("zeroed_at"))
        robot = REC.get("robot")
        if robot is not None:
            st = robot.feedback_status()
            row["stale_zeroed"] = st["stale_zeroed"]
            row["cmd_after"] = list(robot._cmd)
            c = st["command"] or {}
            row["sender"] = {k: c.get(k) for k in ("sent", "failed", "refused", "expired")}
        face = REC.get("face")
        if face is not None:
            wc = face.wheel_commands()
            row["last_delivered_s"] = rel(wc[-1][0]) if wc else None
            row["delivered_after_cut"] = sum(1 for t, _ in wc if t > cut)
            board = face.board if hasattr(face, "board") else getattr(face, "_board", None)
            if board is not None:
                row["setpoints_after_cut"] = [(rel(t), list(sp), why)
                                              for _, t, sp, why in board.setpoint_history()
                                              if t > cut - 0.35]
    with open(os.environ.get("DIAG385_OUT", "diag385.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")
