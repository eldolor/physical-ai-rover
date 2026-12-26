# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: does a fetch the page catches still raise Playwright's `pageerror`?

A bare page of its own (not the twin), served on a free local port, fetches a
closed port from another origin and catches the refusal. It counts what the
page itself saw (window error, unhandledrejection) and what Playwright called
a page error, in Chromium and WebKit. Writes results/probe_pageerror.json."""
import functools
import http.server
import json
import pathlib
import socket
import threading

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
PAGE = b"""<!doctype html><meta charset=utf-8><title>probe</title><script>
window.seen = {error: 0, rejection: 0, caught: 0};
addEventListener('error', () => window.seen.error++);
addEventListener('unhandledrejection', () => window.seen.rejection++);
</script>"""


class Quiet(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]          # bound, never listening, then freed
    out = {}
    with sync_playwright() as p:
        for engine in ("chromium", "webkit"):
            b = getattr(p, engine).launch()
            got = {"version": b.version}
            for name, options in (("plain", {}), ("with a header", {"headers": {"x-app-secret": "dummy"}})):
                page = b.new_page()
                errors, console = [], []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: console.append(m.text))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.evaluate("async ([u, o]) => { try { await fetch(u, o); } catch (e) "
                              "{ window.seen.caught++; window.seen.message = e.name + ': ' + e.message; } }",
                              [f"http://127.0.0.1:{closed}/health", options])
                page.wait_for_timeout(500)
                got[name] = {"page_saw": page.evaluate("window.seen"), "playwright_pageerrors": errors,
                             "console": console}
                page.close()
            out[engine] = got
            b.close()
    server.shutdown()
    (HERE / "results" / "probe_pageerror.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
