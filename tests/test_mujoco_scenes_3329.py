# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C: the scenes on the MuJoCo body (`sim/mujoco_body/scenes/`) and
their records (`evaluations/mujoco-3329/C/results/`).

C1 is pinned (its bar, from the record, and its first rows re-run); C2, C3,
the shag and the corner have no bar until E, so their provenance (seed,
commit, row counts) is pinned and a prefix of each table is re-run against
its record, so a change to the body or the scenes that moves a prediction
fails here. Skipped cleanly without MuJoCo.
"""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco", reason="MuJoCo is optional: requirements-mujoco.txt (3.329)")

ROOT = Path(__file__).resolve().parents[1]
C = ROOT / "evaluations" / "mujoco-3329" / "C"

from sim.mujoco_body import model as M  # noqa: E402
from tests.mujoco_records import recorded_gains  # noqa: E402,F401  (3.402)
from sim.mujoco_body import scenes as SC  # noqa: E402

ROWS = {"c1.json": 24, "c2_board.json": 15, "c3_edges.json": 540, "shag.json": 80, "corner.json": 10}


def _mod(name):
    spec = importlib.util.spec_from_file_location(f"c_{name}", C / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(C))
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def runs():
    return _mod("runs")


@pytest.fixture
def runs_as_recorded(runs, recorded_gains):
    """`runs` with params.yaml as the C records read it (kp 200, 3.402):
    `runs.params()` is cached, so it is cleared on the way in and out."""
    runs.params.cache_clear()
    yield runs
    runs.params.cache_clear()


def _rec(name):
    return json.loads((C / "results" / name).read_text())


# -- the scene file and the builders ----------------------------------------------

def test_every_scene_value_is_a_placeholder():
    """C: every physical parameter of a scene is a [PLACEHOLDER] until D,
    marked so in the scene file."""
    for line in SC.SCENES.read_text().splitlines():
        body = line.split("#", 1)[0].strip()
        if not body or body.endswith(":") or ":" not in body:
            continue
        key = body.split(":")[0].strip()
        if key in ("heights_m", "note"):      # C's own text; the floor is params.yaml's
            continue
        assert "[PLACEHOLDER]" in line, line


def test_the_cell_and_the_scan_plane_are_the_houses_and_the_models():
    from sim.grid_world import OUTLINE_CELL_M
    assert SC.CELL_M == OUTLINE_CELL_M
    S = SC.load_scenes()
    plane = M.xacro_property("laser_z") + M.Geometry().wheel_r
    assert S["corner"]["step_height_m"] < plane          # S5: a step below the lidar's plane
    B = S["board"]
    assert SC.board_sagitta(B) + B["deck_thickness_m"] < plane


# B's model at the commit C branched from (origin/dev 2026-12-07), and the
# sha256 of its MJCF for scaled_house's boxes, visuals off (the visual mesh
# paths are absolute, so they would tie the hash to a checkout's place).
B_MODEL_COMMIT = "7df03cdba73a"
B_MJCF_SHA256 = "136c6a45845e1aa1b7c7d3ff8b0fab6bbddb18c4e3d398ebbdd3503cc3b2449b"


def _b_case():
    from sim.maps import build_world
    from sim.mujoco_body.params import load_params
    P = load_params()
    boxes = M.house_boxes(build_world("scaled_house"), P, SC.CELL_M)
    return P, {"boxes": boxes, "pose": (1.0, -2.0, 0.3), "floor": (3.0, -3.0, 4.0, 4.0), "visuals": False}


def test_the_scene_hooks_default_to_bs_mjcf_to_the_byte():
    """The orchestrator's condition (b), 2026-12-07: `mjcf(scene=, start_z=)`
    left at their defaults compile exactly B's model text."""
    import hashlib
    P, kw = _b_case()
    text = M.mjcf(P, M.Geometry(), **kw)
    assert hashlib.sha256(text.encode()).hexdigest() == B_MJCF_SHA256
    assert M.mjcf(P, M.Geometry(), scene=None, start_z=0.0, **kw) == text
    assert M.mjcf(P, M.Geometry(), scene={}, **kw) == text


def test_the_scene_hooks_default_to_bs_own_code():
    """The same against B's `model.py` itself, read from git at the commit C
    branched from (skipped where that commit is not in the clone)."""
    import types
    p = subprocess.run(["git", "show", f"{B_MODEL_COMMIT}:sim/mujoco_body/model.py"], cwd=ROOT,
                       capture_output=True, text=True)
    if p.returncode != 0:
        pytest.skip(f"{B_MODEL_COMMIT} is not in this clone")
    old = types.ModuleType("b_model")
    exec(compile(p.stdout, "b_model.py", "exec"), old.__dict__)
    P, kw = _b_case()
    for extra in ({}, {"visuals": True}):
        k = dict(kw, **extra)
        assert M.mjcf(P, M.Geometry(), **k) == old.mjcf(P, old.Geometry(), **k)


def test_the_board_weighs_what_the_file_says():
    from sim.mujoco_body.body import MujocoBody
    S = SC.load_scenes()
    b = MujocoBody(None, scene=SC.board((1.0, 0.0), 0.3, S), settle=False)
    bid = mujoco.mj_name2id(b.m, mujoco.mjtObj.mjOBJ_BODY, "board")
    assert b.m.body_subtreemass[bid] == pytest.approx(S["board"]["mass_kg"], rel=0.01)


def test_merge_does_not_repeat_a_shared_material():
    S = SC.load_scenes()
    a = SC.slab("a", (0, 0), 0.0, 0.01, 1, 1)
    b = SC.slab("b", (3, 0), 0.0, 0.01, 1, 1)
    m = SC.merge(a, b, SC.corner((6, 0), 0.0, S))
    assert m["asset"].count('name="mat_scene_hard"') == 1
    from sim.mujoco_body.body import MujocoBody
    MujocoBody(None, scene=m, settle=False)               # compiles


def test_the_placement_rule_is_3263s():
    """Open floor only (the cell and its eight neighbours plain), never
    within 1 m of the start, never cutting off floor; seeded."""
    from sim.maps import build_world
    w = build_world("scaled_house")
    cells = SC.open_cells(w, "t")
    assert cells and cells == SC.open_cells(w, "t") and cells != SC.open_cells(w, "u")
    start = (w.robot_x, w.robot_y)
    for cx, cy in cells[:40]:
        assert math.dist((cx, cy), start) * SC.CELL_M >= SC.KEEP_M
        assert all(w.layout[cy + j][cx + i] == "." for i in (-1, 0, 1) for j in (-1, 0, 1))


def test_a_scene_never_stands_in_the_houses_geometry():
    """Review: a slab, the corner or the board laid through a wall or under
    an object is refused by `footprint_clear`, on every row of the records."""
    from sim.maps import build_world
    w = build_world("scaled_house")
    wall = next((x, y) for y, row in enumerate(w.layout) for x, c in enumerate(row) if c == "#")
    on_wall = SC.cell_centre(wall)
    assert not SC.footprint_clear(w, [(on_wall, (0.05, 0.05), 0.0)])
    obj = next(iter(w.objects))
    assert not SC.footprint_clear(w, [(SC.cell_centre(obj), (0.05, 0.05), 0.7)])
    free = SC.cell_centre(SC.open_cells(w, "t")[0])
    assert SC.footprint_clear(w, [(free, (0.10, 0.10), 0.3)])


def test_the_corners_wall_side_is_independent_of_the_house():
    rows = _rec("corner.json")["rows"]
    pairs = {(x["house"], x["wall_side"]) for x in rows}
    assert pairs == {(h, s) for h in ("scaled_house", "home_first_floor") for s in ("left", "right")}


def test_a_lane_beyond_the_checks_cap_is_refused_not_read_as_blocked(runs):
    lanes = runs.lanes("scaled_house")
    with pytest.raises(ValueError, match="beyond"):
        lanes.lane_clear(0.0, 0.0, 0.0, SC.LANE_CAP_M + 0.1)


# -- the records ------------------------------------------------------------------

def _assert_in_history(sha, repo=ROOT):
    """3.356: `sha` must be an ancestor of HEAD; a shallow clone that cannot say skips."""
    p = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=repo, capture_output=True)
    if p.returncode == 0:
        return
    shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=repo, capture_output=True, text=True)
    if shallow.stdout.strip() == "true":
        pytest.skip(f"{sha} is not reachable in this shallow clone (rc {p.returncode}); `git fetch --deepen=400 origin dev` to check")
    pytest.fail(f"{sha} is not in HEAD's history")


def test_the_records_provenance_is_pinned():
    """Seed, friction, MuJoCo, row counts, one clean commit for all five
    tables, and that commit in this branch's history (C4: the tables were
    frozen there)."""
    commits = set()
    for name, n in ROWS.items():
        r = _rec(name)
        assert r["_rows"] == n == len(r["rows"]), name
        assert r["_seed"] == 0 and r["_friction"] == 1.0 and r["_env"]["mujoco"] == "4.1.0"
        assert not r["_commit"].endswith("+dirty"), name
        commits.add(r["_commit"])
    assert len(commits) == 1
    sha = commits.pop()
    _assert_in_history(sha)


def test_c1_is_met_in_the_record():
    r = _rec("c1.json")
    assert {(x["scene"], x["preferred_house"]) for x in r["rows"]} == {
        (k, h) for k, _ in _mod("runs").c1_scenes() for h in ("scaled_house", "home_first_floor")}
    for x in r["rows"]:
        assert x["max_displacement_m"] <= 0.001 and x["max_penetration_m"] <= 0.002 and x["met"], x


def test_the_tables_cover_every_condition_five_times(runs):
    c3 = _rec("c3_edges.json")["rows"]
    keys = {(x["edge"], x["height_m"], x["angle_deg"], x["speed_m_s"]) for x in c3}
    assert len(keys) == 9 * 3 * 4 and len(c3) == 5 * len(keys)
    c2 = _rec("c2_board.json")["rows"]
    assert sorted({x["speed_m_s"] for x in c2}) == [0.1, 0.2, 0.3] and len(c2) == 15
    assert len(_rec("shag.json")["rows"]) == 2 * (2 + 3 * 2) * 5
    assert len(_rec("corner.json")["rows"]) == 2 * 5


def _same(row, rec, skip=("placement",)):
    for k, v in rec.items():
        if k in skip:
            continue
        w = row[k]
        if isinstance(v, float) and w is not None:
            assert w == pytest.approx(v, rel=1e-3, abs=1e-4), k
        else:
            assert w == v, k


def _c1_job(x):
    """A C1 row's job: an edge scene's (kind, height) from its name."""
    arg = None
    if x["scene"].startswith("edge-"):
        _, kind, mm = x["scene"].split("-")
        arg = (kind, int(mm[:-2]) / 1000)
    return ("c1", (x["scene"], arg, x["house"]))


def _c3_job(x):
    return ("c3", (x["edge"], x["height_m"], x["angle_deg"], x["speed_m_s"], x["i"]))


def _shag_job(x):
    return ("shag", (x["floor"], x["test"], x["angle_deg"], x["speed_m_s"], x["i"]))


# The prefix (review: every kind of piece, the compliant slab and the
# calibration included): row indices in each record's own order.
@pytest.mark.parametrize("name,job_of,i", [
    ("c1.json", _c1_job, 0),                     # hardwood
    ("c1.json", _c1_job, 15),                    # a soft edge (12 mm), home_first_floor
    ("c1.json", _c1_job, 22),                    # the board
    ("c3_edges.json", _c3_job, 0),               # hard 3 mm, square, 0.05 m/s
    ("c3_edges.json", _c3_job, 387),             # soft 12 mm (block 6 of 60), 30 deg, 0.1 m/s, run 2
    ("c3_edges.json", _c3_job, 535),             # the shag's edge, 60 deg, 0.3 m/s
    ("c2_board.json", lambda x: ("c2", (x["speed_m_s"], x["i"])), 0),     # 3.329.C2's variant left it so: one a speed
    ("c2_board.json", lambda x: ("c2", (x["speed_m_s"], x["i"])), 5),
    ("c2_board.json", lambda x: ("c2", (x["speed_m_s"], x["i"])), 13),
    ("shag.json", _shag_job, 0),                 # on the pile, straight
    ("shag.json", _shag_job, 15),                # on the pile, a pivot
    ("corner.json", lambda x: ("corner", (x["speed_m_s"], x["i"])), 0),
    ("corner.json", lambda x: ("corner", (x["speed_m_s"], x["i"])), 7),    # the wall on the right
])
def test_a_prefix_of_each_record_reruns(runs_as_recorded, name, job_of, i):
    """The record's rows are this code's: re-run a few (a regression in the
    body or the scenes moves a prediction and fails here)."""
    rec = _rec(name)["rows"][i]
    kind, args = job_of(rec)
    row = runs_as_recorded.run_job((kind, args))
    _same(row, rec)
    assert row["placement"]["cell"] == rec["placement"]["cell"]


def test_the_page_is_what_the_records_build():
    page = _mod("results_page")
    assert (C / "results.html").read_text() == page.render()
    assert "C1: <span class=\"met\">MET</span>" in page.render()


def test_no_video_is_committed():
    p = subprocess.run(["git", "ls-files", str(C)], cwd=ROOT, capture_output=True, text=True, check=True)
    assert not [f for f in p.stdout.split() if f.endswith(".mp4")]


# -- 3.329.C2: the board rocked back, the board on the rug ------------------------

C2 = ROOT / "evaluations" / "mujoco-3329" / "C2"


def test_the_rocked_board_weighs_what_the_file_says_and_rests_far_end_down():
    """The rocked board's mass is the file's (its mesh a 24-segment half-
    cylinder, so within 1 %), its centre of mass over the rocker's axis, and,
    settled, it lies at asin(2R / L) with the near end (-x) raised."""
    from sim.mujoco_body.body import MujocoBody
    S = SC.load_scenes()
    assert SC.board_rocked_com_over_axis(S) > 0
    b = MujocoBody(None, scene=SC.board_rocked((1.0, 0.0), 0.0, S))
    bid = mujoco.mj_name2id(b.m, mujoco.mjtObj.mjOBJ_BODY, "board")
    assert b.m.body_subtreemass[bid] == pytest.approx(S["board"]["mass_kg"], rel=0.01)
    b.advance(1.0)
    R = b.d.xmat[bid].reshape(3, 3)
    assert math.degrees(math.acos(R[2, 2])) == pytest.approx(math.degrees(SC.board_rocked_tilt(S)), abs=1.0)
    assert R[2, 0] < 0          # the body's x axis (towards the far end) points down


def test_a_rocker_that_would_rest_level_is_refused():
    S = SC.load_scenes()
    S["board_rocked"] = dict(S["board_rocked"], rocker_width_m=S["board"]["deck_width_m"])
    with pytest.raises(ValueError, match="centre of mass"):
        SC.board_rocked((0.0, 0.0), 0.0, S)


def test_the_rug_carries_its_solref_to_the_rover_and_the_board():
    S = SC.load_scenes()
    soft = {"timeconst": 0.08, "damping": 0.7, "mu": 1.0}
    frag = SC.rug_under_board((0.0, 0.0), 0.0, -1.0, S, soft)
    for g in SC.ROVER_GEOMS + SC.BOARD_GEOMS:
        assert f'geom1="rug" geom2="{g}"' in frag["contact"], g
    assert '<exclude body1="rug_body" body2="board"/>' in frag["contact"]
    assert f'friction="{S["rug"]["board_friction"]}' in frag["contact"]


C2_ROWS = {"r1_rest.json": 4, "c2_board_rocked.json": 15, "c2_board_rug.json": 15}


def _rec2(name):
    return json.loads((C2 / "results" / name).read_text())


@pytest.fixture(scope="module")
def runs2():
    spec = importlib.util.spec_from_file_location("c2_runs", C2 / "runs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_c2_records_provenance_is_pinned():
    """Seed, friction, MuJoCo, row counts, one clean commit for the three
    records, in this branch's history (C4: frozen after it)."""
    commits = set()
    for name, n in C2_ROWS.items():
        r = _rec2(name)
        assert r["_rows"] == n == len(r["rows"]), name
        assert r["_seed"] == 0 and r["_friction"] == 1.0 and r["_env"]["mujoco"] == "4.1.0"
        assert not r["_commit"].endswith("+dirty"), name
        commits.add(r["_commit"])
    assert len(commits) == 1
    sha = commits.pop()
    _assert_in_history(sha)


def test_r1_and_r2_are_met_in_the_records():
    r1 = _rec2("r1_rest.json")
    assert r1["_r1_met"] and {(x["scene"], x["preferred_house"]) for x in r1["rows"]} == {
        (v, h) for v in ("rocked", "rug") for h in ("scaled_house", "home_first_floor")}
    for x in r1["rows"]:
        assert x["max_displacement_m"] <= 0.001 and x["max_penetration_m"] <= 0.002 and x["met"], x
    # the houses the runs took (review): the rug fell back to home_first_floor
    # in both, so R1 is NOT RUN for the rug in scaled_house, and says so
    assert {(x["scene"], x["house"]) for x in r1["rows"]} == {
        ("rocked", "scaled_house"), ("rocked", "home_first_floor"), ("rug", "home_first_floor")}
    spec = importlib.util.spec_from_file_location("c2_page_r1", C2 / "results_page.py")
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    assert page.r1_not_run(r1) == [("rug", "scaled_house")]
    q = _rec2("c2_board_rocked.json")["_r2"]
    assert q["met"] and q["worst_tilt_error_deg"] <= 1.0 and q["least_near_underside_over_plate_at_start_m"] > 0


def test_the_c2_tables_cover_every_speed_five_times():
    for name in ("c2_board_rocked.json", "c2_board_rug.json"):
        rows = _rec2(name)["rows"]
        assert sorted({x["speed_m_s"] for x in rows}) == [0.1, 0.2, 0.3] and len(rows) == 15
        assert {x["variant"] for x in rows} == {name.split("_")[-1][:-5]}


@pytest.fixture
def runs2_as_recorded(runs2, recorded_gains):
    """`runs2` with params.yaml as the C2 and R1 records read it (kp 200,
    3.402): its C module's `params()` is cached, so it is cleared on the way
    in and out."""
    runs2.C.params.cache_clear()
    yield runs2
    runs2.C.params.cache_clear()


@pytest.mark.parametrize("name,i", [
    ("c2_board_rocked.json", 0), ("c2_board_rocked.json", 12),
    ("c2_board_rug.json", 1), ("c2_board_rug.json", 14),
])
def test_c2_record_rows_rerun(runs2_as_recorded, name, i):
    rec = _rec2(name)["rows"][i]
    row = runs2_as_recorded.run_job(("c2v", (rec["speed_m_s"], rec["i"], rec["variant"])))
    _same(row, rec)
    assert row["placement"]["cell"] == rec["placement"]["cell"]


def test_an_r1_row_reruns(runs2_as_recorded):
    rec = _rec2("r1_rest.json")["rows"][2]
    row = runs2_as_recorded.run_job(("r1", (rec["scene"], rec["preferred_house"])))
    _same(row, rec)


def test_the_c2_page_is_what_the_records_build():
    spec = importlib.util.spec_from_file_location("c2_page", C2 / "results_page.py")
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    assert (C2 / "results.html").read_text() == page.render()
    assert "R1: <span class=\"met\">MET</span>" in page.render()


def test_the_history_guard_fails_in_a_full_repo_and_skips_in_a_shallow_one(tmp_path):
    """3.356 B3: a sha off the branch fails in full history; the same miss in a shallow clone skips."""
    def git(*a, cwd):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout.strip()
    full = tmp_path / "full"
    full.mkdir()
    git("init", "-q", "-b", "main", cwd=full)
    for n in "abc":
        (full / n).write_text(n)
        git("add", ".", cwd=full)
        git("commit", "-qm", n, cwd=full)
    head = git("rev-parse", "HEAD", cwd=full)
    first = git("rev-list", "--max-parents=0", "HEAD", cwd=full)
    git("checkout", "-q", "-b", "side", first, cwd=full)
    (full / "s").write_text("s")
    git("add", ".", cwd=full)
    git("commit", "-qm", "s", cwd=full)
    off = git("rev-parse", "HEAD", cwd=full)
    git("checkout", "-q", "main", cwd=full)
    _assert_in_history(first, full)
    with pytest.raises(pytest.fail.Exception):
        _assert_in_history(off, full)
    with pytest.raises(pytest.fail.Exception):
        _assert_in_history("1234567", full)
    shallow = tmp_path / "shallow"
    git("clone", "-q", "--depth=1", full.as_uri(), str(shallow), cwd=tmp_path)
    assert git("rev-parse", "--is-shallow-repository", cwd=shallow) == "true"
    with pytest.raises(pytest.skip.Exception):
        _assert_in_history(first, shallow)
    _assert_in_history(head, shallow)
