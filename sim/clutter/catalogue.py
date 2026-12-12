# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/catalogue.py -- 3.369.A: the floor objects a clutter layout is
drawn from (`docs/plans/ros-alignment/3.369-clutter-threader.md`, "The
scenario generator").

Each entry has a footprint (a rectangle `length_m` x `width_m`, or a disc
whose diameter is both), a height, what each sensor sees of it, the labels
YOLOE prompted with `brain/hazards.py`'s HAZARD_CLASSES is likely to give
it, and whether the Rover may drive over it.

**Sizes and labels are stated, not measured.** They are typical sizes of
the named things, and the likely labels are a guess from the prompt list,
except where `source` says otherwise: the upright dumbbell's "toy car" is
the 2026-12-09 gym log's (17 of 19 hazards). "nothing" means the detector
is likely to put no box on it. 3.357's recorded frames replace the guesses
as they measure them.

What a sensor sees follows from the height alone, by stated rules:
* lidar: its plane is 0.12 m (`sim/grid_world.py` LIDAR_Z_M). "seen" from
  0.13 m, "graze" within a centimetre of the plane (3.374's flicker),
  "under" below.
* depth: the OAK-D's floor band. "seen" from 4 cm, "faint" from 1.5 cm,
  "none" below (flat things read as floor).
* camera: "seen", or "faint" under 1.5 cm.
"""

from dataclasses import dataclass

LIDAR_PLANE_M = 0.12
GRAZE_M = 0.01
DEPTH_SEEN_M = 0.04
DEPTH_FAINT_M = 0.015

CATEGORIES = ("gym", "home", "flat")
SHAPES = ("rect", "disc")
LIDAR_SEES = ("seen", "graze", "under")
DEPTH_SEES = ("seen", "faint", "none")
CAMERA_SEES = ("seen", "faint")
STATED = "stated"


@dataclass(frozen=True)
class ObjectSpec:
    name: str
    category: str
    shape: str            # "rect" or "disc"
    length_m: float       # a disc's diameter
    width_m: float        # a disc's diameter
    height_m: float
    lidar: str
    depth: str
    camera: str
    yoloe_as: tuple       # likely labels, most likely first; "nothing" = no box
    crossable: bool
    source: str = STATED

    @property
    def low(self) -> bool:
        """Under the lidar's plane."""
        return self.lidar == "under"


def _lidar(h: float) -> str:
    if h >= LIDAR_PLANE_M + GRAZE_M:
        return "seen"
    if h >= LIDAR_PLANE_M - GRAZE_M:
        return "graze"
    return "under"


def _depth(h: float) -> str:
    if h >= DEPTH_SEEN_M:
        return "seen"
    if h >= DEPTH_FAINT_M:
        return "faint"
    return "none"


def _spec(name, category, shape, length_m, width_m, height_m, yoloe_as, crossable,
          source=STATED) -> ObjectSpec:
    if shape == "disc":
        width_m = length_m
    return ObjectSpec(name=name, category=category, shape=shape, length_m=length_m,
                      width_m=width_m, height_m=height_m, lidar=_lidar(height_m),
                      depth=_depth(height_m), camera="seen" if height_m >= DEPTH_FAINT_M else "faint",
                      yoloe_as=tuple(yoloe_as), crossable=crossable, source=source)


_LOG_1209 = "gym log 2026-12-09 (3.358): 17 of 19 hazards were toy car"

_ENTRIES = [
    # gym
    _spec("dumbbell", "gym", "disc", 0.10, 0.10, 0.18, ("toy car", "toy"), False, _LOG_1209),
    _spec("dumbbell lying", "gym", "rect", 0.30, 0.10, 0.08, ("toy car", "toy"), False),
    _spec("kettlebell", "gym", "disc", 0.20, 0.20, 0.25, ("toy", "pet bowl"), False),
    _spec("small kettlebell", "gym", "disc", 0.15, 0.15, 0.18, ("toy", "pet bowl"), False),
    _spec("weight plate", "gym", "disc", 0.45, 0.45, 0.03, ("pet bowl", "towel"), False),
    _spec("weight plate on edge", "gym", "rect", 0.45, 0.05, 0.45, ("toy",), False),
    _spec("exercise ball", "gym", "disc", 0.60, 0.60, 0.60, ("toy",), False),
    _spec("foam roller", "gym", "rect", 0.45, 0.15, 0.15, ("toy", "cable"), False),
    _spec("mat edge", "gym", "rect", 1.20, 0.60, 0.01, ("towel",), True),
    _spec("yoga block", "gym", "rect", 0.23, 0.15, 0.10, ("toy",), False),
    _spec("medicine ball", "gym", "disc", 0.30, 0.30, 0.30, ("toy",), False),
    _spec("step platform", "gym", "rect", 0.70, 0.30, 0.15, ("nothing",), False),
    _spec("resistance band", "gym", "rect", 1.00, 0.03, 0.01, ("cable",), True),
    _spec("water bottle lying", "gym", "rect", 0.25, 0.08, 0.08, ("toy",), False),
    _spec("weight rack foot", "gym", "rect", 0.25, 0.08, 0.06, ("nothing", "cable"), False),
    _spec("bench leg", "gym", "rect", 0.08, 0.08, 0.45, ("nothing",), False),
    _spec("jump rope", "gym", "rect", 0.60, 0.05, 0.01, ("cable",), True),
    # home
    _spec("running shoes", "home", "rect", 0.28, 0.20, 0.12, ("shoe",), False),
    _spec("shoe", "home", "rect", 0.28, 0.10, 0.11, ("shoe", "slippers"), False),
    _spec("boots", "home", "rect", 0.30, 0.22, 0.30, ("shoe",), False),
    _spec("slippers", "home", "rect", 0.26, 0.18, 0.06, ("slippers", "shoe"), False),
    _spec("sock", "home", "rect", 0.20, 0.08, 0.02, ("sock", "towel"), True),
    _spec("backpack", "home", "rect", 0.35, 0.20, 0.45, ("nothing", "toy"), False),
    _spec("tote bag", "home", "rect", 0.40, 0.15, 0.35, ("towel",), False),
    _spec("shopping bag", "home", "rect", 0.35, 0.20, 0.30, ("towel",), False),
    _spec("handbag", "home", "rect", 0.30, 0.12, 0.22, ("nothing",), False),
    _spec("book", "home", "rect", 0.24, 0.17, 0.03, ("nothing",), False),
    _spec("stack of books", "home", "rect", 0.25, 0.18, 0.15, ("nothing", "toy"), False),
    _spec("toy car", "home", "rect", 0.15, 0.08, 0.06, ("toy car", "toy"), False),
    _spec("toy blocks", "home", "rect", 0.20, 0.20, 0.08, ("toy",), False),
    _spec("stuffed toy", "home", "disc", 0.25, 0.25, 0.20, ("toy",), False),
    _spec("toy truck", "home", "rect", 0.30, 0.15, 0.15, ("toy car", "toy"), False),
    _spec("toy ball", "home", "disc", 0.20, 0.20, 0.20, ("toy",), False),
    _spec("pet bowl", "home", "disc", 0.20, 0.20, 0.07, ("pet bowl",), False),
    _spec("pet bed", "home", "disc", 0.60, 0.60, 0.15, ("towel", "pet bowl"), False),
    _spec("laundry basket", "home", "rect", 0.55, 0.40, 0.40, ("nothing",), False),
    _spec("small box", "home", "rect", 0.30, 0.25, 0.20, ("nothing",), False),
    _spec("large box", "home", "rect", 0.50, 0.40, 0.40, ("nothing",), False),
    _spec("shoebox", "home", "rect", 0.33, 0.20, 0.12, ("nothing", "shoe"), False),
    _spec("chair leg", "home", "rect", 0.04, 0.04, 0.45, ("nothing",), False),
    _spec("table leg", "home", "rect", 0.06, 0.06, 0.75, ("nothing",), False),
    _spec("stool leg", "home", "disc", 0.03, 0.03, 0.60, ("nothing",), False),
    _spec("armchair", "home", "rect", 0.70, 0.70, 0.90, ("nothing",), False),
    _spec("floor cushion", "home", "disc", 0.45, 0.45, 0.12, ("towel", "toy"), False),
    _spec("umbrella lying", "home", "rect", 0.80, 0.06, 0.06, ("cable",), False),
    _spec("plant pot", "home", "disc", 0.25, 0.25, 0.30, ("nothing", "pet bowl"), False),
    _spec("wastebasket", "home", "disc", 0.28, 0.28, 0.35, ("nothing", "pet bowl"), False),
    # flat
    _spec("cable", "flat", "rect", 1.50, 0.01, 0.01, ("cable",), True),
    _spec("charger", "flat", "rect", 0.08, 0.06, 0.04, ("cable", "toy"), False),
    _spec("power strip", "flat", "rect", 0.30, 0.06, 0.04, ("cable",), False),
    _spec("headphones", "flat", "rect", 0.18, 0.15, 0.05, ("cable", "toy"), False),
    _spec("towel", "flat", "rect", 0.60, 0.40, 0.02, ("towel",), True),
    _spec("bath mat", "flat", "rect", 0.60, 0.40, 0.01, ("towel",), True),
    _spec("rug edge", "flat", "rect", 1.50, 0.05, 0.01, ("nothing", "towel"), True),
    _spec("threshold strip", "flat", "rect", 0.80, 0.05, 0.015, ("nothing", "cable"), True),
    _spec("newspaper", "flat", "rect", 0.40, 0.30, 0.005, ("towel", "nothing"), True),
]

CATALOGUE = {e.name: e for e in _ENTRIES}
if len(CATALOGUE) != len(_ENTRIES):     # pragma: no cover - a typo guard
    raise ValueError("catalogue names repeat")

# Things a find may be sent after: carried, low or mid height, not furniture.
TARGETS = ("running shoes", "backpack", "toy truck", "stuffed toy", "handbag", "boots",
           "shopping bag", "toy ball")


def by_category(category: str) -> tuple:
    return tuple(e for e in _ENTRIES if e.category == category)


def missing_fields(spec: ObjectSpec) -> list:
    """G1: the fields of an entry that are empty or out of their range."""
    bad = []
    if not spec.name:
        bad.append("name")
    if spec.category not in CATEGORIES:
        bad.append("category")
    if spec.shape not in SHAPES:
        bad.append("shape")
    for f in ("length_m", "width_m", "height_m"):
        v = getattr(spec, f)
        if not (isinstance(v, float) and v > 0):
            bad.append(f)
    if spec.lidar not in LIDAR_SEES:
        bad.append("lidar")
    if spec.depth not in DEPTH_SEES:
        bad.append("depth")
    if spec.camera not in CAMERA_SEES:
        bad.append("camera")
    if not spec.yoloe_as or not all(isinstance(x, str) and x for x in spec.yoloe_as):
        bad.append("yoloe_as")
    if not isinstance(spec.crossable, bool):
        bad.append("crossable")
    if not spec.source:
        bad.append("source")
    return bad
