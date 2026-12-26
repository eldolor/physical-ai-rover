"""3.252.H, H5 once against dev: with ROBOT_BAND_HOLD unset and the
phantoms at 0.6, this branch's forward_clearance() and floor_clearance()
against another revision's robot/safety.py, 40 poses in each of 3.239's
houses. Usage (repo root): `git show origin/dev:robot/safety.py > /tmp/s.py;
python evaluations/near-field-3252/h5_against_dev.py /tmp/s.py`.
Only against a revision from before 3.438: a later one's safety.py imports
THIS tree's robot/safety_geometry.py and robot/safety_hold.py, so the two
sides would share the code being compared."""
import os, sys, math, importlib.util
sys.path.insert(0, "."); os.environ["SIM_DEPTH_PHANTOM"] = "0.6"; os.environ.pop("ROBOT_BAND_HOLD", None)
import robot.safety as branch
spec = importlib.util.spec_from_file_location("safety_dev", sys.argv[1]); dev = importlib.util.module_from_spec(spec); spec.loader.exec_module(dev)
spec = importlib.util.spec_from_file_location("s39", "evaluations/hazard-kit-3239/sweep.py"); s39 = importlib.util.module_from_spec(spec); spec.loader.exec_module(s39)
s37 = s39.s37
n = diff = 0
for house in s37.HOUSES:
    world = s37.house_world(house, s39.SCATTER); robot = s37.build_robot("R2", world)
    b, d = branch.SafetyController(robot), dev.SafetyController(robot)
    free = [(c, r) for r, row in enumerate(world.layout) for c, ch in enumerate(row) if ch != "#" and (c, r) not in world.objects]
    step = max(1, len(free) // 40)
    for i, (c, r) in enumerate(free[::step][:40]):
        world.x, world.y, world.theta = c + .5, r + .5, math.radians((37 * i) % 360)
        g = robot.get_depth_grid()
        for f in ("forward_clearance", "floor_clearance"):
            n += 1; diff += getattr(b, f)(g) != getattr(d, f)(g)
print("houses", len(s37.HOUSES), "checks", n, "differ", diff)
