# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1 K8 (amendment 3): put the rendered videos on the user's S3 and
list them in ../videos.md.

    python3 upload_videos.py [--dry-run]

Every out/<engine>/<scene>.mp4 (and Drake's meshcat-<scene>.html) goes to
s3://BUCKET/evaluations/mujoco-3329/videos/<engine>/<name>, private (no ACL
is set; the bucket blocks public access). The videos are never committed:
videos.md records each object's key, size, sha256 and the commit that
rendered it. A refused upload stops here and is reported (no IAM change, no
other bucket).
"""

from __future__ import annotations

import os
import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUCKET = os.environ.get("PICAR_RECORDINGS_BUCKET", "<set PICAR_RECORDINGS_BUCKET>")
PREFIX = "evaluations/mujoco-3329/videos"
REGION = "us-east-2"
TYPES = {".mp4": "video/mp4", ".html": "text/html"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    commit = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=HERE,
                            capture_output=True, text=True, check=True).stdout.strip()
    rows = []
    for f in sorted((HERE / "out").glob("*/*")):
        if f.suffix not in TYPES:
            continue
        engine = f.parent.name
        key = f"{PREFIX}/{engine}/{f.name}"
        if not a.dry_run:
            p = subprocess.run(["aws", "s3", "cp", str(f), f"s3://{BUCKET}/{key}",
                                "--region", REGION, "--content-type", TYPES[f.suffix],
                                "--only-show-errors"], capture_output=True, text=True)
            if p.returncode != 0:
                print(f"STOP: the upload of {key} was refused:\n{p.stderr}", file=sys.stderr)
                return 2
        rows.append((engine, f.name, key, f.stat().st_size, sha256(f)))
        print(f"{'(dry) ' if a.dry_run else ''}{key}  {f.stat().st_size} B")
    lines = ["# K8's videos (3.329.A1)", "",
             f"Uploaded from commit `{commit}` (each video's k8 result JSON records when it was rendered); stored private in `s3://{BUCKET}/` "
             "(amendment 3), never committed. Watch them in the Lab console's "
             "Evaluations tab (3.330), folder `mujoco-3329/videos/<engine>`.", "",
             "| engine | file | key | bytes | sha256 |", "|---|---|---|---|---|"]
    lines += [f"| {e} | {n} | `{k}` | {s} | `{h}` |" for e, n, k, s, h in rows]
    if not a.dry_run:
        (HERE.parent / "videos.md").write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
