# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.265 (Y1, PLAN-body-agnostic.md): the wheel-velocity veto fails closed.

A body that takes velocities but reports no wheel state -- and is not
`awaiting_feedback`, the car's "I have wheels, I cannot measure them yet"
(3.34) -- used to have its velocity applied with no vet at all. Now it is
refused, and the wheels are commanded to zero.
"""

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.interface import WheelFeedbackLost, unusable_wheels
from robot.safety import SafetyController
from sim.maps.starter_house import build_starter_world
from sim.mock_robot import MockRobot
from sim.teleop_robot import TeleopRobot
from tests.test_robot_contract import robot  # noqa: F401 -- the per-backend fixture
from world.interface import NullWorld


class NoFeedbackBody(MockRobot):
    """Takes velocities, reports no wheel state: a new backend's first draft."""

    def __init__(self):
        super().__init__(build_starter_world())
        self.applied = []

    def get_wheel_state(self) -> dict:
        return unusable_wheels()

    def set_wheel_velocity(self, left_rad_s: float, right_rad_s: float) -> dict:
        self.applied.append((left_rad_s, right_rad_s))
        return super().set_wheel_velocity(left_rad_s, right_rad_s)


def _serve(monkeypatch, body):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("BATTERY_POWEROFF_CMD", "")
    monkeypatch.setattr(server, "get_robot", lambda *a, **kw: body)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: NullWorld())
    return TestClient(server.create_app())


def _wheels(client, left, right, driver="twin-dpad"):
    return client.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                       headers={"x-driver": driver}).json()


# ---------- criterion 1: the gap is closed ----------


@pytest.mark.parametrize("driver", ["twin-dpad", "brain"])
def test_a_body_with_no_wheel_state_is_refused_a_velocity_and_stopped(monkeypatch, driver):
    body = NoFeedbackBody()
    client = _serve(monkeypatch, body)
    reply = _wheels(client, 1.0, 1.0, driver)
    assert reply["executed"] is False, reply
    assert reply["reason"] == "no_feedback", reply
    assert "NoFeedbackBody" in reply["detail"], reply
    assert body.applied == [(0.0, 0.0)], "the body saw a command other than a stop"
    assert (body._cmd_left_rad_s, body._cmd_right_rad_s) == (0.0, 0.0)


# ---------- criterion 2: a stop always passes ----------


def test_a_stop_always_passes_on_a_body_with_no_wheel_state(monkeypatch):
    body = NoFeedbackBody()
    assert SafetyController(body).vet_wheel_velocity(0.0, 0.0) == (0.0, 0.0, None)
    client = _serve(monkeypatch, body)
    # Take the robot first (refused and zeroed), so the stop below comes from
    # the driver holding it: a zero from anyone else is ignored unapplied.
    assert _wheels(client, 1.0, 1.0)["reason"] == "no_feedback"
    body.applied.clear()
    reply = _wheels(client, 0.0, 0.0)
    assert reply["executed"] is True and "ignored" not in reply, reply
    assert body.applied == [(0.0, 0.0)], "the stop never reached the wheels"


# ---------- criterion 3: a body without motors answers as before ----------


def test_a_body_without_motors_still_answers_unsupported(monkeypatch):
    client = _serve(monkeypatch, TeleopRobot())
    reply = _wheels(client, 1.0, 1.0)
    assert reply["executed"] is False, reply
    assert reply["reason"] == "unsupported", reply


# ---------- criterion 5: the rule, against every shipped backend ----------


def test_the_vet_refuses_only_a_body_that_cannot_say_and_is_not_waiting(robot):
    """Every backend tests/test_robot_contract.py ships, through its fixture."""
    wheels = robot.get_wheel_state()
    vet = SafetyController(robot).vet_wheel_velocity
    if not wheels.get("usable") and not wheels.get("awaiting_feedback"):
        with pytest.raises(WheelFeedbackLost):
            vet(1.0, 1.0)
    else:
        try:
            vet(1.0, 1.0)
        except WheelFeedbackLost as e:            # pragma: no cover -- the failure
            pytest.fail(f"{type(robot).__name__} refused on the vet's own account: {e}")
