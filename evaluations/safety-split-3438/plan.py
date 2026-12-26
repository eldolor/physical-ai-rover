# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438: the cut, as data. Which module each top-level name of the base's
`robot/safety.py` ends in. A name not listed stays in `robot/safety.py`."""

GEOMETRY = "robot/safety_geometry.py"
HOLD = "robot/safety_hold.py"
CONTROLLER = "robot/safety.py"

MOVES = {
    GEOMETRY: (
        "CORRIDOR_SIDE_MARGIN_CM", "SELF_BOX_EDGE_MIN_CM",
        "PIVOT_MARGIN_CM", "PIVOT_AGE_SAMPLES", "PIVOT_NEAR_CM", "PIVOT_FILTER_SLACK_CM",
        "PATH_REFERENCE_CM", "Geometry", "_NOMINAL_GEOMETRY", "PATH_FRACTION",
        "_WIDE_GRID_COLS", "_warned_missing_fov", "_zone_bearings_deg", "path_zone_indices",
        "_corridor_room", "_corridor_rooms", "_ScanPoints", "_PivotRows",
        "_parse_self_box", "_self_box_inside", "self_box",
    ),
    HOLD: (
        "BAND_HOLD_ENV", "BAND_HOLD_NEAR_CM", "BAND_HOLD_TOL_CM", "BAND_HOLD_CM",
        "BAND_HOLD_SLACK_CM", "BAND_HOLD_EVIDENCE_CM", "BAND_HOLD_EVIDENCE_TOL_CM",
        "BAND_HOLD_ABSENT_MIN", "BAND_HOLD_LIDAR_TOL_CM", "BAND_HOLD_LIDAR_HALF_DEG",
        "BAND_HOLD_LIDAR_MIN_RETURNS", "BAND_HOLD_PENDING_CM", "BAND_HOLD_TURN_DEG",
        "BAND_HOLD_BACK_CM", "BAND_HOLD_SCAN_RANGE_M", "BAND_HOLD_MERGE_CM",
        "BAND_HOLD_MERGE_DEG", "BAND_HOLD_MAX_FRAMES", "BAND_HOLD_MAX_READINGS",
        "BAND_HOLD_LOG_S", "BAND_HOLD_STALE_CM", "band_hold_setting", "_HoldFrame", "_BandHold",
    ),
}
WHERE = {name: path for path, names in MOVES.items() for name in names}
# Defined again in each module that logs: the same object, `getLogger("safety")`.
REPEATED = ("logger",)
