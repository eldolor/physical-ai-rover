"""3.230.A2: read 3.229.B's trace (health samples + stack log) per held verb and per stalled goal.

Read-only. Usage: python -I a2_read.py DIR RUN   (RUN = survey3229 or survey3229b)
Reads DIR/RUN.jsonl, DIR/RUN-stack.log and DIR/RUN-ros.log. Prints per-verb and
per-goal tables. The trace holds a home's floor plan, so it is never committed.
"""
import json
import re
import statistics
import sys
from bisect import bisect_left, bisect_right

d, run = sys.argv[1], sys.argv[2]
S = [json.loads(line) for line in open(f"{d}/{run}.jsonl")]
S = [s for s in S if s.get("epoch")]
E = [s["epoch"] for s in S]
EV = []
for line in open(f"{d}/{run}-stack.log"):
    m = re.match(r"^(\d{10}\.\d+) (\w+) (\S+) (?:mission=\S+ )?(.*)", line.rstrip("\n"))
    if m:
        EV.append((float(m[1]), m[2], m[3], m[4]))


def g(s, path, default=None):
    for k in path.split("."):
        if not isinstance(s, dict):
            return default
        s = s.get(k)
    return default if s is None else s


def before(t):
    return S[max(bisect_right(E, t) - 1, 0)]


def after(t):
    return S[min(bisect_left(E, t), len(S) - 1)]


CMD = ["sent", "failed", "coalesced", "refused", "expired"]


def delta(a, b):
    o = {k: (g(b, "h.motor_board.command." + k, 0) or 0) - (g(a, "h.motor_board.command." + k, 0) or 0) for k in CMD}
    o["stale_zeroed"] = (g(b, "h.motor_board.stale_zeroed", 0) or 0) - (g(a, "h.motor_board.stale_zeroed", 0) or 0)
    o["reboots"] = (g(b, "h.motor_board.board_reboots", 0) or 0) - (g(a, "h.motor_board.board_reboots", 0) or 0)
    ra, rb = g(a, "h.refusal_counts", {}), g(b, "h.refusal_counts", {})
    o["refusals"] = {k: rb.get(k, 0) - ra.get(k, 0) for k in rb if rb.get(k, 0) != ra.get(k, 0)}
    return o


def pose(s):
    return (g(s, "p.x_m"), g(s, "p.y_m"), g(s, "p.heading_deg"))


def dist(a, b):
    if None in (a[0], b[0]):
        return None
    return round(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5, 3)


def r2(p):
    return tuple(None if v is None else round(v, 2) for v in p)


vs = [v for v in (g(s, "h.battery.v") for s in S) if v]
print(f"run {run}: {len(S)} samples, epoch {E[0]:.0f}..{E[-1]:.0f}; battery v median {statistics.median(vs):.2f} "
      f"min {min(vs):.2f} max {max(vs):.2f}")

print("\nVERBS ('verb stalled at X of T'):")
VR = re.compile(r"verb stalled at (-?[\d.]+) of (-?[\d.]+)")
for i, (t, lv, src, msg) in enumerate(EV):
    m = VR.search(msg)
    if not m or src != "ros_drive":
        continue
    x, tgt = float(m[1]), float(m[2])
    fin = next((e for e in EV[i:i + 6] if e[2] == "ros_drive" and "verb target" in e[3]), None)
    dur = float(re.search(r"in ([\d.]+)s", fin[3])[1]) if fin else None
    t0 = t - (dur if dur else 0.8)
    kind = "FWD" if abs(tgt) == 0.3 else "TURN"
    a, b = before(t0), after(t)
    vb = [g(s, "h.battery.v") for s in S if t0 - 4 <= s["epoch"] <= t + 4]
    print(f"{kind} run_t={t - E[0]:.0f}s stalled {x:+.3f} of {tgt:+.3f} dur={dur} samples@{a['t']}..{b['t']} "
          f"pose {r2(pose(a))}->{r2(pose(b))} moved={dist(pose(a), pose(b))} v={vb} "
          f"cmd={delta(a, b)} link_after={str(g(b, 'h.motor_board.link_error'))[:30]}")
    for e in EV:
        if t0 - 3 <= e[0] <= t + 1 and (e[1] == "ERROR" or "battery" in e[3] or "lease" in e[3]
                                         or "refused (" in e[3] or "stop" in e[3].lower()):
            print(f"      {e[0] - t:+.1f}s {e[1]} {e[3][:70]}")

print("\nGOALS (goal_ended):")
ros = []
try:
    for line in open(f"{d}/{run}-ros.log"):
        m = re.match(r"\[planner_server-\d+\] \[WARN\] \[([\d.]+)\].*failed to create plan", line)
        if m:
            ros.append(float(m[1]))
except FileNotFoundError:
    pass
for t, lv, src, msg in EV:
    if src != "explore" or '"goal_ended"' not in msg:
        continue
    j = json.loads(msg[msg.index("{"):])
    t0 = t - j["seconds"]
    a, b = before(max(t - 20, t0)), after(t)
    rv = [e for e in EV if t0 <= e[0] <= t and "refused (safety_distance) for ros" in e[3]]
    print(f"{j['state']:9} {j['kind']:10} run_t={t - E[0]:5.0f}s dur={j['seconds']} moved={j['moved_m']} "
          f"plan_fail={sum(1 for r in ros if t0 <= r <= t)} vet_rev={sum('reverse clamped' in e[3] for e in rv)} "
          f"vet_turn={sum('turn' in e[3] for e in rv)} vet_fwd={sum('forward clamped' in e[3] for e in rv)} "
          f"wheelloop_err={sum(1 for e in EV if t0 <= e[0] <= t and e[1] == 'ERROR')} cmd_last20={delta(a, b)}")
