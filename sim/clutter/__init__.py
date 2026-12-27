# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""sim/clutter -- 3.369.A: floors of many low things, drawn from a catalogue,
each layout checked solvable for the Rover's exact footprint
(`docs/plans/ros-alignment/3.369-clutter-threader.md`).

* `catalogue`: the floor objects and what each sensor sees of them.
* `layout`: the seeded generator, its tiers, 3.358's gym course as one
  layout, and the drawing of a layout into the grid world.
* `planner`: the exact-footprint solvability check and shortest path.
* `honesty`: the sensor and body knobs a run turns on.
* `metrics`: what a run is judged by.
"""
