# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.267 open work 7, bar c: the ROS bridge's `x-app-secret` gate.

`picar_bridge/auth.py` is pure Python (no rclpy), so it is tested here, as
`keepalive.py` is; `bridge.py` itself imports rclpy and is checked as text.
"""

import http.client
import http.server
import inspect
import re
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "service/slam/src/picar_bridge"
sys.path.insert(0, str(PKG))
from picar_bridge import auth  # noqa: E402

NON_ASCII = "pässwort-für-das-tor"
OTHER = "pässwort-für-das-tör"


def _serve(expected):
    """An `http.server` gated like the bridge's handler, so the header is
    decoded exactly as the bridge's is."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            ok = auth.gate_admits(self.headers.get("x-app-secret"), expected)
            self.send_response(200 if ok else 401)
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _status(srv, secret):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
    try:
        conn.request("GET", "/", headers={} if secret is None else {"x-app-secret": secret})
        return conn.getresponse().status
    finally:
        conn.close()


def test_ow7_bridge_admits_both_forms_and_refuses_another():
    srv = _serve(NON_ASCII)
    try:
        assert _status(srv, NON_ASCII.encode("utf-8")) == 200      # the C++ plugin, Python clients
        assert _status(srv, NON_ASCII.encode("latin-1")) == 200    # a latin-1 sender
        assert _status(srv, OTHER.encode("utf-8")) == 401
        assert _status(srv, b"") == 401
        assert _status(srv, None) == 401                            # no header at all
    finally:
        srv.shutdown()


def test_ow7_bridge_ascii_inert_and_blank():
    srv = _serve("abcdefghijklmnop")
    try:
        assert _status(srv, b"abcdefghijklmnop") == 200
        assert _status(srv, b"abcdefghijklmnoq") == 401
    finally:
        srv.shutdown()
    assert auth.gate_admits(None, "")                  # unset: inert
    assert not auth.gate_admits("   ", "   ")          # blank: admits no one
    assert not auth.gate_admits("", "   ")


def test_ow7_bridge_refuses_a_surrogate_secret():
    bad = "geheim\udcff-geheim"
    with pytest.raises(RuntimeError, match="not valid UTF-8"):
        auth.refuse_unusable_secret(bad)
    auth.refuse_unusable_secret("")
    auth.refuse_unusable_secret(NON_ASCII)
    assert not auth.gate_admits("geheim\xff-geheim", bad)        # a 401, not a crash


def test_ow7_bridge_client_sends_utf8():
    assert auth.header_value(NON_ASCII) == NON_ASCII.encode("utf-8")


def test_ow7_bridge_has_no_bare_compare_on_the_secret():
    text = (PKG / "picar_bridge/bridge.py").read_text()
    for line in text.splitlines():
        if "secret" in line and re.search(r"[!=]=", line):
            pytest.fail(f"a bare compare on the secret: {line.strip()}")
    assert "auth_rules.gate_admits(" in text
    assert "auth_rules.refuse_unusable_secret(self.secret)" in text
    assert "auth_rules.header_value(self.secret)" in text


def test_ow7_bridge_matcher_is_the_repos():
    from robot import secret_gate
    assert inspect.getsource(auth.secret_matches) == inspect.getsource(secret_gate.secret_matches)
