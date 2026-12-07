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
    assert "Round not done: 4 failures without an answer" in page   # genesis H12.depth, chrono H3.board, chrono e7 error, drake H8 (a failed variant)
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
        {"engine": "drake", "bar": "H8", "reason": "hydroelastic is slower and the point variant met it"},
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


def test_an_error_beside_a_good_result_still_needs_an_answer(rp, rd):
    (rd / "results" / "mujoco" / "H1.error.json").write_text(json.dumps({"error": "x" * 20}))
    page = rp.build(rd)
    assert "an older good result sits beside it" in page and "mujoco: mujoco/H1.error.json" in page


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
    (d / "RESULTS.md").write_text("# r")
    _page(d)
    return d


def _page(d):
    rp = _load("results_page")
    (d / "results.html").write_text(f"<html><meta name='records-digest' content='{rp.records_digest(d)}'></html>")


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
    assert not (d / "videos.md").exists()           # nothing media went up before the refused file
    assert r.calls[-1][3].endswith("H1.png")                           # nothing after the refusal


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


def test_a_later_media_run_merges_and_an_empty_one_leaves_videos_md(up, tmp_path):
    d = _round(tmp_path)
    assert up.main(["--round-dir", str(d)], run=Runner()) == 0
    first = (d / "videos.md").read_text()
    (d / "videos" / "mujoco" / "H1.mp4").unlink()
    (d / "frames" / "mujoco" / "H1.png").unlink()
    assert up.main(["--round-dir", str(d), "--only", "media"], run=Runner()) == 0
    assert (d / "videos.md").read_text() == first                     # nothing new: nothing lost
    (d / "videos" / "mujoco" / "H2.mp4").write_bytes(b"v2")
    assert up.main(["--round-dir", str(d), "--only", "media"], run=Runner()) == 0
    md = (d / "videos.md").read_text()
    assert "H1.mp4" in md and "H2.mp4" in md                          # merged


def test_a_refusal_midway_still_records_what_went_up(up, tmp_path):
    d = _round(tmp_path)
    assert up.main(["--round-dir", str(d)], run=Runner(fail_on="H1.mp4")) == 2
    md = (d / "videos.md").read_text()
    assert "frames/mujoco/H1.png" in md and "H1.mp4" not in md


def test_a_symlinked_record_is_refused(up, tmp_path):
    d = _round(tmp_path)
    (d / "results" / "mujoco" / "x.json").symlink_to(d / "RESULTS.md")
    assert up.main(["--round-dir", str(d)], run=Runner()) == 1


def test_verify_says_when_the_listing_was_truncated(up):
    got = up.verify(["evaluations/engine-reeval-3332/R1/x.png"], lambda: {"objects": [], "truncated": True})
    assert "inconclusive" in got[0]


def test_invalid_records_never_leave_a_green_banner(rp, tmp_path):
    d = tmp_path / "R1"
    (d / "results" / "mujoco").mkdir(parents=True)
    (d / "results" / "mujoco" / "H1.json").write_text("{not json")
    page = rp.build(d)
    assert "Round not done: 1 failure" in page and "No records yet" not in page


def test_a_broken_follow_ups_file_is_said_not_swallowed(rp, rd):
    (rd / "follow-ups.json").write_text("{\"answers\": [")
    assert "follow-ups.json could not be read" in rp.build(rd)
    (rd / "follow-ups.json").write_text("[1, 2]")
    assert "follow-ups.json could not be read" in rp.build(rd)         # a list: no crash


def test_an_r_bar_that_says_false_is_not_painted_failed(rp, rd):
    doc = json.loads((rd / "results" / "mujoco" / "e2.json").read_text())
    doc["test"] = "H0"
    doc["bars"] = {"H0.brake": {"kind": "R", "pass": False, "value": 1}}
    (rd / "results" / "mujoco" / "H0.json").write_text(json.dumps(doc))
    cell = rp.bar_cell("mujoco", "H0.brake", [("default", doc, doc["bars"]["H0.brake"])])
    assert cell.state == "recorded" and "FAILED" not in cell.text


def test_a_timed_error_file_finds_its_answer(rp, rd):
    (rd / "results" / "timed").mkdir()
    (rd / "results" / "timed" / "mujoco-H11.error.json").write_text(json.dumps({"error": "boom boom boom"}))
    fu = json.loads((rd / "follow-ups.json").read_text())
    fu["answers"].append({"engine": "mujoco", "bar": "H11", "reason": "the container was busy; re-timed"})
    (rd / "follow-ups.json").write_text(json.dumps(fu))
    page = rp.build(rd)
    assert "mujoco: timed/mujoco-H11.error.json" not in page
    assert "re-timed" in page


def test_a_failed_p_bar_is_not_painted_met_in_the_overview(rp, rd):
    f = rd / "results" / "mujoco" / "pivot.json"
    doc = json.loads(f.read_text())
    doc["bars"]["P.plausible"]["pass"] = False
    f.write_text(json.dumps(doc))
    page = rp.build(rd)
    assert "out (P)" in page
    row = next(r for r in page.split("<tr>") if "P: the pivot narrows" in r)
    assert "pivot-plausible" not in row.split("</td>")[1]              # mujoco's cell is not the green one


def test_records_of_another_round_or_the_fake_engine_are_refused(rp, rd):
    f = rd / "results" / "mujoco" / "H1.json"
    doc = json.loads(f.read_text())
    doc["round"] = "R2"
    f.write_text(json.dumps(doc))
    g = rd / "results" / "fake"
    g.mkdir()
    doc["round"], doc["engine"] = "R1", "fake"
    (g / "H1.json").write_text(json.dumps(doc))
    recs, _e, invalid, _u = rp.read_records(rd / "results", validate=None, round_name="R1")
    why = " ".join(" ".join(p) for _f, p in invalid)
    assert "round R2" in why and "'fake'" in why


def test_records_from_two_param_files_are_flagged(rp, rd):
    f = rd / "results" / "mujoco" / "H1.json"
    doc = json.loads(f.read_text())
    doc["params_fingerprint"] = "other"
    f.write_text(json.dumps(doc))
    assert "Records disagree on the parameter file" in rp.build(rd)


def test_a_stale_page_is_refused_and_the_page_goes_up_last(up, tmp_path, capsys):
    d = _round(tmp_path)
    jobs = up.plan(d)
    assert [g for g, _f, _k in jobs][-2:] == ["page", "page"]          # the page after records and media
    (d / "results" / "mujoco" / "H2.json").write_text("{}")             # records change after the page was built
    r = Runner()
    assert up.main(["--round-dir", str(d)], run=r) == 1 and r.calls == []
    assert "built before the records" in capsys.readouterr().err


def test_the_round_folder_must_be_named_r_n(up, tmp_path):
    d = _round(tmp_path)
    d2 = tmp_path / "elsewhere"
    d.rename(d2)
    assert up.main(["--round-dir", str(d2)], run=Runner()) == 1


def test_a_symlinked_root_folder_is_refused(up, tmp_path):
    d = _round(tmp_path)
    real = tmp_path / "real_frames"
    (d / "frames").rename(real)
    (d / "frames").symlink_to(real)
    assert up.main(["--round-dir", str(d)], run=Runner()) == 1


def test_a_record_with_a_local_path_in_its_error_is_refused(up, tmp_path):
    d = _round(tmp_path)
    (d / "results" / "mujoco" / "H1.json").write_text(json.dumps({"error": "boom in /root/x/y.py"}))
    _page(d)
    assert up.main(["--round-dir", str(d)], run=Runner()) == 1


def test_a_tracked_video_is_refused_but_a_tracked_still_is_not(up, tmp_path):
    d = _round(tmp_path)
    git = lambda *a: subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=x", *a], cwd=d,
                                    check=True, capture_output=True)
    git("init", "-q")
    git("add", "frames/mujoco/H1.png")
    git("commit", "-qm", "x")
    assert up.is_tracked(d / "frames" / "mujoco" / "H1.png")
    assert not up.is_tracked(d / "videos" / "mujoco" / "H1.mp4")
    up.plan(d)                                                          # a committed still is fine
    git("add", "videos/mujoco/H1.mp4")
    git("commit", "-qm", "v")
    with pytest.raises(ValueError, match="tracked by git"):
        up.plan(d)


def test_a_missing_aws_cli_or_a_hang_is_a_refusal_not_a_crash(up, tmp_path, capsys):
    d = _round(tmp_path)

    def boom(cmd, **kw):
        raise FileNotFoundError("aws")
    assert up.main(["--round-dir", str(d)], run=boom) == 2
    assert "FileNotFoundError" in capsys.readouterr().err


def test_videos_md_keeps_each_rows_own_commit(up, tmp_path, monkeypatch):
    d = _round(tmp_path)
    monkeypatch.setattr(up, "git", lambda *a, **k: "aaaaaaaaaaaa")
    assert up.main(["--round-dir", str(d)], run=Runner()) == 0
    (d / "videos" / "mujoco" / "H1.mp4").unlink()                      # gone locally, still in the bucket
    (d / "videos" / "mujoco" / "H2.mp4").write_bytes(b"v2")
    monkeypatch.setattr(up, "git", lambda *a, **k: "bbbbbbbbbbbb")
    _page(d)
    assert up.main(["--round-dir", str(d), "--only", "media"], run=Runner()) == 0
    rows = {l.split("`")[1]: l for l in (d / "videos.md").read_text().splitlines() if l.startswith("| `")}
    assert "aaaaaaaaaaaa" in rows["evaluations/engine-reeval-3332/R1/videos/mujoco/H1.mp4"]
    assert "bbbbbbbbbbbb" in rows["evaluations/engine-reeval-3332/R1/videos/mujoco/H2.mp4"]


def test_a_url_in_a_record_error_is_not_a_local_path(up, tmp_path):
    d = tmp_path / "e.json"
    d.write_text(json.dumps({"error": "fetch failed http://example.com/a/b"}))
    assert not up._error_path(d)
    d.write_text(json.dumps({"error": "boom in /home/user/x.py"}))
    assert up._error_path(d)


def test_a_corrupt_error_file_is_listed_and_a_changed_still_stales_the_page(rp, rd):
    (rd / "results" / "mujoco" / "H1.error.json").write_text("{trunc")
    assert "unreadable JSON" in rp.build(rd) and "mujoco/H1.error.json" in rp.build(rd)
    before = rp.records_digest(rd)
    (rd / "frames" / "mujoco").mkdir(parents=True)
    (rd / "frames" / "mujoco" / "a.png").write_bytes(b"x")
    assert rp.records_digest(rd) != before


# -- 3.340.C: unverified, coverage, partial pages ----------------------------------

def _put(rd, engine, test, bars, variant="default"):
    d = {"schema": "r1/1", "round": "R1", "engine": engine, "variant": variant, "test": test,
         "commit": "0123456789ab", "params_fingerprint": "fake", "settings": {"variant": variant, "dt": 0.002},
         "dt": 0.002, "quick": False, "timed": False, "wall_s": 1.0, "points": [], "runs": [],
         "bars": bars, "pass": None}
    p = rd / "results" / engine / f"{test}-{variant}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))
    return d


def test_an_unchecked_judged_bar_is_unverified_never_recorded_or_met(rp, rd):
    for kind in ("gate", "J"):
        bar = {"kind": kind, "pass": None, "value": "no sample",
               "detail": {"unverified": ["no evaluable sample"]}}
        cell = rp.bar_cell("genesis", "H12.depth", [("default", {}, bar)])
        assert cell.state == "unverified"
        assert "UNVERIFIED" in cell.text and not cell.text.startswith("recorded") and "no evaluable sample" in cell.text
    # a True and an unverified variant never read met
    mixed = rp.bar_cell("drake", "H12.depth", [("point", {}, {"kind": "gate", "pass": True}),
                                               ("hydroelastic", {}, {"kind": "gate", "pass": None})])
    assert mixed.state == "unverified"


def test_unverified_reaches_the_overview_and_the_verdict(rp, rd):
    _put(rd, "mujoco", "h12", {"H12.depth": {"kind": "gate", "pass": None, "value": "x"}}, "default2")
    page = rp.build(rd)
    assert "UNVERIFIED" in page and "class='unverified'" in page
    assert "unverified: 1 of" in page or "unverified: 1 bar" in page


def test_a_none_on_an_r_or_score_bar_stays_recorded(rp):
    cell = rp.bar_cell("mujoco", "H1.holdspeed", [("default", {}, {"kind": "R", "pass": None})])
    assert cell.state == "recorded" and "UNVERIFIED" not in cell.text


def test_coverage_is_on_every_bar_or_its_absence_is_said(rp):
    cov = {"text": "tier B: 16 points", "tiers": ["B"]}
    with_cov = rp.bar_cell("mujoco", "H1.edge12", [("default", {}, {"kind": "J", "pass": True, "scope": "run_set",
                                                                      "coverage": cov})])
    assert "tier B: 16 points" in with_cov.text and "scope: run set" in with_cov.text
    without = rp.bar_cell("mujoco", "H1.edge12", [("default", {}, {"kind": "J", "pass": True})])
    assert "coverage: not recorded" in without.text
    r = rp.bar_cell("mujoco", "H1.holdspeed", [("default", {}, {"kind": "R", "pass": None})])
    assert "coverage: not recorded" in r.text


def test_a_partial_page_names_its_variants_scenes_and_build_time(rp, tmp_path):
    rd = tmp_path / "R1"
    _put(rd, "drake", "H1", {"H1.edge12": {"kind": "J", "pass": True}}, "point")
    page = rp.build(rd)
    assert "What this page covers" in page and "PARTIAL" in page
    assert "hydroelastic</td><td class='notrun'" in page          # the variant not run
    assert "mujoco</td><td>default</td><td class='notrun'" in page
    assert "Built 20" in page and "UTC" in page
    empty = rp.build(tmp_path / "none" / "R1")
    assert "PARTIAL" not in empty and "class='failed'" not in empty and "class='met'" not in empty


def test_nothing_not_run_is_painted_failed_or_met(rp, tmp_path):
    rd = tmp_path / "R1"
    _put(rd, "drake", "H1", {"H1.edge12": {"kind": "J", "pass": True}}, "point")
    page = rp.build(rd)
    row = page.split("hydroelastic</td>")[1].split("</tr>")[0]
    assert "failed" not in row and "class='met'" not in row


def test_a_scene_with_no_runs_by_design_is_said_so_not_failed_pending_or_met(rp, tmp_path):
    rd = tmp_path / "R1"
    d = _put(rd, "drake", "G", {}, "point")
    d.update({"points": [], "runs": [], "bars": {}, "pass": None, "plan": "amendment13"})
    (rd / "results" / "drake" / "G-point.json").write_text(json.dumps(d))
    page = rp.build(rd)
    assert "g: no runs by design" in page
    row = page.split("g: no runs by design")[1].split("</tr>")[0]
    assert "class='failed'" not in row and "PENDING" not in row and "class='met'" not in row and "class='pending'" not in row


def test_a_sections_rerun_folder_is_its_own_block_not_r1_records(rp, rd):
    """3.351: results/mujoco-3351/ holds a later section's re-judge of R1's runs.
    It must not be read as R1 records (they fail r1/1's schema and would mark
    the round not done), and its verdicts must show, FAILED where they fail,
    with an unreadable file listed, never dropped."""
    clean = rp.build(rd)
    sec = rd / "results" / "mujoco-3351"
    sec.mkdir()
    (sec / "H7-compliant.compare.json").write_text(json.dumps({
        "scene": "H7", "only": "compliant", "complete": True, "units": 160, "runs": 648,
        "bars_r1_same_runs": {"H12.depth": {"pass": False, "value": "358 failed, 0 unverified"}},
        "bars_after": {"H12.depth": {"pass": False, "value": "311 failed, 0 unverified"}},
        "h12_depth_transitions_j5b": {"False -> True": 47},
        "failing_clauses_before": {"wheel_floor": 66}, "failing_clauses_after_j5b": {"wheel_floor": 64}}))
    (sec / "H9-compliant.compare.json").write_text("{not json")
    (sec / "H7-compliant.json").write_text(json.dumps({"schema": "r1-3351/1"}))
    (sec / "H7-compliant.s0of4.shard.json").write_text(json.dumps({"schema": "r1-3351/1"}))
    page = rp.build(rd)
    assert "mujoco-3351/H7-compliant.json" not in page          # not an invalid R1 record
    assert page.count("does not match schema") == clean.count("does not match schema")
    assert "Re-runs by later sections" in page and "Section 3.351" in page
    assert "FAILED: 358 failed" in page and "FAILED: 311 failed" in page
    assert "Unreadable: H9-compliant.compare.json" in page
    assert "H7-compliant.s0of4.shard.json" not in page
    recs, _e, invalid, unreadable = rp.read_records(rd / "results")
    assert not any("mujoco-3351" in r for _eng, r, _d in recs)
    assert not any("mujoco-3351" in r for r, _p in invalid) and not unreadable


def test_a_reruns_shard_files_are_neither_uploaded_nor_in_the_digest(up, rp, tmp_path):
    """3.351's code review: a re-run's shards are work in progress (they change
    while a run goes on). The page never reads them, so they must not make a
    built page stale, and the upload carries the merged record, not them."""
    d = _round(tmp_path)
    sec = d / "results" / "mujoco-3351"
    sec.mkdir()
    (sec / "H7-compliant.json").write_text("{}")
    digest = rp.records_digest(d)
    (sec / "H7-compliant.s0of4.shard.json").write_text(json.dumps({"done": []}))
    assert rp.records_digest(d) == digest
    (sec / "H7-compliant.s0of4.shard.json").write_text(json.dumps({"done": [1]}))
    assert rp.records_digest(d) == digest
    _page(d)
    keys = [k for _g, _f, k in up.plan(d)]
    assert "evaluations/engine-reeval-3332/R1/results/mujoco-3351/H7-compliant.json" in keys
    assert not any(k.endswith(".shard.json") for k in keys)


def test_a_rerun_with_no_matched_r1_runs_says_no_baseline(rp, rd):
    """The bug pass: an empty bars_r1_same_runs (no R1 runs matched) must read
    "no baseline", not a blank "unverified" cell."""
    sec = rd / "results" / "mujoco-3351"
    sec.mkdir()
    (sec / "H5-compliant.compare.json").write_text(json.dumps({
        "scene": "H5", "only": "compliant", "complete": True, "runs": 4,
        "bars_r1_same_runs": {},
        "bars_after": {"H12.depth": {"pass": True, "value": "0 failed, 0 unverified"}}}))
    page = rp.build(rd)
    assert "<td>no baseline</td>" in page


def test_a_rerun_shows_every_bar_that_moved_not_only_h12_depth(rp, rd):
    """3.351's H0 re-run judges H12.friction_floor, not H12.depth, and its
    rows are not run-matched (r1_runs_matched carries the count). The page
    must show the bar that moved and the run count, never "0" runs and "no
    baseline" for a scene whose baseline exists."""
    sec = rd / "results" / "mujoco-3351"
    sec.mkdir()
    (sec / "H0-all.compare.json").write_text(json.dumps({
        "scene": "H0", "only": "all", "complete": True, "runs": 0, "r1_runs_matched": 1586,
        "bars_r1_same_runs": {"H12.friction_floor": {"pass": False, "value": 1217},
                              "H12.blowup": {"pass": True, "value": 0}},
        "bars_after": {"H12.friction_floor": {"pass": True, "value": 0},
                       "H12.blowup": {"pass": True, "value": 0}}}))
    (sec / "H8-compliant.compare.json").write_text(json.dumps({
        "scene": "H8", "only": "compliant", "complete": True, "runs": 1822,
        "bars_r1_same_runs": {"H12.depth": {"pass": False, "value": "180 failed, 1521 unverified"},
                              "H8.J.highcentre": {"pass": True, "value": None},
                              "H8.J.legs": {"pass": False, "value": None}},
        "bars_after": {"H12.depth": {"pass": False, "value": "92 failed, 1668 unverified"},
                       "H8.J.highcentre": {"pass": False, "value": None},
                       "H8.J.legs": {"pass": None, "value": "NOT MET on R1's subset (16 of 122)"}}}))
    page = rp.build(rd)
    h0 = page.split("H0 (all)")[1].split("</tr>")[0]
    assert "<td>1586 (R1 matched)</td>" in h0 and "no baseline" not in h0
    assert "H12.friction_floor: FAILED 1217 -&gt; met 0" in h0 and "H12.blowup" not in h0
    h8 = page.split("H8 (compliant)")[1].split("</tr>")[0]
    assert "H8.J.highcentre: met -&gt; FAILED" in h8
    # R1's judge on the same runs reads the legs miss False, the re-run applies
    # amendment 13's subset reading: the same miss, not a move
    assert "H8.J.legs" not in h8


def test_a_rerun_with_no_baseline_moves_no_bar_and_a_lost_depth_bar_is_not_not_judged(rp, rd):
    """The code review: with no R1 baseline nothing 'moved'; the bug pass: a
    merge that lost H12.depth while R1 had it reads 'none', not the H0-style
    'not judged'."""
    sec = rd / "results" / "mujoco-3351"
    sec.mkdir()
    (sec / "H5-compliant.compare.json").write_text(json.dumps({
        "scene": "H5", "only": "compliant", "complete": True, "runs": 4,
        "bars_r1_same_runs": {},
        "bars_after": {"H12.depth": {"pass": True, "value": "0 failed, 0 unverified"},
                       "E3": {"pass": False, "value": "1/4 freed"}}}))
    (sec / "H3-compliant.compare.json").write_text(json.dumps({
        "scene": "H3", "only": "compliant", "complete": True, "runs": 4,
        "bars_r1_same_runs": {"H12.depth": {"pass": True, "value": "0 failed, 0 unverified"}},
        "bars_after": {"E3": {"pass": True, "value": "4/4 freed"}}}))
    page = rp.build(rd)
    h5 = page.split("H5 (compliant)")[1].split("</tr>")[0]
    assert "E3" not in h5 and "absent" not in h5
    h3 = page.split("H3 (compliant)")[1].split("</tr>")[0]
    assert "<td>none</td>" in h3 and "not judged" not in h3
