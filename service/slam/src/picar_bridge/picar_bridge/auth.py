"""The bridge's `x-app-secret` gate (3.267 open work 7). Pure Python, no
rclpy, so the suite tests it outside the container.

The bridge's HTTP server (`http.server`) decodes a header's bytes as
latin-1, as Starlette does, and a non-ASCII secret reaches it in either of
two forms: the C++ plugin and Python clients send UTF-8 bytes (the decoded
text's latin-1 bytes ARE the secret's UTF-8), a latin-1 sender one byte a
character (the decoded text IS the secret). Both compares run, in constant
time. A copy of the repo's `_secret_matches` (`robot/secret_gate.py`): the
ROS image ships no `robot/`.

The rules are the other gates': unset or "" is inert; a blank secret, or one
with no UTF-8 bytes (a lone surrogate from a stray byte in the secrets file),
admits no one; the latter is refused at start (`refuse_unusable_secret`).
"""

import hmac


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


def gate_admits(header, expected: str) -> bool:
    """Inert when `expected` is unset or ""; closed when it is blank or has
    no UTF-8 bytes; else `secret_matches`. A missing header (None) is ""."""
    if not expected:
        return True
    if not expected.strip() or not encodable(expected):
        return False
    try:
        return secret_matches(header or "", expected)
    except UnicodeEncodeError:
        return False


def refuse_unusable_secret(secret: str) -> None:
    if secret and not encodable(secret):
        raise RuntimeError("APP_SHARED_SECRET is not valid UTF-8 (a stray byte in the "
                           "secrets file?): every gated request would be refused.")


def header_value(secret: str) -> bytes:
    """The secret as a client sends it: UTF-8 bytes (`http.client` would
    encode a str as latin-1 and fail past U+00FF)."""
    return secret.encode("utf-8")
