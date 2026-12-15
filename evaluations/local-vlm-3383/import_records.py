# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/import_records.py

3.383.B: an earlier section's per-frame record on D (a `perception_eval`
records doc, as 3.78, 3.80.M and 3.80.R wrote them) as a 3.383 answer
file, so a candidate already asked D in a 3.383 form is screened from what
it answered then, not asked again. The config names the source file, its
sha256 and the device it ran on; nothing is rescored.

    PY=/home/anshu/vision-picar/.venv/bin/python
    $PY evaluations/local-vlm-3383/import_records.py NAME FORM SOURCE.json

A record whose prompt is not the form's prompt is refused.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness3383 as H     # noqa: E402
import forms3383 as F       # noqa: E402

ANSWERS = H.HERE / "answers"
# 3.80.R's native server asked PaliGemma `detect {target}` (no newline, no
# <image>: its processor adds both).
PROMPT_ALIASES = {"detect": {"detect {target}"}}


def convert(doc: dict, form: str, frames) -> list:
    """Answer rows for the D frames, in D's order. A record with no score
    is an unparsed NO, as everywhere else. A D frame missing from the
    record is an error."""
    by = {f"{r['walk']}/{r['frame']}": r for r in doc["records"]}
    rows = []
    for f in frames:
        r = by.get(f.key)
        if r is None:
            raise KeyError(f"the record does not cover {f.key}")
        s = r.get("score")
        ok = s is not None and s == s
        rows.append({"key": f.key, "set": "D", "target": f.target, "visible": f.visible,
                     "score": float(s) if ok else 0.0, "parsed": ok, "decided": None,
                     "box": None, "box_frac_x": None, "reply": "", "ms": r.get("ms"),
                     "n_in": None, "model_w": None, "model_h": None})
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    ap.add_argument("name")
    ap.add_argument("form", choices=sorted(F.FORMS))
    ap.add_argument("source")
    a = ap.parse_args(argv)
    src = Path(a.source)
    doc = json.loads(src.read_text())
    cfg = doc.get("config") or {}
    want = {F.FORMS[a.form].prompt} | PROMPT_ALIASES.get(a.form, set())
    if cfg.get("prompt") not in want:
        print(f"refused: the record's prompt {cfg.get('prompt')!r} is not form {a.form}'s")
        return 2
    out = ANSWERS / f"{a.name}.{a.form}.D.jsonl"
    if out.exists():
        print(f"{out} exists")
        return 1
    rows = convert(doc, a.form, H.checked_sets()["D"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    out.with_suffix(".config.json").write_text(json.dumps({
        "name": a.name, "set": "D", "form": a.form, "imported_from": str(src),
        "source_sha256": H.sha256_file(src), "source_config": cfg,
        "device": cfg.get("device"), "runtime": cfg.get("runtime"),
        "detector": cfg.get("detector"), "source_noparse": doc.get("noparse"),
        "source_undecided": doc.get("undecided")}, indent=1) + "\n")
    print(f"{out.name}: {len(rows)} rows, {sum(not r['parsed'] for r in rows)} unparsed, "
          f"from {cfg.get('detector')} on {cfg.get('device')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
