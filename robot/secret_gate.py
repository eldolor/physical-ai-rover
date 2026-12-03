# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/secret_gate.py

The `x-app-secret` gate's rules, for the in-repo gates that are not the
robot server's or the walks service's (3.267 open work 7): the simulated
body and sensor programs, the local VLM, and the brain's start-up check.

* **Unset or `""`: inert** (local dev and the suite; `require_secret()`).
* **Blank (whitespace only): admits no one** -- the walks gate's rule
  (3.267 open work 2). Counting it as unset would open the gate; counting it
  as set would admit anyone sending the same spaces.
* **A secret the OS handed over with a lone surrogate** (a stray non-UTF-8
  byte in the secrets file; POSIX decodes it as `\\udcXX`) has no bytes to
  compare: refused at start (`refuse_unusable_secret`), and a gate that sees
  one anyway (the variable changed after start) answers 401, never 500.
* **A non-ASCII secret matches in either form a client sends it**
  (`secret_matches`, open work 6): a browser's latin-1 bytes or a client's
  UTF-8.

`robot/server.py`, `control/brain_server.py`, `control/admin_server.py`,
the vision service and the ROS bridge keep their own copies of the matcher
(the walks Lambda, the vision build context and the ROS image ship no
`robot/`); `tests/test_secret_gates_3267.py` and `tests/test_bridge_auth.py`
pin every copy to this one, and the brain's `_encodable` too.
"""

import hmac
import logging
import os
from typing import Mapping, Optional

ENV = "APP_SHARED_SECRET"
logger = logging.getLogger("secret_gate")


def secret_matches(header: str, expected: str) -> bool:
    """Whether an `x-app-secret` header carries `expected`, in constant time
    (3.267 open work 6). Starlette decodes a header's bytes as latin-1, and a
    non-ASCII secret reaches it in either of two forms, both accepted:
    a browser's fetch sends each character as one latin-1 byte (so the decoded
    text IS the secret), and curl or an httpx client sends UTF-8 bytes (so the
    header's latin-1 bytes ARE the secret's UTF-8). Both compares always run.
    A str outside latin-1 (no header can carry one; only a direct caller's)
    has no wire form, so only its text form is compared."""
    want = expected.encode("utf-8")
    try:
        wire = header.encode("latin-1")
    except UnicodeEncodeError:
        wire = b""
    as_text = hmac.compare_digest(header.encode("utf-8"), want)
    as_wire = hmac.compare_digest(wire, want)
    return as_text | as_wire


def encodable(secret: str) -> bool:
    """False for a str with a lone surrogate, which has no UTF-8 bytes."""
    try:
        secret.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def gate_admits(header: str, expected: Optional[str]) -> bool:
    """The whole rule: inert when `expected` is unset or `""`; closed when it
    is blank or unencodable; else `secret_matches`."""
    if not expected:
        return True
    if not expected.strip() or not encodable(expected):
        return False
    try:
        return secret_matches(header, expected)
    except UnicodeEncodeError:         # a direct caller's lone surrogate: no wire form
        return False


def refuse_unusable_secret(environ: Optional[Mapping[str, str]] = None,
                           name: str = ENV) -> None:
    """Refuse to start on a secret that cannot be compared: every gated
    request would be refused (or, before 3.267 open work 7, a 500)."""
    environ = os.environ if environ is None else environ
    value = environ.get(name, "")
    if value and not encodable(value):
        raise RuntimeError(
            f"{name} is not valid UTF-8 (a stray byte in the secrets file?): every "
            f"gated request would be refused. Rewrite it as UTF-8 text.")
    if value and not value.strip():
        # Review: closed, not refused (the walks gate's rule), but said once at
        # start, so a 401 on every route has a line that explains it.
        logger.warning("%s is blank: every gated route answers 401 until it is set", name)
