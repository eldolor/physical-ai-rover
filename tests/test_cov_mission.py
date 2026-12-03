# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_cov_mission.py

`PLAN-ros-alignment.md` 3.300.C -- coverage of `control/mission_runner.py`'s
failure branches: the gate that refuses goals into an ended mission, the
battery reply that ends it, the back-off that fails, the wall limit, a battery
that cannot be read. A real `MissionRunner` on the starter house; only the
thing that fails is faked. Run with: pytest tests/test_cov_mission.py -v
"""

import pytest

from control.mission_runner import (FAILED, OUT_OF_BUDGET, _GatedNavigator,
                                    StoppedByPerson)
from robot.interface import BATTERY_POWEROFF, BATTERY_RESERVE, BatteryReserve
from robot.safety import SafetyViolation
from tests.conftest import fresh_mock_runner


class _Nav:
    def __init__(self, reply=None):
        self.reply, self.calls = reply or {"accepted": True}, []

    def set_goal(self, x, y):
        self.calls.append(("goal", x, y))
        return dict(self.reply)

    def set_hazards(self, spots, map_id=None):
        self.calls.append(("hazards", spots))
        return {"accepted": True}

    def set_speed_limit(self, cap, ttl, reason=""):
        self.calls.append(("cap", cap))
        return {"accepted": True}


def _gate(nav, running=True):
    state = {"running": running}
    return _GatedNavigator(nav, lambda: state["running"]), state


# ---- the gate between the mission and nav2 ----

@pytest.mark.parametrize("reason", [BATTERY_RESERVE, BATTERY_POWEROFF])
def test_a_battery_refusal_of_a_goal_ends_the_mission_by_name(reason):         # 516
    gate, _ = _gate(_Nav({"accepted": False, "reason": reason, "detail": "10.1 V"}))
    with pytest.raises(BatteryReserve) as e:
        gate.set_goal(1.0, 1.0)
    assert reason in str(e.value) and "10.1 V" in str(e.value)


def test_a_persons_stop_refusal_of_a_goal_ends_the_mission():
    gate, _ = _gate(_Nav({"accepted": False, "reason": "person_stop", "detail": "stop pressed"}))
    with pytest.raises(StoppedByPerson):
        gate.set_goal(1.0, 1.0)


def test_an_accepted_goal_passes_through():
    nav = _Nav()
    gate, _ = _gate(nav)
    assert gate.set_goal(1.0, 2.0)["accepted"] is True
    assert nav.calls == [("goal", 1.0, 2.0)]


@pytest.mark.parametrize("call", [
    lambda g: g.set_goal(1.0, 1.0),
    lambda g: g.set_hazards([{"x": 1}]),                      # 534
    lambda g: g.set_speed_limit(0.1, 5.0, reason="stairs"),   # 551
])
def test_nothing_reaches_nav2_once_the_mission_has_ended(call):
    nav = _Nav()
    gate, state = _gate(nav, running=False)
    reply = call(gate)
    assert reply == {"accepted": False, "reason": "mission_ended"}
    assert nav.calls == []                      # nav2 was never told
    assert gate._in_flight == 0                 # and no call is left counted in flight


def test_hazards_and_speed_caps_are_sent_while_it_runs_and_leave_nothing_in_flight():
    nav = _Nav()
    gate, _ = _gate(nav)
    assert gate.set_hazards([{"x": 1}])["accepted"] is True
    assert gate.set_speed_limit(0.1, 5.0)["accepted"] is True
    assert [c[0] for c in nav.calls] == ["hazards", "cap"]
    assert gate._in_flight == 0


def test_a_navigator_with_no_hazard_call_says_unsupported():
    class Bare:
        pass
    gate, _ = _gate(Bare())
    assert gate.set_hazards([])["reason"] == "unsupported"
    assert gate.set_speed_limit(0.1, 1.0)["reason"] == "unsupported"


# ---- the back-off after a stuck FORWARD ----

def _running_runner(**kw):
    runner = fresh_mock_runner(target_object="red backpack", max_steps=50, **kw)
    runner.start()
    return runner


def test_a_back_off_the_veto_refuses_is_logged_and_the_cooldown_follows():          # 2104-05
    runner = _running_runner()
    def refused(action, **kw):
        raise SafetyViolation("something behind")
    runner.agent.safety.check_and_execute = refused
    runner._back_off()
    assert runner.status()["running"] is True
    assert any("back-off refused" in line for line in runner._log)
    assert runner._cooldown_until > runner.clock()


def test_a_back_off_that_fails_for_any_other_reason_ends_the_mission_failed():      # 2118-20
    runner = _running_runner()
    def boom(action, **kw):
        raise RuntimeError("the board fell over")
    runner.agent.safety.check_and_execute = boom
    runner._back_off()
    st = runner.status()
    assert st["running"] is False and st["outcome"] == FAILED
    assert "back-off failed" in st["error"] and "the board fell over" in st["error"]


# ---- the wall limit ----

def test_the_wall_limit_ends_a_recharging_mission_out_of_budget():                  # 1970-72
    t = {"now": 0.0}
    runner = _running_runner(clock=lambda: t["now"], mission_wall_limit_s=100.0)
    runner._charges = 1                  # a mission that has been to the dock
    t["now"] = runner._started_clock + 99.0
    assert runner._out_of_budget() is False
    t["now"] = runner._started_clock + 100.0
    assert runner._out_of_budget() is True
    st = runner.status()
    assert st["outcome"] == OUT_OF_BUDGET and "wall limit of 100 s" in st["end_reason"]


def test_the_wall_limit_does_not_apply_to_a_mission_that_never_charged():
    t = {"now": 0.0}
    runner = _running_runner(clock=lambda: t["now"], mission_wall_limit_s=100.0)
    t["now"] = runner._started_clock + 10_000.0
    assert runner._out_of_budget() is False


# ---- a battery that cannot be read ----

def test_an_unreadable_battery_is_logged_once_and_never_ends_the_mission():         # 2063-67
    runner = _running_runner()
    reads = {"n": 0}

    def unreadable():
        reads["n"] += 1
        raise ConnectionError("no answer from the pack")

    runner.robot.get_battery = unreadable
    for _ in range(3):
        runner._battery_checked_at = None        # let each call read again
        assert runner._battery_spent() is False
    assert reads["n"] == 3
    lines = [line for line in runner._log if "battery unreadable" in line]
    assert len(lines) == 1 and "no answer from the pack" in lines[0]
    assert runner.status()["running"] is True
