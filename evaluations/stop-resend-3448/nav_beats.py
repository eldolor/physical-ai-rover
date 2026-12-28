# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448: how long a mission's heartbeats keep its nav2 goal's lease after the end.

    python evaluations/stop-resend-3448/nav_beats.py

The mission's real navigator gate over the real `RemoteNavigator`, and a stub robot
server: `goal`, only the goal and keepout routes hang (a robot server that lives, with
a stuck bridge); `all`, nothing is answered. A beat counts if the stub answered it.
"""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from control import mission_runner as mr  # noqa: E402
from control.remote_navigator import RemoteNavigator  # noqa: E402


def run(mode):
    hang, over, beats, released = threading.Event(), threading.Event(), [], []

    class Stub(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _any(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            beat = self.path == "/autonomy/heartbeat"
            if hang.is_set() and (mode == "all" or not beat):
                over.wait(60)
                self.close_connection = True
                return
            if beat:
                (beats if self.command == "POST" else released).append(time.monotonic())
            body = json.dumps({"accepted": True, "goal_id": "g1", "leased": True}).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = do_PUT = do_DELETE = _any

        def log_message(self, *_a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    running = [True]
    nav = RemoteNavigator(f"http://127.0.0.1:{server.server_port}")
    gate = next(c for c in vars(mr).values() if isinstance(c, type) and hasattr(c, "cancel_own"))(
        nav, lambda: running[0])
    nav.start_heartbeat()
    assert gate.set_goal(1.0, 1.0)["accepted"]
    time.sleep(1)
    hang.set()
    t = time.monotonic()
    running[0] = False
    gate.end()
    done = time.monotonic() - t
    after = [b - t for b in beats if b > t]
    over.set()
    server.shutdown()
    return {"mode": mode, "end_took_s": round(done, 2), "beats_answered_after": len(after),
            "last_beat_s": round(after[-1], 2) if after else None,
            "released_s": round(released[-1] - t, 2) if released else None}


if __name__ == "__main__":
    with ThreadPoolExecutor(2) as pool:
        for row in pool.map(run, ("goal", "all")):
            print(json.dumps(row))
