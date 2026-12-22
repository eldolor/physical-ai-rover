# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252.L (amendment 6): the crop, wedge and mirror rules replayed on
synthetic frames (`evaluations/near-field-3252/replay_glare.py`). The rules'
own behavior on clean frames, then L1-L3 on a short run of the script's own
noisy frames and seeds (the record's run is 100 frames a case; the verdicts
here are the record's)."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import numpy as np
import pytest

from robot import drop_guard as dg

_PATH = pathlib.Path(__file__).resolve().parents[1] / "evaluations" / "near-field-3252" / "replay_glare.py"
_spec = importlib.util.spec_from_file_location("replay_glare_3252", _PATH)
rg = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rg          # its dataclasses look their module up
_spec.loader.exec_module(rg)

FRAMES = 12


def clean(z_cm: np.ndarray) -> np.ndarray:
    """A frame with no noise and no wedge: the truth in whole millimetres."""
    ok = np.isfinite(z_cm) & (z_cm >= 18.0) & (z_cm < 6553.0)
    return np.where(ok, np.round(np.where(ok, z_cm, 0.0) * 10.0), 0).astype(np.uint16)


def below(d: np.ndarray) -> np.ndarray:
    fwd, up, _, _, _ = rg._rays(rg.BOARD, rg.MOUNT.pitch_deg)
    return (d > 0) & (rg.MOUNT.height_cm + d * 0.1 * up < -4.0)


# -- the scenes ---------------------------------------------------------------

def test_the_glossy_scene_mirrors_the_wall_100_to_120_cm_below_the_plane():
    sc = rg.scene("a")
    fwd, up, _, _, _ = rg._rays(rg.BOARD, rg.MOUNT.pitch_deg)
    h = rg.MOUNT.height_cm + sc.mirror_z[sc.gloss] * up[sc.gloss]
    assert sc.gloss.sum() > 1000
    assert -120.0 <= h.min() and h.max() <= -100.0
    # Its matte twin is the same scene without the image.
    np.testing.assert_array_equal(sc.z, rg.scene("b").z)


def test_the_wedge_returns_nothing_under_20_px_of_slack():
    sc, rng = rg.scene("b"), np.random.default_rng(1)
    d = rg.frame(sc, rng)
    _, _, _, _, u = rg._rays(rg.BOARD, rg.MOUNT.pitch_deg)
    slack = rg.BOARD.width - 1 - u - rg.FB / sc.z
    assert not d[np.isfinite(sc.z) & (slack < 20.0)].any()
    far = np.isfinite(sc.z) & (slack > 30.0) & (sc.z < 400.0)
    assert (d[far] > 0).mean() > 0.95


def test_the_stairwell_wall_runs_on_above_the_floor_and_the_void_has_none():
    fwd, up, _, _, _ = rg._rays(rg.BOARD, rg.MOUNT.pitch_deg)
    for kind in ("c", "d"):
        z = rg.scene(kind, 150.0).z
        hgt = rg.MOUNT.height_cm + z * up
        above_far = np.isfinite(z) & (z * fwd > 150.0 - rg.MOUNT.x_cm) & (hgt > 1.0)
        assert above_far.any() == (kind == "d")


# -- the rules on clean frames ------------------------------------------------

def test_mirror_zeroes_every_reflection_of_a_wall_it_can_see():
    sc = rg.scene("a")
    z = np.where(sc.gloss, sc.mirror_z, sc.z)
    d = clean(z)
    out, n = rg.mirror(d)
    refl = below(d)
    assert refl.sum() == sc.gloss.sum() and n == refl.sum()
    assert not out[refl].any()
    assert (out[~refl] == d[~refl]).all()


def test_mirror_keeps_a_lip_with_nothing_above_the_void():
    d = clean(rg.scene("c", 100.0).z)
    assert below(d).sum() > 1000
    out, n = rg.mirror(d)
    assert n == 0 and (out == d).all()


def test_mirror_hides_the_stairwell_lip_because_its_wall_mirrors_itself():
    # The case amendment 6 names: the wall below the plane reflects onto the
    # wall above it, a real return at the reflected point.
    d = clean(rg.scene("d", 100.0).z)
    out, n = rg.mirror(d)
    assert n >= 0.99 * below(d).sum() and n > 1000
    assert not rg.edges(rg.geometry(0, False).evidence(out))
    assert rg.edges(rg.geometry(0, False).evidence(d))


def test_mirror_keeps_a_reflection_off_by_more_than_10_cm():
    # The image is 500 cm out; the real wall 3 cm or 20 cm past it.
    sc = rg.scene("a")
    for wall, zeroed in ((503.0, sc.gloss.sum()), (520.0, 0)):
        d = clean(np.where(sc.gloss, sc.mirror_z, rg.cast(wall_fwd_cm=wall)))
        assert rg.mirror(d)[1] == zeroed, wall


def test_the_ring_is_not_seen_past_a_dropout_at_its_floor():
    d = clean(rg.scene("b").z)
    assert rg.ring_seen(rg.walk_block(d, rg.NONE))
    rng, col = rg._floor_cols(rg.BOARD, rg.MOUNT)
    d[(rng >= 28.0) & (rng <= 40.0) & (col >= 44) & (col <= 52)] = 0
    assert not rg.ring_seen(rg.walk_block(d, rg.NONE))
    assert not rg.ring_seen(rg.walk_block(d, rg.Rules(wedge=True)))


def test_crop_blinds_the_bottom_rows_in_the_walk_and_zeroes_them_for_evidence():
    g0, g60 = rg.geometry(0, False), rg.geometry(60, False)
    seen0 = [c for c in g0.col_near if c is not None]
    seen60 = [c for c in g60.col_near if c is not None]
    assert all(b >= a for a, b in zip(g0.col_near, g60.col_near) if a is not None and b is not None)
    assert min(seen60) > min(seen0) + 1.0
    d = clean(rg.scene("b").z)
    out = rg.apply(d, rg.Rules(crop=60))
    assert not out[-60:].any() and (out[:-60] == d[:-60]).all()


def test_the_crop_record_is_the_walks_own_nearest_floor():
    # The walk starts at the block's near (28.8 cm), so only the 60-row cut
    # moves the centre column; the wedge columns reach 62.5 cm (the driver's
    # 32 px) or 69.8 (20 px) (review: the raw crossings said 23.2-30.2).
    rec = rg.crop_record()
    for w in ("driver", "wedge"):
        assert [rec[f"{w}_crop{c}"]["centre_cm"] for c in rg.CROPS] == [28.9, 28.9, 28.9, 30.4]
        for c in rg.CROPS:
            assert rec[f"{w}_crop{c}"]["per_column_cm"] == list(rg.geometry(c, w == "wedge").col_near)
    assert rec["driver_crop0"]["corridor_max_cm"] == 38.0 and rec["driver_crop0"]["max_cm"] == 62.5
    assert rec["wedge_crop0"]["corridor_max_cm"] == 36.9 and rec["wedge_crop0"]["max_cm"] == 69.8


def test_the_20_px_wedge_blinds_less_than_the_drivers_32_px_margin():
    g_drv, g_l = rg.geometry(0, False), rg.geometry(0, True)
    assert g_l._blind.sum() < g_drv._blind.sum()
    assert (g_l._blind <= g_drv._blind).all()


def test_the_wedge_check_passes_at_the_mount_and_raises_past_wedge_cm(monkeypatch):
    assert rg.check_wedge(rg.geometry(0, True)) == pytest.approx(10.6)
    monkeypatch.setattr(dg, "WEDGE_CM", 10.0)
    with pytest.raises(AssertionError, match="WEDGE_CM"):
        rg.check_wedge(rg.geometry(0, True))


# -- the bars, on a short run -------------------------------------------------

@pytest.fixture(scope="module")
def bars():
    return {"l1": rg.l1(FRAMES), "l2": rg.l2(FRAMES), "l3": rg.l3(FRAMES)}


def test_l1_met_the_ring_seen_in_every_matte_frame(bars):
    l1 = bars["l1"]
    assert l1["met"]
    assert all(v == FRAMES for v in l1["ring_seen"].values())


def test_l2_failed_the_mirror_removes_well_under_95_percent(bars):
    l2 = bars["l2"]
    assert not l2["met"]
    fe = l2["false_edges"]
    for mode in ("walk", "evidence"):
        assert fe[mode]["none"] >= FRAMES                 # the glossy floor makes edges
        assert fe[mode]["mirror"] < fe[mode]["none"]      # the rule removes some
        assert l2["removed_share"][mode] < 0.95
    # The matte floor makes none, so every edge on (a) is the glare's.
    assert l2["matte_false_edges"] == {"walk": 0, "evidence": 0}
    assert l2["removed_share"]["walk"] > 0.3
    assert l2["removed_share"]["evidence"] < 0.5
    # The counts on the fixed seed (the record's 100 frames: 277/103, 1,901/1,427).
    assert [fe["walk"]["none"], fe["walk"]["mirror"]] == [31, 9]
    assert [fe["evidence"]["none"], fe["evidence"]["mirror"]] == [228, 171]


def test_l3_the_mirror_hides_the_stairwell_lip_and_every_other_rule_keeps_both(bars):
    l3 = bars["l3"]
    met = l3["met_by_rule"]
    assert met["wedge"] and met["crop20"] and met["crop40"] and met["crop60"]
    assert not met["mirror"]
    assert not any(met[f"crop{c}+wedge+mirror" if c else "wedge+mirror"] for c in rg.CROPS)
    hides = l3["hides_a_lip_by_rule"]
    assert hides["mirror"] and not (hides["wedge"] or hides["crop60"])
    # (d) on the fixed seed: hidden in every frame, these many columns (the
    # record's 100 frames: 6,360, 3,862 and 272).
    cases = l3["cases"]
    assert [cases[f"d@{r}"]["hidden_columns"]["mirror"] for r in (100, 150, 200)] == [751, 466, 31]
    assert all(cases[f"d@{r}"]["hidden_frames"]["mirror"] == FRAMES for r in (100, 150, 200))
    for name, case in l3["cases"].items():
        assert case["frames_without_lip"] == 0 and case["min_lip_columns"] >= 1
        kept = case["kept_frames"]
        assert kept["mirror"] == (FRAMES if name.startswith("c@") else 0), name
        assert kept["wedge"] == kept["crop60"] == FRAMES, name


def test_the_walk_record_l_wedge_reads_wedge_columns_nearer_and_hides_none():
    # The evidence block never reads the walk's blind set, so L3 cannot see
    # L-wedge; the walk can, inside its 70 cm (review).
    r = rg.l3(FRAMES, lips=(45.0,), mode="walk")
    hides = r["hides_a_lip_by_rule"]
    assert not hides["wedge"] and not hides["crop20"] and not hides["crop60"]
    assert hides["mirror"]                                   # the stairwell again
    for name, case in r["cases"].items():
        assert case["min_lip_columns"] >= 50, name
        assert case["hidden_columns"]["wedge"] == 0, name
        assert case["nearer_columns"]["wedge"] > 0, name    # past-the-lip wedge columns
        assert case["kept_frames"]["crop60"] == FRAMES, name


def test_l3_refuses_an_unknown_mode():
    with pytest.raises(ValueError):
        rg.l3(1, mode="band")


def test_l3_counts_a_case_with_no_lip_as_not_kept():
    # A lip past the evidence block's reach: nothing to keep, never "met".
    r = rg.l3(2, lips=(400.0,))
    assert all(c["frames_without_lip"] == 2 for c in r["cases"].values())
    assert not any(r["met_by_rule"].values())
    assert all(r["hides_a_lip_by_rule"].values())


def test_the_one_pixel_mirror_record_still_hides_the_stairwell():
    rec = rg.mirror_px_record(3)
    assert rec["d_kept_frames"] == {"d@100": 0, "d@150": 0, "d@200": 0}
    assert rec["removed_share"]["walk"] > rg.l2(3)["removed_share"]["walk"]


def test_main_prints_the_record_without_per_column_lists(capsys, tmp_path):
    out = tmp_path / "rec.json"
    assert rg.main(["--frames", "1", "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "per_column_cm" not in printed and "per_column_cm" in out.read_text()
