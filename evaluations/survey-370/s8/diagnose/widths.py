import pickle, sys, os, importlib.util
from collections import Counter
from multiprocessing import Pool
here = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv; sys.argv = sys.argv[:2]
spec = importlib.util.spec_from_file_location("o", os.path.join(here, "oracle.py"))
o = importlib.util.module_from_spec(spec); spec.loader.exec_module(o)
from sim.maps import build_world
def one(r):
    m = r["m"]; w, h, res = m["width"], m["height"], m["resolution_m"]
    truth = build_world(r["house"])
    out = {}
    for oc in (4, 6, 8, 10, 13):
        dseg, _ = o.door_cut(r, open_cells=oc)
        out[oc] = o.count(truth, o.layer_from(dseg, r["seeds"], res, w), w)
    return out
if __name__ == "__main__":
    res = pickle.load(open(argv[1], "rb"))
    with Pool(4) as p: out = p.map(one, res)
    for oc in (4, 6, 8, 10, 13):
        print(f"openings <= {oc} cells ({oc*0.3:.1f} m) split", [sum(x[oc][i] for x in out) for i in range(3)])
