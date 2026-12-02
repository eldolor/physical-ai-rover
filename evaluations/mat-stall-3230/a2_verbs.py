"""3.230.A2: every straight (0.3 m) ros_drive verb of a run, with the speed the brain asked for,
the wheels' travel, how long it ran, and the collision_monitor's state at its start.

Read-only. Usage: python -I a2_verbs.py DIR RUN
The speed comes from the explore 'verb' event nearest after the verb's end (held verbs say
"speed": N; an executed one carries it in its detail).
"""
import json
import re
import sys

d, run = sys.argv[1], sys.argv[2]
cm = []
try:
    for line in open(f"{d}/{run}-ros.log"):
        m = re.search(r"\[collision_monitor\]: Robot to (continue|slowdown|stop)", line)
        t = re.search(r"\[(\d{10}\.\d+)\]", line)
        if m and t:
            cm.append((float(t[1]), m[1]))
except FileNotFoundError:
    pass


def state(t):
    s = [x for x in cm if x[0] <= t]
    return s[-1][1] if s else "?"


ev = []
for line in open(f"{d}/{run}-stack.log"):
    m = re.match(r"^(\d{10}\.\d+) (\w+) (\S+) (?:mission=\S+ )?(.*)", line.rstrip("\n"))
    if m:
        ev.append((float(m[1]), m[3], m[4]))
t0 = next(e[0] for e in ev)
print("end_s  travel_m  dur_s  stalled  asked_speed  cm_at_start  cm_changes_in_verb  pose")
for i, (t, src, msg) in enumerate(ev):
    m = re.match(r"verb target=(-?[\d.]+) final=(-?[\d.]+) in ([\d.]+)s", msg)
    if src != "ros_drive" or not m or abs(float(m[1])) != 0.3:
        continue
    stalled = any(e[1] == "ros_drive" and "verb stalled" in e[2] for e in ev[max(0, i - 2):i])
    speed = pose = None
    for e in ev[i:i + 40]:
        if e[1] == "explore" and '"event": "verb"' in e[2] and '"action": "FORWARD"' in e[2]:
            j = json.loads(e[2][e[2].index("{"):])
            sp = re.search(r"'speed': (\d+)", j.get("detail", ""))
            speed = j.get("speed") or (int(sp[1]) if sp else None)
            pose = j.get("pose")
            break
    dur = float(m[3])
    chg = [x[1] for x in cm if t - dur <= x[0] <= t]
    print(f"{t - t0:6.0f} {float(m[2]):+8.3f} {dur:6.2f}  {str(stalled):7}  {str(speed):>5}  {state(t - dur):>10}  {chg}  {pose}")
