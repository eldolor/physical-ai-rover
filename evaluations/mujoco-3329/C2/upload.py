# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C2: put C2's page and records on the recordings bucket, where the
Lab console's Evaluations tab lists them (3.330).

    python evaluations/mujoco-3329/C2/upload.py [--dry-run] [--verify] [--replace]

C's `upload.py`, cut to this folder and without videos: `aws s3 cp` with the
content type set and no ACL (the bucket stays private), into the existing
bucket only. Refused before any upload: a key outside the prefix, a suffix
with no content type, a missing file, a symlink, a key the shelf would not list,
a truncated shelf listing, records not all from one clean commit in HEAD's
history, a page that differs from what its records build, a key already on
the shelf without `--replace` (C4: frozen once published).
"""

from __future__ import annotations

import os
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

BUCKET = os.environ.get("PICAR_RECORDINGS_BUCKET", "<set PICAR_RECORDINGS_BUCKET>")
REGION = "us-east-2"
PREFIX = "evaluations/mujoco-3329/C2"
TYPES = {".html": "text/html", ".json": "application/json"}


def plan() -> list:
    from control.evaluation_shelf import check_key
    sys.path.insert(0, str(HERE))
    import results_page
    items = [(HERE / "results" / f, f"{PREFIX}/{f}") for f in results_page.FILES.values()]
    items.append((HERE / "results.html", f"{PREFIX}/results.html"))      # the page last
    for f, key in items:
        if not key.startswith(PREFIX + "/"):
            raise ValueError(f"{key} is outside {PREFIX}")
        if f.suffix not in TYPES:
            raise ValueError(f"no content type for {f.name}")
        if not f.exists():
            raise ValueError(f"missing: {f}")
        if f.is_symlink():
            raise ValueError(f"a symlink: {f}")
        check_key(key)
    if (HERE / "results.html").read_text() != results_page.render():
        raise ValueError("results.html is not what its records build: run results_page.py")
    commits = {json.loads((HERE / "results" / f).read_text())["_commit"] for f in results_page.FILES.values()}
    if len(commits) != 1 or next(iter(commits)).endswith("+dirty"):
        raise ValueError(f"the records are not from one clean commit: {commits}")
    sha = next(iter(commits))
    if subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=ROOT,
                      capture_output=True).returncode != 0:
        raise ValueError(f"the records' commit {sha} is not in HEAD's history")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--replace", action="store_true", help="overwrite keys already on the shelf")
    a = ap.parse_args()
    items = plan()
    from control.evaluation_shelf import S3EvaluationShelf
    shelf = S3EvaluationShelf(BUCKET).list()
    if shelf["truncated"]:
        # a truncated listing could miss a frozen key and overwrite it unasked
        print("REFUSED: the shelf's listing is truncated, so a key already there may not show", file=sys.stderr)
        sys.exit(5)
    on_shelf = {o["key"] for o in shelf["objects"]}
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
        shelf = S3EvaluationShelf(BUCKET).list()
        listed = {o["key"] for o in shelf["objects"]}
        missing = [k for _, k in items if k not in listed]
        print("verify:", "all listed" if not missing else f"NOT LISTED {missing}"
              + (" (the listing is truncated)" if shelf["truncated"] else ""))
        if missing:
            sys.exit(3)


if __name__ == "__main__":
    main()
