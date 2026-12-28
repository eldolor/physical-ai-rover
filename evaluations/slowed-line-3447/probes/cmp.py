# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
import json,sys
d,c=[{tuple(k):r for *k,r in map(json.loads,open(f))} for f in sys.argv[1:3]]
for (st,v,w) in sorted({k[:3] for k in d}):
    ref=d[(st,v,w,50)]
    s=f"stop{st:g} v{v} {'ahead ' if w>0 else 'astern'} n{len(ref)}"
    for name,x in(("dev",d),("cand",c)):
        for e in (0,20,250,300):
            r=x[(st,v,w,e)]; df=[b["T"]-a["T"] for a,b in zip(r,ref) if abs(a["T"]-b["T"])>.05]
            s+=f" | {name} {e}: {len(df)} differ, max {max(df,default=0):.1f}"
    print(s)
