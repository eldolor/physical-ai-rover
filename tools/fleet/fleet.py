# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.G (docs/plans/ros-alignment/3.380-board-backup.md): the owner's
fleet command. Run on the owner's machine, never on a board: it holds the
admin secret.

    python3 -m tools.fleet.fleet --url https://<walks> \\
        --secrets ~/.vision-picar-fleet-admin enrol <rover> --out FILE
    python3 -m tools.fleet.fleet --url https://<walks> \\
        --secrets ~/.vision-picar-fleet-admin revoke <rover>

`--secrets` is a file holding `FLEET_ADMIN_SECRET=...`, mode 600 (the same
value as the walks service's `FLEET_ADMIN_SECRET`). `--url` may come from
`FLEET_URL`.

`enrol` mints the rover's token and revokes its previous one, so two boards
never back up as the same rover. The token is shown once. With `--out` it is
written as `ROVER_TOKEN=<token>`, mode 600, ready to copy to the board as
`~/.vision-picar-rover-token`; without it, it is printed. `revoke` ends a
rover's token at once: its next call answers 401.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Callable, Optional
from urllib.parse import urlparse

from tools.jetson.hw_metrics import read_secret

ADMIN_HEADER = "x-fleet-admin-secret"
TIMEOUT_S = 20.0
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


class FleetCommandError(Exception):
    """The service refused, or could not be reached; the message says which."""


def check_url(url: str) -> str:
    """The base URL without a trailing slash. HTTPS only, except to this
    machine: the admin secret never crosses a network in the clear."""
    u = urlparse(url or "")
    if u.scheme == "https" and u.hostname:
        return url.rstrip("/")
    if u.scheme == "http" and u.hostname in LOCAL_HOSTS:
        return url.rstrip("/")
    raise FleetCommandError("--url must be https:// (http:// only to this machine)")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the admin secret's header to wherever it
    points; refused, so the secret only ever goes to `--url` (review)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl} refused", headers, fp)


_OPENER = urllib.request.build_opener(_NoRedirect)


def http_post(url: str, secret: str, body: dict, timeout: float = TIMEOUT_S) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"content-type": "application/json", ADMIN_HEADER: secret})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail")
        except Exception:                              # noqa: BLE001 -- the status is enough
            detail = None
        raise FleetCommandError(f"HTTP {e.code}" + (f": {detail}" if detail else "")) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise FleetCommandError(f"no answer: {type(e).__name__}") from None
    if not isinstance(out, dict):
        raise FleetCommandError("the service answered something that is not an object")
    return out


def write_token(path: str, token: str) -> None:
    """`ROVER_TOKEN=<token>` at `path`, created mode 600 beside it and renamed
    into place, so the token is never readable by others, even for a moment."""
    path = os.path.expanduser(path)
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(f"ROVER_TOKEN={token}\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def enrol(base: str, secret: str, rover: str, post: Callable = http_post) -> str:
    out = post(f"{base}/metrics/fleet/enrol", secret, {"rover": rover})
    token = out.get("token")
    if out.get("rover") != rover or not isinstance(token, str) or not token:
        raise FleetCommandError("the service's answer names no token for this rover")
    return token


def revoke(base: str, secret: str, rover: str, post: Callable = http_post) -> None:
    out = post(f"{base}/metrics/fleet/revoke", secret, {"rover": rover})
    if out.get("rover") != rover or out.get("revoked") is not True:
        raise FleetCommandError("the service did not confirm the revoke")


def main(argv: Optional[list] = None, post: Callable = http_post) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m tools.fleet.fleet", description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default=os.environ.get("FLEET_URL"), help="the walks API's base URL")
    ap.add_argument("--secrets", default="~/.vision-picar-fleet-admin",
                    help="a file holding FLEET_ADMIN_SECRET (mode 600)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enrol", help="mint a rover's token; its old one is revoked")
    e.add_argument("rover")
    e.add_argument("--out", help="write ROVER_TOKEN=<token> here, mode 600, instead of printing it")
    r = sub.add_parser("revoke", help="end a rover's token now")
    r.add_argument("rover")
    a = ap.parse_args(argv)
    try:
        base = check_url(a.url)
        secret = read_secret(a.secrets, "FLEET_ADMIN_SECRET")
        if not secret:
            raise FleetCommandError(f"no FLEET_ADMIN_SECRET in {a.secrets} (or the file is readable by others)")
        if a.cmd == "enrol":
            if a.out:
                out = os.path.expanduser(a.out)
                if os.path.exists(out):
                    raise FleetCommandError(f"{a.out} exists; move it first (it may hold a live token)")
                parent = os.path.dirname(os.path.abspath(out))
                if not (os.path.isdir(parent) and os.access(parent, os.W_OK)):
                    raise FleetCommandError(f"cannot write in {parent}; nothing was enrolled")
            token = enrol(base, secret, a.rover, post)
            if a.out:
                try:
                    write_token(a.out, token)
                except OSError as err:
                    # Minted and the old token revoked: never drop the new one (review).
                    print(f"fleet: enrolled {a.rover}, but {a.out} could not be written "
                          f"({type(err).__name__}); the token, shown once:", file=sys.stderr)
                    print(token)
                    return 1
                print(f"enrolled {a.rover}: token in {a.out}; copy it to the board as "
                      f"~/.vision-picar-rover-token (mode 600). Its old token is revoked.")
            else:
                print(f"enrolled {a.rover}; its old token is revoked. The token, shown once:",
                      file=sys.stderr)
                print(token)
        else:
            revoke(base, secret, a.rover, post)
            print(f"revoked {a.rover}")
    except FleetCommandError as err:
        print(f"fleet: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
