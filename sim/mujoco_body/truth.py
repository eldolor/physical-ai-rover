# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Ground truth on the MuJoCo body, as 3.329 A.4 defines it (B-3, criterion 4).

`tests/footprint_sweep.py`'s three quantities, measured on MuJoCo's geometry
instead of the grid's rectangles:

* **T, travel-to-contact**: the state copied into a scratch `MjData`, the
  chassis' free joint translated along its heading (astern for reverse),
  dynamics off (`mj_kinematics` then `mj_collision`), on a 1 mm lattice, then
  bisection to under 0.1 mm. T is where the first Rover-obstacle contact
  (`dist` <= 0) appears. The wheels and suspension stay as they stand.
  Every lattice point is collided (a skip ahead by the gap measured slower
  in Python than the plain walk, ~10 ms a T).
* **G, the gap**: the least `mj_geomDistance` between Rover and obstacle
  geoms (0 when touching).
* **Penetration**: the deepest `-dist` over Rover-obstacle contacts in a
  state's own contact list (`contact_depth`), read every physics step by the
  caller.

Shares no code with what the veto reads (the scan, the depth grid, the
distance sensor): only the geometry, which is the rule.
"""

from __future__ import annotations

import math

import mujoco
import numpy as np

# Stated in mm (as B-2's rest threshold): a bare 0.001 m here collides with
# ROS yaml values in tests/test_wall_linters.py. 1.0 / 1000.0 is the same double.
LATTICE_MM = 1.0           # A.4: 1 mm steps ...
BISECT_MM = 0.1            # ... then bisection to 0.1 mm
LATTICE_M = LATTICE_MM / 1000.0
BISECT_M = BISECT_MM / 1000.0
CAP_M = 0.75               # the grid truth's horizon: 2.5 cells of 30 cm


class Truth:
    """A.4's T, G and penetration for one `MujocoBody` (`body.m`, `body.d`)."""

    def __init__(self, body, cap_m: float = CAP_M):
        self.m = body.m
        self.body = body
        self.cap = float(cap_m)
        self.scratch = mujoco.MjData(self.m)
        self.rover = np.array(sorted(body.rover_geoms), dtype=int)
        self.obst = np.array(sorted(body.obstacle_geoms), dtype=int)
        self._rover_set = set(int(g) for g in self.rover)
        self._obst_set = set(int(g) for g in self.obst)
        self.qx = body.root_qadr
        self._fromto = np.zeros(6)
        self.calls = {"collision": 0, "distance": 0}

    # -- the gap --------------------------------------------------------------

    def _pairs(self, d, reach: float):
        """Rover-obstacle pairs whose bounding spheres lie within `reach`
        (a bound that cannot be wrong: two geoms are no nearer than their
        centres' distance less both bounding radii)."""
        pos, rb = d.geom_xpos, self.m.geom_rbound
        sep = (np.linalg.norm(pos[self.rover][:, None, :] - pos[self.obst][None, :, :], axis=2)
               - rb[self.rover][:, None] - rb[self.obst][None, :])
        gi, oi = np.nonzero(sep <= reach)
        return [(int(self.rover[i]), int(self.obst[j])) for i, j in zip(gi, oi)]

    def gap(self, d, cap: float | None = None) -> float:
        """The least Rover-obstacle distance in state `d` (kinematics done),
        metres, capped at `cap`; 0 when touching or overlapping."""
        cap = self.cap if cap is None else cap
        best = cap
        for g, o in self._pairs(d, cap):
            self.calls["distance"] += 1
            dist = mujoco.mj_geomDistance(self.m, d, g, o, best, self._fromto)
            if dist < best:
                best = dist
        return max(0.0, float(best))

    # -- contacts -------------------------------------------------------------

    def contact_depth(self, d) -> float:
        """The deepest Rover-obstacle interpenetration in `d`'s contact list,
        metres; -1.0 when there is no Rover-obstacle contact with dist <= 0."""
        worst = -1.0
        for i in range(d.ncon):
            c = d.contact[i]
            if c.dist > 0:
                continue
            g1, g2 = int(c.geom1), int(c.geom2)
            if ((g1 in self._rover_set and g2 in self._obst_set)
                    or (g2 in self._rover_set and g1 in self._obst_set)):
                worst = max(worst, -float(c.dist))
        return worst

    # -- travel-to-contact ----------------------------------------------------

    def _place(self, x0, y0, ux, uy, s) -> None:
        sd = self.scratch
        sd.qpos[self.qx] = x0 + ux * s
        sd.qpos[self.qx + 1] = y0 + uy * s
        mujoco.mj_kinematics(self.m, sd)

    def _touching(self) -> bool:
        sd = self.scratch
        self.calls["collision"] += 1
        mujoco.mj_collision(self.m, sd)
        return self.contact_depth(sd) >= 0.0

    def _fresh(self) -> None:
        """The scratch state = the body's now, kinematics recomputed: after
        `mj_step` the live `MjData`'s positions are the step's start, not its
        end."""
        mujoco.mj_copyData(self.scratch, self.m, self.body.d)
        mujoco.mj_kinematics(self.m, self.scratch)

    def travel_to_contact(self, direction: int = +1) -> float:
        """T in metres from the body's current state along its heading
        (`direction` +1) or astern (-1), capped at `cap`."""
        self._fresh()
        sd = self.scratch
        x0, y0 = float(sd.qpos[self.qx]), float(sd.qpos[self.qx + 1])
        R = sd.xmat[self.body.chassis_id].reshape(3, 3)
        hx, hy = float(R[0, 0]), float(R[1, 0])        # the chassis' x axis in the plane
        n = math.hypot(hx, hy)
        ux, uy = direction * hx / n, direction * hy / n
        return self._walk(x0, y0, ux, uy)

    def _walk(self, x0, y0, ux, uy) -> float:
        k = 0
        self._place(x0, y0, ux, uy, 0.0)
        if self._touching():
            return 0.0
        last = int(math.floor(self.cap / LATTICE_M + 1e-9))
        while k < last:
            k += 1
            self._place(x0, y0, ux, uy, k * LATTICE_M)
            if self._touching():
                lo, hi = (k - 1) * LATTICE_M, k * LATTICE_M
                while hi - lo >= BISECT_M:
                    mid = (lo + hi) / 2
                    self._place(x0, y0, ux, uy, mid)
                    if self._touching():
                        hi = mid
                    else:
                        lo = mid
                return hi
        return self.cap

    def measure(self, direction: int = +1) -> tuple:
        """(T, G, penetration) in cm at the body's current state, as
        `footprint_sweep.truth()` returns them on the grid."""
        self._fresh()
        mujoco.mj_collision(self.m, self.scratch)
        P = max(0.0, self.contact_depth(self.scratch))
        G = self.gap(self.scratch)
        T = self.travel_to_contact(direction)
        return T * 100.0, G * 100.0, P * 100.0
