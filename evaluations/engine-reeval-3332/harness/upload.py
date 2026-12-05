# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (3.340.A): put round 1's page, records, stills and videos on the
user's S3, where the Lab console's Evaluations tab lists them (3.330).

    python3 upload.py [--dry-run] [--only page|records|media ...] [--round-dir R1] [--verify]

Ported from 3.329.A1's `upload_videos.py`. Everything goes under
`evaluations/engine-reeval-3332/R1/` in the recordings bucket, by
`aws s3 cp` with the content type set and **no ACL** (the bucket stays
private). A refused upload stops here, exit code 2, and is reported: no IAM
change, no other bucket (3.332).

What goes where (paths relative to R1/):
* page:    results.html, RESULTS.md
* records: results/**/*.json, never `*.error.json` (stderr with local paths)
* media:   frames/**.png|jpg, videos/**.mp4 (and Drake's meshcat .html)
           -> `videos.md` lists each (key, size, sha256, commit); it is
           rewritten only when the media group is uploaded, and only with
           what was uploaded.

Refused before any upload: a media file git tracks (videos are never
committed), a symlink, a key the shelf would not list (`check_key`), a file
type with no content type. `--verify` lists the bucket through
`control/evaluation_shelf.py`, as the console does, and checks that every
key put there is listed.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
ROOT = EVAL.parent.parent
ROUND = EVAL / "R1"
BUCKET = "vision-picar-recordings-303351622021-us-east-2"
REGION = "us-east-2"
PREFIX = "evaluations/engine-reeval-3332"
TYPES = {".mp4": "video/mp4", ".html": "text/html", ".json": "application/json",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".md": "text/plain"}
GROUPS = ("page", "records", "media")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=30).stdout.strip()


def plan(round_dir: Path, only=GROUPS) -> list[tuple[str, Path, str]]:
    """[(group, file, key)] for what `only` selects, sorted. Raises ValueError
    on anything that must not be uploaded (the caller reports and exits 1)."""
    round_dir = round_dir.resolve()
    name = round_dir.name                                  # R1 or R2
    jobs: list[tuple[str, Path, str]] = []
    if "page" in only:
        for f in ("results.html", "RESULTS.md"):
            if (round_dir / f).is_file():
                jobs.append(("page", round_dir / f, f))
    if "records" in only and (round_dir / "results").exists():
        for f in sorted((round_dir / "results").rglob("*.json")):
            if not f.name.endswith(".error.json"):
                jobs.append(("records", f, f.relative_to(round_dir).as_posix()))
    if "media" in only:
        for sub in ("frames", "videos"):
            if (round_dir / sub).exists():
                for f in sorted((round_dir / sub).rglob("*")):
                    if f.is_file() or f.is_symlink():
                        jobs.append(("media", f, f.relative_to(round_dir).as_posix()))
    out, problems = [], []
    sys.path.insert(0, str(ROOT))
    from control.evaluation_shelf import EvaluationShelfError, check_key
    for group, f, rel in jobs:
        key = f"{PREFIX}/{name}/{rel}"
        if f.is_symlink():
            problems.append(f"{rel}: a symlink")
        elif f.suffix.lower() not in TYPES:
            problems.append(f"{rel}: no content type for {f.suffix or 'no extension'}")
        else:
            try:
                check_key(key)
            except EvaluationShelfError:
                problems.append(f"{rel}: the shelf would not list this key")
                continue
            if group == "media" and git("ls-files", "--error-unmatch", str(f)):
                problems.append(f"{rel}: tracked by git (videos and stills are never committed)")
                continue
            out.append((group, f, key))
    if problems:
        raise ValueError("; ".join(problems))
    return out


def put(f: Path, key: str, run=subprocess.run) -> tuple[bool, str]:
    p = run(["aws", "s3", "cp", str(f), f"s3://{BUCKET}/{key}", "--region", REGION,
             "--content-type", TYPES[f.suffix.lower()], "--only-show-errors"],
            capture_output=True, text=True)
    return p.returncode == 0, (p.stderr or "")


def media_md(rows: list[tuple[str, int, str]], commit: str, name: str) -> str:
    head = [f"# {name} media (3.332)", ""]
    if not rows:
        return "\n".join(head + [
            "Nothing uploaded yet. `harness/upload.py` rewrites this file (key, size, sha256, commit) "
            "when it uploads the stills and videos, which are stored private in the recordings bucket "
            "and never committed."]) + "\n"
    head += [f"Uploaded {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from repo commit `{commit}`; "
             "each run's own commit is in its result record. Stored private in "
             f"`s3://{BUCKET}/`, never committed. Watch them in the Lab console's Evaluations tab, "
             f"folder `engine-reeval-3332/{name}/`.", "",
             "| key | bytes | sha256 | commit |", "|---|---|---|---|"]
    return "\n".join(head + [f"| `{k}` | {s} | `{h}` | `{commit}` |" for k, s, h in rows]) + "\n"


def verify(keys: list[str], lister=None) -> list[str]:
    """Keys the console's own listing does not show. `lister` returns the
    shelf's list() dict; default is the real bucket through boto3."""
    if lister is None:
        sys.path.insert(0, str(ROOT))
        from control.evaluation_shelf import S3EvaluationShelf
        lister = S3EvaluationShelf(BUCKET).list
    shown = {o["key"] for o in lister()["objects"]}
    return [k for k in keys if k not in shown]


def main(argv=None, run=subprocess.run, lister=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", nargs="+", choices=GROUPS, default=list(GROUPS))
    ap.add_argument("--round-dir", type=Path, default=ROUND)
    ap.add_argument("--verify", action="store_true", help="check the shelf lists what was put")
    a = ap.parse_args(argv)
    try:
        jobs = plan(a.round_dir, tuple(a.only))
    except ValueError as e:
        print(f"REFUSED before any upload: {e}", file=sys.stderr)
        return 1
    commit = git("rev-parse", "--short=12", "HEAD")
    media, keys = [], []
    for group, f, key in jobs:
        if not a.dry_run:
            ok, err = put(f, key, run)
            if not ok:
                print(f"STOP: the upload of {key} was refused:\n{err}", file=sys.stderr)
                return 2
        keys.append(key)
        if group == "media":
            media.append((key, f.stat().st_size, sha256(f)))
        print(f"{'(dry) ' if a.dry_run else ''}{key}  {f.stat().st_size} B")
    if "media" in a.only and not a.dry_run:
        (a.round_dir / "videos.md").write_text(media_md(media, commit, a.round_dir.name))
    if a.verify and not a.dry_run:
        missing = verify(keys, lister)
        if missing:
            print("NOT LISTED by the shelf: " + ", ".join(missing), file=sys.stderr)
            return 3
        print(f"the shelf lists all {len(keys)} keys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
