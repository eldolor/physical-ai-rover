import pickle, sys, os, importlib.util
from multiprocessing import Pool
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
argv = sys.argv; sys.argv = sys.argv[:2]
spec = importlib.util.spec_from_file_location("o", os.path.join(here, "oracle.py"))
o = importlib.util.module_from_spec(spec); spec.loader.exec_module(o)
import numpy as np, doorsv
from brain import room_labels as rl
from world.interface import CELL_FREE, CELL_OCCUPIED
from sim.maps import build_world
import os
WALL = float(os.environ.get('WALL', '0.6'))
MDS = (1.05, 1.35, 1.65, 1.95)
def seg_doors(m, md):
    w, h = m["width"], m["height"]; c = np.asarray(m["cells"]).reshape(h, w)
    free, occ = c == CELL_FREE, c == CELL_OCCUPIED
    door = doorsv.door_mask(free, occ, m["resolution_m"], md, wall_m=WALL)
    c2 = c.copy(); c2[door] = CELL_OCCUPIED
    seg, _ = rl.segment(dict(m, cells=c2.ravel().tolist()))
    for _ in range(20):
        js, is_ = np.nonzero(door & (seg < 0))
        if not len(js): break
        for j, i in zip(js, is_):
            for jj, ii in ((j+1,i),(j-1,i),(j,i+1),(j,i-1)):
                if 0 <= jj < h and 0 <= ii < w and seg[jj, ii] >= 0:
                    seg[j, i] = seg[jj, ii]; break
    return seg
def one(r):
    m = r["m"]; truth = build_world(r["house"])
    return {md: o.count(truth, o.layer_from(seg_doors(m, md), r["seeds"], m["resolution_m"], m["width"]), m["width"]) for md in MDS}
if __name__ == "__main__":
    res = pickle.load(open(argv[1], "rb"))
    with Pool(4) as p: out = p.map(one, res)
    for md in MDS: print(md, [sum(x[md][i] for x in out) for i in range(3)])
