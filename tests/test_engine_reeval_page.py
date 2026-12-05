# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.340.A: the R1 results page and its S3 uploader (evaluations/engine-reeval-3332/harness/).

The page must never turn a failure into silence: a failed bar is FAILED, a
missing record is "not run", and a failure with no follow-up makes the round
"not done". The uploader must stop at a refusal and never write what it was
told not to."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HARNESS = Path(__file__).resolve().parent.parent / "evaluations" / "engine-reeval-3332" / "harness"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_r1_{name}_under_test", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def rp():
    return _load("results_page")


@pytest.fixture(scope="module")
def up():
    return _load("upload")


@pytest.fixture
def rd(tmp_path, rp):
    d = tmp_path / "R1"
    rp.fake_records(d / "results")
    return d


# -- the page -------------------------------------------------------------------

def test_failures_are_marked_and_the_round_is_not_done(rp, rd):
    page = rp.build(rd)
    assert "FAILED" in page
    assert "Round not done: 3 failures without an answer" in page   # genesis H12.depth, chrono H3.board, chrono e7 error
    assert "genesis: H12.depth" in page and "chrono: H3.board" in page
    assert "<b>NO ANSWER (round not done)</b>" in page


def test_an_answered_failure_shows_its_step_or_reason(rp, rd):
    page = rp.build(rd)
    assert "step 3.332.R2" in page                                   # genesis H1.edge12
    assert "slow by design; R2 re-times it" in page                  # drake E4.rtf


def test_all_answered_flips_the_banner(rp, rd):
    (rd / "follow-ups.json").write_text(json.dumps({"answers": [
        {"engine": "genesis", "bar": "H1", "step": "3.332.R2"},
        {"engine": "genesis", "bar": "H12.depth", "reason": "the board's depth is the engine's own tyre model"},
        {"engine": "chrono", "bar": "H3", "reason": "needs kv 100, outside P: reported to the user"},
        {"engine": "chrono", "bar": "e7", "step": "3.340.C"},
        {"engine": "drake", "bar": "E4", "reason": "re-timed in R2 at the narrowed point"}],
        "artefacts": []}))
    page = rp.build(rd)
    assert "Every failure below has a follow-up" in page
    assert "Round not done" not in page


def test_an_answer_with_neither_step_nor_reason_does_not_count(rp):
    assert not rp.answer_ok({"engine": "x", "bar": "H1", "step": None, "reason": None})
    assert not rp.answer_ok({"engine": "x", "bar": "H1", "reason": "later"})        # under 10 chars
    assert not rp.answer_ok({"engine": "x", "bar": "H1", "step": "soon"})           # not a step id
    assert rp.answer_ok({"engine": "x", "bar": "H1", "step": "3.340.B"})
    assert rp.answer_ok({"engine": "x", "bar": "H1", "reason": "a written reason"})


def test_a_missing_record_is_not_run_never_a_pass(rp, rd):
    page = rp.build(rd)
    assert "class='notrun'>not run" in page
    empty = rp.build(rd.parent / "nothing" / "R1")
    assert "No records yet" in empty
    assert "class='failed'" not in empty and "class='met'" not in empty


def test_variants_that_split_are_mixed_not_hidden(rp, rd):
    page = rp.build(rd)
    assert "point: met" in page and "hydroelastic: FAILED" in page
    assert "class='mixed'" in page


def test_e4_counts_only_when_timed_and_chrono_is_not_comparable(rp, rd):
    page = rp.build(rd)
    assert "met - 3.4" in page                                       # mujoco, timed
    assert "not timed yet" in page                                   # genesis, record untimed
    assert "not comparable: desktop" in page                         # chrono, no timed record


def test_quick_runs_and_errors_are_listed(rp, rd):
    page = rp.build(rd)
    assert "quick run" in page and "genesis/e5" in page
    assert "pychrono import failed" in page
    assert "/root/" not in page                                      # local paths are cut


def test_an_error_beside_a_good_result_needs_no_answer(rp, rd):
    (rd / "results" / "mujoco" / "H1.error.json").write_text(json.dumps({"error": "x" * 20}))
    page = rp.build(rd)
    assert "a good result exists beside it" in page


def test_records_failing_the_schema_are_listed_not_dropped(rp, tmp_path):
    d = tmp_path / "R1"
    (d / "results" / "mujoco").mkdir(parents=True)
    (d / "results" / "mujoco" / "H1.json").write_text(json.dumps({"engine": "mujoco"}))
    recs, errs, invalid, unread = rp.read_records(d / "results", validate=lambda doc: ["missing 'schema'"])
    assert not recs and len(invalid) == 1


def test_unknown_bar_ids_still_appear(rp, rd):
    p = rd / "results" / "mujoco" / "zz.json"
    doc = json.loads((rd / "results" / "mujoco" / "e2.json").read_text())
    doc["test"] = "zz"
    doc["bars"] = {"ZZ.new": {"kind": "gate", "pass": False, "value": 1}}
    p.write_text(json.dumps(doc))
    page = rp.build(rd)
    assert "ZZ.new" in page and "Other bars" in page


def test_group_of(rp):
    assert rp.group_of("E1b.iou", "e1b") == "E1b"
    assert rp.group_of("E1.rays", "e1") == "E1"
    assert rp.group_of("H10.pushed", "H10") == "H10"
    assert rp.group_of("H1.edge12", "H1") == "H1"
    assert rp.group_of("whatever", "hash") == "H12"
    assert rp.group_of("plausible", "pivot") == "P"


def test_page_is_static(rp, rd):
    page = rp.build(rd)
    assert "<script" not in page.lower() and "http://" not in page and "https://" not in page


def test_stills_are_embedded_when_small(rp, rd):
    (rd / "frames" / "mujoco").mkdir(parents=True)
    (rd / "frames" / "mujoco" / "H1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 50)
    (rd / "frames" / "mujoco" / "big.png").write_bytes(b"0" * (rp.IMAGE_EMBED_MAX + 1))
    page = rp.build(rd)
    assert "data:image/png;base64" in page and "Too large to embed" in page and "big.png" in page


def _schema_path():
    for c in (os.environ.get("ENGINE_REEVAL_SCHEMA"), HARNESS / "schema.json"):
        if c and Path(c).exists():
            return Path(c)
    return None


def test_fake_records_match_the_schema(rp, rd):
    sp = _schema_path()
    if sp is None:
        pytest.skip("harness/schema.json (3.338.A) is not on this branch; set ENGINE_REEVAL_SCHEMA")
    com = sp.parent / "common.py"
    if not com.exists():
        pytest.skip("harness/common.py (3.338.A) is not beside the schema")
    spec = importlib.util.spec_from_file_location("_r1_common_check", com)
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    schema = json.loads(sp.read_text())
    n = 0
    for f in (rd / "results").rglob("*.json"):
        if f.name.endswith(".error.json"):
            continue
        n += 1
        assert common.validate(json.loads(f.read_text()), schema) == [], f.name
    assert n > 20


def test_phone_width_has_no_sideways_scroll(rp, rd, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    (tmp_path / "p.html").write_text(rp.build(rd))
    try:
        with pw.sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 390, "height": 844})
            pg.goto((tmp_path / "p.html").as_uri())
            sw, iw = pg.evaluate("[document.documentElement.scrollWidth, innerWidth]")
            b.close()
    except Exception as e:                                           # no browser installed
        pytest.skip(f"no browser: {type(e).__name__}")
    assert sw <= iw


# -- the uploader ------------------------------------------------------------------

def _round(tmp_path):
    d = tmp_path / "R1"
    (d / "results" / "mujoco").mkdir(parents=True)
    (d / "results" / "mujoco" / "H1.json").write_text("{}")
    (d / "results" / "mujoco" / "H1.error.json").write_text("{}")
    (d / "videos" / "mujoco").mkdir(parents=True)
    (d / "videos" / "mujoco" / "H1.mp4").write_bytes(b"vid")
    (d / "frames" / "mujoco").mkdir(parents=True)
    (d / "frames" / "mujoco" / "H1.png").write_bytes(b"png")
    (d / "results.html").write_text("<html></html>")
    (d / "RESULTS.md").write_text("# r")
    return d


class Runner:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        bad = self.fail_on and any(self.fail_on in c for c in cmd)
        return SimpleNamespace(returncode=1 if bad else 0, stderr="AccessDenied" if bad else "")


def test_plan_skips_error_files_and_names_keys(up, tmp_path):
    jobs = up.plan(_round(tmp_path))
    keys = [k for _g, _f, k in jobs]
    assert "evaluations/engine-reeval-3332/R1/results/mujoco/H1.json" in keys
    assert not any(k.endswith(".error.json") for k in keys)
    assert "evaluations/engine-reeval-3332/R1/videos/mujoco/H1.mp4" in keys
    assert "evaluations/engine-reeval-3332/R1/results.html" in keys


def test_put_sets_content_type_and_never_an_acl(up, tmp_path):
    r = Runner()
    f = _round(tmp_path) / "videos" / "mujoco" / "H1.mp4"
    ok, _ = up.put(f, "evaluations/engine-reeval-3332/R1/videos/mujoco/H1.mp4", r)
    cmd = r.calls[0]
    assert ok and cmd[:3] == ["aws", "s3", "cp"]
    assert cmd[cmd.index("--content-type") + 1] == "video/mp4"
    assert not any("acl" in c.lower() for c in cmd)
    assert cmd[3 + 1].startswith(f"s3://{up.BUCKET}/evaluations/engine-reeval-3332/R1/")


def test_a_refusal_stops_and_writes_no_videos_md(up, tmp_path, capsys):
    d = _round(tmp_path)
    r = Runner(fail_on="H1.png")
    rc = up.main(["--round-dir", str(d)], run=r)
    assert rc == 2 and "refused" in capsys.readouterr().err
    assert not (d / "videos.md").exists()
    assert not any("results.html" in " ".join(c) for c in r.calls[r.calls.index(
        next(c for c in r.calls if "H1.png" in " ".join(c))) + 1:])   # nothing after the refusal


def test_videos_md_lists_what_was_uploaded(up, tmp_path):
    d = _round(tmp_path)
    assert up.main(["--round-dir", str(d)], run=Runner()) == 0
    md = (d / "videos.md").read_text()
    assert "R1/videos/mujoco/H1.mp4" in md and "R1/frames/mujoco/H1.png" in md
    assert up.sha256(d / "videos" / "mujoco" / "H1.mp4") in md
    assert "H1.json" not in md                                       # records are not media


def test_only_page_leaves_videos_md_alone(up, tmp_path):
    d = _round(tmp_path)
    (d / "videos.md").write_text("keep")
    r = Runner()
    assert up.main(["--round-dir", str(d), "--only", "page"], run=r) == 0
    assert (d / "videos.md").read_text() == "keep"
    assert len(r.calls) == 2


def test_dry_run_calls_nothing(up, tmp_path):
    d = _round(tmp_path)
    r = Runner()
    assert up.main(["--round-dir", str(d), "--dry-run"], run=r) == 0
    assert r.calls == [] and not (d / "videos.md").exists()


def test_refuses_what_must_not_go(up, tmp_path, capsys):
    d = _round(tmp_path)
    (d / "videos" / "mujoco" / "notes.txt").write_text("x")
    r = Runner()
    assert up.main(["--round-dir", str(d)], run=r) == 1 and r.calls == []   # no content type
    (d / "videos" / "mujoco" / "notes.txt").unlink()
    (d / "videos" / "mujoco" / "bad name.mp4").write_bytes(b"x")
    assert up.main(["--round-dir", str(d)], run=r) == 1 and r.calls == []   # the shelf would not list it
    (d / "videos" / "mujoco" / "bad name.mp4").unlink()
    (d / "videos" / "link.mp4").symlink_to(d / "videos" / "mujoco" / "H1.mp4")
    assert up.main(["--round-dir", str(d)], run=r) == 1 and r.calls == []   # a symlink


def test_a_tracked_media_file_is_refused(up):
    repo = Path(__file__).resolve().parent.parent
    tracked = next(p for p in (repo / "docs").rglob("*.md"))
    assert subprocess.run(["git", "ls-files", "--error-unmatch", str(tracked)], cwd=repo,
                          capture_output=True).returncode == 0
    assert up.git("ls-files", "--error-unmatch", str(tracked))       # the check up.plan() applies to media


def test_verify_reports_keys_the_shelf_does_not_list(up):
    shown = {"objects": [{"key": "evaluations/engine-reeval-3332/R1/results.html"}]}
    assert up.verify(["evaluations/engine-reeval-3332/R1/results.html"], lambda: shown) == []
    assert up.verify(["evaluations/engine-reeval-3332/R1/x.png"], lambda: shown) == [
        "evaluations/engine-reeval-3332/R1/x.png"]
