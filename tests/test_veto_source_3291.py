# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_veto_source_3291.py -- 3.291: the veto run's source tag reads the
guard, never an English word (`docs/plans/ros-alignment/3.291-veto-stall-source.md`).

The Rover's logs of 2026-12-01 read `"source": "the"` on every tilt-refused
veto stall: `robot/veto_run.py`'s tag pattern took the first `(word ` of the
tilt guard's "tilt: backing away (the rear dipped 0.72cm)".

1. The reading: every message the robot server and the guards can build
   (`robot/safety.py`, `robot/tilt_guard.py`, `robot/drop_guard.py`,
   `robot/stairs_guard.py`, swept from their source text with an English
   phrase in every placeholder; and the real ones, built by the guards) reads
   a guard's tag or None.
2. Tilt is named, and 3.260's counting is unchanged for every tag it counts.
3. The log: the real app, its tilt guard tripped, refusing nav2's twists:
   `GET /world/goal` says `source: tilt`; explore logs `"source": "tilt"` and
   `refused N s (tilt)`.
"""
import ast
import json
import logging
import re
import time
from pathlib import Path

import pytest

from robot.veto_run import (COUNTED_TAGS, GUARD_NAMES, VETO_GAP_S, VetoRun, counted_tag,
                            counts_as_halt, edge_tag, source_tag)

ROOT = Path(__file__).resolve().parents[1]
GUARD_FILES = ("robot/safety.py", "robot/safety_geometry.py", "robot/safety_hold.py",
               "robot/tilt_guard.py", "robot/drop_guard.py",
               "robot/stairs_guard.py")
# Placeholders filled with prose: a tag must come from the code's own text,
# never from whatever a value interpolated into it says.
PROSE = "the rear dipped 0.72"
# One-word tags the code writes (every other tag is snake_case).
ONE_WORD_TAGS = set(GUARD_NAMES) | {"retrace"}


def _code_names():
    """Every snake_case string literal in the guards: the names a tag may be."""
    names = set()
    for f in GUARD_FILES + ("robot/server.py",):
        for node in ast.walk(ast.parse((ROOT / f).read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.update(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", node.value))
    return names | ONE_WORD_TAGS


def _render(node):
    """A string expression's text, every placeholder replaced by `PROSE`; None
    for anything not built from string pieces."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else PROSE for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _render(node.left), _render(node.right)
        if a is None and b is None:
            return None
        return (a if a is not None else PROSE) + (b if b is not None else PROSE)
    if isinstance(node, ast.IfExp):
        return _render(node.body)
    return None


def _swept_messages():
    """Each guard file's string expressions (not docstrings), rendered, as
    (file, line, text, whole): every expression, each piece of a `+` chain
    and both arms of an `if/else` on its own; `whole` for one that is not
    part of a larger string expression (it may be a whole clearance source)."""
    out = []
    for f in GUARD_FILES:
        tree = ast.parse((ROOT / f).read_text())
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))
                and n.body and isinstance(n.body[0], ast.Expr)
                and isinstance(n.body[0].value, ast.Constant)}
        inner, part = set(), set()
        for n in ast.walk(tree):
            if isinstance(n, ast.JoinedStr):
                inner.update(id(v) for v in n.values)          # an f-string's own pieces
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
                part.update((id(n.left), id(n.right)))
            elif isinstance(n, ast.IfExp):
                part.update((id(n.body), id(n.orelse)))
        for node in ast.walk(tree):
            if id(node) in docs or id(node) in inner:
                continue
            parts = [node.body, node.orelse] if isinstance(node, ast.IfExp) else [node]
            for p in parts:
                text = _render(p)
                if text and "(" in text:
                    out.append((f, node.lineno, text, id(node) not in part))
    return out


# ---------- 1. the reading ----------

def test_c1_every_swept_message_reads_a_guards_tag_or_none():
    names = _code_names()
    swept = _swept_messages()
    assert len(swept) > 30, len(swept)
    bad = []
    for f, line, text, whole in swept:
        # As it stands, as a verb's refusal, and (a whole one) as the source
        # a clamp names in parentheses.
        for d in (text, "Blocked FORWARD: " + text) + (
                ("forward clamped: 3cm <= 20cm (" + text + ")",) if whole else ()):
            tag = source_tag(d)
            if tag is not None and (tag not in names or ("_" not in tag and tag not in ONE_WORD_TAGS)):
                bad.append((f, line, d, tag))
    assert not bad, bad[:10]


# The real messages, as the guards build them, and the tag each must read.
REAL = [
    # the tilt guard (robot/tilt_guard.py)
    ("tilt: backing away (the rear dipped 0.72cm)", "tilt"),
    ("tilt: backing away (the front dipped 1.4cm, on a resume)", "tilt"),
    ("tilt hold (the rear dipped 0.72cm); clear it on the twin", "tilt"),
    ("tilt backing (the front dipped 1.4cm); clear it on the twin", "tilt"),
    ("tilt holding (the front dipped 1.4cm); clear it on the twin", "tilt"),
    ("tilt_unusable: the IMU stopped reporting", "tilt_unusable"),
    ("tilt guard failed", "tilt"),
    ("Blocked FORWARD: tilt hold (the rear dipped 0.72cm); clear it on the twin", "tilt"),
    # the tilt clause first, a translation clamp after it
    ("tilt: backing away (the rear dipped 0.72cm); forward clamped: 1.0cm <= 20cm (depth_grid)",
     "tilt"),
    # the stairs guard (robot/stairs_guard.py), as a pivot and as a clearance source
    ("pivot clamped (stairs_pivot: a corner would come within 3.0cm of stairs zone s1 "
     "(line 30cm, pose stale))", "stairs_pivot"),
    ("pivot refused (stairs_pivot: a corner would come within 3.0cm of stairs zone s1 "
     "(line 30cm))", "stairs_pivot"),
    ("forward clamped: 0.0cm <= 20cm (stairs near, and the robot has lost where it is)", "stairs"),
    ("forward clamped: 0.0cm <= 20cm (stairs file damaged: re-send the zones)", "stairs"),
    ("forward clamped: 0.0cm <= 20cm (stairs guard failed)", "stairs"),
    ("forward clamped: 4.0cm <= 20cm (stairs_armed)", "stairs_armed"),
    # the drop guard (robot/drop_guard.py)
    ("forward clamped: 0.5cm <= 20cm (drop_edge)", "drop_edge"),
    ("pivot clamped (drop_pivot_edge)", "drop_pivot_edge"),
    ("reverse clamped: 0.0cm <= 20cm (drop_unusable)", "drop_unusable"),
    # robot/safety.py
    ("forward clamped: 0.5cm <= 20cm (floor_band)", "floor_band"),
    ("Blocked REVERSE: rear clearance=0.0cm < min=20cm (scan_footprint (retrace))",
     "scan_footprint"),
    ("Blocked REVERSE: rear clearance=0.0cm < min=20cm (retrace) [track 12 poses, 9 cells "
     "(oldest 4s); best lane 8cm at +3deg; scan 40ms old]", "retrace"),
    ("Blocked REVERSE: rear clearance=0.0cm < min=20cm (astern_occluded) [track 0 poses, "
     "0 cells; best lane 0cm at +0deg]", "astern_occluded"),
    ("turn left clamped: a corner would come within 1.0cm < 1.3cm (scan_footprint)",
     "scan_footprint"),
    # read none, as before 3.291 (`robot/veto_run.py` `_TAG`: explore's wall runs)
    ("turn left clamped: a corner would come within 1.0cm < 1.3cm (scan_footprint, aged 3.0 deg)",
     None),
    ("rear clearance 4.0cm reached min=20.0cm (depth_grid)", "depth_grid"),
    ("line-up LEFT 5 deg refused (Blocked LEFT: no wheel feedback)", None),
    ("Blocked FORWARD: stopped after 0.4cm through ROS -- the wheels did not carry it out "
     "(the safety vet, or the chain, held them)", None),
    # robot/server.py's own tilt refusal (reason "tilt", never a veto run)
    ("the tilt guard is backing the robot away from an edge", None),
    # a colon after a plain word is prose, not a tag (review)
    ("forward clamped: 3cm <= 20cm (note: lidar stale)", None),
    ("no tag here", None),
    ("", None),
]


@pytest.mark.parametrize("detail,tag", REAL)
def test_c1_the_real_messages_read_their_guard(detail, tag):
    assert source_tag(detail) == tag


def test_c1_the_tilt_guards_own_messages_read_tilt():
    """Built by the guard itself, in every state that refuses."""
    from robot.tilt_guard import HOLDING, TiltGuard
    from tests.test_tilt_guard import Body, _dip_deg

    b = Body()
    g = TiltGuard(b, clock=b.clock)
    g.update(-1)
    b.att["pitch_deg"] = -_dip_deg(0.0072 * 1.5)        # the tail dips reversing
    g.update(-1)
    msgs = [g.limit(-0.3, 0.0)[2], g.limit(0.0, 1.0)[2], g.refuses_verb()]
    assert "(the rear dipped" in msgs[0]                 # the 2026-12-01 prose
    g.stop_backoff("a person's Stop")
    assert g.state == HOLDING
    msgs += [g.limit(0.3, 0.0)[2], g.refuses_verb()]
    assert all(m for m in msgs), msgs
    assert [source_tag(m) for m in msgs] == ["tilt"] * len(msgs), msgs


# ---------- 2. tilt named; 3.260's counting unchanged ----------

def test_c2_tilt_is_named_and_still_counts_only_as_3245_did():
    tilt = "tilt: backing away (the rear dipped 0.72cm)"
    assert source_tag(tilt) == "tilt"
    assert "tilt" not in COUNTED_TAGS
    # Not a counted tag: a tilt refusal extends the run only when the twist
    # was halted outright (3.245), as before.
    assert counted_tag(tilt) is None and edge_tag(tilt) is None
    assert counts_as_halt(tilt, True) and not counts_as_halt(tilt, False)
    # A translation clamp after the tilt clause still counts by its own tag,
    # and names the run.
    both = tilt + "; forward clamped: 1.0cm <= 20cm (depth_grid)"
    assert counted_tag(both) == "depth_grid"
    run = VetoRun()
    run.note(1.0, tilt)
    assert run.snapshot(1.0)["source"] == "tilt"
    run.note(1.05, both)
    assert run.snapshot(1.05)["source"] == "depth_grid"


@pytest.mark.parametrize("tag", COUNTED_TAGS)
def test_c2_every_counted_tag_reads_as_before(tag):
    for d in (f"forward clamped: 0.5cm <= 20cm ({tag})",
              f"reverse clamped: 0.0cm <= 20cm ({tag} (retrace))",
              f"tilt hold (the rear dipped 1cm); forward clamped: 0.5cm <= 20cm ({tag})",
              f"pivot clamped (drop_pivot_edge); reverse clamped: 0.0cm <= 20cm ({tag})"):
        assert counted_tag(d) == tag, d
        assert counts_as_halt(d, False), d


# ---------- 3. the log, in the simulator ----------

@pytest.mark.timing      # real sleeps: the run's for_s against VETO_GAP_S (review)
def test_c3_a_tilt_refused_goal_reads_tilt_on_the_server_and_in_explores_log(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    import robot.server as server
    from brain.explore import VETO_STALL_S
    from tests.test_fast_stall import _agent, _hold, _run_goal
    from tests.test_ros_goals import world_with
    from tests.test_ros_world import FakeTruth

    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    world, _ = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    with TestClient(server.create_app()) as client:
        g = client.app.state.tilt_guard
        assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
        # The guard's own trip (the tail over an edge), then a person's Stop:
        # it holds, refusing every move with its prose.
        with g._lock:
            g.base_pitch = g.base_roll = 0.0
            g.rear_drop = 0.0072
            g._trip("rear", 4.0, 0.0, g._clock())
        g.stop_backoff("a person's Stop")
        assert _hold(client, VETO_STALL_S + 0.5, "ros")
        last = client.get("/health").json()["last_refusal"]
        assert "(the rear dipped" in last["detail"], last
        vetoed = client.get("/world/goal").json()["vetoed"]
        assert vetoed["source"] == "tilt", vetoed
        assert vetoed["for_s"] >= VETO_STALL_S
        time.sleep(VETO_GAP_S + 0.3)

    # Explore, given a run whose source is the one the server just reported
    # (injected into the fake nav2's reply: this half pins explore's event and
    # line, the half above the server's reading), logs it as `tilt`.
    grid, nav, agent = _agent()
    real = nav.get_goal

    def get_goal():
        reply = real()
        if "vetoed" in reply:
            reply["vetoed"]["source"] = vetoed["source"]
        return reply

    nav.get_goal = get_goal
    with caplog.at_level(logging.INFO, logger="explore"):
        ended = _run_goal(grid, agent)
    assert ended and ended[0]["state"] == "stalled"
    lines = [r.getMessage() for r in caplog.records if '"veto_stall"' in r.getMessage()]
    assert lines and '"source": "tilt"' in lines[0], lines
    rec = json.loads(lines[0].split("explore ", 1)[1])
    assert rec["source"] == "tilt"
    assert re.search(r"refused \d+\.\d s \(tilt\)", agent.last_event), agent.last_event
