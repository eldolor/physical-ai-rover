# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260 C2 and C6: nav2's refused twists in a live stack's logs, as stretches.

    python evaluations/nav2-cancel-3260/stretches.py <log dir> [> out.json]

Reads `explore_robot.log` (or `.gz`) for `refused (safety_distance) for ros`
lines: a stretch is a run of one source tag (the first `(name)`,
`robot/veto_run.py`'s `source_tag`) with no gap over `VETO_GAP_S`. Each
`drop_edge` stretch is replayed offline through `VetoRun` with
`counts_as_halt` (the log does not say whether the twist was halted, so only
the detail decides: the replay can under-count, never over-count) and
reports when its run first read `for_s >= VETO_STALL_S`. From
`explore_brain.log`, the `veto_stall` events. The verdicts are C2's (the
3.249.C log) and C6's (a re-run on this branch).
"""

import gzip
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from brain.explore import VETO_STALL_S  # noqa: E402
from robot.veto_run import (VETO_GAP_S, WALL_TAGS, VetoRun, counted_tag,  # noqa: E402
                            counts_as_halt, edge_tag, source_tag)

REFUSED = re.compile(r"^(\d+\.\d+) WARNING server (?:mission=\S+ )?refused \(safety_distance\) for ros: (.*)$")
EVENT = re.compile(r"^(\d+\.\d+) INFO explore (?:mission=\S+ )?explore (\{.*\})\s*$")
MAX_S, MAX_N = 5.0, 100         # C6's bars, per drop_edge stretch
C2_BY_N = 70                    # C2: a stretch over 3 s reads for_s >= 3 by its 70th refusal


def _open(path):
    if os.path.exists(path):
        return open(path, errors="replace")
    return gzip.open(path + ".gz", "rt", errors="replace")


def refusals(log_dir):
    out = []
    with _open(os.path.join(log_dir, "explore_robot.log")) as f:
        for line in f:
            m = REFUSED.match(line.rstrip("\n"))
            if m:
                out.append((float(m.group(1)), m.group(2)))
    return out


def tag_of(detail):
    return edge_tag(detail) or source_tag(detail)


def stretches(rows):
    """[(source, [(t, detail), ...]), ...], one source's refusals at a time:
    a gap over VETO_GAP_S between two of the same source ends a stretch. A
    refusal of another source in between does not (review: as the server's
    run and C6's bar, a press broken by one `drop_seen` is one press)."""
    out, open_ = [], {}
    for t, detail in rows:
        tag = tag_of(detail)
        cur = open_.get(tag)
        if cur is not None and t - cur[1][-1][0] <= VETO_GAP_S:
            cur[1].append((t, detail))
        else:
            open_[tag] = (tag, [(t, detail)])
            out.append(open_[tag])
    return out


def replay(items):
    """When the server's veto run, under 3.260's rule, first reads
    `for_s >= VETO_STALL_S` inside one stretch: (refusal index, seconds in),
    or None. `halted` unknown: False (the detail alone decides)."""
    run = VetoRun()
    t0 = items[0][0]
    for i, (t, detail) in enumerate(items, 1):
        if counts_as_halt(detail, False):
            run.note(t, detail)
            snap = run.snapshot(t)
            if snap and snap["for_s"] >= VETO_STALL_S:
                return i, round(t - t0, 2)
    return None


def veto_stalls(log_dir):
    out = []
    with _open(os.path.join(log_dir, "explore_brain.log")) as f:
        for line in f:
            m = EVENT.match(line.rstrip("\n"))
            if m:
                try:
                    e = json.loads(m.group(2))
                except ValueError:
                    continue
                if e.get("event") == "veto_stall":
                    out.append({"at": float(m.group(1)), "for_s": e.get("for_s"),
                                "source": e.get("source"), "n": e.get("n")})
    return out


def score(log_dir):
    rows = refusals(log_dir)
    edges, others = [], {}
    for tag, items in stretches(rows):
        length = round(items[-1][0] - items[0][0], 2)
        if tag == "drop_edge":
            fired = replay(items)
            edges.append({"start": items[0][0], "length_s": length, "n": len(items),
                          "replay_fires_at": fired})
        else:
            # The other sources keep 3.245's rule: none of their clauses counts
            # unless the twist was halted, which the replay cannot see.
            o = others.setdefault(tag or "none", {"stretches": 0, "counted_by_detail": 0})
            o["stretches"] += 1
            # 3.260.D counts a wall's translation clause on purpose, whatever
            # tag comes first in the detail (review): only the rest is a fault.
            o["counted_by_detail"] += sum(counts_as_halt(d, False) and counted_tag(d) not in WALL_TAGS
                                          for _, d in items)
    stalls = veto_stalls(log_dir)
    long_edges = [s for s in edges if s["length_s"] > VETO_STALL_S]
    c2 = bool(long_edges) and all(
        s["replay_fires_at"] is not None and s["replay_fires_at"][0] <= C2_BY_N
        for s in long_edges) and all(o["counted_by_detail"] == 0 for o in others.values())
    c6 = all(s["length_s"] <= MAX_S and s["n"] <= MAX_N for s in edges)
    edge_stalls = [v for v in stalls if v["source"] == "drop_edge"]
    return {"log_dir": log_dir, "edge_refusals": sum(s["n"] for s in edges),
            "edge_stretches": edges, "other_sources": others, "veto_stalls": stalls,
            "C2_replay_met": c2,
            "C6_stretches_met": c6,
            "C6_edge_veto_stalls": len(edge_stalls),
            "C6_long_edge_stretches": len(long_edges)}


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1]), indent=1))
