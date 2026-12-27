"""3.446.A design probe: the candidate distances, patched over the grid house at run
time. No product code. Simulator, in process.

`PICAR_3446` names the parts, any of:
  a  the row's zero is the body's front (half its described length), not half a cell
  b  the row's rays are `cast_ray_exact()`, and no march step is taken off
  p  a zone's range is projected before the body is taken off: on the body's nose for
     a zone within 30 deg of it (where a straight move meets it), else on the camera's
     axis (a peek: the room after facing there)
  c  the scalar is the exact ray on the camera's axis, less half the length, in cm,
     capped at 300 as today; not rounded to cells
  f  (instead of c) the scalar stays a whole number of 30 cm cells, rounded DOWN from
     the exact ray less half a cell (or half the body's length, if that is more)
  s  (with b and p) a zone is the least room over SLICE_RAYS rays across its slice, its
     two edges included, not its center ray alone (the second opinion's corner)
Rounding is down, to 0.1 cm. Unset or empty: nothing is patched, and the tree's own code
is measured. Run every script here from the root of the tree to measure.
`PICAR_3446_ROWS=<dir>`: each script also keeps its rows there, for `judge.py`.

As a pytest plugin:
  PICAR_3446=abpc PYTHONPATH=evaluations/sim-depth-bumper-3446 pytest -p candidate tests/...
"""
import gzip
import json
import math
import os
import sys

sys.path.insert(0, os.getcwd())      # the tree under test is the one it is run from

from robot import interface  # noqa: E402
from sim import mock_robot, renderer  # noqa: E402

SLICE_RAYS = int(os.environ.get("PICAR_3446_RAYS", "5"))
CAP_CELLS = 10                       # distance_ahead()'s max_range


def keep(name, rows):
    """Write a script's rows to `$PICAR_3446_ROWS/<name>.jsonl.gz`, if it is set."""
    out = os.environ.get("PICAR_3446_ROWS")
    if out:
        os.makedirs(out, exist_ok=True)
        with gzip.GzipFile(os.path.join(out, name + ".jsonl.gz"), "wb", mtime=0) as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows).encode())


def floor01(cm):
    return math.floor(cm * 10.0 + 1e-6) / 10.0


def half_cm(robot):
    return robot.describe().footprint.length_m * 50.0


def install(parts):
    M = mock_robot.MockRobot
    old_grid, old_distance = M.get_depth_grid, M.get_distance

    def get_depth_grid(self):
        sensor, self.sensor = self.sensor, None      # the rest of the grid, without a draw
        try:
            grid = old_grid(self)
        finally:
            self.sensor = sensor
        if sensor is not None:
            # noisy bodies: the floor and drop blocks draw from their own streams
            cell = sensor.cell_cm
            if "floor" in grid:
                grid["floor"] = self._floor_band(mock_robot.FLOOR_BAND_COLS, cell)
            if "drop" in grid:
                grid["drop"] = self._drop_block(cell)
        cell = sensor.cell_cm if sensor else mock_robot.DEFAULT_CELL_CM
        w, cols = self.world, grid["cols"]
        zero = half_cm(self) if "a" in parts else mock_robot.ROBOT_HALF_CELL * cell
        zones = []
        for i in range(cols):
            cast = renderer.cast_ray_exact if "b" in parts else renderer.cast_ray
            places = ([(i + j / (SLICE_RAYS - 1)) / cols for j in range(SLICE_RAYS)] if "s" in parts
                      else [(i + 0.5) / cols])
            room, far = math.inf, True
            # the axis is the ZONE's, by its center: one zone never mixes two
            mid = -renderer.FPV_FOV / 2 + renderer.FPV_FOV * (i + 0.5) / cols
            by_nose = abs(renderer.normalize_angle(w.view_angle() + mid - w.theta)) <= renderer.FPV_FOV / 2
            for t in places:
                rel = -renderer.FPV_FOV / 2 + renderer.FPV_FOV * t
                d = cast(w.layout, w.x, w.y, w.view_angle() + rel, solid=w.camera_level_cells)
                far = far and d >= renderer.FPV_MAX_DIST
                if "b" not in parts:
                    d -= renderer.FPV_STEP
                nose = renderer.normalize_angle(w.view_angle() + rel - w.theta)
                along = nose if by_nose else rel
                room = min(room, max(0.0, d * cell * (math.cos(along) if "p" in parts else 1.0) - zero))
            reading = floor01(room) if sensor is None else sensor.read_zone_cm(room)
            zones.append({"status": interface.ZONE_UNUSABLE, "distance_cm": None} if reading is None
                         else {"status": interface.ZONE_NO_TARGET, "distance_cm": None} if far
                         else {"status": interface.ZONE_RANGE, "distance_cm": reading})
        grid["zones"] = zones
        return grid

    def get_distance(self):
        w = self.world
        cell = self.sensor.cell_cm if self.sensor else mock_robot.DEFAULT_CELL_CM
        d = renderer.cast_ray_exact(w.layout, w.x, w.y, w.view_angle(), solid=w.camera_level_cells)
        if "f" in parts:
            free = max(0, min(CAP_CELLS, math.floor(
                d - max(mock_robot.ROBOT_HALF_CELL, half_cm(self) / cell) + 1e-9)))
            return round(free * cell, 1) if self.sensor is None else self.sensor.read(free)
        room = min(CAP_CELLS * cell, max(0.0, d * cell - half_cm(self)))
        if self.sensor is None:
            return floor01(room)
        return self.sensor.read(room / cell)

    if set(parts) & set("abp"):
        M.get_depth_grid = get_depth_grid
    if set(parts) & set("cf"):
        M.get_distance = get_distance
    return old_grid, old_distance


PARTS = os.environ.get("PICAR_3446", "")
if PARTS:
    install(PARTS)
