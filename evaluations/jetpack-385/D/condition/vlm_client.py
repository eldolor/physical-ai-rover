# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.385.D's condition: a closed-loop side client for the local VLM.

D's 299 frames (the retry bench's four walks) to POST /identity, one at a
time, the next sent when the last returns, until the stop flag is removed.
The body is brain/local_vlm.py's (deadline 3.0 s, timeout 5.0 s). One line
of JSON per request; no frame or reply text is kept. Run from a repo root on
the board:

    python vlm_client.py <out.jsonl> <stop-flag> [recordings]
"""
import base64
import json
import os
import sys
import time
from pathlib import Path

import httpx

from control.perception_eval import load_corpus

WALKS = ["blue-bottle-20260907-142454", "blue-bottle-20260907-185007",
         "blue-shoes-20260907-152528", "red-backpack-20260907-144856"]
URL = "http://127.0.0.1:8005"
DEADLINE_S, TIMEOUT_S = 3.0, 5.0


def main() -> int:
    out, flag = Path(sys.argv[1]), Path(sys.argv[2])
    rec = Path(sys.argv[3] if len(sys.argv) > 3 else "recordings")
    secret = os.environ.get("APP_SHARED_SECRET", "")
    frames = [(w.target, base64.b64encode(Path(p).read_bytes()).decode())
              for w in load_corpus(rec, only=WALKS) for p, _, _ in w.frames]
    print(f"{len(frames)} frames", flush=True)
    http = httpx.Client()
    n = 0
    with out.open("a") as f:
        while flag.exists():
            target, b64 = frames[n % len(frames)]
            t0 = time.time()
            row = {"t": round(t0, 3), "i": n % len(frames)}
            try:
                r = http.post(f"{URL}/identity", timeout=TIMEOUT_S,
                              headers={"x-app-secret": secret},
                              json={"image_b64": b64, "target": target, "deadline_s": DEADLINE_S})
                row["http"] = r.status_code
                try:
                    got = r.json()
                    row["status"] = got.get("status") if isinstance(got, dict) else "not-object"
                except ValueError:
                    row["status"] = "not-json"
            except httpx.TimeoutException:
                row["http"], row["status"] = None, "client-timeout"
            except httpx.HTTPError as e:
                row["http"], row["status"] = None, f"conn-{type(e).__name__}"
            row["ms"] = round(1000 * (time.time() - t0), 1)
            row["ok"] = row["http"] == 200 and row["status"] == "answered"
            f.write(json.dumps(row) + "\n")
            f.flush()
            n += 1
            if not row["ok"] and row["http"] is None:
                time.sleep(0.5)  # a dead port would otherwise spin; still counted
    return 0


if __name__ == "__main__":
    sys.exit(main())
