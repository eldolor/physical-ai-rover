# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.446.B: 3.60's inventory sweep on its four seeds, edge gate off and on. Run from the root of the tree measured."""
import sys,json,logging; sys.path.insert(0,'.'); logging.disable(logging.CRITICAL)
from tests import inventory_sweep as sw
def f(a):
    s,k,g=a; r=sw.run_one(sw.starts(seed=s)[k],seed=s*100+k,edge_gate=g); return a,r
if __name__=="__main__":
    from multiprocessing import Pool
    todo=[(s,k,g) for s in(3462,346,3461,3463) for g in(False,True) for k in range(20)]
    with Pool(2) as p: got=p.map(f,todo,chunksize=1)
    for s in(3462,346,3461,3463):
        for g in(False,True):
            rs=[r for a,r in got if a[0]==s and a[2]==g]; sc=sw.score(rs)
            bad=[(k,l["label"],round(l["x_m"],2),round(l["y_m"],2)) for k,r in enumerate(rs) for l in r["report"]["reported"] if sw._nearest_of_class(l)[1]>sw.MATCH_M]
            print(s,"gate",g,{k:v for k,v in sc.items() if "prec" in k or k in("reported","recall","recall_all")},bad,flush=True)
