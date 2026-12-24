"""3.252.H: does the band hold change floor_clearance()'s answer in a P
mission? Each vet is answered with the hold on and again with it off on the
same grid; counts where they differ and by how much. Usage (repo root):
`python evaluations/near-field-3252/diag_hold.py 6` (indexes into the
sweep's jobs; 6 is procthor:val:0, the mission with the most passes)."""
import os, sys, json, collections
sys.path.insert(0, ".")
os.environ["ROBOT_BAND_HOLD"] = "1"; os.environ["SIM_DEPTH_PHANTOM"] = "0.6"
import logging; logging.disable(logging.WARNING)
import importlib.util
spec = importlib.util.spec_from_file_location("sw", "evaluations/near-field-3252/sweep.py")
sw = importlib.util.module_from_spec(spec); spec.loader.exec_module(sw)
import robot.safety as rs
st = collections.Counter(); gains = []
orig = rs.SafetyController.floor_clearance
def fc(self, grid=None):
    if grid is None:
        grid = self.robot.get_depth_grid()
    on = orig(self, grid)
    hold, self._band_hold = self._band_hold, None
    try:
        off = orig(self, grid)
    finally:
        self._band_hold = hold
    st["calls"] += 1
    if hold is not None and hold.last_passed:
        st["some_passed"] += 1
    if on != off:
        st["differ"] += 1
        if on[0] is not None and off[0] is not None and on[0] > off[0]:
            gains.append(round(on[0]-off[0],1)); st["looser"] += 1
            if off[0] < 19.5 <= on[0]: st["lifts_speed50"] += 1
            if off[0] < 12.7 <= on[0]: st["lifts_speed35"] += 1
    return on
rs.SafetyController.floor_clearance = fc
s39 = sw._load("sweep3239", "evaluations/hazard-kit-3239/sweep.py"); s37 = s39.s37
jobs = [(h, *x) for h in s37.HOUSES for x in s37.starts(h, s39.SCATTER, s39.SALT)]
for h, x, y, hd in [jobs[int(a)] for a in sys.argv[1:]]:
    r = sw._run(("P", h, x, y, hd, "survey"))
    print(h, r["coverage"], r["band_hold"], dict(st)); 
print("gains", collections.Counter(gains).most_common(8))
