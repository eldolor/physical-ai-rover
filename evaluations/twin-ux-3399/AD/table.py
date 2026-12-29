# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""`probe.py`'s rows as the section's tables: python table.py ROWS.jsonl"""
import collections
import json
import sys

rows = [json.loads(x) for x in open(sys.argv[1])]
by = collections.OrderedDict()
for r in rows:
    by.setdefault(r["cell"], []).append(r)


def span(v):
    v = [x for x in v if x is not None]
    return "-" if not v else f"{min(v):.0f}" if round(min(v)) == round(max(v)) else f"{min(v):.0f} to {max(v):.0f}"


most = {}
for cell, rs in by.items():
    ok = [r for r in rs if "broke" not in r]
    print(f"{cell}: {len(ok)} runs" + (f", {len(rs) - len(ok)} broke before the tap" if len(ok) < len(rs) else ""))
    for to in dict.fromkeys(s["to"] for r in ok for s in r["stops"]):
        first = [next((s for s in r["stops"] if s["to"] == to), None) for r in ok]
        first = [s for s in first if s]
        print(f"    {to}: left {span([s['left'] for s in first])}, had {span([s['had'] for s in first])}, "
              f"answered {span([s['answered'] for s in first])}, {first[0]['proto']}")
    for r in ok[:1]:
        print("    open at the STOP:", r["open_at_the_stop"], "at the servers:", r["at_the_server"],
              "taps the robot had after it:", [x["served_after"] for x in ok], "the autopilot's own stop had:",
              span([x["brains_stop_had"] for x in ok]))
    for r in ok:
        for k, v in r["most_open"].items():
            most.setdefault(k, {}).setdefault(cell, 0)
            most[k][cell] = max(most[k][cell], v)
print("\nthe most open at once, before the STOP (route: most, in which cells)")
for k, v in sorted(most.items()):
    top = max(v.values())
    print(f"    {k}: {top} ({', '.join(c for c in v if v[c] == top)[:110]})")
