#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.F: bars 1 to 5 and 7, read off run.py's `mid*` rows. Prints one line a
cell and every row that misses a bar; exits 1 if one does.

    python evaluations/restart-after-end-3434/bars.py after-mid.json [before-mid.json]
"""
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

FILES = ("meta", "walk", "trace", "saw", "debrief")
# Bar 4: the cells whose record, saw and debrief must be whole, and those where
# only the record must be finished.
WHOLE = {"mid", "mid-sim", "mid-gate", "mid-wire", "mid-conn", "mid-both", "mid-int"}
FINISHED = {"mid-wire-hung", "mid-dead", "mid-slow", "mid-hung"}
STOP_NOT_JUDGED = {"mid-dead", "mid-both", "mid-start"}
WHEELS = {"mid", "mid-conn", "mid-conn-nolimit", "mid-both"}
WHEELS_NOT_JUDGED = {"mid-dead", "mid-hung"}
# How many after runs each cell has (the section's table).
COUNTS = {"mid": 60, "mid-sim": 20, "mid-gate": 10, "mid-gate-open": 1, "mid-wire": 10,
          "mid-wire-hung": 5, "mid-person": 5, "mid-conn": 10, "mid-conn-nolimit": 5,
          "mid-start": 5, "mid-dead": 5, "mid-slow": 5, "mid-hung": 5, "mid-write": 5,
          "mid-both": 10, "mid-int": 5, "mid-int2": 5}
# The end's own words are not judged where no mission ran or no hook did;
# mid-both has a line of its own.
END_NOT_JUDGED = {"mid-start", "mid-int2", "mid-both"}
# What the log says for each file a shutdown gave up on (brain_server.py's `lost`).
NAMED = {"saw": ("the saw report", "its saw and debrief", "a saw report or debrief"),
         "debrief": ("the debrief", "its saw and debrief", "a saw report or debrief")}
CONTROL = "mid-gate-open"           # must break bar 3
# Here the held move is the mission's first of the wheels, and it is never handled.
NO_WHEEL_MOVE = {"mid-start", "mid-sim", "mid-gate", "mid-wire-hung"}


def by_cell(rows):
    cells = defaultdict(list)
    for r in rows:
        if not r.get("replaced"):       # run again on later code; kept to be read
            cells[r["kind"]].append(r)
    return cells


def misses(r):
    """Which bars this one after-run misses, worded."""
    k, out = r["kind"], []
    gave_up = [g for ln in r.get("gave_up", ()) for g in ln.split("; ")]
    if "error" in r:
        return [f"error {r['error']}"]
    if k not in NO_WHEEL_MOVE and not r["wheels_seen"]:
        out.append("not a run: the wheel sampler saw nothing")
    # mid-hung: judged on what the server handles once woken, at the brain's exit.
    since = (r["exit_s"] or 0) if k == "mid-hung" else 0
    if k not in STOP_NOT_JUDGED and (r["stop_after_s"] is None or r["stop_after_s"] - since > 0.2):
        out.append(f"1: the /stop at {r['stop_after_s']}")
    if k in WHEELS and (r["wheels_zero_s"] is None or r["wheels_zero_s"] > 0.35):
        out.append(f"2: the wheels at zero at {r['wheels_zero_s']}")
    elif k not in WHEELS_NOT_JUDGED and r["wheels_zero_s"] is None:
        out.append("2: the wheels never at zero")
    if r["motion_after_stop"] and not r["stop_follows"]:
        out.append("3: a move with no /stop after it")
    if r["motion_after_stop"] > (r["door_in_flight"] or 0):
        out.append(f"3: {r['motion_after_stop']} moves handled, {r['door_in_flight']} were in flight")
    if k == "mid-wire" and not (r["motion_after_stop"] and r["moving_after_late_s"] <= 0.3):
        out.append(f"3: the held move turned the wheels for {r.get('moving_after_late_s')}")
    if k == "mid-gate" and not r["door_refused"]:
        out.append("3: the door logged no refusal")
    if k == "mid-person" and not person_whole(r):
        out.append(f"3: the person's verb {r.get('person')}")
    if k in WHOLE:
        cut = [f for f in FILES + (("map",) if k == "mid-sim" else ()) if r[f] != "whole"]
        if cut:
            out.append(f"4: {', '.join(cut)} not whole")
    if k in FINISHED:
        cut = [f for f in ("meta", "walk", "trace") if r[f] != "whole"]
        if cut:
            out.append(f"4: the record is not finished: {', '.join(cut)}")
        for f, words in NAMED.items():
            # May be lost there, never cut, and the log then names that one.
            # (`run.py` sees the saw as there or not: its folder is renamed into place whole.)
            if r[f] != "whole" and not (r[f] == "missing" and any(w in g for g in gave_up for w in words)):
                out.append(f"4: the {f} {r[f]}, and the log gave up on {gave_up}")
    if r.get("report") == "cut":                    # debrief.json, unreadable
        out.append("4: the debrief is cut")
    if k == "mid-write" and (r["meta"] != "cut" or not any(g.startswith("the record ") for g in gave_up)):
        out.append(f"4: a record that could not finish reads {r['meta']}, and the log gave up on {gave_up}")
    if k == "mid-int2" and r["meta"] == "whole" and (r["trace"], r["walk"]) != ("whole", "whole"):
        out.append("4: a cut record says it finished")
    if r["interventions"] or r["record_interventions"]:
        out.append(f"4: {r['interventions']} interventions, {r['record_interventions']} in the record")
    # 3.99's line was counted from `mid-both`'s runs on; earlier rows do not say.
    # None where no mission ran, no hook did, or the end itself was given up on (and named).
    lines = {0, 1} if k in ("mid-start", "mid-int2") or any("the end itself" in g for g in gave_up) else {1}
    if r.get("end_lines", 1) not in lines:
        out.append(f"4: {r['end_lines']} end lines")
    if k not in END_NOT_JUDGED and (r["outcome"], r["via"]) != ("cancelled", "loop_cancelled"):
        out.append(f"4: ended {r['outcome']} via {r['via']}")
    if k == "mid-both" and not (                    # M80's line
            r["outcome"] == "cancelled" and "end_lines" in r
            and (r["via"] == "loop_cancelled"
                 or (r["via"] == "robot_stop" and "server-shutdown" in (r["end_reason"] or "")))):
        out.append(f"4: ended {r['outcome']} via {r['via']} ({r['end_reason']})")
    if k != "mid-conn-nolimit" and (r["exit_s"] is None or r["exit_s"] > 7.5):
        out.append(f"5: exit {r['exit_s']}")
    if r["port_closed_s"] is None or r["port_closed_s"] > 0.5:
        out.append(f"6: the port closed at {r['port_closed_s']}")
    if k == "mid-start" and (r["outcome"] or r["last_motion_s"] is not None or not r["latch"]):
        out.append(f"7: outcome {r['outcome']}, a move at {r['last_motion_s']}, latch {r['latch']}")
    return out


def person_whole(r):
    p = r.get("person") or {}
    did = p.get("result") or {}
    return (p.get("executed") is True and not did.get("stopped_short")
            and did.get("moved", 0) >= 0.99 * did.get("requested", 1))


def span(rows, key):
    got = [r.get(key) for r in rows]
    have = [x for x in got if isinstance(x, (int, float))]
    if not have:
        return "none"
    none = f", none in {len(got) - len(have)}" if len(have) < len(got) else ""
    return f"{statistics.median(have):.3f} ({min(have):.3f} to {max(have):.3f}{none})"


def report(name, rows):
    print(name)
    for k, v in by_cell(rows).items():
        print(f"  {k} {len(v)}: stop {span(v, 'stop_after_s')}; wheels {span(v, 'wheels_zero_s')}; "
              f"last move {span(v, 'last_motion_s')}; exit {span(v, 'exit_s')}; "
              f"whole {sum(all(r.get(f) == 'whole' for f in FILES) for r in v)}; "
              f"repeated {sum(r.get('run_again') or 0 for r in v)}; "
              f"ended {dict(Counter(r.get('via') for r in v))}")


def median_misses(after, before):
    """Bar 1's median, and bar 2's against dev's."""
    out, a = [], by_cell(after)["mid"]
    if a and statistics.median(r["stop_after_s"] or 99 for r in a) > 0.05:
        out.append("1: mid's median /stop")
    b = by_cell(before)["mid"] if before else []
    zero = lambda v: statistics.median(99 if r["wheels_zero_s"] is None else r["wheels_zero_s"] for r in v)  # noqa: E731
    if a and b and zero(a) > zero(b):
        out.append(f"2: mid's median {zero(a)} against {zero(b)} before")
    return out


def judge(after, before=()):
    out = [(r["kind"], m) for r in after if r["kind"] != CONTROL and not r.get("replaced") for m in misses(r)]
    out += [("mid", m) for m in median_misses(after, before)]
    cells = by_cell(after)
    out += [(k, f"{len(cells[k])} runs, not {n}") for k, n in COUNTS.items() if len(cells[k]) != n]
    control = cells[CONTROL]
    if not any(m.startswith("3:") for r in control for m in misses(r)):
        out.append((CONTROL, "3: the control did not break the bar"))
    return out


def main():
    after, before = (json.loads(Path(p).read_text()) if p else [] for p in (sys.argv[1:3] + [None])[:2])
    if before:
        report("before", before)
    report("after", after)
    bad = judge([r for r in after if r["kind"].startswith("mid")], before)
    for k, m in bad:
        print("MISSED", k, m)
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
