# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.351: the numbers of MuJoCo's re-run under the fixed judge, pinned
(CLAUDE.md section 7: "record the numbers in the plan entry and pin them in a
test"). The records are in evaluations/engine-reeval-3332/R1/results/mujoco-3351/;
docs/plans/ros-alignment/3.351-r1-judge-fixes.md has each number's reading.

These read committed records; they do not run an engine."""

import json
from pathlib import Path

import pytest

OUT = (Path(__file__).resolve().parent.parent / "evaluations" / "engine-reeval-3332" / "R1"
       / "results" / "mujoco-3351")
HARNESS = "33648557b492"          # every re-run record was made by this judge (2598524b9)


def _load(name):
    return json.loads((OUT / name).read_text())


# -- the probes (J1, J3, J4(a), J5, J5b, J6) ------------------------------------------

def test_j1_every_probe_brake_passes_and_fails_at_half_mu():
    d = _load("h0-probe-j1.json")
    assert d["n"] == 9 and d["j1a"] == 9 and d["j1b_fail"] == 9   # passes; fails at mu / 2
    for b in d["brakes"]:
        assert b["com_peak_m"] >= b["floor_measured_m"] * 0.98
        assert b["fn_impulse_over_mgT"] == pytest.approx(1.0, abs=1e-3)


def test_j2_j3_mujoco_passes_check_adapter_and_the_seam_check():
    d = _load("check-adapter-j2-j3.json")
    assert d["check_adapter"] == [] and d["seams"]["errs"] == []
    assert d["seams"]["record"]["speed_diff_max_m_s"] < 1e-5


def test_j4a_the_spill_run_fails_at_mujocos_own_zeta():
    """J4(a) FAILED: 3.669 mm at 0 N, judged 3.08 mm against 3 mm at zeta 0.302."""
    d = _load("h7-spill-j4.json")
    c = d["h12_depth"]["wheel_floor_contact"]
    assert c["depth_mm"] == pytest.approx(3.669, abs=0.002) and c["force_n"] == pytest.approx(0.0, abs=1e-6)
    assert d["h12_depth"]["wheel_floor_judged_mm"] == pytest.approx(3.08, abs=0.01)
    assert c["zeta"] == pytest.approx(0.302, abs=0.001)
    assert d["h12_depth"]["pass"] is False


def test_j5_fails_as_written_and_j5b_closes_on_every_probe():
    cases = _load("balance-probe-j5.json")["cases"]
    assert len(cases) == 6
    h2 = [c for c in cases if c["scene"] == "H2"]
    assert [round(c["worst_full_force_err"], 3) for c in h2] == [0.14, 0.146, 0.147]
    assert all(not c["full_within_10pct"] for c in h2)            # friction is not the cause
    for c in cases:
        assert c["j5b_impulse"]["pass"] is True
        assert c["j5b_impulse"]["worst_error"] < 2e-6
        assert sum(c["j5b_impulse"]["dropped"].values()) == 1      # the first interval only


def test_j6_the_sheet_does_not_hold_mujocos_wheel():
    """H7's sheet failures: wheel L2 sits at the same depth and load on the
    sheet as on bare floor; the sheet pair carries almost nothing."""
    d = _load("h7-sheet-j6.json")
    bare = d["rows"]["bare_floor"][-1]
    on = d["rows"]["on_sheet"][-1]
    assert bare["floor_depth_mm"] == pytest.approx(1.071, abs=0.005)
    assert bare["floor_fn_n"] == pytest.approx(3.93, abs=0.01)
    assert bare["linear_k_depth_mm"] == pytest.approx(0.82, abs=0.005)
    assert on["floor_depth_mm"] == pytest.approx(bare["floor_depth_mm"], abs=0.01)
    assert on["floor_fn_n"] == pytest.approx(bare["floor_fn_n"], abs=0.05)
    assert on["sheet_depth_mm"] == pytest.approx(1.55, abs=0.01) and on["sheet_fn_n"] < 0.05
    assert d["sheet_verdict"]["pass"] is False


def test_j6_mujocos_landing_wheel_reaches_zero_force_while_still_sinking():
    """H9's wheel-floor failures: R0 landing on the lower floor. The force
    trace is smooth (not chatter): it reaches 0 N while the wheel still sinks,
    and averaging over 5 ms still leaves steps over 3 mm."""
    d = _load("h9-drop-j6.json")
    v = d["verdict"]
    assert v["wheel_floor_pass"] is False
    assert v["contact"]["depth_mm"] == pytest.approx(3.733, abs=0.002) and v["contact"]["force_n"] < 1e-6
    st = d["steps"]
    sinking_at_zero = [s for s in st if s["fn_n"] < 0.01 and (s["rate_m_s"] or 0) > 0.05]
    assert len(sinking_at_zero) >= 10 and max(s["depth_mm"] for s in sinking_at_zero) > 3.7
    assert d["summary"]["over_limit_on_mean_5ms"] == 23 and d["summary"]["over_limit_per_step"] == 39


# -- the re-run, per scene ------------------------------------------------------------

SCENES = {
    # scene-only: (runs, R1 (failed, unverified), after (failed, unverified),
    #              {transition: count} (J5b), failing clauses after (J5b))
    "H7-compliant": (648, (358, 0), (311, 0), {"False -> True": 47},
                     {"wheel_floor": 64, "body:sheet:wheel": 270}),
    # H9: the 12 are 6 runs' different landing under J2's rigid chassis, now
    # unverified on amendment 11's push bound like every H9 run
    "H9-compliant": (1104, (370, 734), (358, 746), {"False -> None": 12},
                     {"wheel_floor": 358, "unverified": 746}),
    # H8: 9 newly failed are J2's different sofa landing (amendment 9 fails
    # them too); the unverified moves are amendment 11's push bound on legs
    "H8-compliant": (1822, (180, 1521), (92, 1668),
                     {"False -> None": 94, "True -> None": 76, "None -> True": 14,
                      "False -> True": 3, "None -> False": 9},
                     {"unverified": 1668, "wheel_floor": 82, "body:spoke0:wheel": 10}),
    # H2: R1's 3 balance failures (the pivots) pass; 26 fail J5b on a "vertical"
    # interval on the held block's edge (h2-cutoff-j6.json); 2 cushion wheel-floor
    "H2-compliant": (2168, (3, 1313), (28, 904),
                     {"False -> True": 3, "None -> True": 382, "True -> None": 1,
                      "None -> False": 28},
                     {"unverified": 904, "balance_impulse(J5b)": 26, "wheel_floor": 2}),
}


@pytest.mark.parametrize("key", sorted(SCENES))
def test_rerun_before_and_after(key):
    runs, before, after, moved, clauses = SCENES[key]
    c = _load(f"{key}.compare.json")
    rec = _load(f"{key}.json")
    assert c["complete"] is True and rec["complete"] is True
    assert {p["harness_source"] for p in rec["prov"]} == {HARNESS}
    assert c["matched_runs"] == c["runs"] == runs
    assert c["bars_r1_same_runs"]["H12.depth"]["value"] == "%d failed, %d unverified" % before
    assert c["bars_after"]["H12.depth"]["value"] == "%d failed, %d unverified" % after
    # every run whose verdict changed, and how
    tr = {k: v for k, v in c["h12_depth_transitions_j5b"].items() if k.split(" -> ")[0] != k.split(" -> ")[1]}
    assert tr == moved
    assert c["failing_clauses_after_j5b"] == clauses


def test_h7_under_j5_as_written_fails_the_same_runs_and_leaves_24_unverified():
    """J5's own verdict, beside the gate's: the same 311 fail; the 24 runs with
    no at-rest sample are unverified (the merge read J5b's verdict as J5's
    until the code review)."""
    c = _load("H7-compliant.compare.json")
    assert c["h12_depth_transitions"] == {"True -> True": 267, "True -> None": 23,
                                          "False -> False": 311, "False -> True": 46,
                                          "False -> None": 1}
    assert c["failing_clauses_after"]["unverified"] == 24


def test_j2a_h8s_chassis_on_the_spoke_is_within_its_cap_and_the_rigid_max():
    """J2(a): the 10 units of R1's chassis failures on H8's star now read the
    nose at 0.04-0.05 mm against the 1 mm edge cap, within 0.1 mm of the
    deepest chassis contact H8's rigid runs recorded under that cap."""
    c = _load("H8-compliant.compare.json")
    ten = {x["id"] for x in c["rows"] if any(w.endswith(":chassis") for w in x["before_why"])}
    assert len(ten) == 10
    runs = {_rid(r): r for r in _load("H8-compliant.json")["runs"]}
    rigid_max = 0.042                       # R1's H8 rigid runs, spoke0 under the 1 mm cap
    for i in ten:
        b = runs[i]["metrics"]["h12_depth"]["bodies"]["spoke0"]
        assert b["contact"]["part_kind"] == "chassis" and b["limit_mm"] == 1.0 and b["pass"]
        assert b["depth_mm"] <= b["limit_mm"] and b["depth_mm"] <= rigid_max + 0.1
        assert b["depth_mm"] == pytest.approx(0.045, abs=0.006)


def test_h8_highcentre_fails_under_the_rigid_chassis_on_20_points():
    """H8.J.highcentre was met on R1's runs (the compliant nose sank into the
    spoke); under J2 the rigid nose stops at the spoke's face and 20 of 108
    points lift no wheel in every seed. Recorded FAILED, not re-scoped."""
    c = _load("H8-compliant.compare.json")
    assert c["bars_r1_same_runs"]["H8.J.highcentre"]["pass"] is True
    assert c["bars_after"]["H8.J.highcentre"]["pass"] is False
    hc = _load("H8-compliant.json")["bars"]["H8.J.highcentre"]
    assert len(hc["detail"]["points_failed"]) == 20 and len(hc["points_met"]) == 88


def _rid(r):
    m = r.get("metrics") or {}
    return json.dumps([r.get("case"), r.get("point_id"), r.get("seed"), r.get("speed"),
                       r.get("angle_deg"), r.get("phase"), m.get("mode")], sort_keys=True,
                      default=str)


def test_h0_rerun_is_r1s_runs_and_j1_clears_every_brake():
    """H0 under J1: R1's 1,217 friction-floor failures go to 0; every brake's
    CoM peak is at or over 0.98 of the floor from its measured normal force,
    and its normal impulse is m g T. The runs themselves are R1's (J2 does
    not touch a flat floor), so only the judge changed."""
    c = _load("H0-all.compare.json")
    assert c["complete"] is True and c["r1_runs_matched"] == 1586
    assert c["bars_r1_same_runs"]["H12.friction_floor"] == {"pass": False, "value": 1217}
    assert c["bars_after"]["H12.friction_floor"] == {"pass": True, "value": 0}
    rec = _load("H0-all.json")
    assert {p["harness_source"] for p in rec["prov"]} == {HARNESS}
    assert rec["bars"]["H12.friction_floor"]["detail"]["r1_net_travel_short"] == 1217
    brakes = [r for r in rec["runs"] if r["phase"] == "brake"]
    assert len(brakes) == 1464
    for r in brakes:
        m = r["metrics"]
        assert m["com_peak_m"] >= 0.98 * m["floor_measured_m"]
        assert m["fn_impulse_over_mgT"] == pytest.approx(1.0, abs=1e-3)
        assert m["com_peak_m"] < 0.98 * m["floor_measured_half_mu_m"]     # J1(b) on every brake


def test_h2s_j5b_failures_are_the_vertical_cutoff_on_the_held_blocks_edge():
    """J6 on H2's 26 J5b failures (13 runs, each with its phase 3): each has
    exactly one interval over 10 %, an interval J5b calls vertical (every
    |n_z| >= 0.95, so no friction allowance) on the held block's edge at n_z
    0.952-0.977. MuJoCo's full contact force, friction included, closes it to
    0.03 %, and so would the cone bound on every interval. The probe
    reproduces each recorded verdict, phase 2's and phase 3's. Recorded
    FAILED; J5b is not changed."""
    d = _load("h2-cutoff-j6.json")
    assert d["summary"]["runs_failing_j5b"] == 26 and d["summary"]["cases"] == 13
    runs = _load("H2-compliant.json")["runs"]
    rec = {(r["case"]["sink_mm"], r["point_id"], r["seed"]): r for r in runs
           if r["phase"] == 3 and r["case"].get("kind") == "shag_block"}
    rec2 = {(r["case"]["sink_mm"], r["point_id"], r["seed"]): r for r in runs
            if r["phase"] == 2 and r["metrics"].get("mode") == "forward"
            and r["case"].get("kind") == "shag_block"}
    for c in d["cases"]:
        assert len(c["over"]) == 1
        o = c["over"][0]
        assert o["vertical"] is True and o["phase"] == 2 and 0.95 <= o["nz_min"] < 0.98
        assert 0.10 < o["normal_only_err"] < 0.125
        assert abs(o["full_force_err"]) < 0.0005 and o["judged_cone_every_interval"] < 0.0005
        assert c["worst_full_force_err"] < 0.0005
        r = rec[(c["sink_mm"], c["point_id"], c["seed"])]["metrics"]["h12_depth"]["balance"]["impulse"]
        assert c["j5b_phase3"]["worst_error"] == pytest.approx(r["worst_error"], rel=1e-9)
        assert r["pass"] is False
        r2 = rec2[(c["sink_mm"], c["point_id"], c["seed"])]["metrics"]["h12_depth"]["balance"]["impulse"]
        assert c["j5b_phase2"]["worst_error"] == pytest.approx(r2["worst_error"], rel=1e-9)
        assert r2["pass"] is False and c["j5b_phase2"]["pass"] is False


def test_h2_r1s_pivots_pass_j5b_and_e3_frees_more_under_the_rigid_chassis():
    """J5b(a) on the recorded runs: R1's three balance failures pass J5b and
    still fail J5 as written. E3: 413 -> 519 of 1,000 freed, every change on
    the held block (J2's rigid chassis no longer sinks into it); still FAILED."""
    c = _load("H2-compliant.compare.json")
    three = [x for x in c["rows"] if x["before"] is False]
    assert len(three) == 3 and all(x["after_j5b"] is True and x["after"] is False for x in three)
    assert all('"pivot"' in x["id"] and '"1aecc2f79f"' in x["id"] for x in three)
    assert c["bars_r1_same_runs"]["E3"]["value"] == "413/1000 freed"
    assert c["bars_after"]["E3"] == {"pass": False, "value": "519/1000 freed"}
