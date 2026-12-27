# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/honesty.py -- 3.369.A: the sensor and body knobs that make a
clutter run behave like the Rover, not like ground truth.

Each knob is a stated model until a recording measures it:
* camera range: a detection's range is a floor cast through a pitch error
  of N(0, `pitch_sigma_deg`) a frame (`sim.grid_world.CameraRangeError`,
  3.358.A's model and its 1.0 deg stand-in, until 3.357/3.363's gym frames
  measure it). Every object but the target: the target's range is
  perception's business (3.365).
* mislabels: the detector reports an object by the first of its
  catalogue `yoloe_as` labels ("nothing" keeps its own name, which no
  hazard class matches). Never the target, which the find must still name.
* objects under the lidar's plane: always on, by the catalogue heights the
  world is drawn with (`GridWorld.low_cells`).
* turn shortfall: the body turns `turn_shortfall` of what its wheels count
  (the Rover turns about 0.45 while `track_scrub` is 1.0; 3.369's text).
* dropped commands: a command period lost with probability `drop_p`
  (`sim.grid_world.CommandDrop`); 2 % is a stand-in, nothing has measured it.
  Harsher than it says today: one lost period ends the whole verb it falls
  in (a known fault, 3.369.J).
"""

import math
from dataclasses import asdict, dataclass

from sim.clutter.catalogue import CATALOGUE


@dataclass(frozen=True)
class Honesty:
    pitch_sigma_deg: float = 1.0
    mislabels: bool = True
    turn_shortfall: float = 0.45
    drop_p: float = 0.02
    drop_period_s: float = 0.05

    def __post_init__(self):
        if not (math.isfinite(self.turn_shortfall) and 0.0 < self.turn_shortfall <= 1.0):
            raise ValueError(f"turn_shortfall is in (0, 1]; got {self.turn_shortfall!r}")

    def to_dict(self) -> dict:
        return asdict(self)

    def apply(self, world, layout, seed: int = 0):
        """Turn the knobs on `world` (drawn from `layout`); returns it."""
        from sim.grid_world import CameraRangeError, CommandDrop
        target = layout.target.name
        names = {p.name: p.kind for p in layout.objects}
        if self.mislabels:
            world.detect_as = {name: CATALOGUE[kind].yoloe_as[0] for name, kind in names.items()
                               if CATALOGUE[kind].yoloe_as[0] != "nothing"
                               and CATALOGUE[kind].yoloe_as[0] != name and name != target}
        if self.pitch_sigma_deg is not None:
            world.camera_range_error = CameraRangeError(
                [n for n in names if n != target], pitch_sigma_deg=self.pitch_sigma_deg, seed=seed)
        world.turn_shortfall = float(self.turn_shortfall)
        if self.drop_p:
            world.command_drop = CommandDrop(self.drop_p, self.drop_period_s, seed=seed)
        return world


# Every knob off: the world's ground truth, as before 3.369.
OFF = Honesty(pitch_sigma_deg=None, mislabels=False, turn_shortfall=1.0, drop_p=0.0)
ON = Honesty()
