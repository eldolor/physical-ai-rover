# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
hw_summary.py

3.367.C (docs/plans/ros-alignment/3.367-board-health-tab.md): the written
analysis of the board's metrics for one mission, day or week, on demand
(the user, 2026-12-10: one call per click, never on its own).

The model sees only numbers: the scope's lows, highs, means and their times,
the previous comparable period's, and the rule-based flags. No frames, no
walks, no map. It is asked to cite the numbers it was given and invent none.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Callable, Optional

from control import admin_prices

MAX_INPUT_BYTES = 24 * 1024
MAX_TOKENS = 700
SCOPES = ("mission", "day", "week")

PROMPT = """You are reviewing the health of a small robot's onboard computer (an NVIDIA Jetson running the robot's servers, a ROS container and local perception models). Below are measured metrics as JSON: for each metric its low, high, mean and unit, and when the low and high happened (UTC). "scope" is the period under review; "previous" is the period just before it of the same kind (null if none); "flags" are rule-based warnings already raised.

Write a short review for the person who maintains the robot:
1. What happened in this period, in two or three sentences.
2. What changed against the previous period, naming each metric and both numbers.
3. Anything that looks wrong or worth watching, and why.
4. What to check next, at most three items.

Rules: use only the numbers in the JSON. Do not invent readings, causes you cannot support, or limits for the hardware that are not given. Say plainly when there is too little data to judge. Plain text, no markdown headings, under 250 words.

{data}"""


def _iso(t) -> Optional[str]:
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        return None
    return dt.datetime.fromtimestamp(t, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _compact(r: Optional[dict]) -> Optional[dict]:
    if r is None:
        return None
    out = {"kind": r.get("kind"), "id": r.get("id"), "job": r.get("job"),
            # 3.367.F: a rebuilt period says so, and a mission how it ended.
            "source": r.get("source"), "outcome": r.get("outcome"),
            "start": _iso(r.get("start_wall")), "end": _iso(r.get("end_wall")),
            "rows": r.get("rows"),
            "metrics": {n: {"unit": m.get("unit"), "lo": round(m["lo"], 2), "lo_at": _iso(m.get("lo_at")),
                            "hi": round(m["hi"], 2), "hi_at": _iso(m.get("hi_at")),
                            "mean": round(m["mean"], 2)}
                        for n, m in sorted((r.get("metrics") or {}).items())}}
    if r.get("open") is True:
        out["open"] = True              # 3.367.G: only when true, so a closed period hashes as before
    return out


def pick(trends: dict, scope: str, rid: str) -> tuple[Optional[dict], Optional[dict], list]:
    """The scope's rollup, the previous one of its kind, and its flags."""
    lists = {"mission": trends.get("missions") or [], "day": trends.get("days") or [],
             "week": trends.get("weeks") or []}[scope]          # each newest first
    for i, r in enumerate(lists):
        if r.get("id") == rid:
            prev = lists[i + 1] if i + 1 < len(lists) else None
            ids = set(r.get("days") or []) | {rid}
            fl = [f for f in trends.get("flags") or [] if f.get("id") in ids
                  and (scope != "mission" or f.get("scope") == "mission")]
            return r, prev, fl
    return None, None, []


def build_input(scope_rollup: dict, previous: Optional[dict], flags: list) -> str:
    data = {"scope": _compact(scope_rollup), "previous": _compact(previous),
            "flags": [{k: f.get(k) for k in ("flag", "scope", "id", "metric", "mark", "value",
                                              "test", "threshold", "source")} | {"at": _iso(f.get("at"))}
                      for f in flags]}
    return json.dumps(data, separators=(",", ":"))


def default_client():                              # pragma: no cover - needs real credentials
    """One attempt, no retry: a retry after a slow answer pays twice."""
    import boto3
    from botocore.config import Config
    return boto3.client("bedrock-runtime",
                        config=Config(retries={"max_attempts": 1, "mode": "standard"},
                                      read_timeout=60, connect_timeout=5))


def summarise(client, model_id: str, data: str, clock: Callable[[], float]) -> dict:
    """One Converse call. Raises on any failure; nothing is saved here."""
    resp = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": PROMPT.format(data=data)}]}],
        inferenceConfig={"maxTokens": MAX_TOKENS},
    )
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
    usage = resp.get("usage") or {}
    tokens = {"input": int(usage.get("inputTokens") or 0), "output": int(usage.get("outputTokens") or 0)}
    return {"text": text, "model_id": model_id, "tokens": tokens,
            "cost_usd": admin_prices.cost_usd(1, model_id, tokens), "written_at": clock()}
