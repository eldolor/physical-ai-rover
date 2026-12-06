"""3.340.D: harness/clips.py renders the console's clips through an adapter."""
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                reason="ffmpeg/ffprobe not installed")
HARNESS = Path(__file__).resolve().parent.parent / "evaluations" / "engine-reeval-3332" / "harness"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_r1_{name}_clips_test", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cl():
    sys.path.insert(0, str(HARNESS))
    return _load("clips")


@pytest.fixture(scope="module")
def Sim(cl):
    return cl.PR.load("fake")


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                          "-show_entries", "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_frames",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["streams"][0]


def test_every_clip_is_a_phone_playable_named_case(cl, Sim, tmp_path):
    point, _ = cl.pick_point(None)
    seen = set()
    for clip in cl.CLIPS:
        path, f = cl.render_clip(Sim, "default", clip, point, tmp_path, "fake")
        s = _probe(path)
        assert (s["codec_name"], s["pix_fmt"], s["width"], s["height"], s["r_frame_rate"]) == \
            ("h264", "yuv420p", 960, 540, "30/1")
        assert int(s["nb_read_frames"]) == f["frames"] and f["frames"] > 30
        assert f["case_id"] in path.name and f["scene"] in path.name       # the case id rides in the key
        seen.add(path.name)
        # faststart: the moov atom comes before the media data
        data = path.read_bytes()
        assert 0 <= data.find(b"moov") < data.find(b"mdat")
    assert len(seen) == 5


def test_the_same_arguments_pick_the_same_case(cl, Sim, tmp_path):
    point, _ = cl.pick_point(None)
    a = cl.render_clip(Sim, "default", "h8", point, tmp_path / "a", "fake")[1]
    b = cl.render_clip(Sim, "default", "h8", point, tmp_path / "b", "fake")[1]
    assert a == b


def test_the_recovery_clip_is_longer_than_a_plain_clip_of_its_scene(cl, Sim, tmp_path):
    point, _ = cl.pick_point(None)
    plain = cl.render_clip(Sim, "default", "h1", point, tmp_path, "fake")[1]
    rec = cl.render_clip(Sim, "default", "recovery", point, tmp_path, "fake")[1]
    assert rec["seconds"] > plain["seconds"] and "retrace" in rec["why"]


def test_an_adapter_that_cannot_render_is_refused_with_no_file(cl, Sim, tmp_path):
    class NoRender(Sim):
        CAN_RENDER = False
    point, _ = cl.pick_point(None)
    with pytest.raises(cl.ClipError, match="cannot render"):
        cl.render_clip(NoRender, "default", "h1", point, tmp_path, "fake")
    assert list(tmp_path.iterdir()) == []


def test_an_adapter_that_fails_mid_clip_leaves_no_file(cl, Sim, tmp_path):
    class Boom(Sim):
        def render(self, cam):
            if self.time > 1.0:
                raise RuntimeError("renderer died")
            return super().render(cam)
    point, _ = cl.pick_point(None)
    with pytest.raises(RuntimeError):
        cl.render_clip(Boom, "default", "h3", point, tmp_path, "fake")
    assert list(tmp_path.glob("*.mp4")) == []


def test_an_unknown_clip_or_a_missing_case_is_refused(cl, Sim, tmp_path):
    point, _ = cl.pick_point(None)
    with pytest.raises(cl.ClipError, match="unknown clip"):
        cl.render_clip(Sim, "default", "nope", point, tmp_path, "fake")
    with pytest.raises(cl.ClipError, match="0 cases"):
        cl.find_case("H1", {"kind": "step", "height": 9.9})


def test_the_point_comes_from_the_first_plausible_pivot_point(cl, tmp_path):
    p = tmp_path / "pivot.json"
    p.write_text(json.dumps({"points": [{"id": "a", "point": {"kv": 1}, "plausible": False},
                                         {"id": "b", "point": {"kv": 10}, "plausible": True}]}))
    assert cl.pick_point(p)[0] == {"kv": 10}
    p.write_text(json.dumps({"points": [{"id": "a", "point": {"kv": 1}, "plausible": False}]}))
    with pytest.raises(cl.ClipError):
        cl.pick_point(p)


def test_a_dirty_evaluations_tree_is_refused_unless_allowed(cl, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cl, "git", lambda *a: " M evaluations/x" if a[0] == "status" else "abc")
    assert cl.main(["fake", "--out", str(tmp_path)]) == 2
    assert "uncommitted" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_the_clip_names_pass_the_shelfs_key_check(cl, Sim, tmp_path):
    from control.evaluation_shelf import check_key
    point, _ = cl.pick_point(None)
    for clip in cl.CLIPS:
        path, _f = cl.render_clip(Sim, "default", clip, point, tmp_path / "videos" / "fake", "fake")
        key = "evaluations/engine-reeval-3332/R1/" + str(path.relative_to(tmp_path))
        assert check_key(key) == key


def test_the_dirty_check_runs_from_the_repo_root_and_ignores_the_videos(cl, tmp_path):
    # a real git call, not a stub: an edited tracked file under evaluations/ shows, the videos do not
    probe = cl.REPO / "evaluations" / "engine-reeval-3332" / "R1" / "videos" / "zz-probe" / "x.mp4"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_bytes(b"x")
    try:
        assert "videos" not in cl.git("status", "--porcelain", "--", "evaluations", f":(exclude){cl.VIDEOS_DIR}")
    finally:
        probe.unlink()
        probe.parent.rmdir()
    tracked = cl.REPO / "evaluations" / "engine-reeval-3332" / "harness" / "params.json"
    before = tracked.read_bytes()
    tracked.write_bytes(before + b"\n")
    try:
        assert "params.json" in cl.git("status", "--porcelain", "--", "evaluations")
    finally:
        tracked.write_bytes(before)


def test_a_clip_that_would_be_cut_short_is_refused(cl, Sim, tmp_path, monkeypatch):
    monkeypatch.setattr(cl.PR, "_duration", lambda scene, v: 40.0)
    point, _ = cl.pick_point(None)
    with pytest.raises(cl.ClipError, match="cap"):
        cl.render_clip(Sim, "default", "h1", point, tmp_path, "fake")


def test_the_recovery_clip_needs_a_contact_before_it_reverses(cl, Sim, tmp_path):
    # the fake's hurdle is touched (the clip renders); an adapter that never reports a contact is refused
    class NoContact(Sim):
        def contacts(self):
            return []
    point, _ = cl.pick_point(None)
    with pytest.raises(cl.ClipError, match="never touched"):
        cl.render_clip(NoContact, "default", "recovery", point, tmp_path, "fake")
    assert list(tmp_path.glob("*.mp4")) == []


def test_a_variant_that_would_leave_the_folder_or_the_key_rules_is_refused(cl, Sim, tmp_path):
    point, _ = cl.pick_point(None)
    for bad in ("../x", "a b", "é", "a/b", ""):
        with pytest.raises(cl.ClipError, match="only letters"):
            cl.render_clip(Sim, bad, "h1", point, tmp_path, "fake")
    assert list(tmp_path.rglob("*")) == []
