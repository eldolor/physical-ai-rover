"""3.424: the turns held back while the robot stood at a goal (the rule is the
section's "Turns held back at a goal"). Reads what a survey already wrote; the
counted rows are never changed.

    python evaluations/live-surveys-5cm-3424/turns_at_goal.py [ROWS.jsonl]

One line of JSON per counted survey, to stdout. Two counts of the same events
from two sides, never to be added: the wheel commands the robot server held
back, and the brain's own turn verbs.
"""
import bisect
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

import lost_time  # noqa: E402
import truth  # noqa: E402

RAW = lost_time.RAW
STATE = {"stop5": RAW / "brain-state", "stop20": RAW / "brain-state-control"}
TURN = re.compile(r"\b(turn left|turn right|pivot) clamped")
GAP_S = 0.5              # a pause this long ends a stretch, as it ends a pivot
TICK_S = 0.05            # the wheel loop's period: what one record alone lasts
SHORT_DEG = 5.0          # a verb that turned this much less than asked was cut short
STOPPED = re.compile(r"stopped after ([\d.]+)deg")
TURNED = re.compile(r"'turned_deg': (-?[\d.]+)")


def held_back(lines):
    """[(epoch s, side, halted)] of the server's records that name a turn."""
    out = []
    for line in lines:
        r = json.loads(line)
        m = TURN.search(r.get("detail") or "")
        if m and r.get("driver") == "ros":        # a verb's own refusal is counted as a verb
            out.append((r["wall"], m[1], bool(r["halted"])))
    return sorted(out)


def stretches(records):
    """Unbroken runs of one side. `refused`: every command in it left the
    wheels at zero. `clamped`: at least one still moved them."""
    out = []
    for t, side, halted in records:
        if out and out[-1]["side"] == side and t - out[-1]["to"] <= GAP_S:
            out[-1]["to"] = t
            out[-1]["n"] += 1
            out[-1]["halted"] &= halted
        else:
            out.append({"side": side, "from": t, "to": t, "n": 1, "halted": halted})
    return out


def verbs(events):
    """[(epoch s, 'refused' or 'cut short')] of the brain's turn verbs."""
    out = []
    for t, e in events:
        if e["event"] != "verb" or e.get("action") not in ("LEFT", "RIGHT") or e.get("waited"):
            continue
        text = str(e.get("detail"))
        m = TURNED.search(text) if e["executed"] else STOPPED.search(text)
        turned = abs(float(m[1])) if m else (None if e["executed"] else 0.0)
        if turned is None:
            out.append((t, "unknown"))
        elif turned < 1.0:
            out.append((t, "refused"))
        elif turned < e["angle"] - SHORT_DEG:
            out.append((t, "cut short"))
    return out


class Track:
    """Where the robot truly was, and the goal it was at, if any."""

    def __init__(self, steps, events):
        self.steps, self.ts = steps, [s[0] for s in steps]
        self.sent = [(t, e["goal"]) for t, e in events if e["event"] == "goal_sent"]

    def place(self, t):
        q = self.steps[max(0, bisect.bisect_right(self.ts, t) - 1)]
        return q[1] * truth.CELL_M, q[2] * truth.CELL_M

    def where(self, t):
        """`at goal`: within AT_GOAL_M of the goal in force (sent last), the
        section's definition. `earlier goal`: not that, but within AT_GOAL_M
        of a goal sent before it, where the robot still stands once the next
        goal is out. `elsewhere`: neither."""
        k = bisect.bisect_right([s[0] for s in self.sent], t)
        here = self.place(t)
        near = [math.dist(g, here) <= truth.AT_GOAL_M for _, g in self.sent[:k]]
        return "at goal" if near and near[-1] else "earlier goal" if any(near) else "elsewhere"


WHERE = ("at goal", "earlier goal", "elsewhere")


def grouped(items):
    """[(place, kind, seconds)] as places, by `lost_time`'s 0.5 m."""
    out = []
    for at, kind, seconds in items:
        for p in out:
            if math.dist(p["at"], at) <= lost_time.PLACE_M:
                break
        else:
            p = {"at": [round(v, 2) for v in at]}
            out.append(p)
        c = p.setdefault(kind, {"n": 0, "seconds": 0.0})
        c["n"] += 1
        c["seconds"] += seconds
    for p in out:
        for c in p.values():
            if isinstance(c, dict):
                c["seconds"] = round(c["seconds"], 1)
    return out


def summed(items, kinds):
    """[(where, place, kind, seconds)] as {where: {kind: n and seconds, places}}."""
    out = {}
    for w in WHERE:
        mine = [i[1:] for i in items if i[0] == w]
        out[w] = {k: {"n": sum(i[1] == k for i in mine),
                      "seconds": round(sum(i[2] for i in mine if i[1] == k), 1)} for k in kinds}
        if w != "elsewhere":
            out[w]["places"] = grouped(mine)
    return out


def survey(row):
    raw = RAW / row["raw"]
    text = (raw / "explore_brain.log").read_text(errors="replace")
    events = lost_time.brain_events(text.splitlines())
    mission = re.search(r"mission=(\S+-survey) mission started", text)[1]
    home = STATE[row.get("arm", "stop5")] / "missions" / mission
    meta = json.loads((home / "meta.json").read_text())
    track = Track(truth.read_steps(RAW / f"{row['run']}-steps.bin"), events)
    # Judged where a stretch began.
    wheel = [(track.where(s["from"]), track.place(s["from"]), "refused" if s["halted"] else "clamped",
              s["to"] - s["from"] + TICK_S)
             for s in stretches(held_back((home / "robot.jsonl").read_text().splitlines()))]
    # A verb is logged when it ends, and has no length of its own in the log.
    turned = [(track.where(t), track.place(t), kind, 0.0) for t, kind in verbs(events)]
    return {"run": row["run"], "arm": row.get("arm", "stop5"),
            "target": meta.get("target_object"),
            "approach_goals": sum(e["event"] == "goal_sent" and e.get("kind") == "approach" for _, e in events),
            "wheel_stretches": summed(wheel, ("refused", "clamped")),
            "turn_verbs": summed(turned, ("refused", "cut short", "unknown"))}


def main(argv):
    path = Path(argv[0]) if argv else HERE / "surveys.jsonl"
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if row["status"] == "counted":
            print(json.dumps(survey(row)))


if __name__ == "__main__":
    main(sys.argv[1:])
