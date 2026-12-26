# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_monitor_stats_3385.py

3.385.F's follow-up: `GET /nav/stats`'s `monitor_stops` and `monitor_slows`
count collision_monitor's own state. They were inferred by pairing each
applied command with the newest `/cmd_vel_mux`, so a command that was still
ramping counted as slowed: 8 "slows" in an R6 run whose monitor never acted.
"""
import ast
import pathlib
import types

import pytest
import yaml

from tests.test_nav2_ready_gate import _bridge, _Manager
from tests.test_review_376h1 import bridge_mod  # noqa: F401  (the fixture)

IDLE, STOP, SLOW, APPROACH, LIMIT = range(5)      # nav2_msgs/CollisionMonitorState


def _tw(v, w=0.0):
    return types.SimpleNamespace(linear=types.SimpleNamespace(x=v), angular=types.SimpleNamespace(z=w))


@pytest.fixture
def b(bridge_mod, monkeypatch):  # noqa: F811
    monkeypatch.setattr(bridge_mod, "MONITOR_STATE", True)
    br = _bridge(bridge_mod, _Manager())
    br.count_publishers = lambda topic: 1 if topic == "/collision_monitor_state" else 0
    br._reset_stats()
    return br


def _mux(b, v):
    """The old pairing's input; the bridge no longer reads it."""
    getattr(b, "_on_mux", lambda _msg: None)(_tw(v))


def _state(b, action, name="PolygonSlow"):
    b._on_monitor_state(types.SimpleNamespace(action_type=action, polygon_name=name))


def _counts(b):
    s = b.nav_stats()
    return s["monitor_stops"], s["monitor_slows"]


def test_a_ramping_command_is_not_a_slowdown(b):
    """Red on the old pairing: the mux had already sent the next, faster
    command when the monitor's copy of the last one arrived."""
    for v in (0.05, 0.10, 0.15, 0.20):
        _mux(b, v)
        b._on_applied(_tw(v - 0.05))
    assert _counts(b) == (0, 0)


def test_the_monitors_own_state_is_counted_per_command(b):
    b._on_applied(_tw(0.2))
    for action in (SLOW, APPROACH, LIMIT):
        _state(b, action)
        b._on_applied(_tw(0.1))
    _state(b, APPROACH)
    b._on_applied(_tw(0.0))                # an approach limited to nothing is a stop
    _state(b, STOP)
    b._on_applied(_tw(0.0))
    _state(b, IDLE, "")
    b._on_applied(_tw(0.2))
    assert _counts(b) == (2, 3)
    assert b.nav_stats()["applied"] == 7


def test_a_reset_keeps_the_state_the_monitor_is_in(b):
    """It is published on a change only, so a reset must not forget it."""
    _state(b, SLOW)
    b._reset_stats()
    b._on_applied(_tw(0.1))
    assert _counts(b) == (0, 1) and b.nav_stats()["monitor_state"] == "slowdown"
    assert b.nav_stats()["monitor_polygon"] == "PolygonSlow"


def test_no_publisher_reads_as_not_known(b):
    b._on_applied(_tw(0.2))
    b.count_publishers = lambda topic: 0
    assert _counts(b) == (None, None)


@pytest.mark.parametrize("on", [True, False])
def test_the_bridge_listens_to_the_state_where_there_is_one(bridge_mod, monkeypatch, on):  # noqa: F811
    monkeypatch.setattr(bridge_mod, "MONITOR_STATE", on)
    subs = {}
    monkeypatch.setattr(bridge_mod.Bridge, "create_subscription",
                        lambda self, _type, topic, cb, *a, **kw: subs.setdefault(topic, cb))
    br = bridge_mod.Bridge()
    assert ("/collision_monitor_state" in subs) is on
    if on:
        assert subs["/collision_monitor_state"] == br._on_monitor_state


def test_humble_publishes_no_state_so_the_counts_are_null(bridge_mod):  # noqa: F811
    assert bridge_mod.MONITOR_STATE is False
    br = _bridge(bridge_mod, _Manager())
    br._reset_stats()
    _mux(br, 0.2)
    br._on_applied(_tw(0.1))
    assert _counts(br) == (None, None) and br.nav_stats()["monitor_state"] is None
    assert br.nav_stats()["applied"] == 1


def test_the_launch_turns_the_state_on_for_jazzy_only_where_the_bridge_listens(bridge_mod):  # noqa: F811
    bringup = pathlib.Path(__file__).resolve().parents[1] / "service/slam/src/picar_bringup"
    tree = ast.parse((bringup / "launch/picar.launch.py").read_text())
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "_for_jazzy")
            or (isinstance(n, ast.Assign) and n.targets[0].id == "JAZZY_BASE_CMD")]
    ns = {}
    exec(compile(ast.Module(keep, []), "launch", "exec"), ns)   # noqa: S102  (our own file)
    params = yaml.safe_load((bringup / "config/nav2.yaml").read_text())
    before = dict(params["collision_monitor"]["ros__parameters"])
    after = ns["_for_jazzy"]("nav2.yaml", params)["collision_monitor"]["ros__parameters"]
    assert "state_topic" not in before
    assert after["state_topic"] == bridge_mod.MONITOR_STATE_TOPIC
