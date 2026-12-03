# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.328.B: `RemoteNavigator.cancel_goal` answers the bridge's spelling,
`cancelled`, on every path. On a 501 (no nav2 behind the world) it said
`canceled`, a key `MissionRunner._GoalGate` never reads (it reads
`reply.get("cancelled") is True`); False either way, so harmless, but two
spellings of one reply."""

import httpx

from control.remote_navigator import RemoteNavigator


def _nav(status, body):
    def handler(request):
        assert request.method == "DELETE"
        return httpx.Response(status, json=body)
    return RemoteNavigator("http://robot.test", client=httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://robot.test"),
        heartbeat_s=None)


def test_a_501_cancel_is_spelled_as_the_bridge_spells_it():
    reply = _nav(501, {"detail": "no nav2"}).cancel_goal()
    assert reply == {"cancelled": False, "reason": "unsupported"}, reply
    assert "canceled" not in reply


def test_a_200_cancel_passes_the_bridge_body_through():
    assert _nav(200, {"cancelled": True}).cancel_goal() == {"cancelled": True}
