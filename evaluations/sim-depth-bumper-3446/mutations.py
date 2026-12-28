"""3.446.B bar 12: each fault put back alone must turn a new test red. Works on a copy of
the committed tree in a temporary folder; the working tree is not touched.

    python evaluations/sim-depth-bumper-3446/mutations.py [revision]
"""
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROBOT, GRID = "sim/mock_robot.py", "sim/grid_world.py"
HALF = "self._half_length_cm = _desc.footprint.length_m * 50.0"
ALONG = "along = off_nose if abs(off_nose) <= renderer.FPV_FOV / 2 else rel"
MUTATIONS = {
    "none (must pass)": (ROBOT, HALF, HALF),
    "the march back in the row": (ROBOT, "dist_cells = renderer.cast_ray_exact(", "dist_cells = renderer.cast_ray("),
    "half a cell back": (ROBOT, "math.cos(along) - self._half_length_cm)", "math.cos(along) - 15.0)"),
    "the projection out": (ROBOT, ALONG, "along = 0.0"),
    "the projection always on the nose": (ROBOT, ALONG, "along = off_nose"),
    "round() back in the scalar": (GRID, "math.floor(raw - front_cells + 1e-9)", "int(round(raw - front_cells))"),
    "no half cell under the scalar": (ROBOT, "max(ROBOT_HALF_CELL, self._half_length_cm / cell_cm)", "self._half_length_cm / cell_cm"),
    "a 12.65 constant": (ROBOT, HALF, "self._half_length_cm = 12.65"),
}


def one(item):
    name, (path, old, new) = item
    with tempfile.TemporaryDirectory() as d:
        tar = subprocess.run(["git", "archive", REV, "sim", "robot", "world", "brain", "control", "config", "bodies",
                              "tests", "tools", "service", "pytest.ini"], check=True, capture_output=True).stdout
        subprocess.run(["tar", "x", "-C", d], input=tar, check=True)
        text = (Path(d) / path).read_text()
        assert text.count(old) == 1, (name, text.count(old))
        (Path(d) / path).write_text(text.replace(old, new))
        r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_sim_depth_to_bumper_3446.py", "-q",
                            "-p", "no:cacheprovider"], cwd=d, capture_output=True, text=True)
    red = [line.split("::")[1].split(" ")[0] for line in r.stdout.splitlines() if line.startswith("FAILED")]
    return name, r.returncode, red


if __name__ == "__main__":
    REV = (sys.argv[1:] or ["HEAD"])[0]
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(one, MUTATIONS.items()))
    for name, code, red in got:
        print(f"{name}: pytest exit {code}, red {red or 'none'}")
    # Exit 1 with a test named red: a mutation that only breaks the import proves nothing.
    ok = all((code == 0 and not red) if name.startswith("none") else (code == 1 and red) for name, code, red in got)
    print("bar 12:", "met" if ok else "MISSED")
    sys.exit(not ok)
