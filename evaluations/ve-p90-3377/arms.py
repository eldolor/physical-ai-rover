# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/ve-p90-3377/arms.py -- 3.377.A's arms, ON the board, from
~/bench-3377 (arms.sh starts it, under the board lock).

    python evaluations/ve-p90-3377/arms.py <out-dir> <engines> <edgellm>

1. `phases.jsonl`: the driver asked directly (`EdgeDriver`), each frame
   twice with the encoder's cache on, so the second ask skips the vision
   encoder: first-token time, decision time, and when the runtime is free
   again. At 640x480 and at the simulator's 320x200, quiet and with the
   perception loop.
2. `arms.jsonl`: 3.136's 299 frames through the service, one call a line, in
   three blocks with the arm order turned: `quiet`, `perc` (YOLOE + CLIP at
   4 Hz), `queue` (a second client), `both`. The perception loop is stopped
   and continued with signals, so memory is the same in every arm.

The second client is a mission's frame question as 3.272.A saw it: a
sighting (`/identity`, box) then `/direction`, small frames, back to back.
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from control.perception_eval import load_corpus
from service.local_vlm.driver import EdgeDriver
from service.local_vlm.server import _decoder
from tools.jetson.bench_identity_llama import decision_reached, p_localised
from tools.jetson.bench_identity_trt import (content_entry, parse_end_line, parse_token_line,
                                             request_doc)

WALKS = ["blue-bottle-20260907-142454", "blue-bottle-20260907-185007",
         "blue-shoes-20260907-152528", "red-backpack-20260907-144856"]
URL = "http://127.0.0.1:8005"
ARMS = ("quiet", "perc", "queue", "both")
BLOCKS = 3
PHASE_FRAMES = 60
SIM_SIZE = (320, 200)
SETTLE_S = 5.0


def note(out: Path, msg: str) -> None:
    line = f"== {time.strftime('%T')} {msg}"
    print(line, flush=True)
    with (out / "run.log").open("a") as f:
        f.write(line + "\n")


def small(jpeg: bytes) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.open(io.BytesIO(jpeg)).convert("RGB").resize(SIM_SIZE).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def blocks(n: int, k: int = BLOCKS) -> list:
    """`range(n)` cut into `k` runs that differ by at most one."""
    edges = [round(i * n / k) for i in range(k + 1)]
    return [range(a, b) for a, b in zip(edges, edges[1:])]


def order(block: int) -> list:
    """The arm order of a block, turned by one each time."""
    return [ARMS[(i + block) % len(ARMS)] for i in range(len(ARMS))]


class Perception:
    """perc_run.py (3.136's P1 loop), paused and continued by signal."""

    def __init__(self, out: Path):
        self.log = out / "perception.log"
        env = dict(os.environ, PERC_LOG=str(out / "perc.jsonl"), PYTHONPATH=".")
        with self.log.open("w") as f:
            self.proc = subprocess.Popen(
                [sys.executable, "evaluations/jetson-perf-3136/perc_run.py", "7200"],
                stdout=f, stderr=subprocess.STDOUT, env=env)
        try:
            self._warm()
        except BaseException:                # a TERM here too: never leave the loop behind
            self.close()
            raise

    def _warm(self) -> None:
        end = time.time() + 300
        while " absent" not in self.log.read_text() and " detected" not in self.log.read_text():
            if self.proc.poll() is not None or time.time() > end:
                raise SystemExit("STOP: the perception loop gave no frame (perception.log)")
            time.sleep(1)
        time.sleep(20)                       # past its first frames, as steady.sh's WARM_S

    def on(self, want: bool) -> None:
        if self.proc.poll() is not None:
            raise SystemExit("STOP: the perception loop died (perception.log)")
        self.proc.send_signal(signal.SIGCONT if want else signal.SIGSTOP)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGCONT)
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def ask_phases(drv: EdgeDriver, req: Path) -> dict:
    """One question to the driver, stamped at its first token, at the
    deciding token and when the runtime is free again (after the cancel)."""
    t0, first, dec, content = time.time(), None, None, []
    drv._send(str(req))
    while True:
        line = drv._next(30.0)
        if line is None:
            raise SystemExit("STOP: no line from the driver in 30 s")
        now = time.time()
        if line.startswith("T "):
            first = first or now
            if dec is None:
                chosen, alts = parse_token_line(line)
                content.append(content_entry(drv.decode, chosen, alts))
                if decision_reached(content):
                    dec = now
                    drv._send("C")
        elif line.startswith("E "):
            _, _, ok = parse_end_line(line)
            return {"t0": t0, "first_s": first and first - t0, "decision_s": dec and dec - t0,
                    "free_s": now - t0, "tokens": len(content), "ok": ok,
                    "score": p_localised(content)[0] if content else None}


def phases(out: Path, engines: Path, edgellm: Path, frames: list, perc: Perception) -> None:
    env = dict(os.environ, EDGELLM_ENCODER_CACHE_MB="256",
               EDGELLM_PLUGIN_PATH=str(edgellm / "build/libNvInfer_edgellm_plugin.so"))
    with (out / "driver-phases.log").open("w") as err, (out / "phases.jsonl").open("w") as f:
        drv = EdgeDriver([str(edgellm / "build/examples/llm/edgellm_identity"), str(engines / "llm"),
                          str(engines / "visual")], env, _decoder(engines / "llm/tokenizer.json"),
                         stderr=err)
        try:
            first_for_oom(drv.proc.pid)
            drv.wait_ready(300)
            work = Path("/dev/shm") / f"ve3377-{os.getpid()}"
            work.mkdir()
            try:
                n = 0
                # Fresh frames for each load: a frame seen before is in the cache.
                for load in ("quiet", "perc"):
                    perc.on(load == "perc")
                    time.sleep(SETTLE_S)
                    # Taken in turn, so both loads see every walk.
                    base = 0 if load == "quiet" else 1
                    picked = [frames[(2 * i + base) * len(frames) // (2 * PHASE_FRAMES)]
                              for i in range(PHASE_FRAMES)]
                    for size in ("640x480", "320x200"):
                        for i, (target, jpeg, key, _) in enumerate(picked):
                            n += 1
                            img, req = work / f"{n}.jpg", work / f"{n}.json"
                            img.write_bytes(jpeg if size == "640x480" else small(jpeg))
                            req.write_text(json.dumps(request_doc(img, target)))
                            for cached in (False, True):
                                got = ask_phases(drv, req)
                                f.write(json.dumps({"load": load, "size": size, "i": i, "frame": key,
                                                    "cached": cached, **got}) + "\n")
                            img.unlink()
                            req.unlink()
                        f.flush()
                        note(out, f"phases {load} {size} done")
            finally:
                for p in work.iterdir():
                    p.unlink()
                work.rmdir()
        finally:
            drv.close()


def first_for_oom(pid: int) -> None:
    """The VLM first for the OOM killer, as its unit has it."""
    subprocess.run(["sudo", "-n", "tee", f"/proc/{pid}/oom_score_adj"], input=b"1000",
                   stdout=subprocess.DEVNULL, check=True)


def post(route: str, jpeg: bytes, target: str, box: bool, deadline_s: float) -> dict:
    body = {"image_b64": base64.b64encode(jpeg).decode(), "target": target, "deadline_s": deadline_s}
    if box:
        body["box"] = True
    req = urllib.request.Request(f"{URL}/{route}", data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "x-app-secret": os.environ.get("APP_SHARED_SECRET", "")})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=deadline_s + 5) as r:
            got = json.loads(r.read())
    except (OSError, ValueError, http.client.HTTPException) as e:      # one failed call is one row, never the run's end
        got = {"status": f"error {type(e).__name__}", "score": None}
    return {"t0": t0, "t1": time.time(), "status": got.get("status"), "score": got.get("score")}


class Second(threading.Thread):
    """The mission's client: sighting, then direction, back to back."""

    def __init__(self, frames: list, sink):
        super().__init__(daemon=True)
        self.frames, self.sink, self.stop = frames, sink, threading.Event()

    def run(self) -> None:
        i = 0
        while not self.stop.is_set():
            target, jpeg = self.frames[i % len(self.frames)]
            i += 1
            for route in ("identity", "direction"):
                if self.stop.is_set():
                    return
                self.sink({"who": "mission", "route": route, "i": i,
                           **post(route, jpeg, target, route == "identity", 3.0)})


def service_arms(out: Path, engines: Path, edgellm: Path, frames: list, perc: Perception) -> None:
    log = (out / "local_vlm.log").open("w")
    srv = subprocess.Popen([sys.executable, "-m", "service.local_vlm.server"], stdout=log,
                           stderr=subprocess.STDOUT,
                           env=dict(os.environ, LOCAL_VLM_ENGINES=str(engines),
                                    LOCAL_VLM_EDGELLM=str(edgellm)))
    lock = threading.Lock()
    f = (out / "arms.jsonl").open("w")
    try:
        first_for_oom(srv.pid)               # its driver child inherits it
        end = time.time() + 300
        while True:
            try:
                with urllib.request.urlopen(f"{URL}/health", timeout=2) as r:
                    if json.loads(r.read()).get("ready"):
                        break
            except (OSError, ValueError):
                pass
            if srv.poll() is not None or time.time() > end:
                raise SystemExit("STOP: the local VLM is not ready (local_vlm.log)")
            time.sleep(1)
        # The mission's frames: ones without the target, so a sighting ends at
        # its no (3.272.A: 97.5% of a mission's sightings do).
        sims = [(t, small(j)) for t, j, _, vis in frames if not vis][:40]
        for b, idx in enumerate(blocks(len(frames))):
            for arm in order(b):
                def sink(row, arm=arm, b=b):
                    with lock:
                        f.write(json.dumps({"arm": arm, "block": b, **row}) + "\n")
                        f.flush()
                perc.on(arm in ("perc", "both"))
                time.sleep(SETTLE_S)
                second = Second(sims, sink) if arm in ("queue", "both") else None
                if second:
                    second.start()
                for j in list(idx)[:2]:      # warm, not scored
                    post("identity", frames[j][1], frames[j][0], False, 10.0)
                for j in idx:
                    target, jpeg, key, _ = frames[j]
                    sink({"who": "bench", "i": j, "frame": key,
                          **post("identity", jpeg, target, False, 10.0)})
                if second:
                    if not second.is_alive():
                        raise SystemExit(f"STOP: the second client died in block {b} {arm}")
                    second.stop.set()
                    second.join(15)
                    if second.is_alive():
                        raise SystemExit("STOP: the second client did not end")
                note(out, f"block {b} {arm} done; MemAvailable {mem_mb()} MB")
    finally:
        f.close()
        srv.terminate()
        try:
            srv.wait(30)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.close()


def mem_mb() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) // 1024
    return -1


def main() -> int:
    out, engines, edgellm = (Path(a).expanduser() for a in sys.argv[1:4])
    frames = [(w.target, p.read_bytes(), f"{w.name}/{p.name}", vis)
              for w in load_corpus(Path("recordings"), only=WALKS) for p, vis, _ in w.frames]
    if len(frames) != 299:
        raise SystemExit(f"STOP: {len(frames)} frames, not 3.136's 299")
    perc = Perception(out)
    try:
        note(out, f"perception warm; MemAvailable {mem_mb()} MB")
        phases(out, engines, edgellm, frames, perc)
        service_arms(out, engines, edgellm, frames, perc)
    finally:
        perc.close()
    note(out, "done")
    return 0


if __name__ == "__main__":
    # A TERM (the lease's) ends it through the finallys, so no child is left.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(main())
