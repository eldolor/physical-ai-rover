# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3: put B-3's page, records and video on the recordings bucket,
where the Lab console's Evaluations tab lists them (3.330).

    python evaluations/mujoco-3329/B3/upload.py [--dry-run] [--verify]

3.332's `harness/upload.py` pattern, cut to this folder: `aws s3 cp` with
the content type set and **no ACL** (the bucket stays private), into the
existing bucket only; nothing created. Refused before any upload: a video
git tracks (videos are never committed), a symlink, a key the shelf would
not list (`control.evaluation_shelf.check_key`), a missing video, a page
that differs from what its records build. `--verify` lists the bucket through `control/evaluation_shelf.py`,
as the console does, and checks every key put there is listed.
"""

from __future__ import annotations

import os
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

BUCKET = os.environ.get("PICAR_RECORDINGS_BUCKET", "<set PICAR_RECORDINGS_BUCKET>")
REGION = "us-east-2"
PREFIX = "evaluations/mujoco-3329/B3"
TYPES = {".mp4": "video/mp4", ".html": "text/html", ".json": "application/json",
         ".png": "image/png"}


def is_tracked(f: Path) -> bool:
    p = subprocess.run(["git", "ls-files", "--error-unmatch", str(f.relative_to(ROOT))], cwd=ROOT,
                       capture_output=True, text=True, timeout=30)
    if p.returncode not in (0, 1):
        raise ValueError(f"git could not be asked about {f.name}: {p.stderr.strip()}")
    return p.returncode == 0


def plan(video: Path, page_only: bool = False) -> list:
    """[(local path, key)] after every refusal check. `page_only` (3.329.B-4's
    wording revision): the records and the page, the video left as it is on
    the bucket; refused unless the bucket already lists the video's key."""
    from control.evaluation_shelf import check_key
    sys.path.insert(0, str(HERE))
    import results_page
    # The video and the records first, the page last (review): a page never
    # goes up naming a file that did not.
    if f"{PREFIX}/videos/{video.name}" != results_page.VIDEO_KEY:
        raise ValueError(f"the page names {results_page.VIDEO_KEY}, not videos/{video.name}")
    items = [(video, f"{PREFIX}/videos/{video.name}"),
             (HERE / "results" / "b4.json", f"{PREFIX}/b4.json"),
             (HERE / "b7" / "b7.json", f"{PREFIX}/b7.json"),
             (HERE / "results.html", f"{PREFIX}/results.html")]
    if page_only:
        # The key itself, not the shelf's newest-N listing (review).
        p = subprocess.run(["aws", "s3api", "head-object", "--bucket", BUCKET, "--key", items[0][1],
                            "--region", REGION], capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            raise ValueError(f"--page-only: the bucket has no {items[0][1]}: {p.stderr.strip()}")
        items = items[1:]
    for f, key in items:
        if not f.exists():
            raise ValueError(f"missing: {f}")
        if f.is_symlink():
            raise ValueError(f"a symlink: {f}")
        if f.suffix not in TYPES:
            raise ValueError(f"no content type for {f.name}")
        if f.suffix == ".mp4" and is_tracked(f):
            raise ValueError(f"git tracks the video {f.name}: videos are never committed")
        check_key(key)
    if (HERE / "results.html").read_text() != results_page.render():
        raise ValueError("results.html is not what its records build: run results_page.py")
    return items


def plan_b4_lag() -> list:
    """3.329.B-4's record and page (the page last), refused if the page is
    not what its records build."""
    from control.evaluation_shelf import check_key
    import importlib.util
    spec = importlib.util.spec_from_file_location("b3_b4_lag_page", HERE / "b4_lag_page.py")
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    items = [(HERE / "results" / "b4-lag" / "b4-lag.json", f"{PREFIX}/b4-lag.json"),
             (page.PAGE, page.KEY)]
    for f, key in items:
        if not f.exists() or f.is_symlink():
            raise ValueError(f"missing or a symlink: {f}")
        check_key(key)
    if page.PAGE.read_text() != page.render():
        raise ValueError("results-b4-lag.html is not what its records build: run b4_lag_page.py")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--video", default=str(HERE / "out" / "survey-scaled_house.mp4"))
    ap.add_argument("--page-only", action="store_true",
                    help="the records and the page; the video already on the bucket")
    ap.add_argument("--b4-lag", action="store_true", help="3.329.B-4's record and page only")
    a = ap.parse_args()
    if a.b4_lag and a.page_only:
        ap.error("--b4-lag and --page-only are separate uploads")
    items = plan_b4_lag() if a.b4_lag else plan(Path(a.video), a.page_only)
    for f, key in items:
        cmd = ["aws", "s3", "cp", str(f), f"s3://{BUCKET}/{key}", "--region", REGION,
               "--content-type", TYPES[f.suffix], "--only-show-errors"]
        print(("DRY " if a.dry_run else "") + " ".join(cmd[3:5]))
        if not a.dry_run:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if p.returncode != 0:
                print(f"REFUSED: {key}: {p.stderr.strip()}", file=sys.stderr)
                sys.exit(2)
    if a.verify:
        from control.evaluation_shelf import S3EvaluationShelf
        listed = {o["key"] for o in S3EvaluationShelf(BUCKET).list()["objects"]}
        missing = [k for _, k in items if k not in listed]
        print("verify:", "all listed" if not missing else f"NOT LISTED {missing}")
        if missing:
            sys.exit(3)


if __name__ == "__main__":
    main()
