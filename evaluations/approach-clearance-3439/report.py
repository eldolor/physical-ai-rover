# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.439.A's counts from its rows, as the section defines them.

    python evaluations/approach-clearance-3439/report.py
"""
import json
import statistics
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rows(name):
    p = HERE / name
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def cause(a, map_cm):
    """The section's first cause that fits a goal the chassis overlaps something at on arrival."""
    if any(not shown for _, shown in a["touches"]):
        return "unseen"
    if a["straight"]:
        return "no floor in the band"
    if map_cm == 30 and a["at_5cm"]:
        return "cell size"
    if a["at_2_cells"]:
        return "clearance"
    return "surroundings"


def after(r):
    """Contacts contacts.py names an approach's that began once no approach goal was live."""
    live = [(a["t"], a["t"] + a["end_s"]) for a in r["approaches"] if a.get("end_s") is not None]
    return [c for c in r["contacts"] if c["goal"] == "approach"
            and not any(t0 - 0.06 <= c["t"] <= t1 + 0.06 for t0, t1 in live)]


def arm(name, rs):
    nav, map_cm = name.split(":")[0], int(name.split(":")[1])
    goals = [a for r in rs for a in r["approaches"]]
    bad = [a for a in goals if a["touches"]]
    n = max(1, len(goals))
    print(f"\n{name}: {len(rs)} missions, {dict(Counter(r['outcome'] for r in rs))}")
    print(f"  approach goals {len(goals)}, straight-line {sum(a['straight'] for a in goals)};"
          f" cannot be stood at on arrival {len(bad)} = {len(bad) / n:.2%} in {sum(any(a['touches'] for a in r['approaches']) for r in rs)}"
          f" missions; at any heading {sum(a['headings_ok'] == 0 for a in goals)}; at some {sum(a['headings_ok'] < 72 for a in goals)}")
    print("  causes", dict(Counter(cause(a, map_cm) for a in bad)), "of them some other heading works",
          sum(a["headings_ok"] > 0 for a in bad))
    print("  overlaps", dict(Counter("target" if any(w == "red backpack" for w, _ in a["touches"]) else
                                     "wall" if all(w == "wall" for w, _ in a["touches"]) else "furniture" for a in bad)))
    print("  ends: cannot", dict(Counter(a["end"] for a in bad)), "can", dict(Counter(a["end"] for a in goals if not a["touches"])))
    for label, group in (("cannot", bad), ("can", [a for a in goals if not a["touches"]])):
        t = [a["end_s"] for a in group if a.get("end_s") is not None]
        if t:
            print(f"  seconds a goal ({label}): median {statistics.median(t)}, mean {statistics.mean(t):.1f}")
    print("  approach goals with a contact while live", sum(a["contact_steps"] > 0 for a in goals),
          "steps", sum(a["contact_steps"] for a in goals), "contacts after one ended", sum(len(after(r)) for r in rs),
          "all contacts", {f"{k} {g}": v for (k, g), v in
                           Counter((c["kind"], c["goal"]) for r in rs for c in r["contacts"]).items()},
          "steps begun touching", sum(sum(r["in_contact_steps"].values()) for r in rs))
    verbs = sum((Counter(r["verbs"]) for r in rs), Counter())
    print("  close-in verbs", dict(verbs))
    found = [r for r in rs if r["outcome"] == "found"]
    if found:
        print(f"  found {len(found)}: sim s median {statistics.median(r['sim_s'] for r in found)}, mean"
              f" {statistics.mean(r['sim_s'] for r in found):.1f}; m mean {statistics.mean(r['metres'] for r in found):.2f};"
              f" from the target median {statistics.median(r['target_m'] for r in found)} m, most {max(r['target_m'] for r in found)}")
    has = {r["house"]: any(a["touches"] for a in r["approaches"]) for r in rs}
    if nav == "drive":
        for k in (True, False):
            g = [r for r in rs if has[r["house"]] is k]
            if g:
                print(f"  missions {'with' if k else 'without'} such a goal: {len(g)}, found {sum(r['outcome'] == 'found' for r in g)}")


def against(base, other, name):
    """`other` house by house against `base`: N3. Where the oracle would choose every goal
    the base chose, the base's row stands for it (amendments 1 and 2)."""
    from measure import same_mission
    ran = {r["house"] for r in other}
    other = other + [r for r in base if r["house"] not in ran and same_mission(r)]
    crashed = {r["house"] for r in base + other if r["outcome"] == "exception"}
    a, b = ({r["house"]: r for r in rs if r["house"] not in crashed} for rs in (base, other))
    if crashed:
        print("  dropped, an exception in one arm:", sorted(crashed))
    waits = [h for h in a if h not in b]
    print(f"  {name}: {len(a) - len(waits)} of {len(a)} houses compared, {len(ran)} oracle missions run"
          + (f"; NOT DECIDED, {len(waits)} wait for an oracle mission" if waits else ""))
    both = [h for h in a if h in b and a[h]["outcome"] == b[h]["outcome"] == "found"]
    lost = [h for h in a if h in b and a[h]["outcome"] != "found" and b[h]["outcome"] == "found"]
    gone = [h for h in a if h in b and a[h]["outcome"] == "found" and b[h]["outcome"] != "found"]
    if not both:
        return
    s, o = (statistics.mean(x[h]["sim_s"] for h in both) for x in (a, b))
    m, q = (statistics.mean(x[h]["metres"] for h in both) for x in (a, b))
    print(f"  oracle against {name}: finds more {len(lost)}, fewer {len(gone)}, net {len(lost) - len(gone):+d};"
          f" both found {len(both)}, mean sim s {s:.1f} -> {o:.1f} ({(o - s) / s:+.2%}), m {m:.2f} -> {q:.2f};"
          f" houses that differ {sum(a[h]['sim_s'] != b[h]['sim_s'] for h in both)}")
    print("    more", lost, "fewer", gone)


def main():
    by = {}
    for r in rows("hop.jsonl") + rows("drive.jsonl"):
        by.setdefault(r["arm"], []).append(r)
    for name, rs in by.items():
        errors = [r for r in rs if r["outcome"] == "exception"]
        if errors:
            print(name, "EXCEPTIONS", [(r["house"], r["error"]) for r in errors])
        arm(name, [r for r in rs if r["outcome"] != "exception"])
    print()
    for name in by:
        if name + ":oracle" in by:
            against(by[name], by[name + ":oracle"], name)
    s = rows("slam.jsonl")
    if s:
        bad = [r for r in s if r["touches"]]
        print(f"\nSLAM's maps: {len(s)} goals in {len({r['run'] for r in s})} runs, straight-line {sum(r['straight'] for r in s)};"
              f" cannot be stood at on arrival {len(bad)} = {len(bad) / len(s):.2%}, straight-line among them"
              f" {sum(r['straight'] for r in bad)}; at any heading {sum(r['headings_ok'] == 0 for r in s)};"
              f" at some {sum(r['headings_ok'] < 72 for r in s)}")
        print("  the rest, not straight-line:", [(r["run"], r["target"], r["goal"], r["face_cm"]) for r in bad if not r["straight"]][:20])


if __name__ == "__main__":
    main()
