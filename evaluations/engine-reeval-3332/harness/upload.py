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
* media:   frames/**.png|jpg (stills; committed, 3.332's layout), videos/**.mp4 (and
           Drake's meshcat .html; never committed)
           -> `videos.md` lists each (key, size, sha256, commit; `+dirty` if the tree had changes); it is
           rewritten only when the media group is uploaded, and only with
           what was uploaded.

Refused before any upload: a video git tracks (videos are never
committed; stills are), a symlink (a file or a root folder), a round folder
not named R<n>, a result record whose `error` carries a local path, a
`results.html` built before the records last changed, git or the AWS CLI
failing,  a key the shelf would not list (`check_key`), a file
type with no content type. `--verify` lists the bucket through
`control/evaluation_shelf.py`, as the console does, and checks that every
key put there is listed.
"""

from __future__ import annotations

import os
import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
ROOT = EVAL.parent.parent
ROUND = EVAL / "R1"
BUCKET = os.environ.get("PICAR_RECORDINGS_BUCKET", "<set PICAR_RECORDINGS_BUCKET>")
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


def is_tracked(f: Path) -> bool:
    """True if git tracks the file. Fails closed: any git failure other than
    'not a repository' or 'not tracked' raises, and the upload is refused."""
    try:
        p = subprocess.run(["git", "ls-files", "--error-unmatch", f.name], cwd=f.parent,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"{f.name}: git could not be asked ({type(e).__name__})") from e
    if p.returncode == 0:
        return True
    if p.returncode == 1 or "not a git repository" in p.stderr:
        return False
    raise ValueError(f"{f.name}: git failed ({p.stderr.strip()[:80]})")


def _results_page():
    spec = importlib.util.spec_from_file_location("_r1_results_page_for_upload", HERE / "results_page.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plan(round_dir: Path, only=GROUPS) -> list[tuple[str, Path, str]]:
    """[(group, file, key)] for what `only` selects, sorted. Raises ValueError
    on anything that must not be uploaded (the caller reports and exits 1)."""
    name = round_dir.resolve().name                        # R1 or R2
    if not re.fullmatch(r"R[0-9]+", name):
        raise ValueError(f"the round folder is {name!r}: it must be named R<n> (it becomes the key)")
    for sub in ("results", "frames", "videos"):
        if (round_dir / sub).is_symlink():
            raise ValueError(f"{sub}: a symlinked root folder")
    round_dir = round_dir.resolve()
    jobs: list[tuple[str, Path, str]] = []
    if "records" in only and (round_dir / "results").exists():
        for f in sorted((round_dir / "results").rglob("*.json")):
            # a shard is a re-run's work in progress; its merged record is uploaded
            if not f.name.endswith((".error.json", ".shard.json")):
                jobs.append(("records", f, f.relative_to(round_dir).as_posix()))
    if "media" in only:
        for sub in ("frames", "videos"):
            if (round_dir / sub).exists():
                for f in sorted((round_dir / sub).rglob("*")):
                    if f.is_file() or f.is_symlink():
                        jobs.append(("media", f, f.relative_to(round_dir).as_posix()))
    if "page" in only:         # last: a refusal midway never leaves a new page beside old records
        for f in ("results.html", "RESULTS.md"):
            if (round_dir / f).is_file():
                jobs.append(("page", round_dir / f, f))
        page = round_dir / "results.html"
        if page.is_file():
            try:
                want = _results_page().records_digest(round_dir)
            except Exception as e:                        # noqa: BLE001 - reported as a refusal
                raise ValueError(f"results_page.py could not be loaded to check the page ({type(e).__name__})") from e
            if f"content='{want}'" not in page.read_text():
                raise ValueError("results.html was built before the records or follow-ups last changed: "
                                 "run results_page.py again")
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
            if group == "media" and rel.startswith("videos/") and is_tracked(f):
                problems.append(f"{rel}: tracked by git (videos are never committed)")
                continue
            if group == "records" and _error_path(f):
                problems.append(f"{rel}: its `error` carries a local path (like an .error.json, never uploaded)")
                continue
            out.append((group, f, key))
    if problems:
        raise ValueError("; ".join(problems))
    return out


def _error_path(f: Path) -> bool:
    try:
        err = json.loads(f.read_text()).get("error")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(err, str) and bool(re.search(r"(?<![\w:/.])(?:/[\w.@+-]+){2,}", err))


def put(f: Path, key: str, run=subprocess.run) -> tuple[bool, str]:
    try:
        p = run(["aws", "s3", "cp", str(f), f"s3://{BUCKET}/{key}", "--region", REGION,
                 "--content-type", TYPES[f.suffix.lower()], "--only-show-errors"],
                capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as e:    # no aws CLI, or it hung
        return False, f"{type(e).__name__}: {e}"
    return p.returncode == 0, (p.stderr or "")


def media_md(rows: list[tuple[str, int, str, str]], commit: str, name: str) -> str:
    """rows: (key, bytes, sha256, commit of the upload that put it there)."""
    head = [f"# {name} media (3.332)", ""]
    if not rows:
        return "\n".join(head + [
            "Nothing uploaded yet. `harness/upload.py` rewrites this file (key, size, sha256, commit) "
            "when it uploads the stills and videos, which are stored private in the recordings bucket "
            "and never committed."]) + "\n"
    head += [f"Last upload {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from repo commit `{commit}`; "
             "each row's commit is the repo commit of the upload that put it there, and each run's own commit is in its result record. Stored private in "
             f"`s3://{BUCKET}/`, never committed. **Rule (the user, 2026-12-06): every physics-sim step uploads its "
             "results page and videos to the console and confirms they show (Evaluations tab, each item "
             "listed and opening) before it reports done; see 3.340's Log.** Watch them in the Lab console's Evaluations tab, "
             f"folder `engine-reeval-3332/{name}/`.", "",
             "| key | bytes | sha256 | commit |", "|---|---|---|---|"]
    return "\n".join(head + [f"| `{k}` | {s} | `{h}` | `{c}` |" for k, s, h, c in rows]) + "\n"


def read_rows(md: Path) -> dict[str, tuple[int, str, str]]:
    """key -> (bytes, sha256, commit) from an existing videos.md, so a later run adds to it."""
    rows: dict[str, tuple[int, str, str]] = {}
    if md.exists():
        for line in md.read_text().splitlines():
            c = [x.strip(" `") for x in line.strip("|").split("|")]
            if len(c) >= 4 and c[0].startswith(PREFIX) and c[1].isdigit():
                rows[c[0]] = (int(c[1]), c[2], c[3])
    return rows


def write_media_md(round_dir: Path, media: list[tuple[str, int, str]], commit: str) -> None:
    """Merge this run's media rows into videos.md (earlier rows keep their own
    commit); an empty run leaves it alone."""
    if not media:
        return
    rows = read_rows(round_dir / "videos.md")
    rows.update({k: (s, h, commit) for k, s, h in media})
    (round_dir / "videos.md").write_text(media_md([(k, *v) for k, v in sorted(rows.items())],
                                                  commit, round_dir.name))


def verify(keys: list[str], lister=None) -> list[str]:
    """Keys the console's own listing does not show (the listing is capped:
    when it says `truncated`, a missing key is inconclusive and the first
    entry says so). `lister` returns the shelf's list() dict; default is the
    real bucket through boto3."""
    if lister is None:
        sys.path.insert(0, str(ROOT))
        from control.evaluation_shelf import S3EvaluationShelf
        lister = S3EvaluationShelf(BUCKET).list
    got = lister()
    shown = {o["key"] for o in got["objects"]}
    missing = [k for k in keys if k not in shown]
    if missing and got.get("truncated"):
        missing.insert(0, "(the shelf's listing was truncated: inconclusive)")
    return missing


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
    commit = git("rev-parse", "--short=12", "HEAD") + ("+dirty" if git("status", "--porcelain", "--untracked-files=no") else "")
    media, keys = [], []
    for group, f, key in jobs:
        if not a.dry_run:
            ok, err = put(f, key, run)
            if not ok:
                print(f"STOP: the upload of {key} was refused:\n{err}", file=sys.stderr)
                write_media_md(a.round_dir, media, commit)     # what did go up is still recorded
                return 2
        keys.append(key)
        if group == "media":
            media.append((key, f.stat().st_size, sha256(f)))
        print(f"{'(dry) ' if a.dry_run else ''}{key}  {f.stat().st_size} B")
    if "media" in a.only and not a.dry_run:
        write_media_md(a.round_dir, media, commit)
    if a.verify and not a.dry_run:
        missing = verify(keys, lister)
        if missing:
            print("NOT LISTED by the shelf: " + ", ".join(missing), file=sys.stderr)
            return 3
        print(f"the shelf lists all {len(keys)} keys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
