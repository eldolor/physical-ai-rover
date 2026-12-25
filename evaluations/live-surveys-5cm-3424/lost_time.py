"""3.424: the seconds a counted survey lost to its goals, in kinds (the rule
is the section's "Lost time, in two kinds"). Reads the raw logs only; the
rows in `surveys.jsonl` are never written.

    python evaluations/live-surveys-5cm-3424/lost_time.py [ROWS.jsonl]

One line of JSON per counted survey, to stdout.
"""
import json
import math
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RAW = pathlib.Path.home() / "picar-traces-3424"
PLACE_M = 0.5            # goals that ended this near a place's first are one place
CREEP_SPEED = 5          # brain/explore.py's: a creep's own verb is not the usual reverse
PLAN_FAILURES = 2        # a single one can be the start alone, after which it drives
ANSI = re.compile(r"\x1b\[[0-9;]*m")
STAMP = re.compile(r"\[(\d{10}\.\d+)\]")


def brain_events(lines):
    """[(epoch s, event)] of the brain log's explore events."""
    out = []
    for line in lines:
        i = line.find('{"event"')
        if i < 0:
            continue
        try:
            out.append((float(line.split(None, 1)[0]), json.loads(line[i:])))
        except ValueError:
            continue
    return out


def plan_failures(lines):
    """The epoch second of each "failed to plan" of nav2's planner."""
    found = (STAMP.search(ANSI.sub("", s)) for s in lines if "failed to plan" in s)
    return [float(m[1]) for m in found if m]


def goals(events, failures, t0):
    """Each ended goal with its kind of loss: `lip`, `no_plan`,
    `other_stalled`, `other_timeout`, or None for any other end."""
    out = []
    for t, e in events:
        if e["event"] != "goal_ended":
            continue
        start, state = t - e["seconds"], e["state"]
        stalls = [v for u, v in events if v["event"] == "veto_stall" and start <= u <= t]
        failed = sum(start <= f <= t for f in failures)
        kind = None
        if state == "stalled":
            kind = "lip" if stalls and stalls[-1].get("source") == "drop_edge" else "other_stalled"
        elif state == "timeout":
            kind = "no_plan" if failed >= PLAN_FAILURES else "other_timeout"
        out.append({"kind": kind, "state": state, "end_s": round(t - t0, 1),
                    "seconds": e["seconds"], "plan_failures": failed,
                    "at": (e.get("pose") or [None, None])[:2]})
    return out


def escapes(events, t0):
    """What the escape did after each lip goal, up to the next goal sent: the
    usual reverse, the creeps, and if the robot had left when the next goal
    ended (None: no goal ended after it)."""
    ended = [(t, e) for t, e in events if e["event"] == "goal_ended"]
    kinds = goals(events, [], t0)
    out = []
    for i, ((t, e), g) in enumerate(zip(ended, kinds)):
        if g["kind"] != "lip":
            continue
        until = min((u for u, v in events if v["event"] == "goal_sent" and u >= t), default=math.inf)
        after = [v for u, v in events if t <= u < until and not v.get("waited")]
        backs = [v["executed"] for v in after if v["event"] == "verb"
                 and v.get("action") == "REVERSE" and v.get("speed") != CREEP_SPEED]
        then = kinds[i + 1]["at"] if i + 1 < len(kinds) else [None, None]
        known = None not in then and None not in g["at"]
        out.append({"end_s": g["end_s"],
                    "reverse": None if not backs else "ran" if backs[0] else "refused",
                    "creeps": [[v["way"], "ran" if v["executed"] else "refused"]
                               for v in after if v["event"] == "creep"],
                    "left": math.dist(then, g["at"]) > PLACE_M if known else None})
    return out


def places(rows):
    """The rows grouped by where the robot stood when each goal ended."""
    out = []
    for r in rows:
        for p in out:
            if None not in r["at"] and None not in p["at"] and math.dist(p["at"], r["at"]) <= PLACE_M:
                break
        else:
            p = {"at": r["at"], "goals": 0, "seconds": 0.0, "first_s": r["end_s"]}
            out.append(p)
        p["goals"] += 1
        p["seconds"] = round(p["seconds"] + r["seconds"], 1)
        p["last_s"] = r["end_s"]
    return out


def lost(rows):
    out = {}
    for kind in ("lip", "no_plan", "other_stalled", "other_timeout"):
        mine = [r for r in rows if r["kind"] == kind]
        out[kind] = {"goals": len(mine), "seconds": round(sum(r["seconds"] for r in mine), 1),
                     "places": places(mine)}
    out["no_plan"]["plan_failures"] = sum(r["plan_failures"] for r in rows if r["kind"] == "no_plan")
    return out


def main(argv):
    path = pathlib.Path(argv[0]) if argv else HERE / "surveys.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    ended = {r["run"] for r in rows if r["status"] == "invalid" or "t0" in r}
    for r in rows:
        if r["status"] == "begun" and r["run"] not in ended:
            print(json.dumps({"run": r["run"], "arm": r.get("arm", "stop5"),
                              "error": "it counts, but died with no end row: read its logs by hand"}))
    for row in rows:
        if row["status"] != "counted" or "t0" not in row:
            continue
        raw = RAW / row["raw"]
        brain = (raw / "explore_brain.log").read_text(errors="replace").splitlines()
        ros_logs = sorted(raw.glob("explore_ros_*.log"))
        if not ros_logs:
            raise SystemExit(f"{row['run']}: no ROS log, so no plan failures can be counted")
        ros = [s for p in ros_logs for s in p.read_text(errors="replace").splitlines()]
        events = brain_events(brain)
        got = goals(events, plan_failures(ros), row["t0"])
        print(json.dumps({"run": row["run"], "arm": row.get("arm", "stop5"),
                          "mission_s": round(row["t1"] - row["t0"], 1), **lost(got),
                          "lip_escapes": escapes(events, row["t0"])}))


if __name__ == "__main__":
    main(sys.argv[1:])
