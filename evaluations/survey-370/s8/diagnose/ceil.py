import pickle, sys, os, importlib.util
from multiprocessing import Pool
here = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv; sys.argv = sys.argv[:2]
spec = importlib.util.spec_from_file_location("o", os.path.join(here, "oracle.py"))
o = importlib.util.module_from_spec(spec); spec.loader.exec_module(o)
import numpy as np
from brain import room_labels as rl
from world.interface import CELL_FREE
from sim.maps import build_world
def one(r):
    m = r["m"]; w, h, res = m["width"], m["height"], m["resolution_m"]
    truth = build_world(r["house"])
    tseg, _ = o.door_cut(r, open_cells=10**9)   # every room its own piece (doorway cells to nearest)
    dseg, _ = o.door_cut(r)
    return (o.count(truth, r["layer"], w), o.count(truth, o.layer_from(tseg, r["seeds"], res, w), w),
            o.count(truth, o.layer_from(dseg, r["seeds"], res, w), w))
if __name__ == "__main__":
    res = pickle.load(open(argv[1], "rb"))
    with Pool(4) as p: out = p.map(one, res)
    for k, name in enumerate(("now", "truthcut", "doorcut")):
        print(name, [sum(x[k][i] for x in out) for i in range(3)])
