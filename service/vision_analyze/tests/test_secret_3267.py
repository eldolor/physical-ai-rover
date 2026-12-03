"""3.267 open work 7: this service's `x-app-secret` gate (its own copy of
the repo's matcher; the build context ships no `robot/`).

A non-ASCII secret in both forms (a browser's latin-1 bytes, a client's
UTF-8), a different one refused; a blank secret admits no one; a secret with
a lone surrogate is refused at start and is a 401, never a 500, at the gate.
"""

import asyncio

import pytest
from fastapi import FastAPI, Request

import app as app_module

NON_ASCII = "pässwort-für-das-tor"
OTHER = "pässwort-für-das-tör"


def _gated():
    app = FastAPI()

    @app.get("/gated")
    def gated(request: Request):
        app_module._check_secret(request)
        return {"ok": True}
    return app


def _status(app, secret: bytes) -> int:
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": "/gated", "raw_path": b"/gated",
             "root_path": "", "query_string": b"", "server": ("test", 80),
             "client": ("test", 1), "headers": [(b"host", b"test"), (b"x-app-secret", secret)]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def test_3267_ow7_a_non_ascii_secret_in_both_forms(monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    app = _gated()
    assert _status(app, NON_ASCII.encode("utf-8")) == 200
    assert _status(app, NON_ASCII.encode("latin-1")) == 200
    assert _status(app, OTHER.encode("utf-8")) == 401
    assert _status(app, OTHER.encode("latin-1")) == 401
    assert _status(app, b"") == 401


def test_3267_ow7_ascii_unset_and_blank(monkeypatch):
    app = _gated()
    monkeypatch.setenv("APP_SHARED_SECRET", "s3cret")
    assert _status(app, b"s3cret") == 200
    assert _status(app, b"s3creT") == 401
    monkeypatch.delenv("APP_SHARED_SECRET")
    assert _status(app, b"") == 200                       # unset: inert (local docker run)
    monkeypatch.setenv("APP_SHARED_SECRET", "   ")
    assert _status(app, b"   ") == 401                    # blank: admits no one
    assert _status(app, b"") == 401


def test_3267_ow7_a_surrogate_secret(monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "geheim\udcff-geheim")
    assert _status(_gated(), b"geheim\xff-geheim") == 401
    with pytest.raises(RuntimeError, match="not valid UTF-8"):
        app_module.create_app()
