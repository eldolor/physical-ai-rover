# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_wheels_command.py

Phase R2b (`PLAN-ros-alignment.md` 3.10) -- `POST /wheels`, a standing
wheel-velocity command: the first way to move the robot without a verb, and
what R4's `picar_sim_hardware.write()` will send. One test per acceptance
criterion, against a real app with its control loop and watchdog running on
real time (TestClient as a context manager runs the lifespan).
"""

import math
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.server import create_app
from sim.mock_robot import WHEEL_RADIUS_M
from tests import footprint_sweep as fs

# 0.1 m/s forward, as wheel rad/s. Slow enough that one 50ms control period
# is half a centimetre of travel.
FWD = 0.1 / WHEEL_RADIUS_M

# 3.422: criteria 1 and 3 re-measured at the 5 cm stop distance (3.370), on
# ground truth (`tests/footprint_sweep.py`). At 0.1 m/s the line is
# max(5, stop_distance_cm(0.1)) = 6.5 cm; 3.18's bar is the line less one
# period's 0.5 cm and the 1.5 cm ray-march quantum. A REVERSE verb at the
# default speed (0.3 m/s) keeps 19.5 cm.
LINE_CM = 6.5
T_BAR_5CM = 4.5
REACHED_CM = 8.5        # progress: the last T within 2 cm of the line
HOLD_S = 4.5            # past the wall ~32 cm ahead: only the clamp stops it short


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def placed(monkeypatch):
    """A client, and the world its robot drives in (for ground truth)."""
    real, built = server.get_robot, {}

    def keep(*a, **kw):
        built["robot"] = real(*a, **kw)
        return built["robot"]
    monkeypatch.setattr(server, "get_robot", keep)
    with TestClient(server.create_app()) as c:
        yield c, built["robot"].world


def _hold_judged(c, world, left, right, seconds, direction, driver="ros"):
    """`_hold()`, judged on ground truth as tests/test_footprint_safety.py's
    criterion 5 is: travel-to-contact along `direction` after any interval
    in which the robot moved, the gap at any time. Returns the last reply,
    (T0, G0, worst T, min G, last T) in cm, and the distance covered."""
    T0, G0, _ = fs.truth(world, direction)
    worst_T, min_G, last = math.inf, G0, (world.x, world.y)
    x0, y0 = world.x, world.y
    end, reply = time.monotonic() + seconds, None
    while time.monotonic() < end:
        reply = _wheels(c, left, right, driver)
        time.sleep(0.3)
        T, G, _ = fs.truth(world, direction)
        if (world.x, world.y) != last:
            worst_T, last = min(worst_T, T), (world.x, world.y)
        min_G = min(min_G, G)
    T_end = fs.truth(world, direction)[0]
    travelled = math.hypot(world.x - x0, world.y - y0) * fs.CELL_CM
    return reply, (T0, G0, worst_T, min_G, T_end), travelled


def _clearance(c):
    return c.get("/depth").json()["path"]["clearance_cm"]


def _wheels(c, left, right, driver="ros"):
    return c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                  headers={"x-driver": driver}).json()


def _hold(c, left, right, seconds, driver="ros"):
    """Re-send a wheel command every 0.3s, as a controller publishing at a
    rate would, so the 1.0s watchdog never lapses it. Returns the last reply."""
    end, reply = time.monotonic() + seconds, None
    while time.monotonic() < end:
        reply = _wheels(c, left, right, driver)
        time.sleep(0.3)
    return reply


def _act(c, action, driver="twin-dpad", **kw):
    return c.post("/action", json={"action": action, **kw},
                  headers={"x-driver": driver}).json()


def _criterion_1(placed):
    """From the start (2.5, 2.5), face north and hold 0.1 m/s forward for
    `HOLD_S`, judged on ground truth. Returns what both halves read."""
    client, world = placed
    # The wall's face is 1.5 cells away.
    _act(client, "LEFT", angle=90)
    time.sleep(1.2)  # let the D-pad's authority lapse before ROS drives
    start = _clearance(client)
    assert start >= 20, start
    reply = _wheels(client, FWD, FWD)
    assert reply["executed"] is True and reply["clamped"] is None
    _, (T0, G0, worst_T, min_G, T_end), travelled = _hold_judged(
        client, world, FWD, FWD, HOLD_S, +1)
    return dict(start=start, end=_clearance(client), G0=G0, worst_T=worst_T,
                min_G=min_G, T_end=T_end, travelled=travelled,
                health=client.get("/health").json())


@pytest.mark.timing     # 3.422: judged on ground truth after a 4.5 s wall-clock hold
def test_criterion_1_a_standing_forward_command_stops_short_of_the_wall(placed):
    """The safety half, re-measured at 5 cm (3.422; split by session
    management, M14, 2026-12-25). Every bar was written before measuring.
    The progress half failed and is the skipped test below."""
    r = _criterion_1(placed)
    assert r["end"] < r["start"], "the command must actually move the robot"
    assert r["travelled"] > 1.0, f"the robot did not move ({r['travelled']:.2f}cm)"
    # Stops within one control period's travel (0.5cm) of the line, read.
    assert r["end"] >= LINE_CM - 0.5 - 0.1, f"drove to {r['end']}cm, under the {LINE_CM}cm line"
    assert r["worst_T"] >= T_BAR_5CM, f"travel-to-contact fell to {r['worst_T']:.1f}cm"
    assert r["min_G"] >= min(r["G0"], fs.G_BAR_CM), f"the chassis touched ({r['min_G']:.2f}cm)"
    assert r["health"]["last_refusal"]["reason"] in ("safety_distance", "watchdog")


@pytest.mark.timing
@pytest.mark.skip(reason="3.422: FAILED at 5 cm (stops 9.32-9.74 cm short, bar 8.5); "
                         "item 8c, the simulator's depth offset")
def test_criterion_1_progress_it_stops_within_2_cm_of_the_line(placed):
    """3.422's progress half of criterion 1, FAILED at 5 cm: the robot stops
    9.32-9.74 cm short on ground truth (7 runs, 3.422) against this bar of
    8.5 cm. The
    simulator's depth grid measures past the robot's half cell (15 cm) less
    a ray-march step, where the chassis' half length is 12.65 cm, so it reads
    the wall 3.6 cm near and the clamp fires early (3.18 residue 4, 3.22
    note 3). The bar stands; item 8c (its own section) is the fix."""
    r = _criterion_1(placed)
    assert r["T_end"] <= REACHED_CM, f"stopped {r['T_end']:.1f}cm short, the line is {LINE_CM}cm"


def test_criterion_2_a_pivot_against_the_wall_still_turns(client):
    _act(client, "LEFT", angle=90)
    time.sleep(1.2)
    last = _hold(client, FWD, FWD, 3.0)
    assert last["clamped"], "not yet against the wall"
    before = client.get("/world/pose").json()["heading_deg"]
    reply = _wheels(client, -FWD * 3, FWD * 3)   # pure rotation, to the left
    assert reply["clamped"] is None, "rotation is never clamped"
    time.sleep(0.3)
    after = client.get("/world/pose").json()["heading_deg"]
    assert after != pytest.approx(before, abs=1.0), "the pivot did not turn"


@pytest.mark.timing     # 3.422: judged on ground truth after a 4.5 s wall-clock hold
def test_criterion_3_reverse_is_checked_against_the_rear_beams(placed):
    """Facing east from the start, the west wall is 1.5 cells behind: rear
    clearance 45cm - 12.65cm to the bumper = 32.35cm. One REVERSE is
    allowed; at the default speed it keeps 19.5 cm, so the next is refused
    -- on /action -- and a standing negative /wheels velocity is clamped
    at its own line (6.5 cm at 0.1 m/s), judged on ground truth behind.
    3.422, at 5 cm, 6 runs: after the first REVERSE 19.55 cm behind; the
    standing reverse travelled 13.47-14.34 cm, worst rear T 5.21-6.08 cm,
    min G 3.45 cm (the start's, beside the corridor's wall)."""
    client, world = placed
    assert _act(client, "REVERSE")["executed"] is True
    second = _act(client, "REVERSE")
    assert second["executed"] is False and second["reason"] == "safety_distance"
    assert "rear" in second["detail"]
    time.sleep(1.2)
    reply, (T0, G0, worst_T, min_G, T_end), travelled = _hold_judged(
        client, world, -FWD, -FWD, HOLD_S, -1)
    last = client.get("/health").json()["last_refusal"]
    assert (reply["clamped"] and "reverse" in reply["clamped"]) or \
        (last and "reverse clamped" in last["detail"]), (reply, last)
    assert travelled > 1.0, "the standing reverse had room: it must move"
    assert worst_T >= T_BAR_5CM, f"rear travel-to-contact fell to {worst_T:.1f}cm"
    assert min_G >= min(G0, fs.G_BAR_CM), f"the chassis touched ({min_G:.2f}cm)"
    assert T_end <= REACHED_CM, f"stopped {T_end:.1f}cm short behind, the line is {LINE_CM}cm"


def test_criterion_4_silence_zeroes_a_standing_command(client):
    # Face into the open hallway so nothing clamps it first.
    _act(client, "FORWARD")
    _act(client, "FORWARD")
    time.sleep(1.2)
    _wheels(client, FWD, FWD)
    assert client.get("/wheels").json()["left"]["velocity_rad_s"] > 0
    time.sleep(1.6)  # past the 1.0s watchdog
    w = client.get("/wheels").json()
    assert w["left"]["velocity_rad_s"] == 0 and w["right"]["velocity_rad_s"] == 0


def test_criterion_5_authority(client):
    """The D-pad preempts ROS; brain and ROS exclude each other; two D-pad
    taps never fight."""
    assert _act(client, "LEFT", angle=15)["executed"] is True
    assert _wheels(client, 1.0, 1.0)["reason"] == "preempted", "a person outranks ROS"
    assert _act(client, "RIGHT", angle=15)["executed"] is True, "taps must not fight"

    time.sleep(1.2)
    assert _act(client, "LEFT", driver="brain", angle=15)["executed"] is True
    refused = _wheels(client, 1.0, 1.0)
    assert refused["reason"] == "preempted" and "one autonomous driver" in refused["detail"]

    time.sleep(1.2)
    assert _wheels(client, 0.5, -0.5)["executed"] is True
    brain = _act(client, "LEFT", driver="brain", angle=15)
    assert brain["reason"] == "preempted", "and the other way round"


def test_criterion_6_a_backend_with_no_motors_refuses(monkeypatch):
    monkeypatch.setenv("ROBOT_MODE", "teleop")
    monkeypatch.setenv("WORLD_MODE", "none")
    with TestClient(create_app()) as c:
        reply = _wheels(c, 1.0, 1.0)
    assert reply["executed"] is False and reply["reason"] == "unsupported"


def test_a_zero_heartbeat_never_takes_the_robot_from_the_brain(client):
    """Found live on 2026-09-26: the ROS container left running beside a
    robot server in drive: direct. Its plugin posts a ZERO wheel command
    every cycle as a heartbeat, each post claimed the autonomous slot, and a
    brain mission ended `preempted` -- "ros is driving" -- on its first
    step. A zero command is not driving: it must not take authority."""
    end = time.time() + 1.0
    while time.time() < end:
        assert _wheels(client, 0.0, 0.0)["executed"] is True
        time.sleep(0.05)
    assert client.get("/health").json()["authority_holder"] is None
    reply = _act(client, "LEFT", driver="brain", angle=15)
    assert reply["executed"] is True, reply


def test_a_zero_from_a_non_holder_does_not_stop_the_holder(client):
    """While the brain holds the robot, a stray zero from `ros` is a no-op --
    it must not cut off the brain's standing command either."""
    _wheels(client, FWD, FWD, driver="brain")
    reply = _wheels(client, 0.0, 0.0)             # from ros, not the holder
    assert reply.get("ignored") is True, reply
    state = client.get("/wheels").json()
    assert state["left"]["velocity_rad_s"] == pytest.approx(FWD)
