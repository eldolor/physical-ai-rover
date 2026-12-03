# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
release.py

What `sync.sh` uploads, in what order, under which keys -- Y20 part B
(section 3.310, `PLAN-body-agnostic.md`).

    python3 service/static/release.py rows --out-dir DIR

prints one tab-separated row per object (`src key content-type cache`) in
upload order, after writing the generated root `index.html` into DIR. It
exits non-zero, printing nothing on stdout, when the release cannot be
named honestly: a malformed `VERSION`, no git, or a twin file, `VERSION`
or `assets.json` that is modified or untracked against HEAD.

## The versioned prefix

The twin (every asset whose `publish` is `versioned` or `both`) is put under

    v/<VERSION>-<git sha, 12 hex>/<key>

with a year's `immutable` cache. The tag says which release; the sha says
which commit, so a twin change deployed between two tags still gets a
prefix of its own and **a prefix's bytes never change** -- which is what
makes the long cache and "old pages keep their files" true.

## The flip

The root `index.html` is the twin's own `index.html` with
`<base href="/v/<prefix>/">` inserted first in `<head>`. Every reference in
the twin is relative, so the base sends them all into the prefix. It is the
LAST object put: until then no page knows the prefix exists, so the order of
the objects inside it does not matter, and one put switches every new load.
A page opened before keeps loading from its own prefix.

The lab console (`publish: root`) stays at the root and is put in place as
before: its tabs are `#walks` links, which a `<base>` would send to another
page. `both` objects (ui.css, the PWA manifest and icons) are put in the
prefix and at the root: the lab links ui.css, and the manifest names its
icons by absolute path.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "service" / "static" / "assets.json"
VERSION_FILE = ROOT / "VERSION"

# Kept equal to robot/identity.py's VERSION_PATTERN (a test pins it): this
# script runs without the repo on sys.path, so it does not import it.
VERSION_PATTERN = re.compile(r"^\d{4}\.(?:[1-9]|1[0-2])\.\d+$")

PUBLISH = ("versioned", "root", "both")
VERSIONED_CACHE = "immutable"
TWIN_INDEX_SRC = "web-twin/index.html"
ROOT_INDEX_KEY = "index.html"
SHA_LEN = 12


class ReleaseError(Exception):
    """The release cannot be named honestly; nothing may be put."""


def read_version(path: Path = VERSION_FILE) -> str:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ReleaseError(f"cannot read {path}: {e}") from e
    if not VERSION_PATTERN.match(text):
        raise ReleaseError(f"{path} holds {text!r}, not a YYYY.MM.N release tag")
    return text


def _git(root: Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", "-C", str(root), *args],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ReleaseError(f"git {' '.join(args)} failed: {e}") from e
    if out.returncode != 0:
        raise ReleaseError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def head_sha(root: Path = ROOT) -> str:
    sha = _git(root, "rev-parse", "HEAD").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise ReleaseError(f"git rev-parse HEAD gave {sha!r}")
    return sha[:SHA_LEN]


def check_committed(srcs, root: Path = ROOT) -> None:
    """Every versioned file is tracked and identical to HEAD: the prefix
    names a commit, so its bytes must come from that commit."""
    srcs = sorted(set(srcs))
    tracked = set(_git(root, "ls-files", "--", *srcs).splitlines())
    untracked = [s for s in srcs if s not in tracked]
    if untracked:
        raise ReleaseError("not committed: " + ", ".join(untracked))
    dirty = _git(root, "status", "--porcelain", "--", *srcs).strip()
    if dirty:
        raise ReleaseError("differs from HEAD, commit it first:\n" + dirty)


def prefix(version: str, sha: str) -> str:
    return f"v/{version}-{sha}"


def load_assets(manifest: Path = MANIFEST) -> list:
    assets = json.loads(manifest.read_text(encoding="utf-8"))["assets"]
    for a in assets:
        if a.get("publish") not in PUBLISH:
            raise ReleaseError(f"{a.get('key')}: publish must be one of {PUBLISH}")
    return assets


def root_index(html: str, pfx: str) -> str:
    """The twin's index.html with a <base> to the prefix, first in <head>."""
    if re.search(r"<base[\s>]", html, re.IGNORECASE):
        raise ReleaseError(f"{TWIN_INDEX_SRC} already has a <base>")
    heads = list(re.finditer(r"<head>", html))
    if len(heads) != 1:
        raise ReleaseError(f"{TWIN_INDEX_SRC}: expected one <head>, found {len(heads)}")
    at = heads[0].end()
    return html[:at] + f'\n<base href="/{pfx}/">' + html[at:]


def plan(out_dir: Path, root: Path = ROOT, manifest: Path = MANIFEST,
         version_file: Path = VERSION_FILE) -> list:
    """The rows `sync.sh` puts, in order: the whole prefix, then the root
    objects, then the root index.html last (the flip)."""
    assets = load_assets(manifest)
    versioned = [a for a in assets if a["publish"] in ("versioned", "both")]
    if not any(a["src"] == TWIN_INDEX_SRC for a in versioned):
        raise ReleaseError(f"{TWIN_INDEX_SRC} is not in the versioned set")
    if any(a["key"] == ROOT_INDEX_KEY and a["publish"] != "versioned" for a in assets):
        raise ReleaseError("the root index.html is generated; publish it 'versioned'")
    version = read_version(version_file)
    # VERSION names the prefix and assets.json its keys and content types:
    # both are part of what the prefix promises never changes.
    check_committed([a["src"] for a in versioned]
                    + [str(p.relative_to(root)) for p in (version_file, manifest)
                       if p.is_relative_to(root)], root)
    pfx = prefix(version, head_sha(root))

    rows = [(a["src"], f"{pfx}/{a['key']}", a["type"], VERSIONED_CACHE) for a in versioned]
    rows += [(a["src"], a["key"], a["type"], a["cache"])
             for a in assets if a["publish"] in ("root", "both")]

    index = next(a for a in versioned if a["src"] == TWIN_INDEX_SRC)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = out_dir / "index.html"
    generated.write_text(root_index((root / TWIN_INDEX_SRC).read_text(encoding="utf-8"), pfx),
                         encoding="utf-8")
    rows.append((str(generated), ROOT_INDEX_KEY, index["type"], index["cache"]))
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rows", help="print the upload rows (TSV), in order")
    r.add_argument("--out-dir", required=True, type=Path,
                   help="where the generated root index.html is written")
    sub.add_parser("prefix", help="print this release's versioned prefix")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "prefix":
            print(prefix(read_version(), head_sha()))
            return 0
        rows = plan(args.out_dir)
    except ReleaseError as e:
        print(f"release.py: {e}", file=sys.stderr)
        return 1
    for row in rows:
        print("\t".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
