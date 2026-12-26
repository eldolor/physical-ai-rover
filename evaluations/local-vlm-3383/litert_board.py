# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/litert_board.py

3.383 (amendment 2): a LiteRT-LM build asked one pinned set ON the board, in
the board's LiteRT venv (`~/litert-346/venv`: litert_lm and PIL, no numpy).
Gemma 4 E2B fits the board only under LiteRT-LM (3.46 amendment 9: a
2,733 MB drop; llama.cpp loads the per-layer embeddings and does not fit).

LiteRT-LM returns text, no token probabilities: each reply is scored 1 (a
box) or 0 by `forms3383.score_text`, so the candidate has no gate to choose
(3.383 Method). As 3.46 ran it: GPU backend, greedy (top_k 1), thinking off,
repetition penalty 1.05; 64 new tokens, as every 3.383 row.

`frames.json` comes from the desktop (`[[key, target, visible, sha256]]`,
the pinned set): every frame's JPEG is checked against its pin here, and a
mismatch stops the run before a model loads. Resumable: keys already in the
output are skipped. A call that raises is not written, so a rerun asks it.

    ~/litert-346/venv/bin/python evaluations/local-vlm-3383/litert_board.py \\
        --model ~/litert-346/models/gemma-4-E2B-it.litertlm --form gemma_yx \\
        --frames frames-D.json --recordings ~/vp-378/recordings --out out.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forms3383 as F     # noqa: E402

MAX_TOKENS = 64


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--form", required=True, choices=sorted(F.FORMS))
    ap.add_argument("--frames", required=True)
    ap.add_argument("--recordings", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", default="D")
    ap.add_argument("--coords", required=True, help="the reply's box convention, forms3383.COORDS")
    ap.add_argument("--device", default="gpu", choices=("gpu", "cpu"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    form = F.FORMS[a.form]
    if not form.chat:
        sys.exit(f"form {a.form} is a raw prompt; LiteRT-LM asks through its chat template")
    rec = Path(a.recordings).expanduser()
    frames = json.loads(Path(a.frames).read_text())
    if a.limit:
        frames = frames[:a.limit]
    bad = [k for k, _, _, h in frames if sha256(rec / k) != h]
    if bad:
        sys.exit(f"STOP: {len(bad)} frames differ from their pins, e.g. {bad[:3]}")
    out = Path(a.out)
    done = set()
    if out.exists():
        # A run killed mid-write leaves a partial last line: drop it, so the
        # frame is asked again rather than the resume failing for good.
        lines = [l for l in out.read_text().splitlines() if l.strip()]
        good = []
        for i, l in enumerate(lines):
            try:
                good.append(json.loads(l))
            except json.JSONDecodeError:
                if i != len(lines) - 1:
                    sys.exit(f"STOP: {out} line {i + 1} is not JSON")
                print(f"dropping a partial last line of {out}", flush=True)
        out.write_text("".join(json.dumps(r) + "\n" for r in good))
        done = {r["key"] for r in good}

    import litert_lm as lm
    backend = lm.Backend.GPU() if a.device == "gpu" else lm.Backend.CPU()
    t0 = time.perf_counter()
    engine = lm.Engine(str(Path(a.model).expanduser()), backend=backend, vision_backend=backend,
                       max_num_images=1)
    print(f"loaded in {time.perf_counter() - t0:.1f} s", flush=True)

    def ask(path: Path, target: str) -> tuple:
        t = time.perf_counter()
        with engine.create_conversation(
                sampler_config=lm.SamplerConfig(top_k=1),
                thinking_config=lm.ThinkingConfig(enable_thinking=False),
                max_output_tokens=MAX_TOKENS) as conv:
            msg = conv.send_message(
                lm.Contents.of(lm.Content.ImageFile(absolute_path=str(path.resolve())),
                               form.prompt.format(target=target)),
                repetition_penalty_config=lm.RepetitionPenaltyConfig(repetition_penalty=1.05))
        text = "".join(getattr(c, "text", "") or "" for c in msg.contents)
        return text, (time.perf_counter() - t) * 1000

    errors = 0
    with out.open("a") as fh:
        for key, target, visible, _ in frames:
            if key in done:
                continue
            try:
                reply, ms = ask(rec / key, target)
            except Exception as exc:  # noqa: BLE001 -- not written, so a rerun asks it
                print(f"{key} ERROR {exc}", flush=True)
                errors += 1
                continue
            score, parsed, box = F.score_text(form, reply)
            row = {"key": key, "set": a.set, "target": target, "visible": visible,
                   "score": score, "parsed": parsed, "decided": None, "box": box,
                   "box_frac_x": F.box_frac_x(box, a.coords) if box else None,
                   "reply": reply[:200], "ms": round(ms, 1), "n_in": None,
                   "model_w": None, "model_h": None}
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            print(f"{key} vis={visible} p={score:.0f} parsed={parsed} {ms:.0f}ms", flush=True)
    if errors:
        print(f"{errors} frames failed and were not written: rerun with RESUME=1", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
