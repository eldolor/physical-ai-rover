"""3.399.AD: does a request held by Playwright's page.route() take one of the
browser's six connections? A check of the harness, not of the page. Uncounted.

    python evaluations/twin-ux-3399/AD/route_check.py
"""
import http.server
import json
import threading
import time

from playwright.sync_api import sync_playwright

HOLD_S = 2.0


class Server(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if self.path.startswith("/hold"):
            time.sleep(HOLD_S)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


JS = """async (path) => {
  for (let i = 0; i < 8; i++) fetch(path + "?" + i).catch(() => {});
  await new Promise(r => setTimeout(r, 200));
  const t0 = performance.now();
  await fetch("/quick");
  return performance.now() - t0;
}"""

server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"
with sync_playwright() as p:
    browser = p.chromium.launch()
    for run in range(3):
        for held_by, path in (("the server", "/hold"), ("page.route()", "/routed")):
            page = browser.new_page()
            page.route("**/routed*", lambda route: None)      # never answered
            page.goto(base + "/page")
            ms = page.evaluate(JS, path)
            print(json.dumps({"held_by": held_by, "held": 8, "run": run,
                              "the_next_fetch_answered_ms": round(ms, 1), "counted": False}))
            page.close()
    browser.close()
