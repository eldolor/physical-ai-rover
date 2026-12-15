# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/local-vlm-3383/label_check.py

3.383's label check: before T's verdict, every T frame where VE and a
candidate decide differently is shown to the user, blind. The page shows the
frame and the target's words only: no model, no score, no current label, in
an order shuffled with seed 3383. The user's call replaces the label for
every model alike (`harness3383.apply_overrides`).

    PY=/home/anshu/vision-picar/.venv/bin/python
    $PY evaluations/local-vlm-3383/label_check.py build NAME [NAME ...]
    $PY evaluations/local-vlm-3383/label_check.py serve      # http://127.0.0.1:8383/

`build` adds the disagreement frames of the named candidates (each at its
frozen gate) to `label-check-queue.json`. Keys already queued keep their
place; new ones are shuffled and appended, so a later candidate never
re-asks a frame. `serve` binds 127.0.0.1 only: frames never leave the
desktop. Answers append to `label-check.jsonl`.
"""

from __future__ import annotations

import argparse
import html
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness3383 as H     # noqa: E402

QUEUE = H.HERE / "label-check-queue.json"
PORT = 8383


def load_queue(path: Path = QUEUE) -> list:
    return json.loads(Path(path).read_text())["keys"] if Path(path).exists() else []


def extend_queue(queued: list, new: list, seed: int = H.SEED) -> list:
    """`queued` in its order, then the keys of `new` not yet queued, in an
    order shuffled by `seed` and the queue's length (so each extension is
    its own reproducible shuffle)."""
    have = set(queued)
    add = sorted(k for k in set(new) if k not in have)
    rng = np.random.default_rng([seed, len(queued)])
    return queued + [add[i] for i in rng.permutation(len(add))]


def answered(path: Path = H.LABEL_CHECK) -> dict:
    out = {}
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["key"]] = r["answer"]
    return out


def cmd_build(a) -> int:
    frames = H.checked_sets()["T"]
    ve = H.load_ve_t()
    cands = []
    for name in a.names:
        ch = H.load_choice(name)
        if ch is None:
            print(f"no frozen D choice for {name}")
            return 2
        ans = H.load_answers(Path(H.HERE / "answers" / f"{name}.{ch['form']}.T.jsonl"))
        gaps = H.coverage(frames, ans)
        if gaps:
            print(f"{name}: {len(gaps)} T frames unanswered")
            return 2
        cands.append((ans, ch["gate"]))
    keys = H.disagreements(frames, ve, cands)
    old = load_queue()
    q = extend_queue(old, keys)
    QUEUE.write_text(json.dumps({"seed": H.SEED, "keys": q}, indent=0) + "\n")
    print(f"{len(keys)} disagreement frames; queue {len(old)} -> {len(q)}; "
          f"{len(q) - len(answered())} to answer")
    return 0


def page(i: int, n: int, target: str, done: int, token: str = "") -> str:
    """The blind page: the frame, the target's words, three buttons."""
    t = html.escape(target)
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Label check</title>
<style>body{{font-family:sans-serif;margin:12px;background:#111;color:#eee}}
img{{max-width:100%;max-height:75vh;display:block;margin:8px 0}}
button{{font-size:20px;padding:12px 18px;margin:4px}}</style></head><body>
<div>Frame {i + 1} of {n} ({done} answered). Is <b>{t}</b> in view?</div>
<img src="/frame/{i}" alt="frame">
<form method="post" action="/answer">
<input type="hidden" name="i" value="{i}">
<input type="hidden" name="t" value="{html.escape(token)}">
<button name="a" value="{H.YES}">In view (y)</button>
<button name="a" value="{H.NO}">Not in view (n)</button>
<button name="a" value="{H.UNSURE}">Can't tell (u)</button>
</form>
<script>document.addEventListener('keydown',e=>{{const m={{y:0,n:1,u:2}}[e.key];
if(m!==undefined)document.querySelectorAll('button')[m].click();}});</script>
</body></html>"""


def make_handler(queue: list, frames: dict, out: Path, token: str = None):
    """`token` is a per-server secret in the page's form: a POST from any
    other page in the same browser cannot know it, so cannot forge a call."""
    token = token or secrets.token_urlsafe(16)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("content-type", ctype)
            self.send_header("cache-control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/frame/"):
                try:
                    f = frames[queue[int(self.path.split("/")[2])]]
                except (ValueError, IndexError, KeyError):
                    return self._send(404, b"no such frame")
                return self._send(200, f.path.read_bytes(), "image/jpeg")
            done = answered(out)
            todo = [i for i, k in enumerate(queue) if k not in done]
            if not todo:
                return self._send(200, f"All {len(queue)} answered. Thank you.".encode())
            i = todo[0]
            self._send(200, page(i, len(queue), frames[queue[i]].target, len(done),
                                 token).encode())

        def do_POST(self):
            from urllib.parse import parse_qs
            n = int(self.headers.get("content-length") or 0)
            q = parse_qs(self.rfile.read(n).decode())
            if not secrets.compare_digest((q.get("t") or [""])[0], token):
                return self._send(403, b"stale or foreign form; reload the page")
            origin = self.headers.get("origin")
            host = self.headers.get("host") or ""
            if origin and origin != f"http://{host}":
                return self._send(403, b"foreign origin")
            try:
                i, ans = int(q["i"][0]), q["a"][0]
                key = queue[i]
            except (KeyError, ValueError, IndexError):
                return self._send(400, b"bad answer")
            if ans not in (H.YES, H.NO, H.UNSURE):
                return self._send(400, b"bad answer")
            with out.open("a") as fh:
                fh.write(json.dumps({"key": key, "answer": ans,
                                     "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}) + "\n")
            self.send_response(303)
            self.send_header("location", "/")
            self.end_headers()
    return Handler


def cmd_serve(a) -> int:  # pragma: no cover - interactive
    queue = load_queue()
    if not queue:
        print("the queue is empty; run build first")
        return 2
    frames = {f.key: f for f in H.checked_sets()["T"]}
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(queue, frames, H.LABEL_CHECK))
    print(f"label check on http://127.0.0.1:{a.port}/ ({len(queue)} frames)", flush=True)
    srv.serve_forever()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="3.383 blind label check")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").add_argument("names", nargs="+")
    sub.add_parser("serve").add_argument("--port", type=int, default=PORT)
    a = ap.parse_args(argv)
    return {"build": cmd_build, "serve": cmd_serve}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
