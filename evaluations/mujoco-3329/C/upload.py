# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C: put C's page, records and videos on the recordings bucket,
where the Lab console's Evaluations tab lists them (3.330).

    python evaluations/mujoco-3329/C/upload.py [--dry-run] [--verify]

3.332's `harness/upload.py` pattern, cut to this folder: `aws s3 cp` with
the content type set and **no ACL** (the bucket stays private), into the
existing bucket only; nothing created. Refused before any upload: a video
git tracks (videos are never committed), a symlink, a key the shelf would
not list (`control.evaluation_shelf.check_key`), a missing video, records not all from one
clean commit in HEAD's history, videos not rendered at that commit (`out/videos.json`), a key
already on the shelf without `--replace` (C4: the tables are frozen once published), a page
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
PREFIX = "evaluations/mujoco-3329/C"
TYPES = {".mp4": "video/mp4", ".html": "text/html", ".json": "application/json",
         ".png": "image/png"}


def is_tracked(f: Path) -> bool:
    try:
        rel = f.resolve().relative_to(ROOT)
    except ValueError:
        return False                       # outside the repository: git cannot track it
    p = subprocess.run(["git", "ls-files", "--error-unmatch", str(rel)], cwd=ROOT,
                       capture_output=True, text=True, timeout=30)
    if p.returncode not in (0, 1):
        raise ValueError(f"git could not be asked about {f.name}: {p.stderr.strip()}")
    return p.returncode == 0


def plan(video_dir: Path) -> list:
    """[(local path, key)] after every refusal check."""
    from control.evaluation_shelf import check_key
    sys.path.insert(0, str(HERE))
    import results_page
    # The videos and the records first, the page last (B-3's review): a page
    # never goes up naming a file that did not.
    items = [(video_dir / v, f"{results_page.VIDEO_PREFIX}{v}") for v in results_page.VIDEOS]
    items += [(HERE / "results" / f, f"{PREFIX}/{f}") for f in results_page.FILES.values()]
    items.append((HERE / "results.html", f"{PREFIX}/results.html"))
    for f, key in items:
        if not key.startswith(PREFIX + "/"):
            raise ValueError(f"{key} is outside {PREFIX}")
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
    import json
    commits = {json.loads((HERE / "results" / f).read_text())["_commit"] for f in results_page.FILES.values()}
    if len(commits) != 1 or next(iter(commits)).endswith("+dirty"):
        raise ValueError(f"the records are not from one clean commit: {commits}")
    sha = next(iter(commits))
    anc = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=ROOT, capture_output=True)
    if anc.returncode != 0:
        raise ValueError(f"the records' commit {sha} is not in HEAD's history")
    side = video_dir / "videos.json"
    if not side.exists() or json.loads(side.read_text()).get("_commit") != sha:
        raise ValueError(f"the videos were not rendered at the records' commit {sha}: run video.py")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--videos", default=str(HERE / "out"))
    ap.add_argument("--replace", action="store_true", help="overwrite keys already on the shelf")
    a = ap.parse_args()
    items = plan(Path(a.videos))
    from control.evaluation_shelf import S3EvaluationShelf
    on_shelf = {o["key"] for o in S3EvaluationShelf(BUCKET).list()["objects"]}
    there = [k for _, k in items if k in on_shelf]
    if there and not a.replace:
        print(f"REFUSED: already on the shelf (C4: frozen once published; --replace to overwrite): {there}",
              file=sys.stderr)
        sys.exit(4)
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
