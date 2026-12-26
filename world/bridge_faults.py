# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
world/bridge_faults.py -- can waiting mend a ROS bridge error? (3.82)

One rule, shared by the places that decide it: `RosWorld` (the bridge's
own replies) and the robot server's goal routes, which pass the verdict on
as fields and headers -- never as prose a caller must match -- to
`RemoteNavigator` and `brain/explore.py`, which wait on a transient fault
and end the mission on any other. Before this each had its own rule.

A transport error or a 5xx may pass,
and so may 408, 409 and 429: the split `brain/navigate.py`'s
`CloudUnavailable` uses, plus 409, which the bridge answers while its SLAM
session changes. Any other 4xx -- a 401 for a mismatched secret, a 404
from a bridge without the route -- and a 200 that is not a JSON object (a
proxy's page; `httpx.DecodingError`), like a bridge URL with no scheme,
are faults in how the two are set up, which no wait mends; `hint()` says
what to check.
"""

from typing import Optional

import httpx

RETRYABLE_4XX = (408, 409, 429)
# The robot server's headers on a goal read or cancel it could not complete
# (its body stays the old `ros_unavailable: ...` detail).
RETRYABLE_HEADER = "x-bridge-retryable"
STATUS_HEADER = "x-bridge-status"


def retryable_status(status: Optional[int]) -> bool:
    """True for no status (a transport error), a 5xx, 408, 409 or 429."""
    return status is None or status >= 500 or status in RETRYABLE_4XX


def classify(exc: Exception) -> dict:
    """`{"bridge_status": int | None, "retryable": bool}` for an error from
    a bridge call."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return {"bridge_status": status, "retryable": retryable_status(status)}
    if isinstance(exc, httpx.TransportError) and not isinstance(exc, httpx.UnsupportedProtocol):
        # Every protocol error included: httpcore raises LocalProtocolError
        # for a pooled connection the bridge dropped, not only for a header
        # it cannot send, so it is not told apart (3.82 round 5).
        return {"bridge_status": None, "retryable": True}
    # A 200 that is not JSON (DecodingError), a URL with no scheme
    # (UnsupportedProtocol), a redirect loop: how the two are set up.
    return {"bridge_status": None, "retryable": False}


# 3.127: a goal the bridge HOLDS rather than fails is refused by the hold's
# name instead of `ros_unavailable`; it is retryable all the same (a 503).
# 3.133: the bridge names the hold itself -- its 503 body's `hold`
# (picar_bridge `_goal_refusal`), set only for a state it knows will pass:
# nav2 still in its start (never yet active, the manager never answered), or
# slam_toolbox `starting`, `checking` or `remapping`. A crash, a reset, a
# failed bring-up or SLAM `failed` is `null`: an outage. The same two names
# as picar_bridge's HOLD_NAV2 / HOLD_SLAM (tests/test_bridge_hold.py).
HOLD_NAV2 = "nav2_starting"
HOLD_SLAM = "slam_not_ready"
HOLDS = (HOLD_NAV2, HOLD_SLAM)


def hold_reason(exc: Exception) -> Optional[str]:
    """`nav2_starting` / `slam_not_ready` for a bridge 503 whose JSON body's
    `hold` names one, else None (an outage or a setup fault).

    A body with no `hold` -- a bridge image built before 3.133 -- is None,
    as before 3.127, never 3.127's guess from the body's shape: that guess
    is what read a crash as a start and a slow start as an outage, and the
    only cost is the wording (a 503 is retryable either way)."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 503:
        return None
    try:
        body = exc.response.json()
    except ValueError:
        return None
    hold = body.get("hold") if isinstance(body, dict) else None
    return hold if isinstance(hold, str) and hold in HOLDS else None


# 3.105.B: a nav2 the bridge has seen inactive for NAV2_STUCK_S of SLAM-ready
# time is no hold -- waiting will not mend it -- and is named by its 503
# body's `fault` (picar_bridge FAULT_NAV2_STUCK, the same name:
# tests/test_nav2_stuck.py). The robot server refuses the goal by it, not as
# `ros_unavailable`, and explore ends its mission on it. Still a 503 and so
# `retryable` by classify(): a person may restart nav2, and a tap may be
# tried again; the mission is what gives up.
NAV2_STUCK = "nav2_stuck"
FAULTS = (NAV2_STUCK,)


def stuck_reason(exc: Exception) -> Optional[str]:
    """`nav2_stuck` for a bridge 503 whose JSON body's `fault` names it,
    else None (a hold, an outage, a setup fault, or an older bridge)."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 503:
        return None
    try:
        body = exc.response.json()
    except ValueError:
        return None
    fault = body.get("fault") if isinstance(body, dict) else None
    return fault if isinstance(fault, str) and fault in FAULTS else None


def refusal_reason(exc: Exception) -> str:
    """A refused goal's `reason` for the robot server's callers: the bridge's
    named fault (`nav2_stuck`), else its named hold (`nav2_starting`,
    `slam_not_ready`), else `ros_unavailable`."""
    return stuck_reason(exc) or hold_reason(exc) or "ros_unavailable"


def headers_for(fault: dict) -> dict:
    """The fault as the robot server's response headers."""
    out = {RETRYABLE_HEADER: "true" if fault["retryable"] else "false"}
    if fault["bridge_status"] is not None:
        out[STATUS_HEADER] = str(fault["bridge_status"])
    if fault.get("ros_silent_s") is not None:
        out[ROS_SILENT_HEADER] = f"{fault['ros_silent_s']:g}"
    return out


# 3.385.E G3: the robot server's own word that ROS is DOWN: seconds its
# actuator plugin has been silent, set only once past ROS_SILENCE_S under
# `drive: ros` (3.24 G3's pulse; the bridge's half of `ros_up` is left out,
# because one failed send marks it), and only beside a goal call that failed
# as an OUTAGE (never a hold, `nav2_stuck` or a setup fault). Explore ends its
# mission `failed` on two failed goal calls of one unbroken outage of at
# least 1.0 s (brain/explore.py ROS_DOWN_END_S, ROS_DOWN_CALLS); anything
# less is a blip and is waited on (3.76). A header on a goal read or cancel
# (explore's cancels swallow it), the `ros_silent_s` field on a refused goal.
ROS_SILENT_HEADER = "x-ros-silent-s"


def ros_silent_from_headers(headers) -> Optional[float]:
    """The robot server's ROS-down seconds from its headers, or None when it
    sent none (ROS alive, `drive: direct`, an older server) or a mangled one."""
    raw = (headers or {}).get(ROS_SILENT_HEADER)
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def fault_from_headers(headers) -> Optional[dict]:
    """The robot server's verdict from its headers, or None when it sent
    none. A status header that is not a number is kept as None."""
    verdict = (headers or {}).get(RETRYABLE_HEADER)
    if verdict not in ("true", "false"):
        return None
    raw = (headers or {}).get(STATUS_HEADER)
    try:
        status = int(raw) if raw else None
    except ValueError:
        status = None
    return {"bridge_status": status, "retryable": verdict == "true"}


def hint(status: Optional[int]) -> str:
    """What an operator should check for a fault no wait mends."""
    if status in (401, 403):
        return "check that the robot server and the ROS container share APP_SHARED_SECRET"
    if status is None:
        return "check ROS_BRIDGE_URL: the bridge's own http:// address, answering JSON"
    return ("check ROS_BRIDGE_URL, and rebuild vision-picar-ros:latest from dev if the "
            "image is older than the robot server")


def setup_fault_message(what: str, fault: dict, detail: Optional[str] = None) -> str:
    """One wording for a fault no wait mends, wherever it is reported."""
    status = fault.get("bridge_status")
    why = (f"the bridge answered HTTP {status}" if status is not None
           else "no usable request or reply")
    tail = f": {detail}" if detail else ""
    return (f"a ROS bridge call for {what} failed ({why}), a setup fault no wait mends -- "
            f"{hint(status)}{tail}")


def response_detail(r) -> Optional[str]:
    """An HTTP error reply's JSON `detail`, or None: never a proxy's page,
    which would end up in a mission's end reason."""
    try:
        body = r.json()
    except ValueError:
        return None
    return str(body["detail"]) if isinstance(body, dict) and body.get("detail") else None
