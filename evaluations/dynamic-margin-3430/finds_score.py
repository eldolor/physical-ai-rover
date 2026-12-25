# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Bar 9's table: python finds_score.py finds-2026-12-25.json"""
import collections
import json
import statistics as st
import sys

R = json.load(open(sys.argv[1]))
for where in ("hazard", "home", None):
    for arm in ("F20", "F5", "DYN"):
        r = [x for x in R if x["arm"] == arm and where in (None, x["where"])]
        ok = [x for x in r if not x.get("error")]
        f = [x for x in ok if x["outcome"] == "found"]
        s = lambda k: sum(x[k] for x in ok)
        print(f"{where or 'both':6s} {arm:3s} runs {len(r)} errors {len(r) - len(ok)} found {len(f)} {sorted(x['k'] for x in f) if where else ''} "
              f"contacts low {s('low_contacts')} other {s('other_contacts')} in {sum(x['low_contacts'] + x['other_contacts'] > 0 for x in ok)} runs, "
              f"blocked runs {sum(x['blocked'] > 0 for x in ok)} | median {st.median(x['metres'] for x in ok):.1f} m, {st.median(x['sim_s'] for x in ok):.0f} s; "
              f"finds' median {st.median(x['sim_s'] for x in f) if f else 0:.0f} s | {dict(collections.Counter(x['outcome'] for x in ok))}")
at = {(x["where"], x["k"], x["arm"]): x for x in R}
for a, b in (("F5", "F20"), ("DYN", "F20"), ("DYN", "F5")):
    won = [k for k in at if k[2] == a and at[k]["outcome"] == "found" and at[(*k[:2], b)]["outcome"] != "found"]
    lost = [k for k in at if k[2] == b and at[k]["outcome"] == "found" and at[(*k[:2], a)]["outcome"] != "found"]
    print(f"{a} against {b}: found only by {a} {len(won)}, only by {b} {len(lost)}")
