# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
import json,sys
R=[r for f in sys.argv[1:] for r in json.load(open(f))]; q=lambda l,p: sorted(l)[min(len(l)-1,int(p*len(l)))] if l else float('nan')
L={20:7.4,17:max(5,3+100*(.25*.102+.102**2)),50:19.5,100:54}
for sp in L:
  for a in ("FORWARD","REVERSE"):
    x=[r for r in R if r['sp']==sp and r['a']==a]
    if not x: continue
    o=[]
    for m in ("dev","fix","direct"):
        u=[L[sp]-r[m]['room'] for r in x if r[m]['room']<L[sp]-.3 and r['T0']>=L[sp] and r[m]['travel']>.1]
        o.append(f"{m}: under line {len(u)} (med {q(u,.5):.1f} max {max(u or [0]):.1f}) least room {min(r[m]['room'] for r in x):.1f} full {sum(r[m]['travel']>=29.4 for r in x)} mean {sum(r[m]['travel'] for r in x)/len(x):.1f}cm ref {sum(r[m]['ref'] for r in x)}")
    les=[r['dev']['travel']-r['fix']['travel'] for r in x]; o.append(f"fix shorter>1cm {sum(l>1 for l in les)} max {max(les):.1f} longer>1 {sum(l<-1 for l in les)}; least gap dev {min(r['dev']['gap'] for r in x):.1f} fix {min(r['fix']['gap'] for r in x):.1f}; touch dev {sum(r['dev']['gap']<=0 for r in x)}")
    print(sp,a,"n",len(x),*o,sep="\n   ")
