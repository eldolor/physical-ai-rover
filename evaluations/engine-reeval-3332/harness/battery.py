# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (sensor layer, 3.339.A): E8's pack under motor load.

3.332's E8: "the engine gives each wheel's torque and speed every step. Our
pack model in the fake board turns them into `v`." Thresholds, judged once
on this layer and recorded per engine: "(a) cruising, the sag is 0.5-0.6 V
at 11.1-11.8 V; (b) a dip at motor start, swept from 0.5 to 2.5 V deep and
20 to 200 ms long (`[PLACEHOLDER]` until v4's D0b measures it); (c)
bit-repeatable with the dip seeded."

    pack = battery.Pack(P, seed, dip=None)   # dip: None (off), True (seeded from the
                                             #   ranges), or {"v": V, "ms": ms}
    pack.on_step(sim)                        # after every sim.step(1)
    pack.v                                   # V: what the fake board reports now

**The model.** The fake board's pack, `sim.battery.SimBattery` (3.137;
used by `sim/fake_esp32.py`), on sim time: its reading, and its sag at
motor start as the dip (`sag_v`, `sag_s`), which it opens when the wheels
start turning and holds while they turn. On top, the load's drop through
the pack's internal resistance (`sensors.battery.r_internal`):

    v = SimBattery.read(t) - r_internal * I,
    I = I_board + sum over driven wheels |tau| / K_T

* `K_T` (N m per A at the wheel) is the motor's stall torque over its stall
  current, the Rover's gear motor (docs/hardware/HARDWARE-BOM.md: "stall 4A,
  stall torque 10 kg.cm", `[V]`): a DC motor's current is proportional to
  its torque. A1's and R1's torque is the servo's applied torque
  (`wheels()["torque"]`), so a wheel holding against a block draws as much
  as it pushes.
* `I_BOARD` is the Jetson's 15 W budget (the board is kept at 15 W,
  CLAUDE.md 3a) at the pack's cruise voltage; the motors' no-load current
  is not known and is left out.

Both are judgement from the repo's records, not measurements of this
Rover's pack, and are kept here, not in params.json (the harness's file
holds the pack's own numbers). The pack starts at the middle of
`v_cruise`. (a) is judged on the sag `v_rest - v` while cruising (the
Jetson draws at rest too, so the sag is the motors'); with no motor no-load
current and little torque on a flat floor, (a) is expected to read low:
recorded, not tuned.
"""

from __future__ import annotations

import math
import sys

import numpy as np

import common as C

if str(C.ROOT) not in sys.path:
    sys.path.append(str(C.ROOT))
from sim.battery import SimBattery  # noqa: E402  (the fake board's pack)

KG_CM = 9.80665 / 100.0             # N m per kg.cm
K_T = 10.0 * KG_CM / 4.0            # N m / A at the wheel: stall torque / stall current
JETSON_W = 15.0                     # W: the board's power mode
TURNING_RAD_S = 0.05                # a wheel faster than this is turning (2 mm/s at the rim)


class Pack:
    def __init__(self, P: dict, seed: int = 0, dip=None, v0: float | None = None):
        b = P["sensors"]["battery"]
        self.P, self.seed = P, int(seed)
        self.r = float(b["r_internal"])
        self.v0 = float(np.mean(b["v_cruise"])) if v0 is None else float(v0)
        self.i_board = JETSON_W / self.v0
        self.dip = self._dip(dip, b)
        self.t = 0.0
        sag_v, sag_s = (self.dip["v"], self.dip["ms"] / 1000.0) if self.dip else (0.0, 1.0)
        self.batt = SimBattery(v0=self.v0, drain_v_per_s=0.0, refresh_s=0.0, sag_v=sag_v,
                               sag_s=sag_s, clock=lambda: self.t)
        self.v = self.v_rest = self.batt.read(0.0) - self.r * self.i_board
        self.current = self.i_board
        self.trace: list = []

    def _dip(self, dip, b):
        if dip is None or dip is False:
            return None
        if dip is True:
            r = np.random.default_rng([self.seed, 8])
            return {"v": float(r.uniform(*b["dip_v"])), "ms": float(r.uniform(*b["dip_ms"]))}
        return {"v": float(dip["v"]), "ms": float(dip["ms"])}

    def on_step(self, sim) -> float:
        self.t = float(sim.time)
        wh = sim.wheels()
        turning = any(abs(w["speed"]) > TURNING_RAD_S for w in wh.values() if w["driven"])
        self.batt.driving(turning, self.t)
        i_motor = sum(abs(float(w["torque"])) for w in wh.values() if w["driven"]) / K_T
        self.current = self.i_board + i_motor
        self.v = self.batt.read(self.t) - self.r * self.current
        self.trace.append((self.t, self.v, self.current))
        return self.v

    def summary(self, cruise_from: float = 1.0) -> dict:
        """E8's record over the trace: the cruise sag (the median v after
        `cruise_from` s against v at rest), the deepest dip and its length
        below the cruise level less 0.1 V."""
        if not self.trace:
            return {}
        t, v, i = (np.array(x) for x in zip(*self.trace))
        cruise = v[t >= cruise_from]
        v_cruise = float(np.median(cruise)) if cruise.size else float("nan")
        low = v < v_cruise - 0.1
        dip_s = float(np.sum(np.diff(t, prepend=t[0])[low])) if low.any() else 0.0
        b = self.P["sensors"]["battery"]
        sag = self.v_rest - v_cruise          # the motors' load: the board draws at rest too
        return {"v0": self.v0, "v_rest": self.v_rest, "v_cruise": v_cruise,
                "sag_v": float(sag),
                "min_v": float(v.min()), "dip": self.dip, "dip_depth_v": float(v_cruise - v.min()),
                "dip_s": dip_s, "i_cruise_a": float(np.median(i[t >= cruise_from])) if cruise.size else None,
                "a_pass": bool(0.5 <= sag <= 0.6 and b["v_cruise"][0] <= v_cruise <= b["v_cruise"][1])
                if math.isfinite(sag) else False}
