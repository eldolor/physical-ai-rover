# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.342: the soak's brain record, `m<k>/brain_record.jsonl`.

One JSON object a line, each with `kind` and `t` (epoch s). Built only from
what the brain already publishes (nothing here touches `brain/`):

  goal           explore sent goal `n` (`id`, `goal_kind`)   from status explore.sent
  event          explore's `last_event` text, on change       from status explore
  arrival        the arrival rule's readout, on change        from status arrival
  verdict        a decided arrival identity, once each        from status arrival_verdicts
  explore_event  an `explore {json}` brain.log INFO record    from brain.log, at teardown
"""

import json
from pathlib import Path
from typing import Optional

ARRIVAL_KEYS = ("state", "streak", "range_m", "bearing_deg", "radius_m", "source", "reason")
_EXPLORE_MARK = " explore {"


class BrainRecord:
    def __init__(self, path: Path, enabled: bool = True):
        self.path = Path(path)
        self.enabled = enabled
        self._goals_seen = 0
        self._last_event: Optional[str] = None
        self._last_arrival: Optional[dict] = None
        self._verdict_n = 0

    def _write(self, rows: list) -> None:
        if not (self.enabled and rows):
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as f:
            for r in rows:
                f.write(json.dumps(r, default=str) + "\n")

    def observe(self, status: dict, t: float) -> int:
        """One `/mission/status` poll; writes what is new. Returns the lines written."""
        rows = []
        ex = status.get("explore")
        if isinstance(ex, dict):
            for item in list(ex.get("sent") or []):
                if isinstance(item, (list, tuple)) and len(item) >= 3 and item[0] > self._goals_seen:
                    self._goals_seen = item[0]
                    rows.append({"kind": "goal", "t": t, "n": item[0], "id": item[1],
                                 "goal_kind": item[2]})
            ev = ex.get("last_event")
            if ev and ev != self._last_event:
                self._last_event = ev
                rows.append({"kind": "event", "t": t, "text": ev})
        arr = status.get("arrival")
        if isinstance(arr, dict):
            cur = {k: arr.get(k) for k in ARRIVAL_KEYS}
            if cur != self._last_arrival:
                self._last_arrival = cur
                rows.append({**cur, "kind": "arrival", "t": t})
        for v in status.get("arrival_verdicts") or []:
            if isinstance(v, dict) and (v.get("n") or 0) > self._verdict_n:
                self._verdict_n = v["n"]
                rows.append({**v, "kind": "verdict", "t": t})
        self._write(rows)
        return len(rows)

    def add_brain_log(self, log_path: Path) -> int:
        """Append every `explore {json}` line of the brain's log (INFO records)."""
        log_path = Path(log_path)
        if not (self.enabled and log_path.exists()):
            return 0
        rows = []
        with open(log_path, errors="replace") as f:   # streamed: the log can be large
            lines = [x for x in f if _EXPLORE_MARK in x]
        for line in lines:
            i = line.find(_EXPLORE_MARK)
            if i < 0:
                continue
            try:
                rec = json.loads(line[i + len(_EXPLORE_MARK) - 1:])
            except ValueError:
                continue
            t = rec.get("t")                         # explore's own clock, kept as `explore_t`
            explore_t = t
            head = line[:i].split(" ", 1)[0]
            try:
                t = float(head)                      # the log line's epoch stamp
            except ValueError:
                pass
            # The record's own `kind` (a goal's kind) must not shadow ours.
            body = {("goal_kind" if k == "kind" else k): v for k, v in rec.items() if k != "t"}
            rows.append({**body, "kind": "explore_event", "t": t, "explore_t": explore_t})
        self._write(rows)
        return len(rows)
