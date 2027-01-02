---
kind: engineering
domain: safety
status: current
verified: 2026-12-01
parent: docs/safety/ARCHITECTURE.md
---

# Safety -- engineering

How the safety layer, driver arbitration and the watchdog are built today.
The rules and why they are shaped that way are in the
[architecture spec](../../safety/ARCHITECTURE.md). This document is true only
until the implementation changes, and is updated in the same commit that
changes it.

## Implementation

| Where | What |
|---|---|
| `robot/safety.py` | `SafetyController`: every clearance judgement, the wheel-command vet, the guarded-verb runner and the settle pass. Since 3.438 the geometry and the band hold are in the two files below, and every name of theirs is re-exported here (`robot.safety.X`). `Geometry` (3.278, Y8): the numbers a controller judges by -- footprint, lidar offset, cone width, chassis cap, verb step and what derives from them -- from its own robot's description (`SafetyController.body`: `describe()`, read on first use and kept; the brain's controller reads the robot server's `GET /body` through `RemoteRobot`; `body=` names one). The module functions take a `Geometry` and default to the nominal Rover's only for the frozen references (`tests/test_layering.py` checks every live call passes one). `SafetyViolation`, `scan_points_cm()`, `verb_speed_m_s()`, `CREEP_M_S` and `CREEP_MARGIN_CM` are defined in `robot/motion.py` (3.270 / Y6; the creep pair since Y8) and re-exported here (one object, not a copy): brain/ and control/ import them from `robot.motion`, and only `brain/agent.py` names `robot.safety` for `SafetyController` (D-7) |
| `robot/safety_geometry.py` | 3.438: `Geometry`, the path cone (`path_zone_indices()`), the corridor (`_corridor_room()`, `_corridor_rooms()`), a scan's points (`_ScanPoints`), the pivot rows (`_PivotRows`), `self_box()`, and their constants. Imports neither `robot.safety` nor the hold |
| `robot/safety_hold.py` | 3.438: `_BandHold` and its constants (The band hold, below). Imports neither `robot.safety` nor the geometry. **A test that replaces a name of either file sets it on that file:** a re-export is a second binding, and setting `robot.safety.X` does not reach a function here (`tests/test_safety_split_3438.py` refuses it). A name the controller reads too (`CORRIDOR_SIDE_MARGIN_CM`, `PIVOT_MARGIN_CM`, `PIVOT_NEAR_CM`, `BAND_HOLD_NEAR_CM`, `_ScanPoints`, `_BandHold`, `_zone_bearings_deg()`, `_parse_self_box()`, `_self_box_inside()`) is set on both files, or the two judge by different numbers, and the test's `ALLOWED` names the file that does it |
| `robot/motion.py` | The safety layer's shared vocabulary (3.270 / Y6): the veto exception, the scan-to-body-frame conversion, a verb's speed in m/s, and the two numbers those need |
| `robot/interface.py` | The rank table `DRIVER_PRIORITY`, `driver_priority()` (unknown names rank as manual), `Preempted`, and `carry_out_verb()`, the loop `run_verb()` supplies a limit to |
| `robot/server.py`, inside `create_app()` | `authority_holder()`, `arbitrate()`, `refuse()`, `goal_in_progress()`, `ros_up()`, `watchdog_loop()`, `wheel_loop()`, and the `motion_lock` that serialises everything that moves the robot. Under ROS drive, a second `SafetyController` (`fallback_safety`) runs over the wrapped body |
| `robot/battery_ladder.py` | 3.137: `BatteryLadder`, the battery ladder's rules (pure, no I/O): two distinct samples per level, the read at rest, Reserve's timer |
| `robot/server.py`, inside `create_app()`, 3.137 | `battery_poll()`, `enter_reserve()`, `battery_refusal()`, `power_off()`, `battery_loop()`; `battery_settings()` at module level |
| `control/remote_robot.py` | Maps refusal reasons to `Preempted` / `StoppedByPerson` / `AutonomyLapsed` / `BatteryReserve` / `RobotTransportError` / `SafetyViolation` |
| `brain/agent.py` | The brain's own `SafetyController` (an early out; the server's is authoritative). Its `min_distance_cm` comes from the `brain:` block |
| `tests/footprint_sweep.py`, `tests/verb_sweep.py`, `tests/ros_verb_sweep.py` | Ground-truth instruments: the URDF rectangle against the house's occupied cells, sharing no geometry code with `robot/safety.py` |
| `tests/body_conformance.py` | 3.294 (Y9): footprint_sweep's sweep and pivots per body. The controller judges by the body's description (`SafetyController(body=description)`); the simulator collides, and the truth is measured against, the body's TRUE outer size, written apart from it (`GridWorld.set_outline`). Bodies, with no registry (D-1): the Rover (`bodies/rover/`, truth footprint_sweep's URDF outline) and every `tests/fixtures/bodies/<name>/` (`body.yaml` + `truth.yaml` with `expect: pass|fail`). Imports footprint_sweep's primitives and bars unchanged; for the Rover its runs equal `fs.run()`/`fs.pivot_run()`. A test body may vary its footprint only (another drive or lidar is refused: the sim could not honour it) |

### What each motion is vetted against

| Motion | Path | Check |
|---|---|---|
| `/action` FORWARD | `check_and_execute()` | Refused outright (`ahead_not_observed`) on a body with wheels and no usable scan (3.144). Pre-check `forward_clearance() < required_clearance_cm(v, creep)` raises, where `v` is the verb's `speed` as m/s (`verb_speed_m_s()`). Then, if the body has a `verb_plan()`, `run_verb()` re-vets every 50 ms period with look-ahead against the same bar |
| `/action` REVERSE | same | `reverse_clearance()`, then `run_verb()`. Refused outright (`astern_not_observed`) on a body with wheels and no usable scan |
| `/action` LEFT / RIGHT | same | No pre-check. `run_verb()` limits each step with `pivot_scale()` (only on bodies with a plan). With no usable scan: refused when the body `scan_expected()` (3.274), never limited when it expects none |
| `/action` LOOK_* (LOOK_STEP: `angle` the signed step, required -- a 422 without it, never the turn's default 90; 3.220.B; TILT_STEP the same, up positive, 3.220.C) / STOP | `_dispatch()` | None: camera-only (`CAMERA_ONLY` in `robot/server.py`), no wheel moves |
| `POST /wheels` (direct drive) | `vet_wheel_velocity()` on receipt, then every `wheel_loop()` tick | Forward/reverse look-ahead and clamp; rotation scaled by `pivot_scale()`. While the body's wheel state is unusable it passes a command through only when the body says `awaiting_feedback` (it has wheels and refuses motion itself: `HardwareRobot`, `no_feedback`, 3.34); a body with no wheel state at all has a non-zero command refused (`WheelFeedbackLost`), the route commands zero and answers `no_feedback` (`unsupported` when the body has no motors) (3.265), so no new command reaches a body's wheels unvetted. A standing command on a body whose wheel state turns unusable mid-motion is not re-vetted (Known gaps). A tick reads `stop_count` before the command and skips its write, or zeroes after it, if a `/stop` (which never takes `motion_lock`) landed in between (3.76 A2) |
| ROS drive: verbs | `check_and_execute()` -> `RosDriveRobot` (no plan) | The pre-check, then the actuator's `/wheels` posts are vetted on receipt and every tick. `_refuse_if_nothing_achieved()` turns a verb that covered under 1 cm / 0.5 deg into a `SafetyViolation`, except one `RosDriveRobot` marks `superseded` (cut off by a newer verb or a stop, 3.76 T1): `/action` answers that one `preempted` when another driver now holds the robot, else as done |
| ROS drive, ROS down: a person's verbs | `fallback_safety.check_and_execute()` on the wrapped body | Exactly direct drive's path |

### Clearance sources

Each clearance method returns `(cm or None, source)`. `None` means nothing
within range, never "unknown".

| Method | Sources | Meaning |
|---|---|---|
| `path_clearance()` | `depth_grid_facing_away`, `depth_grid`, `depth_grid_no_target`, `scan_path`, `scan_path_no_target`, `distance_sensor` | The cone, tried in that order. A panned grid with no path zones left is no opinion (`None`); otherwise the nearest `ZONE_RANGE` in the path zones; otherwise, if any path zone answered, no target; otherwise, with a usable scan, its beams within `Geometry.path_half_angle_deg` of ahead minus `Geometry.lidar_to_front_bumper_cm` (3.42: without it a lidar-only car fell to the scalar's 0.0 and could never drive forward); otherwise the scalar `get_distance()`. Unusable zones are dropped. All values are bumper-relative (the grid's and the scalar's with `sensor_to_bumper_cm` subtracted, the scan's with the lidar's own offset; floored at 0) |
| `footprint_clearance(+1 / -1)` | `scan_footprint`, `scan_footprint_no_target`, `no_scan` | Returns in the body frame within half-width + 3 cm of the centre-line and beyond the leading edge: distance past the edge. A return inside the outline reads 0.0 |
| `rear_clearance()` | `scan_rear`, `scan_rear_no_target`, `no_rear_sensor` | Beams within `Geometry.path_half_angle_deg` of astern, minus `Geometry.lidar_to_rear_bumper_cm` |
| `floor_clearance(grid)` | `floor_band`, `floor_band_no_target`, `floor_band_unusable`, `no_floor_band` | 3.74. The depth grid's `floor` block (the depth camera's floor band: body-fixed, `origin_x_cm` ahead of `base_link`, `fov_deg`, `min_range_cm`, zones of `{status, distance_cm, bearing_deg?}`; fields in `RobotInterface.get_depth_grid()`). Each `ZONE_RANGE` zone is a point in the body frame -- range from the origin along the zone's `bearing_deg` (null or absent: its centre) -- judged by `_corridor_room()`, the one corridor rule the scan's `footprint_clearance()` uses too: ahead of the front edge within half-width + 3 cm, the room past the edge; beside the body only within the half-width (0.0). Inside the band's minimum range nothing is seen or carried (Known gaps). Unusable zones never compared. `no_floor_band` for a grid without the block or with no usable `fov_deg` (a real body without `ROBOT_DEPTH`, 3.222). `floor_band_unusable` (3.76 K1) when no zone could be read (blind is not clear) or the band itself cannot be: a field that does not parse, or zones that disagree with its `cols`; a malformed zone is skipped as unusable, never raised out of the check (a raise made every FORWARD a 400 and skipped the wheel loop's re-vet). 3.252.H: with the band hold on (`ROBOT_BAND_HOLD=1`; off by default) a zone in the corridor nearer than `BAND_HOLD_NEAR_CM` waits for the hold, and one it passes this frame binds at the blind edge plus 3 cm instead of its reading (The band hold, below). Every other zone binds as before |
| `forward_clearance()` | `ahead_not_observed` (0.0), `path_not_observed` (0.0), or the least of cone, corridor, floor band and drop; then aged (below); then the least of that, the stairs and (3.431) the blind-strip memory, which are not aged | The cone and the band read ONE depth grid, the corridor and the band ONE scan. `(0.0, "ahead_not_observed")` when the scan is missing or unusable **and** `_has_wheels()`, whatever the cone says (3.144, FMEA F9: the lidar stopped and the cone alone let the board drive 101-105 cm). Both directions ask one `_blind(scan)`. Otherwise `path_not_observed` when the grid faces away and there is no scan (a body without wheels); the band does not lift either |
| `reverse_clearance()` | `astern_not_observed` (0.0), `astern_occluded` (0.0, 3.218: a lidar self box is set -- the robot's own mast hides the rear -- and the body has no track to retrace), `retrace` (3.224: with a self box, the room back along the body's own recent track, `robot/retrace.py`'s `RetraceTrack.room_cm()`, since 3.248 the larger of that and `covered_room_cm()` (the floor the outline covered, below), never aged (it is not a scan); the nearer of it, the corridor astern with the self box's returns masked (`footprint_clearance(-1, mask_self_box=True)`, aged) and drop astern; when one of the others is nearer its source is tagged ` (retrace)`, and `vet_wheel_velocity()` caps a reverse whose source contains `retrace` at `RETRACE_V_M_S`), or the least of rear, corridor astern and drop astern, off one scan; then aged (below); in both branches the stairs and (3.431) the blind-strip memory astern join the least, not aged | `(0.0, "astern_not_observed")` when the scan is missing or unusable **and** `_has_wheels()` (the body's `get_wheel_state()` reports `usable: true`; a body without the method, or whose call raises, has none). Otherwise, with no scan, `(None, "no_rear_sensor")` and the reverse proceeds. The rule and its reasons: [architecture spec](../../safety/ARCHITECTURE.md), "A body that cannot see astern does not reverse" |
| `pivot_blocked(omega)` / `pivot_scale(omega)` | reason string or None / `(fraction, reason)` | A return whose distance to the rectangle would end under `PIVOT_MARGIN_CM` **and** shrink. Binary search to 1/64 of the turn rate. **No usable scan** (3.274, Y1C): a body whose `scan_expected()` is True (it carries a lidar, so the scan is out, not absent; `RobotInterface`'s default, and a duck-typed body without the method reads the same) has every non-zero turn refused, `turn {side} clamped: scan_unusable`, and `pivot_scale()` answers `(0.0, reason)` without searching; a body that expects none (`TeleopRobot`, `ReplayRobot`) keeps the pre-3.19 rule, never blocked. Zero is never refused. Turning away blind is refused too (the section's decision, on its progress number). Measured in 3.271 before it: a scan dropped mid-pivot touched on 518 of 600 runs; after it, 0 (`tests/blind_pivot_sweep.py`, `tests/test_blind_pivot_sweep.py`). **Aged rotation** (3.42): `_turn_since_scan()` is the turn the scan has missed -- the body's own answer (`turn_since_scan()`, `HardwareRobot` from its encoder heading history) or else yaw rate x `sensor_age_s()` -- and the check runs from `PIVOT_AGE_SAMPLES` + 1 rotations across that arc. Zero for a body whose readings have no age. **One set of rows for the search** (3.141): `pivot_scale()` builds a `_PivotRows` once -- the returns in the body frame across the aged arc, those within `PIVOT_NEAR_CM` of the chassis now, built in one numpy pass from the scan's exact body-frame points (3.141.E: `_ScanPoints`, below) -- and every pass of its search uses it, so `_turn_since_scan()` is read once per search. Each pass looks ahead in numpy as a filter only (`PIVOT_FILTER_SLACK_CM`); every row it passes is decided in scan order by the exact per-point expressions, so the first blocking return and its reason are the old loop's (`tests/pivot_reference.py`, `tests/test_pivot_3141.py`). Before, a turn clamped beside furniture cost ~22 ms on the board, on the wheel loop's event loop. **One conversion per scan** (3.141.E): `_ScanPoints.of(scan)` keeps the last scan's body-frame points (`scan_points_cm()`'s exact arithmetic, as read-only numpy arrays), keyed every call by the scan's angles, the body's lidar offset and its ranges (no identity shortcut: a scan changed in place gets new points), so the corridor, the turn guard and a tick's two vets (the wheel loop's and `/wheels`') convert a scan once. `footprint_clearance()` is `_corridor_rooms()`, `_corridor_room()`'s rule over every return in numpy (a test pins the two equal; `floor_clearance()` keeps the scalar one) -- a product, differences and comparisons, the same IEEE operations as Python's, so the same numbers (`tests/vet_reference.py`, `tests/test_vet_cost_3141.py`). On the board an unclamped vet's turn guard was 82.5% of its time (3.141.E0) |
| `drop_clearance(direction, grid)` | `drop_edge`, `drop_unseen`, `drop_unseen_astern`, `drop_unusable`, `drop_floor_seen`, `no_drop_sensor` | 3.159 (`robot/drop_guard.py`). The depth grid's `drop` block (`cols`, `fov_deg`, `pan_deg`, `origin_x_cm`, `near_cm`, `far_cm`, zones of `{status, distance_cm, kind: edge|thing}`: how far floor runs from the lens and what ended it) is folded into the robot's floor memory (`guard_for(robot)`: one per robot, a `WeakKeyDictionary`), then the swept corridor (half-width + 3 cm, sampled every 3 cm across and 2.5 cm along, out to `RUN_CM` 60) is followed ahead or astern. Memory: 5 cm cells, `floor`/`edge`/`thing`, in the body's dead-reckoned frame (wheel travel, odometry heading); seeded with a 30 cm disc at the first reading (the dock); the body's own outline is floor every update; an edge is sticky (nothing but an edge rewrites one); cells seen more than 3 m of travel ago are pruned once 4,000 are held. Per frame, floor first, then the ends (an edge or a thing), and two neighbouring columns' thing ends within 10 cm are joined into a line. When every corridor column sees floor at the MinZ ring, the band from the bumper to the ring (half a cell wider) is floor. **A zone's own reach** (3.222 amendment 7): a zone may carry `near_cm` / `far_cm` (the car's do; the simulator's do not and are judged by the block's as before); `no_target` is floor from its near to its far, `near_cm` None a column with no floor to see. A column is on the ring when its own near lies inside the corridor; the part of its ray inside the corridor it cannot see, from the block's near to its own near or the corridor's side, is blind range (the stereo's wedge): filled with the band when the ring passes if at most `WEDGE_CM` (20) long and the column saw a cell of floor past its own near (else nothing is filled there: something may stand in it), and the ring fails if longer, so a block that sees no floor never passes it. A ring column passes on a cell of floor past its own near (any before a thing). A `no_target` zone's `unseen_to_cm` (a run it saw unreturned) forgets remembered floor along that stretch, edges and things kept, before the frame's floor is marked: a lip that returns nothing is not a sticky edge, so floor once misread past it must not stay. In the search a thing excuses unseen floor on its line and every line outward of it on that side, and an unseen cell whose sightline from the lens crosses a thing is the thing's shadow; a remembered edge on any line is always the answer. An edge or an unseen cell returns its room past the front edge **less** `DROP_MARGIN_CM` (10 cm since 3.370, the user 2026-12-10; it was `min_distance_cm - CREEP_MARGIN_CM`, 17 cm at a 20 cm stop distance, and would have been 2 cm at 5). Each caller passes its own margin. `no_drop_sensor` until a block has been seen: a real body without `ROBOT_DEPTH` (3.222), every house without a `v` cell; `drop_unusable` (0 cm) once on with no pose (no usable wheels or odometry yet). Astern, and for a turn, the grid is fetched until the first answer (`probed`), so a first move that is a reverse or a turn finds the memory switched on; a body that showed no block then is not asked again (a house without a drop senses exactly as before). **Evidence mode** (3.249: a block with `"mode": "evidence"`, from `ROBOT_DEPTH_DROP=evidence` or `SIM_DROP=evidence`; the guard's `mode` follows each block it reads): no floor the camera sees is remembered and floor never seen ahead is passed (the body's own outline, sampled every half cell so every cell it touches at any heading, is still marked floor every update); each `ZONE_RANGE` zone with `kind: edge` and `below: true` is a point `distance_cm` from the lens on its column's bearing. A point is a **candidate** (`_cands`, keyed by cell: where seen, the robot's memory position then, the update it was last seen) that refuses a straight move through it while seen within `CANDIDATE_FRAMES` (15) frames (`drop_seen`), never a turn (review: a block carrying `frame` -- the car's, and the simulator's at 15 fps of sim time -- is folded once per frame and candidates age by the frames that passed, at most `CANDIDATE_FRAMES + 1` a fold; a block is a new frame when its number changed (one that goes back is a restarted counter, aged one; an int-valued float or numpy id is a number, `_frame_no()`), only a framed block sets the last number, a frameless block is folded when it sees anything, and a frameless block with no usable zone (a stale camera) ages nothing; one without counts each update as a frame; `blind` is judged on every block, repeated or not); evidence within `CONFIRM_LINK_CM` (7.5) of a candidate first seen `CONFIRM_BASE_CM` (15) or more away marks an `EDGE` lip there (sticky; `confirmed` counts them) and keeps the candidate, so the lip's neighbouring samples confirm too. The corridor search stops at an edge (`drop_edge`) or a live candidate (`drop_seen`), less the same margin; nothing met is `(None, "drop_evidence_clear")`. Astern (review) the search also stops at a cell the body has never stood on, within its own half-width (`drop_unseen_astern`): the camera never looks there, and a back-out along the track just driven passes at any heading. A block with no usable zone (a stale or dead camera, a covered lens), or a grid that arrives without a block once the guard is on (the split simulator's stale bundle), sets `blind`, and a forward move is refused `(0, "drop_unusable")` until a usable frame (review: M3). The turn check is the lip rule above on confirmed edges. Candidates are pruned every `CANDIDATE_FRAMES` frames and capped at `MAX_CANDIDATES` (2,000) |
| `blind_strip_clearance(direction)` | `blind_strip_memory`, `blind_strip_no_target`, `blind_strip_failed` (0.0) | 3.431 (off by default; The blind-strip memory, below). The memory's bound points now, judged by `_corridor_rooms()` ahead (+1) or astern (-1), the rule the scan and the band are judged by. `blind_strip_no_target` with the memory off or nothing in the corridor; a memory that raises refuses (0.0). Astern it first hands the memory the grid (a reverse reads no band of its own) |
| `blind_strip_pivot_blocked(omega, exact)` | `turn {side} clamped: ... (blind_strip_memory)`, `... blind_strip_failed`, or None | 3.431: a remembered point whose distance to the rectangle would end under `PIVOT_MARGIN_CM` and shrink, `pivot_blocked()`'s rule and look-ahead, swept in steps of a degree at most. Asked after the turn guard, the drop and the stairs in `vet_wheel_velocity()` (zeroes the turn), in `run_verb()` (ends the step) and in a corrective line-up's dry run over its whole angle (skips it); it first hands the memory the grid |
| `drop_pivot_blocked(omega)` | `drop_pivot_edge` or None | 3.159 (B2, B3, amendments 3-4): a turn that shrinks the chassis outline's gap to a remembered lip and ends it under the guard's `pivot_gap_cm` (3.316: `pivot_gap_cm(half_len, half_wid)`, a corner's swing past the outline (half-diagonal less the smaller half-size) plus `LIP_SPACING_CM` 2.4 cm, up to the whole cm: 8 cm on the Rover), looked at in 5-degree steps out to the larger of 5 degrees and `PIVOT_HORIZON_S` (0.1 s) of the turn. The gap is measured to the lip's line (each edge cell keeps where its ray ended; samples within `LIP_LINK_CM`, 10 cm, are one lip, joined by segments), lip by lip, so a lip the turn opens, or one already inside the outline, never excuses another it closes; a turn that opens every gap, or keeps it at `pivot_gap_cm` or more, is never refused. `drop_unusable` once on with no pose. Unseen floor does not refuse a turn (a corner swings at most the half-diagonal less the smaller half-size past the outline: 5.6 cm on the Rover). Outside `pivot_scale()`, whose answers `tests/pivot_reference.py` freezes; `vet_wheel_velocity()` zeroes omega on it, `run_verb()` refuses the step. Off (None) until the memory is active |
| `stairs_clearance(direction)` | `stairs zone <id>` (`, pose stale`/`, pose lost`), `stairs_clear`, `stairs_no_pose`, `stairs_not_current`, `stairs_none`, `stairs near, and the robot has lost where it is` (`unplaced`), `stairs file damaged: ...`, `stairs guard failed`, `no_stairs` | 3.243 (`robot/stairs_guard.py`; the robot server sets `safety.stairs` on both controllers, a controller without one answers `no_stairs`). The outline (`FOOTPRINT_*`, copied as `LENGTH_M`/`WIDTH_M`, pinned equal) at the pose is followed straight ahead or astern (steps of `distance - grow`, at least `MIN_STEP_M` 5 mm, out to `HORIZON_M` 1.2 m, the crossing halved 12 times) to where it comes within `grow` of a stairs zone's rectangle: the clearance is that travel + `CREEP_MARGIN_CM`, so a creep may reach the line and a full move stops its bar less 3 cm short. Already within `grow` and the move closing (or, over the zone itself, the centre going in): 0.0. Moving away: None. `grow` is `STAIRS_MARGIN_M` (0.15 m) while `armed`, `STALE_REACH_M` (1.0 m) + `DRIFT_PER_M` (0.10) x the wheels' travel since the last good pose while `stale` (no usable pose on the zones' map for `POSE_FRESH_S`, 1.0 s) or `lost` (the pose unusable or naming no saved map). The pose is `refresh()`'s (the robot server's `stairs-pose` thread, every `REFRESH_S` 0.2 s, only while a saved map has stairs; refreshes and `set_zones` serialised): the wheels are read first, then the pose (`RosWorld.get_pose_aged()` where the world has it), placed at its `age_s` from a `HISTORY_N` wheel history and dead-reckoned by the wheels' positions at every ask (midpoint heading; compass heading falls with CCW yaw). Readings older than the last integrated are ignored; the history is kept by time (`HISTORY_S`), and a pose older than it counts stale (`_good_at` = -inf inside the guard; `status()` reports its `pose_age_s` as null, never inf, 3.251). A wheel step over `JUMP_M` (0.5 m) or `JUMP_DEG` (90°) (never the catch-up from a pose's age), or `LOST_TRAVEL_MAX_M` (10 m) dead-reckoned while stale or lost, drops the estimate: `unplaced`, every translation 0.0 until a pose places it again, turns allowed. Past `MAX_STEPS` a golden search finds the convex minimum, so a slide clear of the line stays clear. A straight move is followed at most `MAX_STEPS` (48), then the travel so far is the answer. With no stairs loaded a vet does no I/O. The stairs reading is put beside the others after `_aged()` (its position is already now). `no_pose` / `not_current` refuse nothing (D4: the twin says so). A file that cannot be read refuses every translation on its map (0.0) until a set is sent again. A guard that raises answers 0.0: a veto never fails open |
| `stairs_pivot_blocked(omega, exact)` | `stairs_pivot: ...` or None | 3.243: a turn whose look-ahead (`pivot_blocked()`'s: `PIVOT_LOOKAHEAD_S`, at least `PIVOT_MIN_LOOKAHEAD_DEG` unless `exact`) ends the outline within `grow` of a stairs zone and closer than now. Turning away, or a turn that keeps the gap, is never refused. Outside `pivot_scale()` (frozen by `tests/pivot_reference.py`): `vet_wheel_velocity()` zeroes omega on it, `run_verb()` refuses the step (`exact`, the step itself) |
| `_tilt_limit(v, omega)` / `tilt_refusal(action)` | `(v, omega, reason)` / reason or None; reasons `tilt: backing away (...)`, `tilt hold (...); clear it on the twin`, `tilt backing (...)`, `tilt_unusable: the IMU stopped reporting`, `tilt_unusable: the IMU is dead (<rule>)` (3.461), `tilt guard failed` | 3.247 (`robot/tilt_guard.py`; the robot server sets `safety.tilt` on both controllers, one shared guard; a controller without one has no tilt veto). Asked FIRST in `vet_wheel_velocity()` (what it allows is vetted by everything after it), at the start of `_check_and_execute()` for a motion verb, and in `run_verb()`'s per-period limit, so a dip mid-verb ends it. See "The tilt guard" below. A guard that raises answers 0: never fails open |

**Aged readings** (`_aged(result, direction)`, `PLAN-ros-alignment.md`
3.36). The look-ahead (3.24 G2) stops a move AT the line only if the
clearance is the clearance now. A body that reports how old its readings
are (`sensor_age_s()`: `sim/body_client.py`'s `SimBodyClient`, whose
polled bundle is up to `SENSOR_STALE_S` 0.15 s old, and since 3.42
`HardwareRobot` with a lidar, whose scan is 0-150 ms old) has the way
covered since subtracted: `clearance - max(0, direction x v) x age`, with
`v` the mean wheel speed times `wheel_radius_m`, floored at 0.0 and
rounded to 0.1 cm, and the source gains `, aged <n> ms`. It is skipped,
leaving the result untouched, when the clearance is None or 0, the body
has no `sensor_age_s` or reports no age, the wheel state is unusable or
raises, or the robot is not closing (moving away, or still). Every
in-process backend reads on demand and is unchanged. 3.36's sweep fed
three-period-old readings: worst travel-to-contact 18.2 cm without it,
19.0 cm with it (`tests/test_footprint_safety.py`). On the car a lidar scan
is 0-100 ms old when it is read, which is the rule's reason beyond the
sim.

Comparison edges: the verb pre-check refuses at `< need`; the wheel vet
clamps at `<= need` and otherwise limits speed to `(clearance - need) /
0.05 s`. `run_verb()`'s limit allows `clearance - need` metres, so it ends
`clamped` at the line.

**The bar, `need` (3.44):** `required_clearance_cm(v, creep)` is
`CREEP_MARGIN_CM` (3 cm) when `creep` and `|v| <= CREEP_M_S` (0.03 m/s),
else `max(min_distance_cm, stop_distance_cm(v))` with
`stop_distance_cm(v) = 3 + 100 (|v| x T_REACT_S + v^2 / (2 x 0.5))` cm,
`T_REACT_S` 0.25 s since 3.216 (the board's 0.2 s heartbeat plus one period:
a dead robot server's blind travel) -- 20 cm up to about 0.31 m/s, 29 at
0.4, 40.5 at 0.5, 54 at 0.6 (25, 35.5 and 48 under 3.44's 0.15 s). `v` unknown
(None): `min_distance_cm`. `creep` is true only while a straight verb
ASKED at creep speed runs: `check_and_execute()` sets `_asked_v_m_s` and
`_creep_asked` through `_asking()` for the verb's whole run and clears them
in `finally`. The server shares one `SafetyController` between `/action`
and the wheel loop, so under ROS drive the twists of a creep verb are
vetted at the creep bar while it runs; nav2's twists, which no verb asked,
never are. The wheel vet computes `need` from the speed the move was ASKED at (`_line_v()`, below), and `run_verb()` from the asked speed, so the
vet's own slowing never earns the creep margin, nor a lower line. A ROS verb's ramp-down twist is a new command, asked at its own speed (3.450).

### The band hold (3.252.H; off by default)

`_BandHold` in `robot/safety_hold.py`, one per controller, all its state under
one lock (the wheel loop, a verb's thread and `/depth` all vet). It only
ever loosens a zone, and never past the band's blind edge; whatever it
cannot judge binds as before, and an exception inside it passes nothing. `floor_clearance()` hands it the band's
zones and the corridor zones nearer than `BAND_HOLD_NEAR_CM` (35 cm); it
answers the columns it passes this frame (`last_passed`; `passed` and
`voids` count over the controller's life). With no such zone and nothing
held it reads nothing at all.

* **Frames.** Per vet: the signed mean wheel travel and the odometry
  heading, dead-reckoned into a pose (cm, degrees clockwise, body x ahead
  and y right, the band's and the scan's bearing convention); every column's
  ranges and which read nothing in range; and, for a new frame, a scan asked
  to `BAND_HOLD_SCAN_RANGE_M` (8 m), its returns within 28 deg of ahead and
  their median x within `BAND_HOLD_LIDAR_HALF_DEG` (3 deg). Frames nearer
  than 0.25 cm and 1 deg merge (a column keeps its latest 6 readings). Kept: the last
  `BAND_HOLD_CM` + `BAND_HOLD_SLACK_CM` (18 cm) of travel, at most 256.
* **The same band again** (a grid that has not updated, or a camera slower
  than the vets) is never recorded at the new pose: it names the pose it
  was taken at. Its last answer stands for `BAND_HOLD_STALE_CM` (6 cm) of
  travel, then everything held is void (`stale_grid`).
* **Voids** (all frames dropped, counted by reason): `reverse` (travel back
  past 0.5 cm), `wheels_unread` (wheel state or odometry unusable or
  unreadable), `stale_grid` (above), `slip` (below).
* **A brain-side controller keeps no hold.** One whose body re-vets every
  move on the robot server (`vets_moves_on_server()`, `RemoteRobot`)
  binds each corridor zone nearer than 35 cm at the blind edge plus the
  creep margin (below), leaves the rest to the server's hold, which has the
  last word (rule 4), and reads nothing more over HTTP. Set
  `ROBOT_BAND_HOLD=1` for both processes: a brain without it clamps on the
  phantoms before the server sees the move.
* **Travel confirmed:** the first kept frame with a scan is the base. Its
  returns carried through the pose change to each later frame must give a
  straight-ahead median within `BAND_HOLD_LIDAR_TOL_CM` (2 cm) of that
  frame's own; a frame that disagrees voids (`slip`), one that cannot tell
  (too few returns) is unconfirmed. Nothing passes unless the newest
  confirmed frame is within `BAND_HOLD_PENDING_CM` (2 cm) of now, the base
  is `BAND_HOLD_CM` (8 cm) of confirmed travel back, and the kept headings
  span at most `BAND_HOLD_TURN_DEG` (20 deg).
* **A column passes** when (1) its near readings over the kept frames and
  this one span at most `BAND_HOLD_TOL_CM` (3.5 cm), one of them at least
  8 cm of confirmed travel back (frames with nothing near are gaps); and
  (2) the zone's point, carried back to every kept frame
  `BAND_HOLD_EVIDENCE_CM` (7 cm) or more of travel ago, was read within
  `BAND_HOLD_EVIDENCE_TOL_CM` (1.5 cm) in none of its column and the two
  beside it, and seen past in at least `BAND_HOLD_ABSENT_MIN` (3): its own
  column read nothing in range or farther, or its own column was hidden by
  a nearer reading and both neighbours read past. (2) is what stops a real
  thing that sweeps across the 0.76 deg columns from matching a column's
  phantom history.
* **A passed zone still binds at the blind edge.** Its room is the room of
  the band's minimum range along its bearing, plus `CREEP_MARGIN_CM`
  (3 cm), whichever is more. A thing put down at the phantoms' ranges after
  the evidence frames looks like a phantom until it goes blind; this bound
  keeps the robot able to stop before it does (Thermos pass, finding 1).
  The cost: only speeds whose bar is within that room (about 12.9 cm at
  the field's edges; speed 35 and below) gain from the hold. At speed 40
  and above a passed phantom still holds the robot.
* **Gone blind.** A column the hold passed within the last 8 cm of travel
  whose column or a neighbour now reads `UNUSABLE` binds at the blind edge
  of its centre bearing, even though an unusable zone is otherwise never
  compared (M3): it was a reading inside the blind range a moment ago.

Measured on ground truth in 3.252.H (`tests/test_band_hold_3252.py`).

### The blind-strip memory (3.431; off by default)

`robot/blind_strip.py`'s `BlindStripMemory` keeps what the floor band ranged
after it drops inside the band's minimum range (20 cm from the lens, about
14 cm past the bumper) or beside the band's field, so the veto judges it
there too. Off unless `safety.blind_strip_memory: true`
(`ROBOT_BLIND_STRIP_MEMORY=1` or `0` overrides it either way; anything else
is refused at start). The robot server makes ONE and hands it to its
controller and its ROS fallback controller; a controller whose body
`vets_moves_on_server()` (the brain's `RemoteRobot`) keeps none, as the band
hold. Every read and write is under the memory's lock.

* **Pose.** `_BandHold._pose()`: the signed mean wheel travel and the
  odometry heading, integrated at the mid heading into a dead-reckoned frame
  (cm, heading clockwise-positive, body y right). Unread: nothing recorded or
  forgotten, the points answered where they were in the body frame. A step
  over 20 cm or 45 degrees between two reads in a row is a reset (a board
  reboot), not a move: the body stays put (`resets`). So is one across an
  unread stretch in which the wheels went unread too (3.34 allows no
  motion then). Across one in which the wheels read and the heading did
  not it could be a real turn, so every cell is forgotten (`lost_pose`). The last second of poses is kept.
* **Recorded.** `floor_clearance()` hands each parsed band to the memory;
  `blind_strip_pivot_blocked()` and the astern clearance read the grid and
  hand it too (a turn or a reverse reads no band of its own). Every
  `ZONE_RANGE` zone within 60 cm of the lens is a point (range along its
  bearing from the lens), placed at the pose `sensor_age_s()` ago when the
  body reports an age (the band's own `age_s` when it carries one, read with
  its zones: the OAK-D reader stamps it; else `sensor_age_s()`, the oldest
  sensor's), and binned in 2 cm cells: the latest hit point, the
  images that ranged it, the least and most lens range, and the lens at the
  first and latest hit. An image among the last 8 is not recorded again.
* **Bound.** A cell ranged in 3 images over a lens-range span of 5 cm and a
  lens travel of 5 cm. A thing on the floor closes on the lens; 3.252's
  phantoms (20-23.5 cm from the lens, riding with the body) span 3.5 cm at
  most; noise on a still robot never moves the lens.
* **Forgotten.** Two clear observations in a row, from different images or
  poses, and from two frame numbers when the band carries one (`frame`:
  one frame read twice is one look); the point in the band's view at or 0.5 cm
  past where the camera sees floor (the band's `min_range_cm`, or its
  `floor_from_cm` when farther: a real camera's lowest ray meets the floor
  past its minimum range, and a low thing nearer reads no target), the
  column there `ZONE_NO_TARGET` or a range 3 cm or more past it; `UNUSABLE`
  is no evidence; a hit resets the count). Farther than 70 cm from
  `base_link`. Past 2,048 cells, unbound first, then the farthest. Nothing
  expires: a REVERSE frees the strip ahead of a stale point, and the band
  then sees it clear (3.431 bar 14).
* **Judged.** `blind_strip_clearance()` and `blind_strip_pivot_blocked()`
  (Clearance sources, above). A point inside the front half of the outline
  binds a forward move at 0.0 and leaves reverse and turns free.
* **Logged.** An INFO summary at most every 10 s while it records: cells,
  bound, images, forgotten by reason. `stats()` answers the same.

Measured on ground truth in 3.431 (`tests/blind_strip_sweep.py`,
`evaluations/blind-strip-3431/`; `tests/test_blind_strip_3431.py`).

### The battery ladder (3.137)

The robot server reads the pack (`robot.get_battery()`, the board's `v`) every
`BATTERY_POLL_S` of the robot's clock -- the simulator's in process, the
monotonic clock otherwise, wrapped so it never runs backwards across a house
swap -- from `battery_loop()` (off the event loop), and, only when that loop
is not running (in process: tests, evaluations), at the top of `/action`,
`/wheels` and `/world/goal`; `/battery` polls (rate-limited, forced only
before the first reading) and returns that poll's reading. Each
read goes to `BatteryLadder.observe(v, now, at_rest)`; `at_rest` is nothing
having turned the wheels for `BATTERY_REST_S`, stamped where motion happens
(a verb's start and end, a non-zero wheel command, a moving wheel-loop tick)
and sampled at the poll; unusable wheel state counts as turning.
"Autonomy" below is every rank under a person's (`!= DRIVER_MANUAL`).

| Level (`battery:`) | Crossed by | What the server does | Refusal |
|---|---|---|---|
| Low, `low_v` 10.5 | Two distinct samples under it; not latched | Reports it (`/battery` `level`); the brain refuses a start (`battery_low`) and its own `battery_floor_v` ends a mission | none here |
| Reserve, `reserve_v` 10.2 | Two distinct samples under it, at rest (else CHECK); latched | `enter_reserve()`: lapses an autonomous claim, counts a goal end (the Stop's goal-ending loop and hold, no person's latch), `robot.stop()`. Autonomy refused; a person's verb has its `speed` capped at `reserve_speed` (30), a person's `/wheels` scaled by it; no goal from anyone; `ros` wheel posts zeroed under `drive: direct` (under `drive: ros` they carry the person's verbs) | `battery_reserve` (autonomy only) |
| Power-off, `poweroff_v` 10.0, or Reserve held `reserve_max_s` (120 s) | As Reserve; latched | Everything Reserve does, then `power_off()` on its own thread, once: the wheels at rest (up to 2 s), each `shutdown_steps` command in order (60 s each), `os.sync()`, `poweroff_cmd`. Every step is recorded (`/battery` `ladder.shutdown`) | `battery_poweroff` (everyone; `/stop` still answers) |
| CHECK (a crossing read with the wheels turning) | -- | `robot.stop()`; autonomy held, and under `drive: ros` every `ros` wheel post zeroed (nav2's goal held still, not ended) except while a person's body verb runs (`ros_battery_hold()`), until the next distinct sample: over every level clears it (a sag), under one and at rest fires the highest level the last two distinct samples are both under (one glitch at rest is not two); `check_max_s` (15 s) without a sample at rest fires if the last two are still under | `battery_check` (autonomy only, and never a camera pan; the brain reads it as a veto it does not count toward `stuck_after`) |

**A person's shutdown (3.170).** `POST /power/shutdown` sets `batt["requested"]`,
calls `stop()` under the person's name, then starts the same `power_off()`; a lock
around its guard makes one run whoever asks (the phone, a retry, the ladder). The
ladder's level does not move. While it runs, a person's and ROS's commands are
refused `shutting_down`, the brain's by the Stop's latch (so its mission ends
`cancelled`), `POST /autonomy/resume` lifts nothing, and `POST /stop` answers.
`/battery`'s `ladder.request` is null or `{by, seconds_ago, phase, settle_s}`:
`stopping`, `powering_off` (`poweroff_begun` set before the command runs, because
`systemctl poweroff` may kill the server before its result is read; held for
`POWEROFF_NOTICE_S` (3 s) before the command runs on a person's Shut down (the ladder's
own power-off on a spent pack does not wait), because on the board the
server died ~20 ms after the request and a phone polling each second never saw
it, 3.137.C), `failed`
(non-zero or timed out; the robot stays latched and on until it is restarted) or
`stub`. `SHUTDOWN_SETTLE_S` (30 s) is a placeholder until 3.137.C. The Rover's
hardware power button is a hard cut and nothing here touches it.

**A shutdown signal (3.268).** SIGTERM or SIGINT to the robot server runs the same
shutdown at the signal, minus the power-off. `batt["requested"]` is set (by
`server-shutdown`, unless a person's shutdown set it), then `stop()` runs under that name
(a person's rank).

* In the 100-200 ms before uvicorn closes its socket, every refusal above holds: a person's
  and ROS's commands answer `shutting_down` (ROS's posts are zeroed; the detail names the
  server's restart, not a person), the brain's are refused
  by the Stop's latch, and `POST /stop` answers.
* `last_stop_reason`'s detail names the server's shutdown, not a person's press.
* `/battery`'s `ladder.request` stays null: a restart is not a person's Shut down, and a
  phone must not show one. A person's `POST /power/shutdown` in that window is a 409
  `server_restarting`.
* The lifespan then stops and closes the body again. The mechanism is in
  [control-api engineering](../control-api/ENGINEERING.md), "Shutdown".

`battery_refusal()` is checked where `person_stop_refusal()` is: before
arbitration, and again at execution after the verb's stop baseline is set
(on the `drive: ros` fallback too since 3.456),
so a level latched in between stops the robot and ends the verb. On `/wheels`
a non-zero command from any driver but ROS asks it at both points (3.171; ROS's
posts are zeroed instead, and a zero command is never refused). The brain
ends a mission `out_of_budget` on `battery_reserve` / `battery_poweroff`
(`BatteryReserve`, a `Preempted`), and also on reading `level` reserve or
power-off from `GET /battery` with its floor set. `poweroff_cmd` defaults to
`systemctl poweroff` only in `mode: hardware` with a real board; the
simulator and `SIM_MOTOR_BOARD=fake` get the logged stub, so a desktop drain
test cannot power off the desktop. The board is the one exception (3.137.C):
its `picar-stack.service` runs `mode: sim` and sets `BATTERY_POWEROFF_CMD=systemctl
poweroff`, allowed to user `picar` alone by a polkit rule
(`tools/jetson/systemd/50-picar-poweroff.{pkla,rules}`, `power-off` and
`power-off-multiple-sessions` only, no `ignore-inhibit`: a held inhibitor makes
the command fail, and the phase reads `failed`). The unit sets no sim battery, so
only a person's Shut down reaches it there (`tests/test_jetson_poweroff_3137c.py`).

### The hold run (3.230.C; nothing in the veto reads it)

`robot/hold_run.py`'s `HoldRun` finds the wheels **driven and held**: a
setpoint the vet let through, delivered to the board, and wheels that do not
turn (the Rover at a doormat's lip, 3.230.A2). The robot server's wheel loop
feeds it every moving period with the **vetted** translation it writes
(`(new_left + new_right) / 2 x wheel_radius_m`) and the wheel reading taken at
the top of that period (so the travel a sample shows is the last period's
setpoint's doing), whether the board's route is delivering
(`route_delivering()`: the body's `feedback_status()` `command`
`undelivered_age_s` past its `stale_after_s` is not; no route, the serial
board and the simulator, read as delivered; the same `command` carries
`last_delivered_age_s` and `last_failed_age_s` since 3.353.F, the seconds
since the board last answered any command 200 (or the sender started) and
since a request last failed, which the brain's route-health gate reads), the driver (`wheel_writer()`,
3.230.C12: who wrote the command, which the loop's own `safety_distance`
refusal is labelled with too. Under `drive: ros` the actuator's posts never
stamp `state["driver"]`, so it is `ros` when the actuator posted within
`ROS_SILENCE_S`, no verb is running nor ended within `VERB_TAIL_S` (0.6 s,
its last twist still on its way: the slot's claim is younger than that),
and the tilt guard's back-off is not the command; else, and always under
`drive: direct`, `state["driver"]`. A `ros` refusal feeds `vetoed` as
under `drive: direct`. Before C12 nav2's holds under `drive: ros` carried
the brain's stale name and `GET /world/goal` dropped them), and a clearance
callable (`forward_clearance()` / `reverse_clearance()` by the setpoint's
sign, asked only when a hold is found). A zero command calls `idle()`.

A hold is a stretch of at least `HOLD_S` (1.0 s) whose every applied setpoint
asks a translation of at least `MIN_LINEAR_M_S` (0.02 m/s, the verb floor) one
way, no two samples more than `GAP_S` (0.5 s) apart, over which the wheels'
mean travel along the setpoint is under `HOLD_RATIO` (0.25) of what the
setpoints asked and under `HOLD_MAX_M` (0.015 m) in size. By construction it
is never a vet refusal (the vet's zero is the applied setpoint, under the
floor: the stretch ends), never a command under the floor, a settle pass or a
pivot, and never stale feedback (an unusable reading ends the stretch and
counts `no_feedback`). A stretch whose setpoints were not all delivered is
`not_delivered` (3.230.A's H2), a fault: counted apart, never `traction`. The
first period a run is found it logs one WARNING (`hold_line()`): verdict,
driver, the setpoint and how long it was applied, delivered or not, the
wheels' measured speed and travel against what was asked, and the clearance
the way it went with its source (read once per hold on the event loop: a
remote body's sensor fetch, once). A run is counted and logged once: a hold
found again within `CONTINUE_GAP_S` of its last held sample is the same run,
and a later undelivered sample only turns it `not_delivered`. Stale
feedback in the live wheel loop ends the stretch (`no_feedback`) rather than
being skipped over. `route_delivering()` also reads a rise in the body's
`stale_zeroed` as not delivered, and asks at most every `ROUTE_LOOK_S`
(0.25 s). A goal sent or cancelled resets it.
`GET /world/goal` carries the live run as `held` while a goal is active
([control API](../control-api/ENGINEERING.md)); explore acts on it
(`explore_held`, [policy engineering](../policy/ENGINEERING.md)). It vetoes
nothing and moves nothing (rule 4); the wheel loop catches anything it raises.

### The mover tracker (3.234.B, revised in 3.234.B2; nothing in the veto reads it yet)

`robot/mover_tracker.py`'s `MoverTracker` tracks people and pets on the
lidar's scan, in the robot server's process space (rule 3), for 3.234.C to
add as predicted points to the swept-corridor check, behind a key, where a
prediction may only shrink clearance. In B it is imported only by its
tests and `tests/mover_track_sweep.py`.

* **Input:** `get_scan()`'s dict, its `capture_unix`, and the odometry
  pose as a function of time (x, y, yaw; right-handed, metres).
* **Clusters:** bins split at a range jump (12 cm plus 6 cm a metre); at
  least 2 returns, at most 80 cm wide, and neither edge hidden by a nearer
  bin. The centre is the nearest return plus half the width along the
  middle bearing (the returns' centroid sits on the near face).
* **Time:** each cluster is stamped when the beam crossed it, from its
  bearing (a revolution runs lidar angle 0-360 in 0.1 s; yaw -90), and
  placed from the pose at that instant, so a turning body's revolution is
  tracked de-rotated (B skipped any that turned over 3 degrees; B2 tracks
  them all).
* **Tracks:** nearest-neighbour association within 50 cm of the
  prediction; velocity is a least-squares slope over up to 4 observations,
  restarted from the newest when one falls off the line (3 cm plus 15 % of
  the predicted step); dropped after 0.25 s unseen.
* **Free space:** an observation whose nearest return lay where any kept
  scan 0.2-1 s older saw at least 15 cm further, on its bin and both
  neighbours (each old beam cast from the pose at its own instant,
  interpolated from the revolution's start, middle and end poses). A
  revolution that turned more than 3 degrees is not kept for this test (at
  a pivot's 40 degrees a revolution a beam grazing a corner read as clear).
* **Moving** = speed 0.3-4 m/s and, in the current fit (a restart clears
  both): 3 observations with at least one free, or 2 observations both
  free and both taken while the body turned no more than 1 degree in the
  revolution (the early tier). `movers()` reports only tracks seen in the
  latest scan; `coasting()` the rest.

Measured in 3.234.B (offline, A's missions through the fake lidar's
timing; the reviewed tracker, seed 0): 1.38 false moving tracks per 10
minutes of driving (B1 failed, bar 1); velocity error median 0.038 m/s, p90
0.174 m/s; a track within 3 scans of a mover coming into view for 45 % of
visits (failed). **The revision measured in 3.234.B2** (fresh seed 2, the
tracker this file describes): **1.44 false moving tracks per 10 minutes
(B1 failed)**; velocity error median 0.040 m/s, p90 0.196 m/s pooled
(0.094 / 0.225 / 0.811 m/s at 0.5 / 1.2 / 2.5 m/s); a track within 3 scans
for **75.6 % of visits (failed; bar every visit)**, median 3 and p90 5 scans
once tracked, 162 of 4,585 visits never. Cost in the cloud container: p90
0.49 ms a scan (B: 0.25 ms; the free-space test reads up to 9 old scans);
the Jetson's figure is B3's, open.

* **The caller's contract (for C):** `pose(t)` must answer up to the
  revolution's last point (`capture_unix + 0.05 s`); feed each revolution
  once (a repeat `capture_unix` is ignored); pass the driver's real period
  as `revolution_s` when it is known.

### The tilt guard (3.247)

`robot/tilt_guard.py`, from the body's attitude (`get_attitude()`: the
motor board's IMU on the car, the sprung chassis in the sim).

* **The dip:** a leading corner wheel's drop below level: -(its axle's x)
  x sin(pitch off the baseline) + half the body's track
  (`drive.diff.track_m / 2`, 0.086, from its description since Y8) x
  |sin(roll off it)|, for the front axle and the rear (`dips()`, the
  description's `drive.diff.axle_x_m` front and rear since 3.312, the Rover's
  +/-0.0855, which was `HALF_BASE_M`); the front's forward and turning, the
  rear's reversing.
* **The baseline:** a `BASELINE_TAU_S` (5 s) average, moved only within
  `BASELINE_FOLLOW_DEG` (1 deg) of it and below `BASELINE_STILL_DPS`
  (5 deg/s). The wheel loop's idle ticks feed it (`observe()`, never a trip),
  so it knows level before the first move.
* **Trip** at `TRIP_DROP_M` (0.6 cm, 3.247.A amendment 1; 3.353.D tried
  2.0, 1.8, 1.6 and 1.5 cm for the rug crossings and none still caught the
  sim's square drops at a crawl, so it stays) on the leading
  end: state `backing`. Every vet then refuses all but a straight move away
  from the dip at up to `BACKOFF_M_S` (0.05 m/s), turns included; a verb is
  refused outright. The robot server's wheel loop drives the back-off itself
  (`backoff_command()`, vetted like any standing command, feeding the
  watchdog), and `/wheels` from anyone else is refused `tilt` while it runs
  (ROS's posts answered quietly). After the guard's `backoff_m` (3.316: `backoff_m(body)`, the farther axle's distance from the centre plus `BACKOFF_MARGIN_M` 0.06 m, up to the cm: 0.15 m on the Rover, within
  `BACKOFF_TOL_M` 1 cm), or `BACKOFF_MAX_S` (8 s: a refused reverse), it
  `holding`s: nothing moves. A person's Stop during the back-off holds at
  once; the brain's Stop (a mission's teardown) does not end it, the wheel
  loop commands it again next tick (the back-off is the server's, not a
  driver's). A verb refused while backing does not call `stop()`, which
  would cut the back-off short. The back-off write re-checks `stop_count`
  (a `/stop` landing between the read and the write wins). Under `drive:
  ros` a refused nav2 post still stamps `last_ros_post_at`, so ROS does not
  read as down.
* **Braking allowance** (3.276): every read (`update()` and `observe()`)
  records the applied wheel command (`get_wheel_state()`'s velocities, the
  standing command) as a signed forward speed, over the last
  `BRAKE_HOLD_S` (1.0 s), with the distance driven so far: either wheel's
  measured travel between reads whose earlier command was non-zero (so a
  pivot counts, and coasting to a halt under a zero command does not). Of
  the samples driven at most `BRAKE_TRAVEL_M` (2 cm) ago, the largest drop
  to the speed now raises the front's trip, the largest rise the rear's,
  counting a sample only if the command never went back past the speed now
  since it (by more than `BRAKE_BACK_TOL_M_S`, 0.02 m/s: a stop then a
  resume gets none once the resume starts; 3.276 amendment 2), by
  `BRAKE_ALLOW_M_PER_M_S` (3.0 cm per m/s) x the change, at most
  `BRAKE_ALLOW_MAX_M` (0.9 cm, so never above 1.5 cm); a change under
  `BRAKE_MIN_CHANGE_M_S` (0.05 m/s: a command's jitter) earns none. A read
  older than the last recorded one (another thread lost the race for the
  lock) is not recorded. **A resume is judged without it** (3.276.C):
  `vet_wheel_velocity()` asks `confirm(v)` with the final forward speed
  after every clamp; above the applied speed the guard last read (by more
  than `BRAKE_BACK_TOL_M_S`) the front trips at `TRIP_DROP_M` alone, below
  it the rear (`last_trip.resume`); a clamp still holding (final 0) or a
  slowdown held keeps the allowance; only a speed toward the dipped end
  counts (a reverse slowing is no resume toward the front). The applied
  speed is read fresh; a quiet IMU gives no verdict. A straight verb's
  start (`tilt_refusal()`) asks it at `VERB_RESUME_M_S` (0.05 m/s). A
  resume trip records `allow_withdrawn_cm`; the clamp's own reason is kept
  beside it. A guard that raises there refuses.
  Why: a hard stop dips the nose on the
  springs and in the estimator (its wheel-acceleration correction is
  smoothed over 0.25 s and clamped at 1.5 m/s^2), stopping a reverse dips
  the tail; the Rover read 0.6-0.9 cm on flat floor. An end with no speed
  change in the window trips at `TRIP_DROP_M` exactly as before; no wheels
  (`usable` false or a malformed reading): no allowance.
* **Latch:** `POST /safety/tilt/clear`, a person's rank only (403
  otherwise; an unnamed driver ranks as a person, as for `/stop`), from
  `holding` only, back to `watching`, the baseline kept (so a nose still
  over the edge trips again on the first move); from `backing` it answers
  `cleared: false` (Stop first). Never cleared by itself (the lidar and the
  brain do not see the edge; an auto-clear would drive back into it).
* **Unusable:** no IMU ever, `no_imu` and off; an IMU that reported and
  has been quiet `UNUSABLE_AFTER_S` (0.3 s), straight moves refused while
  `watching` (turns not), and a tripped guard stays tripped.
* **Dead** (3.461): an IMU that dies while the board's frames go on. The
  stock firmware sends the last sample again when a read fails, and nothing
  in the frame says how old it is. `robot/attitude.py`'s `ImuAlive` says dead
  when for `DEAD_S` (0.40 s, a `[PLACEHOLDER]` until the Rover's recording)
  and at least `DEAD_FRAMES` (5) no frame brought a new accelerometer triple
  (`accel_repeats`), or a new gyro triple (`gyro_repeats`), or a plausible
  gravity (`no_gravity`); alive again after `ALIVE_S` (1.5 s) in which none of
  them was missing for `ALIVE_GAP_S` (0.25 s, a `[PLACEHOLDER]` too: over the
  0.2 s of one repeated or late sample), a silence between frames included. One
  that never gave a gravity is `no_imu`, not dead. The body tells it as
  `get_attitude()["dead"]` beside an angle that is still usable. The guard
  (`_update()`) keeps the word of its own last read (`_dead`; only a usable
  answer without it takes it back) and then:
  * judges the angle as before, so what the live half still feels trips, on a
    turn too;
  * gives no braking allowance (the speeds' history goes on): the refusal is
    itself a stop, and a stop earns an allowance that would raise the trip
    just then;
  * refuses straight moves (`straight_refusal()`, asked by `limit()` and
    `tilt_refusal()`): `tilt_unusable: the IMU is dead (accel_repeats)`. An
    arc becomes a turn in place. `unusable()` and `confirm()` are unchanged,
    and the back-off goes on.
  It is never later than the guard before it on the same robot
  (`evaluations/imu-dies-frames-come-3461/strict.py`), but it does not only
  trip sooner: on a turn in place just after braking, with both ends dipping,
  the end that the robot drove toward (the front after forward, the rear after
  reverse) now trips at 0.6 cm, where before it still had its allowance and
  the other end tripped, 0 to 0.15 s after that (16 of 3,223 simulated
  trips, uncounted, `strict.py --ends 6000`). So the back-off goes the other way, back
  over the floor that the robot came from. Under
  `drive: ros` a verb asks the guard only at its start: a death in mid-verb
  ends it short at the wheels (`/wheels` refuses; they stood 0.34 to 0.44 s
  after the death in three uncounted runs, simulator, stub bridge), its answer
  says `executed: true` with no `tilt_unusable`, and `/health` tells it.
* **Not judged on the attitude during the back-off:** a chassis coming
  back level rebounds past it, which read as the far end dipping.
* **Record mode** (3.331.G; the user, 2026-12-04: "Record below 2 cm hard
  limit"), for 3.329.D's attended edge, shag and board runs only.
  `TiltGuard(record=True)` adds `HARD_DROP_M` (2.0 cm, above the most the
  braking allowance raises a trip, 1.5 cm). In `update()`, a read whose
  trip condition holds as above (`trip_drop_m` plus the end's allowance)
  is judged by `_record()`: an end whose dip is at or over the hard limit
  trips exactly as without record mode (the same read, `_trip()`, back-off,
  hold, Clear; `last_trip` gains only `hard_limit_cm`); an end under it is
  a **would-be trip** -- counted once (`would_trips`) until that end's dip
  falls back under `REARM_FRACTION` (0.5) of `trip_drop_m` (review: a dip
  wobbling about the trip counted each wobble; both ends new at one read
  count once, `ends` naming both), kept
  as `last_would_trip` (the trip's record plus `record: true`,
  `would_trip` (the count), both ends' dips, `hard_limit_cm`) and not acted
  on: the state stays `watching`, so no vet refuses, no back-off, no hold.
  `confirm()` (a resume) the same way: under the hard limit, a would-be
  trip with `resume` and `allow_withdrawn_cm`, the allowance and the
  command untouched, None returned; at or over it, the trip as without.
  `limit()`, `refuses_verb()`, `unusable()`, the back-off and `clear()` are
  unchanged: a tripped guard in record mode backs off and holds as on dev,
  and a quiet IMU refuses straight moves as on dev. Every trip and would-be
  trip logs one WARNING `tilt trip {json}` (the record /health keeps; a
  would-be trip's carries `record: true`), with or without record mode,
  queued under `_lock` and written after it is released (`update()` and
  `confirm()` wrap `_update()` and `_confirm()`), so a slow log never
  holds the wheel loop.
  **Only while the drop guard is armed and fresh** (the orchestrator's
  review): the robot server passes `record_gate` = `drop_guard_armed(robot)`
  (the body's `depth_status()`, in memory: a driver, `drop` "on", `fresh`
  true); `update()` and `confirm()` read it (`_gate()`) before taking
  `_lock` and decide on the answer they read themselves, never on another
  thread's (a trip records the reason its own read gave); a yes read before
  one already written (a sequence number) never overwrites it, and a no
  always does. A no (or a raise) suspends record mode at once; a
  yes resumes it only after `RECORD_RESUME_S` (1 s) of yeses, so a camera
  flapping about its 0.5 s staleness stays suspended. Suspended --
  `record_active` false, `record_suspended` the reason ("not checked yet"
  before the first read, `RESUME_WAIT` during the wait), one WARNING line
  at the first suspension, at each new reason and at each resumption (not
  for the wait, so a flapping camera stays quiet), the would-be
  latches cleared -- the guard trips exactly as without record mode (0.6
  cm plus the allowance), its `last_trip` carrying `record_suspended`
  instead of `hard_limit_cm`. `fresh` means a frame within the driver's
  0.5 s; a frame whose drop zones are unusable still counts as fresh, and
  those zones refuse motion themselves (`drop_unusable`). A guard with no
  gate (the sweeps, the unit tests) always applies it.
  **Set only at start:** `record_at_start(mode)`, called once by
  `create_app()`. With `ROBOT_TILT_RECORD` unset it answers off and touches
  nothing (`TiltGuard(robot)` as before). Set, it reads and then removes
  the one-shot token file `RECORD_TOKEN_PATH` (`~/.picar-tilt-record`,
  written by `test_day board --tilt-record` beside its `/run` drop-in), and
  records only if the mode is `hardware`, the OAK-D drop guard is armed
  (the user, 2026-12-04: "Require the drop guard": `ROBOT_DEPTH=oakd` and
  `ROBOT_DEPTH_DROP` unset or `on` in any case, as the factory reads it;
  `off` and `evidence` refused),
  `attitude.IMU_AXES_MEASURED` is true (3.247.B) and the token equals the
  key (compared as bytes); otherwise it logs an ERROR
  and the guard trips as always, `record_refused` saying why. The token is
  spent by the first start, so a restart of the server with the same
  drop-in comes back not recording (a reboot drops the drop-in; putback
  removes both). No config key, no route, no default. `test_day` (its
  docstring) refuses `--tilt-record` with `--attended`, without the keys
  sending `ROBOT_DEPTH=oakd` with the drop block on (so `--with-kit`),
  through `--key`, outside hardware mode, at a revision without the key or without measured axes,
  puts the board back unless `/health` reports `record` true with the axes
  measured and `depth.drop` "on", and then, within 30 s (`LIVE_PROBE`), the
  guard `watching`, not `unusable`, and the OAK-D's frames `fresh`
  (`depth.drop` is the block's mode, not a camera seeing) (a guard with
  no IMU reading trips at no dip at all); `putback` answers 1 if the
  server still reports recording. **Restart** (3.390, after 2026-12-10's
  restart dropped record mode unseen): `test_day restart [--tilt-record]`
  reads the board's drop-in (`dropin_keys()`) and `STATE`'s revision, drops
  any `ROBOT_TILT_RECORD`, and with the flag adds a fresh token through the
  same `tilt_record_keys()` on those keys (an `--attended` day's
  `ROBOT_DEPTH_DROP=off` refuses it, a kit-less day's missing
  `ROBOT_DEPTH=oakd` too), all before the board lock and any change; then
  `start_stack()` (the drop-in rewritten, the token written or removed
  before the start) and `check_servers()`, both shared with `board`, and a
  failure puts the board back. A revision missing from the desktop's
  checkout (`have_commit()`) is refused as such. Under `ROBOT_DRIVE=ros`
  the ROS container is left running and the bridge's `/health` must answer
  after the start. The banner prints only once the board lock is held; a
  hold this worktree already has keeps its deadline. No `--key`, `--with-kit` or `--attended`. The
  token stays one-shot: the start spends it, so any later restart comes up
  not recording. 3.331.C's driver reads `would_trips` and aborts a run
  at its third. **What it costs** (`evaluations/tilt-record-3331G/`): in
  the sim, at a real drop edge the 2.0 cm trip comes after the centre of
  mass is over (3.247's slow edges that dev catches fall in record mode),
  which is why it is attended, no edge over 2 cm is driven, and the drop
  guard must be armed (with it on, 0 of those 14 rows fall in the sim).
* **Known gaps:** a robot standing on a rug edge or a threshold (one end
  up) reads the other end as dipped; a pivot or a reverse from there trips
  (3.276 leaves it). A real edge met while the command is dropping (a
  clamp or a stop within `BRAKE_TRAVEL_M` of it) trips up to the allowance
  later (3.276 C4). A robot parked on a slope steeper than about 4 deg off
  its baseline never re-learns level (the baseline follows only within
  1 deg), so its next move trips and a person clears it. On the car the
  board's axis map (`IMU_AXES`) was measured by hand tilts in 3.247.B
  (2026-11-30 signs, 2026-12-08 against a phone level; the left pose 0.2 deg
  past its 1 deg bar, marked measured on the user's word). A wrong sign
  would miss a dip (no worse than no guard) or stop on a climb (a safe
  stop); `/health` reports `imu_axes_measured`.
* `/health` carries `tilt` (`status()`): `state`, `unusable`, `dead` (3.461: the rule, or None; with one, `unusable` is True), `imu_axes_measured`,
  `trip_drop_cm`, `front_drop_cm`, `rear_drop_cm`, `front_allow_cm` and
  `rear_allow_cm` (3.276), the baseline, `trips`, `clears`, `backoff_left_cm`,
  `last_trip` (with `allow_cm`, the allowance that trip was judged against),
  and 3.331.G's `record`, `record_active`, `record_suspended`, `would_trips`, `hard_drop_cm` (None unless
  recording), `last_would_trip` and `record_refused` (why a set key was not
  honoured, else None).
* **`unusable` in `status()` is not the veto's `unusable()`** (3.459). The
  guard's clock runs from its own last read, and nothing reads the guard while a
  camera step (1.3 s; 1.5 s if the servo sticks; simulator) holds `motion_lock`. So `status()` asks once more:
  * While the guard's clock says the IMU reports, or there never was one, that is
    the answer, and the body is not asked.
    `dead` is then the guard's kept word (3.461), the one the veto judges by.
  * When it says quiet, `status()` lets `_lock` go and calls `get_attitude()`. Only
    `usable` True with no `dead` takes the word back. None, no `usable` or a raise leaves it.
  * It writes nothing, and the veto still asks `unusable()`. A move right after a
    look is refused over an IMU gap that a standing robot is forgiven, as before.
  * The price: an IMU that stops in a camera step is told after the body's 0.25 s
    (`FEEDBACK_STALE_S`), where the false alert was already up. Everywhere else it
    is told as before.
* **What it can do** (3.247's numbers, `evaluations/tilt-3247/`): see the
  section file. In short, a last-ditch guard at walking-pace-or-less speeds,
  which stops for most door thresholds and doormats too. **Floor steps**
  (3.315.A, `evaluations/tilt-edges-3315/`): it trips on 1,012 of 3,072
  carpet and lip crossings of 0.3-1.5 cm in the sim (every 1.5 cm step down,
  357 of 384 at 1.0 cm; steps up only at 60 deg or on a pivot). A step down
  reads as a drop, sample for sample, until its wheels land, at a dip where a
  later trip already adds falls at real edges (0.8 cm: 13 of 3.247's cells
  worse), so nothing on the IMU alone fixes it. Steps up: a climb latch
  (3.315 option 2) was built and dropped -- dev's trip at a step is what
  stops it before a drop just past the step, and without it the falls rose
  in every climb-then-drop row (3.315's section file).
* **Its refusals name it** (3.291): the guard's prose starts with its own
  name -- `tilt: backing away (the rear dipped 0.72cm)`, `tilt hold (...)`,
  `tilt backing|holding (...)`, `tilt_unusable: ...`, `tilt guard failed` --
  and carries no `(tag)`. `robot/veto_run.py` `source_tag()` reads a refusal's
  source as the first of a `(name)` tag (a code name closed at once or
  followed by ` (`, or a snake_case name followed by `:`: never `(the ...`, `(line ...`, `(oldest ...`, `(note: ...`) and a
  guard that names itself at the start of the detail or of a clause
  (`GUARD_NAMES`: `tilt_unusable`, `tilt`, `stairs`), so nav2's veto run and
  explore's `veto_stall` read `tilt` (until 3.291 they read `the`: the Rover's
  runs 3 and 4 of 2026-12-01). `tilt` is not a counted tag (`COUNTED_TAGS`):
  a tilt refusal extends the run only when the twist was halted, as before.
  A tag followed by a comma (the aged turn clamp's `(scan_footprint, aged N
  deg)`, and `_aged()`'s `(depth_grid, aged N ms)` on a translation clamp)
  still reads none, as before, so explore's wall runs and 3.260's counting
  are unchanged (that an aged wall clamp is not counted predates 3.291 and
  is left open). Other readings that changed: a stairs pivot refusal
  `(stairs_pivot: ... (line 30cm))` reads `stairs_pivot` (was `line`), and
  `pivot clamped (turn toward the stairs line)` none (was `turn`).
  Bookkeeping only: no guard's text, decision or threshold changed.

### The line of a slowed move (3.447)

A straight move keeps the line it was asked at until the next command, whatever slows it: the look-ahead (3.24), a speed cap (3.250), the
retrace's 0.10 m/s (3.224). The wheel loop re-vets the speeds it reads back (`vet_wheel_velocity(..., revet=True)`), and a slowed speed has a
lower line of its own. Judged at that one, a command held at 0.3 m/s crept from its 19.5 cm line to 5 cm of room.

`_line_v(v, capped, revet)` answers the speed to bar the move at, and keeps it in `_cap_bar_v`, signed:

* A new command (`revet` False) sets it to its own speed. A planner slowing near its goal so gets its own, lower line, and each nav2 post is
  a new command.
* A re-vet in the same direction is barred at the larger of the speed read back and the one kept.
* Under a live cap, a held verb's asked speed (`_asked_v_m_s`) raises it, and the raised one is kept. With no cap it is not read, so a ROS
  verb's ramp-down twists have their own lines. So under `drive: ros` a verb can end inside the line it was asked at. In 3.450's probes
  (simulator) that was by up to 14.5 cm at 0.3 m/s and 29.7 cm at 0.6, and never by more than 0.2 cm inside the 5 cm stop with the ideal body (a creep verb has its own 3 cm margin and was not in them). `drive: direct` keeps the asked line. 3.450 measured
  this and kept it: each line is that speed's own stopping distance. It rests on `DECEL_M_S2`, 0.5 m/s2, a placeholder; below that on the Rover, 3.450 opens again.
* While the tilt guard moves the wheels (`_tilt_limit()` gives a reason), each tick is a new command: the back-off keeps its own 0.05 m/s line.

It is forgotten when a zero is read back: the wheel loop at rest calls `forget_cap_bar()` (a stop, the watchdog, ROS silent, a verb's end),
and the vet clears it on `v == 0` (under `drive: ros` a held nav2 goal's zeros, a turn left after a veto, a tilt refusal). A driver's own zero post skips the vet, so the loop at rest forgets it one tick later. A change of direction drops it. **The vet does not
forget it as it zeroes a move:** a zero that never reached the wheels would have the standing speed judged at its own low line.

**A vet that raises puts back the line it found (3.447.C)**, and raises the same exception. Its command never reaches the wheels, so the one that
stands keeps its own line. Before this, a failed slower command left a standing 0.3 m/s move up to 14.5 cm inside its line, and a failed faster one
stopped a 0.1 m/s move 13 cm early (simulator, exact clock, failures planted). A failed write needs no code: `HardwareRobot` sets its setpoint to zero when a write
raises, and the loop then forgets the line. If the vet keeps raising, the loop's ticks skip `advance()`, so nothing feeds the board's 200 ms
heartbeat and it stops the wheels. The setpoint stands while posts are held, and the move goes on, vetted, once the vet works again. The tilt guard's back-off (3.247)
is apart: the loop writes its speed before each vet, so the heartbeat stays fed and it runs on until the guard ends it.

### The speed cap (3.250)

`robot/speed_limit.py` keeps the brain's cap (`PUT /world/speed_limit`, 3.244's
stairs slow; the route is in the control-api spec); the controller applies it,
on the speed path every move already takes (rule 4). It only ever lowers a speed.

* **What it bounds: the chassis' linear speed |v|.** `vet_wheel_velocity()`
  asks `safety.speed_cap()` (a callable the robot server sets; None on every
  other controller) after `_tilt_limit()` and scales v and omega together by
  `min(1, cap / |v|)` (`scale_wheels()`): an arc keeps its curvature, a pivot
  is untouched. Every `/wheels` post and every wheel-loop tick, so a standing
  nav2 command is capped by the next tick. `check_and_execute(...,
  cap_m_s=)` (popped, never passed to the body) lowers a straight verb's
  speed to `floor(cap / 0.6 * 100)` and stretches its duration by the same
  factor (`cap_verb()`): slower, the same ground.
* **A cap changes a speed, never a bar.** The straight bar
  (`required_clearance_cm()`) is computed from the speed the move was asked
  at, before the cap, in both places; a capped verb keeps its asked speed in
  `_asking()`, so the creep margin applies only to a verb asked at creep.
  `_line_v()` (above) keeps the asked speed through the wheel loop's re-vets, also when the cap is raised or lapses under a standing command.
* **Who:** the robot server's callable answers the cap for autonomy
  (`driver_priority < DRIVER_MANUAL`: the brain, `teleop`, a local brain, and
  `ros`), None for a person (3.250's decision), for the tilt guard's back-off,
  and under `drive: ros` while a person's verb is in flight (its twists come
  back as `ros` posts). A verb's cap is read as it starts: a `drive: direct`
  verb already running keeps its speed to its end; under `drive: ros` its
  twists are capped as they come back. The fallback controller has none.
* A callable that raises is no cap (logged): it is speed control, never a
  veto, and no bar depends on it.

### The demonstration recorder (3.335.B; it only watches)

`robot/demo_recorder.py`'s `DemoRecorder` keeps what a person drives as
(observation, action) samples for imitation learning. It sits beside the
safety path, never in it: rule 4 holds because nothing here decides,
delays or skips a move.

* **Off by default** (`demo.record`, env `DEMO_RECORD`). Off, the robot
  server builds no recorder, starts no thread and creates no directory, and
  `demo_watch` returns each route unchanged.
* **The routes only note.** `/action`, `/wheels` and `/stop` are wrapped by
  `DemoRecorder.watch()`: after the handler has answered, one append to a
  list under the recorder's own lock. The outermost watched call on a thread
  is the one noted (`/action`'s STOP runs `/stop`'s handler inside it). A
  route that raises is noted with its status and re-raised. `/action` adds
  its `verb_seq` through `demo_recorder.annotate()`, a no-op unless watched.
  The note takes no robot lock and reads no sensor.
* **One thread samples** (`demo-recorder`, started in the lifespan, closed
  after the shutdown's stop). It calls the routes' own functions (`frame`,
  `scan`, `depth`, `odometry`, `world_pose`), so a sample holds what the
  twin is served; it never takes `motion_lock` and never runs on the event
  loop or in the wheel loop. Every write (a JPEG, then its JSON line) is
  flushed and fsynced on that thread.
* **What a sample keeps of the veto.** Each command carries the answer the
  route gave (`outcome`) and its `fate`: `executed`, `clamped` (`clamped`,
  `speed_cap`, or a result that `ended` clamped or stopped), `refused`
  (`executed: false`, with its `reason`) or `error` (a 4xx or 5xx). A refused
  command is a label too.
* **Episodes** open on a person's move (MANUAL rank: a FORWARD, REVERSE,
  LEFT or RIGHT verb, `MOVES`, equal to the server's `BODY_MOVES`, or a
  non-zero `/wheels`; a camera step or a STOP does not) and end after
  `pause_s` without a person's command or a person's verb still running, at
  the free-space floor, or at shutdown. While an autonomous driver has MOVED
  the body within `lead_in_s` (ros's idle zero twists do not count), samples
  are held in memory and written at the head of a person's episode (step
  A1's takeover).
* **Disk.** `min_free_mb` is checked before an episode opens (below it, no
  episode: `refused_low_disk`, one warning, the next try after
  `LOW_DISK_RETRY_S`) and every `FREE_CHECK_S` during one (below it, the
  episode ends `low_disk`).
* **A failed write** (a full or read-only disk) ends the episode `error`
  and holds new ones off for `ERROR_BACKOFF_S`. Its sample's commands are
  counted (`commands_unwritten`), never queued again: a line whose fsync
  failed may already be on disk. A person's commands during either hold are
  counted (`commands_while_low_disk`, `commands_while_error`), judged when
  each command ends; autonomy's stay for the lead-in. A NaN or infinity in
  a reading is written as null.
* **The command in force** is the newest move, `/wheels` command or STOP; a
  camera step (LOOK, TILT) never replaces it.
* **Nothing is lost uncounted.** A row that cannot be built counts its
  sample's commands `commands_unwritten`; at shutdown the lead-in's
  commands count `lead_commands_trimmed` and the unsampled ones, and any
  that end after `close()`, `commands_outside`.
* **A recorder that cannot start** (its thread refused) is logged; the robot
  server runs on without it, and the routes pass straight through, as after
  `close()`.

### Driving without a lidar

The canonical statement of what a body that moves but has no usable scan
may do; other specs link here. On the car that is `HardwareRobot` started
without its lidar driver (`ROBOT_LIDAR` unset: no `sensors`, no scan, the
default all-unusable depth grid, `get_distance()` 0.0), or with the D500's
scan gone stale. `HardwareRobot.scan_expected()` is True always (3.274): a
lidar that is not read is out, not absent. Once the board's first feedback
frame has arrived (`get_wheel_state()` usable):

| Motion | Result | Why |
|---|---|---|
| FORWARD verb, or a forward component of `/wheels` | Refused / clamped, `ahead_not_observed` | `forward_clearance()` with `_has_wheels()` and no scan (3.144; before it, the cone's fallback to the scalar, 0.0) |
| REVERSE verb, a reverse component of `/wheels`, a settle pass astern | Refused / clamped, `astern_not_observed` | `reverse_clearance()` with `_has_wheels()` and no scan |
| LEFT / RIGHT verb, rotation in `/wheels`, a turning settle pass | Refused when the body `scan_expected()` (3.274); allowed, never limited, on a body that expects no scan | `pivot_blocked()` / `pivot_scale()` refuse a turn with an unusable expected scan (`scan_unusable`) |

So on the car nothing moves while it has no usable scan: straight moves
are refused by `_blind()` in the two clearances, and turns by
`pivot_blocked()` (`turn {side} clamped: scan_unusable`), because
`HardwareRobot.scan_expected()` is True; a blind guarded turn achieves 0 deg
and is refused under `VERB_MIN_TURN_DEG`. Until 3.274 (2026-12-01) turns
were the one motion allowed blind. A body that expects no scan (`TeleopRobot`,
`ReplayRobot`) keeps the old rule: turns allowed, never limited. The car's
driver, `robot/lidar_ld19.py`, reads the real D500: 3.42 criterion 7's checks
were met as 3.140's L0.6 on 2026-11-26 (recorded in 3.140's log; 3.42's own
file still reads "deferred") (0 CRC failures in 12,530 packets,
9.90 Hz, a taped wall at 182.5 cm against 182.9, an object dead ahead at
+1.0 deg). **Before the first feedback
frame** (and whenever feedback is stale) the body refuses every non-zero
command and verb `no_feedback` (3.34), so the table's gaps there are moot
(`tests/test_startup_race.py` pins the first-frame case). The decision
behind the reverse row:
[architecture spec](../../safety/ARCHITECTURE.md), "A body that cannot see
astern does not reverse".

## Interfaces

**`SafetyController(robot, min_distance_cm=20.0, sensor_to_bumper_cm=0.0)`**

| Method | Returns / raises |
|---|---|
| `check_and_execute(action, speed=, duration=, angle=, line_up=, legs=, cap_m_s=, arrived_at=)` | `cap_m_s` (3.250): see "The speed cap". `arrived_at` (3.410): see "One request's time". The body's result dict. Raises `SafetyViolation` on a veto, or when a guarded verb achieved under `VERB_MIN_MOVE_M` / `VERB_MIN_TURN_DEG`; `ValueError` on an unknown action. A straight verb's `speed` (default 50) sets its bar (3.44). 3.228.B: with `defer_astern_occluded` (the body's `vets_moves_on_server()` returned exactly True: `RemoteRobot`, through `_HaltGate`), a REVERSE whose clearance is `(0.0, "astern_occluded")` is not refused here but dispatched to the body, whose robot server vets it again against its own 20 Hz retrace track (rule 4); every other refusal is unchanged, and a body that does not say so (every robot-server backend) never defers. 3.248 widened it: a REVERSE short of room whose source `_rear_unseen_shortfall()` names -- `astern_occluded`, `retrace`, or a `scan_footprint...` corridor return (never a drop or stairs zone) -- is deferred the same way (the server's track is sampled at 20 Hz and it may line up). `line_up=True` (3.248; the robot server passed it for driver `brain`'s REVERSE only until 3.256, and since then for every driver's REVERSE -- the user's D1, a person's D-pad REVERSE lines up too -- `robot/server.py` `line_up_for()`; popped here, never passed to the body): a REVERSE short of room with such a source (and a track) first calls `_line_up_for_reverse()` -- `_line_up_turn()` asks `RetraceTrack.line_up_deg()` for a turn (clockwise positive, the project's heading sense) after which the covered room exceeds the bar plus `LINE_UP_GAIN_CM` AND the corridor astern of the scan, masked and rotated to that heading, does too; the turn runs as an ordinary LEFT/RIGHT verb through `_check_and_execute()` (every turn vet applies; the angle rounded half up, at least 1 deg) -- then the reverse is judged again as before; at most `LINE_UP_TRIES` line-ups while the room stays short. A line-up turn that is refused refuses the REVERSE (`robot.stop()`, `SafetyViolation` naming the line-up): a REVERSE dispatched after that stop would end at once yet read as done. One that a stop cut short (the body's `stop_count` moved past `verb_stop_baseline()`, the baseline the turn itself ends against) or another driver's verb superseded (drive: ros, `{"superseded": True}`) returns a REVERSE-shaped result (`moved_m` 0.0, `stopped_short: "stopped"`, `line_up_turned_deg`; a superseded turn's own result), and no REVERSE runs; a turn refusal that follows a stop (the count past the baseline by more than the refusal's own one) also reads as stopped: a person's Stop reads as a stopped verb, never as a safety veto. A corrective (second) line-up after the first already gave room above the bar is first checked against every turn vet over its whole angle (tilt, `pivot_scale()`, drop and stairs pivots) and skipped if one would refuse it, so the room won is kept (`/code-review` on `7bb7774c` and `084b7606`). The brain's deferral needs a self box (`self_box_cm`): with none, a seen wall astern is refused in the brain as before. 3.253: in that `line_up` branch, `_settle_after_line_up()` runs first -- then the clearance is read again, and if it now has room (or a source that is not the unseen rear) no turn is made -- and again after each line-up turn that neither was refused nor superseded nor stopped, before its stop check: it polls the heading (`get_odometry()`) and `sensor_age_s()` every `LINE_UP_POLL_S` on `settle_clock`/`settle_sleep` (`time.monotonic`/`time.sleep`; a simulator with its own scan clock replaces both), and returns once the heading has stayed within `LINE_UP_STILL_DEG` for `LINE_UP_STILL_S` and the readings are younger than that stillness, or after `LINE_UP_SETTLE_MAX_S`; it commands nothing. None (no wait) for a body without `sensor_age_s` (every in-process one); a body whose `sensor_age_s()` answers None (a stale or absent sensor) waits the limit; with no usable heading, stillness is judged on the readings' age alone (a trade-off: without a heading nothing shows the body still turning, so a scan cast during a settle after 0.1 s can count; the line-up's turn verb is itself closed on that heading, so a body with none does not line up far); a stop (`stop_count` moving) ends it at once; it samples the track every poll (a body settling after the turn, unsampled past `GAP_S`, wiped it). The first wait is skipped with no track (nothing to line up), and both waits' stop checks use `verb_stop_baseline()` (the request's). A stop during the first wait returns a REVERSE-shaped stopped result and runs nothing. An unseen-rear REVERSE refusal ends with `_rear_diagnosis()`: ` [track N poses, M cells (oldest S s); best lane L cm at +D deg; scan A ms old; last drop: R T s ago]` (`RetraceTrack.describe()`, `best_lane()`), after the source tag, so `robot/veto_run.py`'s first `(tag)` is unchanged. 3.256 (D2, the user's "back out in legs"): `legs=N` (popped, never passed to the body; the robot server passes `LINE_UP_LEGS` for driver `brain`'s REVERSE, 1 for everyone else's, `legs_for()`) with `line_up` and a track runs `_reverse_in_legs()`: leg 1 is `_check_and_execute_leg()` -- the body above, unchanged but that `_line_up_turn()` now searches with `LINE_UP_GAIN_CM`, then `LEG_GAIN_CM`, and passes `on_cover=True` (every chosen turn keeps the outline, inset `PIVOT_COVER_INSET_CM`, on covered cells at every degree it passes) -- and raises as before. While fewer than N legs ran, nothing moved `stop_count` past `verb_stop_baseline()`, the result is not superseded, the wheels are measured, at least `LEG_GAIN_CM` of the asked distance (`_asked_reverse_m()`: the plan's target, else speed x duration) is left and fits in the time left (`LEGS_MAX_S` less `LEG_OVERHEAD_S`, at the asked speed, on `legs_clock`), and `reverse_clearance()` is an unseen-rear shortfall under the bar plus `LEG_GAIN_CM` (the leg ended at its lane's end), the next leg is `_check_and_execute_leg()` again with `leg_trigger_cm=LEG_GAIN_CM` (line up while the room is short of the bar plus that too) and `leg_target_m` (the plan's `target` capped to the distance left; without a plan, the duration scaled to it) and `leg_deadline` (the request's deadline: after its own line-up, the distance is cut again to what the asked speed covers before then -- review: a line-up's turns and waits can outlast `LEG_OVERHEAD_S`); its `SafetyViolation` is logged and ends the legs without raising (the refusal already stopped the robot). The result is the last leg's plus `legs` and `backed_m` (the wheels' travel over all legs); out of time with a leg still worth it, `stopped_short: "timeout"` and `VERB_MAX_REASON`. `WheelFeedbackLost` from any leg propagates (3.34: the next move cannot be closed either). The line-up's cover check (`on_cover`) tests the headings a turn passes, not the one it starts at (review: a doubt about the body's own cells must not silence every line-up) |
| `required_clearance_cm(v_m_s, creep=False)` | The straight-move bar in cm, as above |
| `scan_hint_m()` | The range the vet's scans ask for: half the chassis length plus 1.5 x the bar at the body's `drive.max_v_m_s` (about 0.94 m since 3.216; 0.85 m under 3.44) |
| `vet_wheel_velocity(left_rad_s, right_rad_s, revet=False)` | `(left, right, reason)`. `reason` is None when only slowed (a speed cap's scaling included, 3.250). `revet`: the wheel loop judging the speeds it reads back, at the line of the command that set them (3.447). Wheels unusable: pass-through if the body says `awaiting_feedback` (it refuses motion itself, 3.34); otherwise a non-zero command raises `WheelFeedbackLost` naming the body, and a zero passes (3.265). A forward or reverse component on a blind body with wheels is clamped to zero with `ahead_not_observed` / `astern_not_observed` in the reason; the loop writes the clamped command back, so a scan that returns does not restart it -- only a new command drives (3.144). That clamp leaves rotation to `pivot_scale()`, which on a body that `scan_expected()` refuses it too (`scan_unusable`, 3.274) |
| `run_verb(plan)` | `carry_out_verb()`'s `{"done", "ended", "reason"}`, after the settle pass when the plan asks for one |
| `forward_clearance()`, `reverse_clearance()` (both aged), `path_clearance()`, `footprint_clearance(direction, scan)`, `rear_clearance(scan)`, `pivot_scale(omega, scan)`, `pivot_blocked(omega, scan, exact)` | See above |

**Driver ranks** (`DRIVER_PRIORITY`): `twin-dpad` 30, `teleop-operator` 30,
any unnamed or unknown name 30 (`DRIVER_UNKNOWN = "unknown"`), `brain` 20,
`teleop` 20, `ros` 20, `twin-local-brain` 10 (a dead rank: the in-browser
brain was deleted 2026-09-25).

**`arbitrate(driver, now)`**, in order:

1. If `driver` is autonomous and not `ros`, and the world reports a nav2 goal
   `pending` or `active`: refuse `preempted`. An unreadable bridge counts as
   no goal.
2. If nobody holds the robot, or the holder is `driver`: allow. The holder
   is `driver` while any `/action` verb is being carried out, or a goal
   naming a person is with the bridge (`state["verbs_running"]`, every drive
   path, 3.76 A1; the goal since 3.82), else `driver` until
   `watchdog_timeout_s` after `driver_at`. A verb's end re-stamps
   `driver_at` if its driver still holds the robot, before the count drops,
   so a verb longer than the timeout never lapses mid-run; a person's goal re-stamps it only when
   the bridge took the goal, and otherwise gives the slot back to whoever
   held it if nobody has driven since.
3. Lower rank than the holder: refuse `preempted`.
4. Both autonomous: refuse `preempted`.
5. Otherwise allow (equal manual rank, or a higher rank taking over).

Allowed `/action` and non-zero direct `/wheels` set `driver`, `driver_at`
and `last_command_at` as soon as `arbitrate()` passes, before the command
runs. Under ROS drive `/action` never puts `last_command_at` back: it writes the
newer of its arrival time and the stamp (3.455, below). The claim stands even if the command is then refused or fails:
`ros_unavailable`, `safety_distance`, `no_feedback`, a 400 for an unknown
action, or `unsupported` from `/wheels` on a body without motors. `/stop` sets only `last_command_at` of the three; a person's also lapses the brain's claim at once unless a verb is running (3.76 K1). A zero direct
`/wheels` is never arbitrated and sets none of the three: from the holder
it zeroes the wheels, from anyone else it returns `ignored: true` (direct
drive only). Under ROS drive, `/wheels` is accepted only from `ros`, is not
arbitrated, and sets `last_command_at` and `last_ros_post_at`, never
authority. `POST /world/goal` arbitrates as `ros`, or as the person its
`x-driver` names (handoff 3b, Known gaps), and does not feed the watchdog.

**A person's move ends a nav2 goal too** (3.97, the user 2026-10-24:
one rule under every drive). `do_action` calls `begin_goal_end()` for a
person's (`DRIVER_MANUAL`) `FORWARD`, `REVERSE`, `LEFT` or `RIGHT`
(`BODY_MOVES`; never `LOOK_*`) before it reads `goal_stop["stops"]`: on a
world with `cancel_goal` and only while `goal_in_progress()` (a bridge
read new on a person's move -- arbitration reads the goal only for the
brain -- skipped under `drive: ros` while the ROS stack is down), it counts a stop and starts the same loop as
`/stop` below (`_count_goal_end()`, `_start_goal_end()`), without the
latch or `robot.stop()` -- the move itself runs. A move the safety layer
then refuses still ends the goal (the press is the take-over), and an
unnamed caller ranks as a person, so a script's `/action` move ends one too. Counted before the verb's
own count is read, so its own loop never reads as a stop that overtook it.
A move that a STOP overtook during that read counts nothing (3.454, below).
Under `drive: ros` the bridge's cancel on a `twin-dpad` twist (3.15) is
kept; the two cancels are harmless together. A goal that has not landed is in no
read; 3.456 (below) ends it.

**...and so does a person's `/wheels`** (3.335.C; the route had the gap
since 3.219's held press). `set_wheels` (not under `drive: ros`, where a
person's `/wheels` is refused `not_the_actuator`) calls
`person_wheels_take_over()` for a person's non-zero command, after the
battery ladder's refusal and before arbitration, as `do_action` calls
`begin_goal_end()`: in the request, so a command the safety layer then
refuses still counts and the count lands before the person's next command
reads `stops`. A post that a STOP overtook during its read counts nothing and
leaves the read due (3.454, below), unless the driver's newest post arrived after
both the STOP and the newest goal that the bridge took or has now (`newest`,
`goal_stop["goal_no"]`; one refused or failed gives the number back): that post made
no read of its own, so this read, if it found a goal, ends it for that post.
Not on every post, because the goal read is a bridge request
and a held press re-posts every 250 ms (the joystick up to 10 a second).
`person_wheels[driver]` keeps a count of the driver's posts (`seq`), the
last non-zero one (`post_at`), whether a zero ended the stream (`ended`;
`person_wheels_release()` marks it and keeps the entry), the
`(goal_stop["stops"], goal_stop["gen"])` the stream has seen (`mark`),
whether a read is out (`reading`) and when a failed read is retried
(`retry_at`, `retry_s`). A read is due once per press, as `/action` reads
once per verb: on a stream's first non-zero post (the driver's first,
after a zero from them, or after a silence longer than
`watchdog_timeout_s`, counted from when the last post went on). Within a
stream it is due again after a goal-ending stop or an accepted goal (both
move `gen`: a goal sent mid-stream, the person's own tap too, is ended by
their next non-zero post, as a verb after a tap ends the tap's goal), and
after a read that failed (`read_goal()`, which `goal_in_progress()` now
wraps, tells a failure from "no goal") at `retry_at`, counted from the
read's end and doubling from `watchdog_timeout_s` to 30 s. One read per
driver at a time: `reading` is set under `goal_gen_lock` before it, and
that driver's posts meanwhile go on without one. One read, not two: a goal
found is counted and its loop started here (`_count_goal_end()`,
`_start_goal_end()`, as `/stop` does), unless the loop that owns the current
generation already counted a stop (`goal_stop["counted"]`, set by
`_count_goal_end()`: a Stop, or another person's press, while nav2 still
reports the goal it is cancelling; counting again would make each person's
stream read and count in turn) and has not yet seen its goal over
(`goal_stop["over"]`): after that, even during the read, the loop only
settles, and the goal found gets a loop of its own (the answer may be the
older goal; ending it twice is the safe side). A lease's lapse counts no stop, so a press
during its loop still counts, as a verb's `begin_goal_end()` would. With a
goal found the mark is then the counters as they stand; with nothing counted it stays the one taken before the read, so a
goal accepted during the read is read again by the next post. A post whose read was overtaken by a newer post from the same driver
(a zero included: a page-hide beacon or a second tab can pass the page's
one-post queue) is dropped, answered `ignored`, never driven. A world
without `cancel_goal` is never read. As with `/action`, under
`drive: direct` a hung bridge holds the post that reads for the client's
timeout (2 s; the watchdog stops the wheels meanwhile). Entries quiet for
60 s are pruned. `tests/test_person_wheels_ends_goal.py`.

**Stop ends a nav2 goal** (handoff 2026-10-02 1b; completed after
`docs-review/SPEC-REVIEW-3.md` V1-V2). `POST /stop` -- unless its
`x-driver` is autonomous and not `ros` (the brain), which spares the goal
-- bumps `goal_stop["gen"]` and sets `goal_stop["hold"]` before
`robot.stop()` (3.76 K1, below), and after it starts a daemon thread
`_end_goal_after_stop(gen)` (`stop-end-goal`), when the world has
`cancel_goal` (`RosWorld`). Every
`GOAL_STOP_POLL_S` the thread, under `goal_stop_lock` (held across the
bridge calls), reads
`world_model.get_goal()` and re-sends `cancel_goal()` (`DELETE /goal`)
while the goal is `pending` or `active`; once it is neither it waits
`GOAL_STOP_SETTLE_S` and clears the hold. An exception (bridge down,
timeout) is logged once and retried, still holding. While the hold is set,
a non-zero `/wheels` from `ros` is treated as zero: under ROS drive it is
applied as zero; under direct drive it takes the zero-command branch. A
newer stop or an accepted `POST /world/goal` bumps the generation, so one
loop runs at a time and never cancels a new goal (the goal route sets it
under the same lock). A stop that ends a goal (every stop but the
brain's) also counts itself in `goal_stop["stops"]`, which only those stops
move. The goal route reads that count
as the request arrives -- before arbitration and any wait on
`goal_stop_lock` -- and, only when `set_goal()`'s answer is `accepted: true`
and no stop has been pressed since, bumps the generation and clears the hold
(3.82). A goal a stop overtook while it waited for the lock is answered
`{"accepted": false, "reason": "stopped"}` without being sent; another goal
accepted meanwhile does not make it stale. A goal the bridge took while a
stop was pressed is answered `stopped` too (the stop's loop ends it, and the
person's claim is given back):
a refused goal (bridge unreachable, its 409, nav2 down, `accepted: false`)
never existed, so the stop's loop keeps ending the goal it was for and
keeps its hold; and a stop that landed while `set_goal()` was in flight owns the
newer generation, so its loop, waiting on `goal_stop_lock`, ends the goal
just taken. `goal_stop` has its own lock,
`goal_gen_lock`, never held across a bridge call; `/stop` takes only that
one, so it answers at once while the bridge hangs (3.76 A8). The loop
clears the hold only if its generation is still current (and then sets
`goal_stop["ending"]`, the generation `/stop` gave it, back to None). A verb
allowed through on the ROS drive path lifts the hold, as it lifts
`RosDriveRobot`'s own stop hold (`lift_hold_for_verb()`, 3.84): under
`goal_gen_lock`, and only if `goal_stop["stops"]` is still the count `/action`
read as the request arrived -- a verb a stop overtook is not run and is
refused `stopped`, and the stop keeps its hold. `goal_stop["lifted"]`
counts the verbs running with the hold lifted, keyed by the stop count they
lifted it under; when the LAST one lifted under the newest stop ends
(`rehold_after_verb()`, in a `finally`; one lifted before a newer stop
neither counts nor re-holds), the hold is set again if a stop's
loop is still ending a goal and is the current one (`ending == gen`; an
accepted goal clears `ending`), so nav2's `ros` commands for the stopped goal
stay at zero after a person's move; the loop keeps cancelling and lifts it
when it settles. The watchdog does none of this; it calls `robot.stop()`.
(An `/action` STOP is answered by `/stop` itself since 3.76 K1, below.)

**A person's Stop is the last word over autonomy** (3.84, decided with the
user 2026-10-15). A `POST /stop` whose driver ranks as a person
(`driver_priority() == DRIVER_MANUAL`: `twin-dpad`, `teleop-operator`, an
unnamed caller, any unknown name) sets `goal_stop["autonomy_stopped"]`
(`{"by", "at"}`, under `goal_gen_lock`) BEFORE `robot.stop()`, whatever the
world. While it is set, `person_stop_refusal()` refuses every command from
an autonomous driver other than `ros` (`is_autonomy()`: `brain`, `teleop`)
with `reason: "person_stop"`, before arbitration: `/action`, a non-zero
direct `/wheels`, and a `POST /world/goal` naming `brain` (explore names
itself since 3.84; the latch is re-read under the goal lock, and a brain
goal under it answers `person_stop` whether or not it is stale, 3.76 K1).
A brain command refused on arrival lets go of the robot too
(`lapse_refused_claim()` with the claim's stamp read on arrival, 3.76 K1).
`/stop` counts its stop (`stops`, `gen`, the hold) in the same
`goal_gen_lock` step as the latch, before `robot.stop()`, and starts the
goal-ending loop even if `robot.stop()` raises (3.76 K1: counted after it,
a goal landing in between was accepted -- a brain goal under the latch, or
a person's tap the Stop then cancelled). Every `/action STOP`, from anyone,
is answered by `/stop` (never arbitrated). It is read again
at execution, because an autonomous verb's arbitration can wait on the
bridge: a direct verb under `motion_lock`, a ROS verb in
`lift_hold_for_verb()` under `goal_gen_lock`. Just before that read the
server takes the robot's `stop_count` and hands it to the verb as
`robot.interface.VERB_STOP_BASELINE` (a context variable): `carry_out_verb()`,
`SafetyController.run_verb()`'s settle and `RosDriveRobot._begin()` use it
as their stop baseline instead of reading the count later, so a Stop that
lands between the read and the verb's first motion (the Stop latches before
its `robot.stop()`) ends the verb unmoved -- `_begin()` then returns an
already-superseded generation and leaves the Stop's own hold in place
(`RosDriveRobot.stop_count` is its own stops plus the inner robot's, so a
stop made on the inner robot directly counts too). Under a person's
latch set by the time a brain verb ends, every answer but a fault (`FAULTS`:
`no_feedback`, `ros_unavailable`) becomes `person_stop` -- cut by the Stop, ended unmoved by the
baseline, or read as a veto because of the Stop's zeroing; a move that ran
is recorded as that refusal once, a refusal already recorded is not
recorded again -- and any answer that is not a move lets go of the robot. A brain command refused at execution
(`person_stop`, or `stopped`) had been given the robot by arbitration; its
claim lapses at once (`lapse_refused_claim()`), only if `driver_at` is still
that command's own stamp (`verb_running(stamped=...)`), never a newer
one's; `autonomous_at` keeps it (the house swap stays refused: the safe
side). A direct verb sets `verb_active` before taking
the baseline, so a watchdog stop cannot land in between. Nothing is logged
under `goal_gen_lock`. A direct `/wheels` takes
`stop_count` before its vet and, if any stop landed by the end of its write
(`/stop` never takes `motion_lock`), zeroes the wheels again and answers
`person_stop` (the brain, latched) or `stopped`. The latch never refuses (a
command that a STOP overtook is another matter, 3.454 below):
any `/stop`, `DELETE /world/goal`, a person's verbs and goals, unnamed
goals (ranked `ros`, today's behaviour), and `ros`'s `/wheels` (the hold
governs those). `brain`, `teleop` and `ros` stops set nothing. Only
`POST /autonomy/resume` clears it, which the brain sends when a mission
starts (`RemoteRobot.resume_autonomy()`, in the brain's start route once the start is not refused, before the mission is built): a
person's next verb or goal does not, so a mission the person stopped can
never drive again. A start refused after the lift (400, 403, 409, any
error) began no mission, so the brain puts the latch back with
`POST /autonomy/relatch` (3.76 K2), which only latches and keeps a latch
a Stop during the build set since.

**A person's command that the server had before their STOP** (3.454) does not
start to move the robot after that STOP has run, wherever it waited and
whichever way it is carried out. One that arrives after the STOP is not touched.

* `ArrivalOrder`, the outermost middleware, gives each HTTP request the next
  number of one counter as uvicorn hands it over: the headers are in, no thread
  has been asked for and `require_secret` has not run. `REQUEST_NO`, a context
  variable, carries it into the route's thread.
* `stop()` raises `goal_stop["halted"]` to its own number for a person's Stop, in
  the lock hold that sets the latch, before `robot.stop()` and in every world. All
  the ways a person stops the robot are that function: `POST /stop`, `/action`
  with `STOP`, `POST /power/shutdown`. The shutdown signal's stop has no request,
  so it takes a new number and is after all the server has. `halted` only rises,
  and a mission's start leaves it. The brain's stop and `begin_goal_end()` do not
  write it.
* `overtaken(driver)` is true for a command whose number is below `halted`, from
  any driver but `ros` and autonomy: the latch binds the brain and the hold binds
  nav2. A person's motion with no number is never overtaken, and is logged once.
* It is refused `stopped` through `refuse()`, HTTP 200. A goal is answered so
  without being recorded or counted, as one that a STOP overtook at the bridge is (3.82). As every refusal, it becomes
  `last_stop_reason`, so after a dropped tap that reads `stopped` and not `person_stop`.

| Path | Where it is asked |
|---|---|
| `/action` | after the battery ladder and before the goal read; after that read, before arbitration; at execution |
| ... through ROS | in `lift_hold_for_verb()`, in the lock hold that would lift the hold |
| ... direct, and the `drive: ros` fallback | inside `motion_lock`, after `VERB_STOP_BASELINE` is set (the fallback's from `robot.inner`, the body it drives) |
| `/wheels`, non-zero | before `person_wheels_take_over()`, after it, and inside `motion_lock` after `stops0`. A zero is never refused |
| the "move" count of `begin_goal_end()` and `person_wheels_take_over()` | under `goal_gen_lock`: an older command does not end a goal sent after the STOP |
| `POST /world/goal` | right after `stops` is read; from there `stops` covers it (3.82) |

A STOP writes `halted` and then stops the robot, so either the test sees it or the
stop count passes the baseline and the verb ends unmoved. A command dropped at one
of the first two checks leaves the driver as it was. One dropped at execution had
claimed the robot already, and the claim lapses on silence. It also reads as motion
to the battery ladder (`stopped` can be a verb cut mid-motion), which only puts off a
reading at rest.

Not covered:

* The STOP's own wait in the browser: behind six open requests it was about 2 s with
  a healthy bridge and 4 s with a hung one (simulator, 3.454's trials).
* A STOP that waits for a pool thread: until it runs, older commands go on.
* A tap that the server gets after the STOP though the finger was first: another
  connection, the tunnel, or a CORS preflight on a twin from another origin. It
  drives.
* A held press on a second phone posts every 250 ms. Its next post is a new command.
* The page's second stop of one tap writes its number too, up to about 2 s after the
  tap with a hung bridge. A press between the two that still waits is dropped.
* A camera step that passed the check just before the STOP finishes.
* A brain verb that waits while a person's Stop is latched and a new search lifts it.

**A goal that the server had before a person's move** (3.456) does not outlive the
move, also when its post is still on its way to the bridge, where no read shows it.

* `person_moved()` raises `goal_stop["moved"]` to the move's own `REQUEST_NO`, under
  `goal_gen_lock` and before the move's goal read: in `begin_goal_end()` for a
  driver, ROS up or down, and in `person_wheels_take_over()` for every post. So a
  zero, a camera step, the brain, `ros` and the shutdown's own goal end never write
  it, and a move that the safety layer then refuses does. It only rises.
* `world_goal_set()` asks `move_overtook_goal()`: is its own number lower? Before the
  post, inside `goal_stop_lock`, such a goal is not sent. Once the bridge has taken
  it, in the lock hold that would accept it, it is ended by
  `_end_goal_unstopped("move", verbs_too=False)` and a loop of its own. A Stop counted
  since, or the lease of a mission that is over, goes first. A tap that still turns
  under `drive: ros` turns on, and the hold is set as it ends. A goal with no number
  is never ended so.
* The answer is `accepted: false`, `reason: stopped`, "a person drove after this goal
  was sent; it was not kept". No stop is counted for it, so a goal sent after the move
  is kept, and the brain's lease is not touched. A goal that the move's own read finds
  is ended by 3.97's count, and is answered as one that a stop overtook. So is one
  that waits as the read finds an older goal.

The move writes and then reads the bridge. The goal lands and then compares. So the
goal is ended by the number, or the read finds it.

Not covered:

* A person's or an unnamed goal whose post got no clear answer. It is answered
  `ros_unavailable` before the comparison, and 3.452.B's loop ends such a goal for
  autonomy alone, so one that lands after the move's read lives.
* A move whose own read is still out ends a goal sent after it, if that read finds it.
* A held press's next post, while nav2 still shows the goal that the number ended, counts
  a stop (as after a lapse). What it then refuses, that post ends anyway.
* The brain may send its next goal once the person's claim lapses: a move latches nothing.
* A press on `/wheels` while the tilt guard backs off. It is answered `tilt` before
  `person_wheels_take_over()` and leaves no number, so a goal still on its way lives.
  It may drive once a person has cleared the guard. A later press or a Stop before
  that ends it. Whether nav2 still holds it by then is not checked. A tap does leave
  its number.

**A verb that waited on the bridge, under `drive: ros`** (3.455). A person's verb
reads the goal before arbitration and the brain's in it, for up to 2 s each. The
actuator's posts keep `last_command_at` fresh meanwhile. `do_action()` used to write
its arrival time over them, so a watchdog poll before the next post read a silence of
2 s and ended the verb before it moved (13 of 60 waiting verbs; simulator, stub bridge,
trials). Now it writes `max(stamp, arrival)`. There is no lock: a post that lands in
between leaves a stamp one post (50 ms) old. `/wheels` under `drive: direct` still
writes its arrival time, on purpose. It is a standing command, and that stamp ends it
at the next poll when it waited longer than the watchdog's second.

`ended_unmoved()` answers a body move that a stop ended before any wheel command but
zero ran: `executed: false`. The reason is `person_stop` for the brain under a person's
Stop, the battery ladder's own while it refuses the driver, else `stopped`, whose detail
says "a person's stop ended this ..." (`overtaken()`, asked first), "the watchdog stopped
this ..." (`state["watchdog_stop_from"]`) or, of any other stop, "a stop ended this ...".
A `/wheels` command that a stop overtook between its stop count and its write says the
same three ways, composed once the wheels have their zero (`landed_on_wheels()`, 3.462). A shutdown's
stop ranks as a person's, and is "a stop" there.
The twin reads how these sentences begin, so they are held in `SAID`
(`tests/test_stopped_says_who.py`). "Ran" is `RosDriveRobot.wheel_drives`, compared across the verb. Any other
writer's command raises it too, so the answer can only err toward what it said before,
`executed: true` with `superseded`. `last_stop_reason` is this `stopped` only after a
watchdog's stop, which writes none itself. After any other stop the answer leaves the
field to that stop (`person_stop`, `driver_gone`); one that records no reason (the
brain's own Stop, the battery's check at rest) leaves the older one there.

Not covered:

* A verb that drove and was then cut, and a tap that the same person's next tap
  replaced before it moved, still say `executed: true`. The replaced tap's twist may
  still be on its way, so the server cannot say that it did not run.
* A plugin that died during the wait gives no fallback: `_carry_out()` asks `ros_up()`
  with the arrival time. The verb stands until the watchdog ends it, and says so.
* After a stop, a new press within the 0.6 s hold lifts it. An old twist that arrives
  just then could drive for one post, after the answer.
* A direct or fallback verb that a STOP ends between its last check and its first motion
  still says `executed: true`. The watchdog cannot cut those (`verb_active`).
* A `/wheels` post that waited runs up to one poll and is answered `executed: true`.

**A start tapped before a person's Stop** (3.399.R). A start lost on the way
for a while used to lift the Stop tapped after it. `StopMarks`
(`robot/server.py`, all of it under `goal_gen_lock`) now counts persons' Stops,
and a start says which ones its page knew of.

* The mark is `stop_mark: {run, count}`, on `/health` and in `/stop`'s answer.
  `run` is a random name made when the server starts. `count` is the number of
  taps counted in that run.
* `POST /stop` takes two headers, and its body stays `{}`. `x-stop-tap` is the
  tap's ID (`ID_PATTERN`). One ID counts once, so a second `/stop` of the same
  tap adds nothing. A person's Stop with no ID, or a bad one, is counted and no
  start can list it. `none` is a stop that nobody tapped, such as this server's
  own as it goes down: it latches and is not counted.
  `x-stop-ends: search` says that the tap also goes to the brain's
  `/mission/stop` (Home's Stop, Record's Stop and Close). The latch keeps it,
  and the refusal then reads "pressed Stop on the search".
* `POST /autonomy/resume` takes `mark`, `stops` (the IDs of the page's own Stops
  tapped before the start, at most `OWN_STOPS_MAX`, 64), `start_id` and `lift`.
  It checks and lifts in one hold of the lock. A refusal is a 200 with `refused`
  and the present mark, and it changes nothing else, the last trip included.

| `refused` | When |
|---|---|
| `voided` | This `start_id` was undone before |
| `person_stop` | A schedule's start (`lift: false`), with autonomy latched, or a person's Stop still owed (3.448.B, below) |
| `restarted` | The mark is of another run, or counts more than this one has |
| `stopped_since` | A Stop counted since the mark is not in `stops`, whether or not its latch still stands. Every one is read. One older than the last `STOPS_KEPT` (1,000) is one not listed |
| `no_mark` | No mark, and a person's Stop is latched. A lapsed lease is no person's Stop |

* The server keeps the last `STARTS_KEPT` (200) starts by ID, each with the latch
  it lifted and the mission it opened. `POST /autonomy/void {start_id}`, and
  `/autonomy/relatch` with a `start_id`, undo that start alone (`undo_start()`):
  its mission is closed, and its latch goes back if no start was accepted since
  and no Stop counted since. A second undo changes nothing. An ID the server does
  not know is kept as undone, so its resume is refused if it lands later.
* A brain whose resume got no answer refuses the start and sends the void until
  it is answered ([mission engineering](../mission/ENGINEERING.md)).
* After a tap on Home's Stop, or on a walk that the autopilot drives or is about to
  on Record's Stop, or on Close with its search running or starting, autonomy is
  latched as after the STOP bar. Schedules stay held until
  the next Start whose first command is accepted (3.448.B, below).

**A person's Stop is owed until a person's search has begun** (3.448.B). The latch
is in the memory of the robot server, and a start lifts it before its search runs.
So a restart, or a brain that died with its start half made, lost the Stop, and the
next schedule drove. `StopOwed` (`robot/stop_owed.py`) keeps one fact beside the latch.

* `owed` is set in `stop()`, in the hold of `goal_gen_lock` that sets the latch, by
  every person's Stop but two: `x-stop-tap: none`, and the Stop inside a person's Shut
  down (`SHUT_DOWN_TAP`), which is counted as before. The brain's `/stop` does not set it.
* `mission_moved()` clears it: a mission that a start opened, still open, had a command
  accepted (it may be the camera's: a search looks to the center first, and a command
  counts before its veto). A Stop, a void, a relatch and a close all shut the mission, so a start that
  was undone, or whose brain died in the build, clears nothing.
* A schedule's start is refused `person_stop` while it is set, latched or not. With no
  latch `stopped_by` reads "an earlier Stop". The brain writes that due time off as
  `skipped`, `person_stop_latched`, at once: under a latch it waits up to 600 s.
* Nothing else reads it. A person's start, with any mark or none, is answered as before.
* On disk it is `no_stop_owed.json` in recordings/robot, beside the schedules' recordings/schedules, so
  a release that keeps the schedules keeps it. The file is there, with one fixed line,
  only while nothing is owed. Missing, empty, cut off, other bytes or unreadable all read
  as a Stop owed. After the first start of this code schedules wait for one Start that drives.
* `set()` and `clear()` set a flag and an event. One thread does the disk, with no lock
  held: `/stop` never waits for it. The thread looks at the flag again before the rename
  and after it, so a Stop in between takes the file away. A failure, the folder's
  fsync included, is logged, tried again every `RETRY_S` (1 s), and reads `stop_file: failed` on `/health`. A file that
  cannot be removed is emptied. The server's end waits up to `CLOSE_WAIT_S` (1 s) for it.
* `ROBOT_STOP_FILE` names another file. `off` keeps none and is for tests: `/health`
  then says `stop_file: off`, and a restart forgets.

Not covered:

* **A start with no mark after a restart of the robot server, over an earlier Stop. It
  is still accepted:** `owed` holds schedules only. So is one after a brain that ended (a
  deploy, a reboot, a crash) while its void or its put-back had no answer.
* A robot server that hung and was then killed: a `/stop` it never handled is in no file.
  The page says that the robot has not answered.
* A process killed, or a power cut, between a Stop and its file's removal: the Stop is
  lost for schedules. In the simulator's cloud container the file was gone 0.44 ms after the
  Stop (median of 300; the longest 2.4 ms). A kill between the thread's look at the
  flag and its rename, with a Stop in that gap, is the same: 0.03 ms (the longest
  0.12 ms). The Jetson's disk is not measured.
* A Stop taken by a robot server older than 3.448.B, which leaves the file as it was:
  after a rollback the file has to be removed (`RELEASES.md`).
* A Stop sent to the brain alone (`/mission/stop`: a script, a page with no robot
  address). It ends the search and has never latched. Later schedules run.
* A lapsed goal lease (3.145) holds schedules until the next start, and a restart
  forgets it. It is no person's Stop.
* A person's Start whose search ends before any command of it was accepted leaves the
  Stop owed: later schedules are skipped until a Start that gets one.
* A disk that goes read-only for good with the file on it: memory holds the Stop and
  `/health` says `stop_file: failed`, but after a restart the old file reads as nothing owed.
  So with a Stop, a failed try and the server's end all in one try of a bad disk: the
  thread ends without one more, and the log says so.
* A tool that sends `/autonomy/resume` as `brain` and then drives
  (`tools/rover/contact_runs.py`, on the user's typed yes) ends it as a search does.
* Two robot servers of one checkout on two ports write one file, unless
  `ROBOT_STOP_FILE` names one for each. A file that one of them wrote can hide the other's Stop after a restart.
* A Stop the robot never got. A start delayed past it is accepted if that Stop was
  tapped on another phone, or if the start's answer is lost too. (The phone that
  tapped both, and hears the answer, stops the search again.) The page of the Stop
  says that it did not reach the robot, or that the robot has not answered.
* A start with no mark, delayed past a Stop, when a later start has lifted that
  Stop or the server has restarted since. An older page and a script send none.
  Nor does a page that has not read a mark yet, or whose brain's `/health` has no
  `stop_mark`.
* Record's Stop and Close on a walk that the autopilot does not drive, while
  another page's search drives the robot. They end the phone's own walk and send
  the robot nothing. The STOP bar is up then, over the full screen too, if the page is
  connected to the brain or the robot, and its tap reaches the robot (session management, M104).

**The brain's goal lease** (3.145; 3.135.B's F6g/F7g). Under `drive: ros`
nav2's wheel posts feed the watchdog, so a goal the brain sent drove on to
its end after the brain died or froze. Now a goal lives only while its
brain does. `RemoteNavigator` names itself with `x-lease-id` (a uuid per
navigator, so a restarted brain beating as `brain` never keeps a dead one's
lease) and, from its first goal to its close, beats
`POST /autonomy/heartbeat` every `HEARTBEAT_S` (0.25 s) on its own thread
(a long tick never starves it). The route is `async` on the event loop and
only records the beat under `goal_gen_lock`. An accepted goal from an
autonomous driver whose `(driver, lease id)` beat within
`watchdog_timeout_s` arms the lease (`lease`: owner, id, the goal
generation `gen`); its reply carries `leased`, and the navigator warns on a
goal accepted unleased. A brain that never beats (older than 3.145) arms
nothing and keeps the old behaviour; a person's or an unnamed goal replaces
any lease. Every watchdog wake, `lease_lapsed()` drops a lease whose
generation moved on (a Stop, a person's move, another goal) and, when the
owner has been silent past `watchdog_timeout_s`, ends the goal the way a
Stop does -- the hold set at once (nav2's next post zeroed), a new
generation for `_end_goal_after_stop` on its own thread -- without counting
a stop (a person's command in flight is never read as overtaken), counts it
(`/health` `goal_lease.lapses`, `last_refusal` `autonomy_lapsed`) and sets
the autonomy latch with `lapsed: true` unless a person's Stop holds it. While
latched so, the brain's verbs and goals are refused `autonomy_lapsed`
(`RemoteRobot` and the runner's gated navigator raise `AutonomyLapsed`, and
the mission ends `failed` naming it), until `POST /autonomy/resume`; a
relatch for a start then refused puts it back as a lapse (`resumed_from`).
`DELETE /autonomy/heartbeat` RELEASES the lease as the mission ends
(3.452): in that request the hold is set and the ending loop starts
(`_end_goal_unstopped()`), if the goal is still the brain's, with no latch
and no lapse. It takes `goal_gen_lock` only, so a hung bridge never delays
it. The lease id is retired; the last `LEASES_RETIRED_KEPT` (16) are kept.
The answer says `retired: true`, on every repeat, only if this server took a
goal of that id (`lease["taken"]`): a server restarted since knows of none, and
the brain still sends its cancel. A later post of that id with no clear answer
takes it out again, since nav2 may hold a goal that no lease covers; a release
that ends a live goal itself puts it back. A goal that names a retired id is
refused `mission_ended` before the bridge, or ended as the bridge takes it,
and a late beat of one is not heard. A live goal of that id taken without a
lease is ended too. A goal post out at the bridge is noted (`lease["posting"]`):
with no goal of that id live yet, its release sets the hold alone, and
`goal_post_over()` settles it (M146). A goal taken is ended, and a refusal
lifts the hold if no Stop or loop owns it by then.

**A goal post with no clear answer** (3.452.B, M152). `goal_never_taken()`
tells a refusal (no goal at the bridge for certain: the pose read failed, the
connection was never made, a 401, a 404, a 503 with the bridge's own `error`)
from an open answer (a read timeout, a proxy's page, any other status). After
an open answer to an autonomous driver, whose sender is told `ros_unavailable`,
`goal_post_over()` holds nav2 and starts the ending loop at once: no release
or lapse is waited for, and there is no latch, no lapse and no counted stop.
The loop spares one goal, `goal_stop["known"]`: the bridge's `goal_id` of the
last goal this server took, whoever sent it. The hold is lifted at the first
read that shows it. Every other live goal is canceled. `known` is cleared by
all that ends that goal (a Stop, a person's move, the battery's Reserve, a
release, a lapse, `DELETE /world/goal`) and by a goal taken without an id; with
none known, whatever is live is ended, a person's goal too. No loop starts
while a lease, or this navigator's own earlier goal, is at the current
generation (its release or lapse ends what is live), nor while a loop has not
yet seen its goal over. A post whose own mission was released while it was out
is not left to another navigator's lease: whatever is live is ended. A verb
that is already turning under `drive: ros` turns on, and the hold is set as it
ends (`hold_nav2(verbs_too=False)`). The post can still land, so while
`unclear` is set (until a loop has read on so, or a goal is taken) every
ending loop, a Stop's too, reads on for `GOAL_LANDS_S`
(1.5 s) after its last clear read of a live goal, and cancels what turns up. A
shutdown clears `known`, so nothing is spared any more, and waits for the loop
at work, also for one that found a goal after it had read none, but not for a goal that lands after the server is down. Known
limit: a mission's next goal after its first one ended still counts as
covered by the lease, so an orphan of that post drives until the next goal,
the release or a lapse. While the bridge hangs, or answers every goal route with an error,
nobody can tell which goal nav2 has, so the hold stays: a person's goal stands
still too. A Stop and the D-pad work, and the next goal taken ends the hold.
`/health` `nav2_hold` (`held`, `why`: `stop`, `move`, `battery`, `release`,
`lapse` or `unclear`, `held_s`) shows it; it is description, never a verdict.

A verb that lifts this hold gives it back as it ends. The hold binds nav2's posts only, never a D-pad. The brain sends the release before anything that waits
on the bridge, and no cancel once its id is retired. An id that has beaten
and is silent past the lease when its goal is posted, or when the bridge
takes it, has lapsed (M144): refused, or leased from its last beat, so the
next wake ends it. It is not judged at the post while the event loop is late
(beats may be waiting), and it latches nothing out if a new mission has
opened since its last beat: its goal is refused or ended all the same.
`beats` is never pruned, or such an id would read as one
that never beat. A `DELETE /world/goal` keeps the lease. A wake more than three periods late
(the event loop held, the beats waiting with it) skips the judgement once,
never twice running. Known limits: the lease proves the brain's process is
alive, not its loop (B3.3's tick guard ends a wedged mission, whose end
then releases the lease); a release that no try got through ends as a lapse; after a lapse with no goal active the latch still
holds the brain out until a start.

**ROS liveness** (handoff 1d; refined by `docs-review/SPEC-REVIEW-3.md`
V7-V9). Under ROS drive, `ros_up(now)` is true when the actuator's last
`/wheels` post is younger than `ROS_SILENCE_S` AND `robot.bridge_up()`.
`RosDriveRobot._send()` marks the bridge down on a transport error
(connect, timeout) or a 5xx; a 4xx is the bridge answering, so it does not
mark it down and clears an earlier mark, as does any successful send.
`bridge_up()` never blocks: while down it answers false and starts at most
one background `GET /health` probe per `BRIDGE_PROBE_S` (the probe's
constants are in [body engineering](../body/ENGINEERING.md)); a 200 marks
the bridge up. So the first `bridge_up()` after a mark always answers false,
and the probe runs only when something asks. While the bridge is down, an
actuator `/wheels` post still stamps `last_ros_post_at` but is answered
`ros_unavailable` (unlogged, at 20 Hz) and moves nothing, so a person on
the fallback is the only writer. `/health` publishes `drive.bridge_up` and
`drive.ros_post_age_s` beside `drive.ros_up`.

**A silent actuator's standing command** (3.254). Under ROS drive, each
`wheel_loop()` tick in which the wheels are commanded to turn, no verb is
running (`verb_active`), the tilt guard is not backing off, and the last
`/wheels` post is `ROS_SILENCE_S` old or older, `ros_silent_stop()` calls
`robot.stop()` and records `ros_unavailable` for driver `ros` -- once per
silence (`state["ros_silent_stop_for"]` holds the post stamp it stopped for),
so a person's fallback verb later in the same outage is never cut by it. So
a command ROS left standing stops within `ROS_SILENCE_S` plus a wheel tick
of the last post (0.47-0.54 s after the last post measured, in process and over real processes; 0.95-0.97 s after the kill at the watchdog before),
not at the watchdog; a silence shorter than `ROS_SILENCE_S` changes nothing.
It is the watchdog's `robot.stop()`, so what follows a stop follows it:
under ROS drive the 0.6 s stop hold (`STOP_HOLD_S`) and the zeroing of every
`twist_mux` input, so a silence of 0.5-1.0 s that then ends stops the robot
and holds ROS's resumed posts at zero for 0.6 s, where before it drove
through anything under the watchdog's 1.0 s. It is an earlier stop for one
cause, not a fourth failsafe: the watchdog
below is unchanged and still stops every silence. Not under direct drive,
where `/wheels` is arbitrated and silence is the watchdog's alone.

**The watchdog** (`watchdog_loop()`): every `WATCHDOG_POLL_INTERVAL_S` it
judges the goal lease and a hung brain (above and below; a running verb
does not skip those), then skips while `verb_active`, else calls `robot.stop()` once
`now - last_command_at > watchdog_timeout_s`. Detection is therefore the
timeout plus up to one poll (1.1 s today). Under ROS drive the actuator's
20 Hz posts feed it, so it fires only when the actuator itself goes silent;
a silent ROS input is dropped first by `twist_mux` (0.25 s,
`service/slam/src/picar_bringup/config/twist_mux.yaml`) and then
`diff_drive_controller`'s `cmd_vel_timeout` (0.25 s,
`service/slam/src/picar_bringup/config/controllers.yaml`). The watchdog's
`robot.stop()` runs on the event loop and must not block; `RosDriveRobot`'s
does not wait on the bridge ([body engineering](../body/ENGINEERING.md)).

**A verb whose autonomous caller hung up (3.147).** The verb skip above
let a FORWARD run to its end after its brain was killed (3.135.B F6, ~24 cm).
`CallerWatch`, the outermost of the app's added middleware but `ArrivalOrder` (3.454), puts a `threading.Event` in the
`CALLER_GONE` contextvar for every `POST /action` and, once the app has read
the whole body, waits on the server's next message: `http.disconnect` sets
the Event (a killed process's kernel closes its sockets; a busy brain keeps
its connection open). `do_action()` registers an AUTONOMOUS driver's verb
(`is_autonomy()`) in `state["verb_callers"]` for the length of
`_carry_out()`, on every drive path, and removes it before the answer is
sent -- so the disconnect uvicorn also reports once a response completes
never finds one. Each watchdog wake, before the verb skip,
`end_verbs_of_gone_callers()` calls `robot.stop()` (outside `verbs_lock`) for
a registered verb whose Event is set **while it is still the newest verb
arbitrated** (`state["verb_seq"]`, counted in `do_action()` at arbitration), every wake until the verb ends (a verb still waiting for
`motion_lock` reads its baseline after a first stop)
(a person's verb, or this driver's next one, already arbitrated is never cut), which
ends the verb through its stop baseline (3.84) as `/stop` does, and records
`last_stop_reason` `driver_gone` once. A client that gives up on its own call
(a `RemoteRobot` read timeout, 10 s, against a verb of up to `VERB_MAX_S` plus
its wait) closes the socket too and is treated the same: nobody waits for that
verb's answer, as is a tunnel that closes an idle upstream (a `teleop` phone's
verb ends early: the safe side). The twin labels the reason by its name
(`DRIVER GONE`, a fault colour; no `REFUSAL_LABEL` entry yet). A person's verb, and `twin-local-brain`'s (rank 10, not
`is_autonomy()`), are not registered. Not covered: a frozen brain (`SIGSTOP`) or a proxy that holds the connection --
the verb runs out and the timeout above stops the robot. Pinned by
`tests/test_verb_caller_gone.py` on ground truth over a real socket.

**One request's time (3.410).** One `POST /action` can be several verbs: a
REVERSE's line-up turns, its legs, a real board's settle corrections. Each
had `VERB_MAX_S` of its own, and the sum outlasted `RemoteRobot`'s 10 s
(3.228.C's nook 8: a 3.26 s turn, then 6.79 s of back-out). The robot server
owns the budget: `_carry_out()` passes `arrived_at` (the request's arrival)
for an autonomous driver's verb, and `check_and_execute()` sets
`interface.REQUEST_DEADLINE` (a contextvar) to that plus `LEGS_MAX_S` for the
verb's length. `carry_out_verb()` (wall clock), `RosDriveRobot._run()`,
`_settle()`, `_settle_after_line_up()` and the legs all end by it. After a
line-up turn with under `LEG_OVERHEAD_S` left the request ends there, nothing
moving, `stopped_short: "timeout"` with `VERB_MAX_REASON` and `backed_m`; the
next request goes on from that heading (a turn the deadline cut is finished then). A later leg
whose line-up took the time is not counted: the last leg's answer stands. A ROS REVERSE that began over `LATE_START_S` into
the budget and was cut by it is never made a refusal by
`_refuse_if_nothing_achieved()`. A person's verb has no budget (no client of
theirs gives up at 10 s), so its REVERSE can still take as long as its parts;
a call with `legs` and no `arrived_at` counts from the call. The bound is the
deadline plus one verb's zero and settle (0.15 s) and the reply; a slow bridge
can add to it, as in 3.89. No failsafe changed: a bounded request is what lets
the watchdog skip `verb_active`, and 10 s still means a server that does not
answer. An autonomous body verb's answer is logged at INFO with its seconds
(`REVERSE for brain answered in 7.12s`).

**Refusal reasons** (body `{"executed": false, "reason", "detail"}`,
counted in `/health` `refusal_counts`, last one in `last_refusal`):
`safety_distance`, `preempted`, `ros_unavailable`, `not_the_actuator`,
`unsupported`, `no_feedback` (3.34: the body's wheel feedback is stale, so
it refuses to move them; from driver `ros` on `/wheels` it is answered
unlogged, as `ros_unavailable` is), `person_stop`, `autonomy_lapsed` and
`stopped` (a command a stop overtook, or a `drive: ros` verb that a stop or the
watchdog ended before it moved, 3.455), the battery ladder's
`battery_reserve`, `battery_poweroff`, `battery_check` and `shutting_down`
(each in its section above), and `watchdog` (recorded in `last_refusal`
only, once per silence). A goal's `no_go_zone` is answered without being
recorded or counted.

**The watchdog's record beside the reason (3.164).** `last_refusal` is
replaced by the watchdog's record about a second after whatever stopped the
robot, so `/health` also carries:

* `last_stop_reason`: the last refusal that was not the watchdog (nor 3.455's
  `stopped` after another stop), or a
  person's Stop (`person_stop`), or a verb ended because its caller hung up
  (`driver_gone`, 3.147). Same fields as `last_refusal`.
* `watchdog`: `mission_live`, `last_fired` (`during`: `goal`, `mission` or
  null; once per silence), `trip`, `trip_after_s`. A mission is opened by a
  brain's `/autonomy/resume` and closed by `/autonomy/relatch`, a person's
  Stop or the brain's `/autonomy/mission-closed` at its end (3.171: named by the
  Start's `mission_id`, sent beside the final stop and retried for up to 20 s, so
  a lost final `/stop` is no false trip; it reports only); it is live once the brain has moved since its last `/stop` (its stop
  runs on blind steps too). **B3.1 firing mid-mission is not a hang: it fires
  in every cloud wait.** `trip` is set once per mission, and kept until the next
  Start, when a live mission's brain has said nothing (no move, verb end or navigator
  beat) for `trip_after_s` (0.8 x `brain.tick_timeout_s`, `how: "silence"`) or when its goal lease lapses (`how: "lease"`). Records
  only: the watchdog's timing and who drives are untouched.

## Parameters and configuration

| Key / constant | Value | Unit | Read in | Why |
|---|---|---|---|---|
| `HOLD_S`, `HOLD_RATIO`, `HOLD_MAX_M`, `MIN_LINEAR_M_S`, `GAP_S`, `REPORT_GAP_S`, `CONTINUE_GAP_S` | 1.0 s, 0.25, 0.015 m, 0.02 m/s, 0.5 s, 1.0 s, 1.5 s | mixed | `robot/hold_run.py` | 3.230.C: the hold run (above). Metres and seconds, never ticks. `HOLD_MAX_M` over A2's 0-6 mm because the simulator's step lets a centimetre through after a pause; `GAP_S` over the 20 Hz loop's late tick because nav2's stand-in in the sweeps pauses its stream about 0.3 s between polls; `REPORT_GAP_S`: how long after its last held sample a run is still reported. A 0.6 s feedback freeze inside a 1 s window of level driving still shows 40 % of the travel (C4 (iii): 10,000 s, 0 holds) |
| `safety.min_distance_cm` | 5 since 2026-12-10 (3.370, the user's call after the Rover's runs; was 20; the tests measured at 20 were re-measured at 5 in 3.422, 3.423, 3.427 and 3.413.A, their misses recorded in place, except 3.423's 16 small-room cases: they run at a 20 cm stop set by name and were not measured at 5, where the small-room goal is off) (accepted [5, 100]; `config/schema.py` refuses the start outside it, 3.269) | cm | `robot/server.py` | The stopping floor. 20 on both server and brain since S5: 3.3 sigma clear of one cell under sensor noise; 30 vetoed ~45% of legal moves |
| `brain.min_distance_cm` | see mission | cm | `control/brain_config.py` -> `brain/agent.py` | The brain's early out. Value and code default: [mission engineering](../mission/ENGINEERING.md), the canonical home |
| `safety.watchdog_timeout_s` | 1.0 (accepted (0, 5]; refused at start outside it, 3.269) | s | `robot/server.py` | Watchdog and authority lapse |
| `safety.sensor_to_bumper_cm` | 0.0 (accepted 0 or more; refused at start under it, 3.442) | cm | `robot/server.py` | Subtracted from the level row and the scalar. Leave it at 0.0: every backend that fills them has taken the body off already, and the lidar and the OAK-D carry their own places (3.442) |
| `safety.blind_strip_memory`, `ROBOT_BLIND_STRIP_MEMORY` (env), `SafetyController(blind_strip_memory=)` | false (off); the env `1` or `0` overrides the file; anything else refused at start; the argument: a `BlindStripMemory` (shared), True, False or None (the env) | -- | `config/schema.py`, `robot/server.py`, `robot/blind_strip.py` `setting()`/`resolved()` | 3.431: the blind-strip memory (above). Off until its bars are met |
| `CELL_CM`, `RECORD_CM`, `CONFIRM_IMAGES`, `CONFIRM_SPAN_CM`, `CLEAR_TOL_CM`, `CLEAR_TIMES`, `CLEAR_EDGE_CM`, `KEEP_CM`, `MAX_CELLS`, `RECENT_IMAGES`, `POSE_HISTORY_S`, `RESET_CM`, `RESET_DEG` | 2 cm, 60 cm, 3 images, 5 cm, 3 cm, 2, 0.5 cm, 70 cm, 2048, 8 images, 1.0 s, 20 cm, 45 deg | mixed | `robot/blind_strip.py` | 3.431. `CONFIRM_SPAN_CM` is over the simulator's phantom spread (3.5 cm); `KEEP_CM` is over `RECORD_CM` plus the lens offset, so a cell is never made and dropped in one image (3.431 D7) |
| `ROBOT_BAND_HOLD` (env), `SafetyController(band_hold=)` | unset (off); `1` on, `0` off, anything else refused at start | -- | `robot/safety_hold.py` `band_hold_setting()` | 3.252.H: the band hold (above). Off until 3.252.I sets the tolerance from the Rover's phantoms (B) |
| `BAND_HOLD_NEAR_CM`, `BAND_HOLD_TOL_CM`, `BAND_HOLD_CM`, `BAND_HOLD_SLACK_CM`, `BAND_HOLD_EVIDENCE_CM`, `BAND_HOLD_EVIDENCE_TOL_CM`, `BAND_HOLD_ABSENT_MIN`, `BAND_HOLD_LIDAR_TOL_CM`, `BAND_HOLD_PENDING_CM`, `BAND_HOLD_TURN_DEG`, `BAND_HOLD_STALE_CM` | 35, 3.5, 8, 10, 7, 1.5 cm, 3 frames, 2, 2 cm, 20 deg, 6 cm | mixed | `robot/safety_hold.py` | 3.252.H. The tolerance is the simulator's phantom spread (20-23.5 cm); `BAND_HOLD_CM` is at least twice it, so a thing approached slowly closes by more than the tolerance first; `BAND_HOLD_EVIDENCE_CM` puts a projected point past the phantoms' ranges at the field's edge (`tests/test_band_hold_3252.py` pins both). Centimetres of travel, never vets |
| `WATCHDOG_POLL_INTERVAL_S` | 0.1 | s | `robot/server.py` | Watchdog wake rate; published in `/health` for `control/health.py` |
| `WHEEL_LOOP_INTERVAL_S` / `VERB_PERIOD_S` / `PIVOT_LOOKAHEAD_S` | 0.05 | s | `robot/server.py`, `robot/interface.py`, `robot/safety.py` | nav2's controller rate. A tick over 0.1 s counts as late |
| `ROS_SILENCE_S` | 0.5 | s | `robot/server.py` | Ten missed 20 Hz actuator posts = ROS down (3.24 G3) |
| `battery.low_v` / `reserve_v` / `poweroff_v` | 10.5 / 10.2 / 10.0 | V | `robot/server.py` | 3.137's ladder; placeholders until 3.137.E measures the Rover's discharge curve (the user, 2026-11-01). 10.0 is `HARDWARE-BOM.md` 6's clean-shutdown level, above the Jetson's 9 V input floor. Env `BATTERY_LOW_V` / `BATTERY_RESERVE_V` / `BATTERY_POWEROFF_V` override (3.137.E, a test day's `--key`); an override under `BATTERY_POWEROFF_FLOOR_V` (9.5 V: the cells are unprotected), a non-number or a level out of order fails the start. `BATTERY_LOW_V` moves the ladder's Low only, not the brain's `battery_floor_v` |
| `battery.reserve_max_s` | 120 | s | `robot/server.py` | Reserve held this long powers off, whatever the voltage. Env `BATTERY_RESERVE_MAX_S` overrides (3.137.E: a drain raises it so the voltage decides) |
| `battery.reserve_speed` | 30 | 0-100 | `robot/server.py` | A person's speed cap at Reserve (the user's call: drive slowly to the charger) |
| `battery.shutdown_steps` / `poweroff_cmd` | `[]` / null | | `robot/server.py` | The power-off's order; env `BATTERY_SHUTDOWN_CMDS` (JSON pairs) and `BATTERY_POWEROFF_CMD` ("" = stub) override. Set on the board by 3.137.C |
| `BATTERY_POLL_S` / `BATTERY_REST_S` | 0.5 / 0.5 | s | `robot/server.py` | Read rate; how long the wheels must be still for a read to count as at rest |
| `READINGS` / `SAMPLE_S` | 2 / 12 | count / s | `robot/battery_ladder.py` | M2.7's two distinct samples: a repeat counts again after the board's 10 s refresh plus slack |
| `GOAL_STOP_POLL_S`, `GOAL_STOP_SETTLE_S` | 0.25, 0.6 | s | `robot/server.py` | How often a stop re-reads and re-cancels a goal until nav2 reports it over, and how long `ros` wheel commands stay held after that. The settle is `STOP_HOLD_S`'s derivation: twist_mux's input timeout plus the controller's `cmd_vel_timeout` (they add) plus one plugin period |
| `Geometry`: `length_m`, `width_m`, `lidar_x_m`, `lidar_to_rear_bumper_cm`, `lidar_to_front_bumper_cm` | see platform | m / cm | `robot/safety_geometry.py`, per controller from its robot's description (Y8, 3.278; Y7's module aliases are gone: `FOOTPRINT_LENGTH_M` / `FOOTPRINT_WIDTH_M` remain only for the frozen `tests/pivot_reference.py`, read by no live code) | The chassis geometry every check places returns against. `lidar_to_rear_bumper_cm` is derived: half the length plus the lidar offset; `lidar_to_front_bumper_cm` half the length minus it (3.42). Values and sources: [platform engineering](../platform/ENGINEERING.md), the canonical table. Held equal to the xacro and nav2 by `tests/test_wall_linters.py` |
| `ROBOT_LIDAR_SELF_BOX_CM`, else the unit's `bodies/rover/calibration/<unit>.yaml` `lidar_self_box_cm` (real board only; Y7, 3.277: the yaml key moved), else body.yaml's nominal (none) | unset | `x_min,x_max,y_min,y_max` cm, body frame (x ahead, y left) | `robot/body.py` `load_body()` resolves it; `robot/server.py` takes it from `description_of(robot)` -> `SafetyController(self_box_cm=, body=)`: its shape checked by `_parse_self_box()`, its place inside the body's OWN outline by `_self_box_inside()` in `_set_body` (Y8, 3.278) | 3.218: the part of the robot its own lidar sees. `footprint_clearance(+1)` drops returns inside it; `reverse_clearance()` answers `(0.0, "astern_occluded")` while it is set unless the body's own track gives room (3.224, `retrace`); it also switches on the track (`_retrace_sample()` on every forward and reverse clearance: signed mean wheel travel times `wheel_radius_m`, and `get_odometry()`'s heading; a body without either method, or any failure reading them, drops the track and never raises); nothing else reads it. Must lie inside the chassis outline by `SELF_BOX_EDGE_MIN_CM` (0.5) on every side and not reach ahead of the lidar (`x_max` <= 4 cm), or the server refuses to start (it passes its body, so the check runs at construction). An empty variable switches a yaml box off. A controller built with no box asks its body (`lidar_self_box_cm()`): the brain's, through `RemoteRobot`, gets the server's from `/health`, so both judge the scan alike; no valid answer is no box, and a box the body reports that does not fit the body's outline is dropped with a warning. The brain's controller checks it against `GET /body` at construction, or, when `/body` cannot be read then, on first use (Y8 review: building never raises for it). The Rover's, measured 2026-11-26 (`evaluations/lidar-self-box-3218/`): `-7.1,3.2,-10.7,8.5` (the mast's returns, x -6.1..2.2, y -9.7..7.5, plus 1 cm). Not in the shipped yaml; reported in `/health` as `lidar_self_box_cm` (description). |
| `COVER_CELL_CM`, `COVER_INSET_CM`, `COVER_STEP_CM`, `COVER_EDGE_STEP_CM`, `LINE_UP_MAX_DEG`, `LINE_UP_GAIN_CM`, `LINE_UP_TRIES` | 1.0, 2.0, 0.5, 1.0, 60, 10, 2 | cm, cm, cm, cm, deg, cm, count | `robot/retrace.py` | 3.248: the covered floor. Every kept pose of the track (and its first) stamps the cells the outline lies wholly over -- since 3.311 the body's own: `RetraceTrack(body)` reads `body.footprint` (half-length `length_m * 50.0` by half-width `width_m * 50.0` cm, `outline_cm`, the expression `Geometry` uses; the Rover's 12.65 by 11.55, bit-identical to the literals it replaced), and `SafetyController` builds its track with its own body (the robot server's `body=`, else its robot's `describe()`); a body not read at build (the brain's `GET /body` failing) gives the track `None`, which keeps poses but stamps and offers no covered floor until `_set_body()` (on first use: any vet's `geometry`; a sample never asks the body, review: no HTTP request per sample under `_sample_lock`) hands it `set_outline()`; the outline is checked (`outline_of()`: positive and finite, else ValueError) before `_set_body()` keeps anything; a bad one at build is logged and leaves the track with none. The outline is one tuple (`outline_cm`; no half-changed pair). A first outline stamps the newest pose at once (the floor driven before the read stays uncovered: a stamp per kept pose would hold the lock up to a second); a changed one forgets the cells; `_snapshot()` carries it. Each cell is stamped -- all four cell corners inside -- with the sample's time; a cell older than `RETRACE_WINDOW_S` is not covered (pruned every `COVER_PRUNE_EVERY` stamps); the cells clear whenever the track starts afresh (jump, gap, unusable wheels or odometry). `covered_room_cm(now, turn_deg=0)`: the rear edge, inset by `COVER_INSET_CM` and sampled every `COVER_EDGE_STEP_CM`, walked back in `COVER_STEP_CM` steps until a point leaves covered cells (a straight reverse's new floor is what the rear edge traces), less the inset (counted from the bumper: along the heading the room ends where covered floor does, and a body that has been nowhere has none), capped at `RETRACE_MAX_CM` less how far the body has backed from the most forward wheel travel of this back-out (3.224's rule); driving forward `RENEW_M` (20 cm: above explore's ~10 cm escape creep, so a reverse-creep-reverse cycle stays one back-out; below a goal's drive) from the back-out's lowest point ends it and the next starts afresh, so a turn's scrub barely moves it and a long mission never wears it down. The inset is the tolerance: the outline may lie at most that far outside floor the body truly covered, and it gives a line-up 2-4 deg of slack. `line_up_deg(now, need, max_deg, step_deg=1, also=None)`: the band of turns nearest 0 (clockwise first) whose covered room exceeds `need` (and `also(turn)`), answered at its middle; it searches a snapshot of the cells (`_snapshot()`), outside the track's lock; only the copy holds it (2.3 ms for 83k cells, 120 s of driving, on the desktop; the Jetson's is step B's). Stamping costs ~0.5 ms a sample on the desktop. `vet_wheel_velocity()` and a turn verb's per-period limit now sample the track every tick too: a pivot asks no straight clearance, and a turn longer than `GAP_S` unsampled wiped the track; samples are serialised by the controller's `_sample_lock` (a reading taken first but applied second would read as a step backwards). |
| `LINE_UP_LEGS`, `LEG_GAIN_CM`, `PIVOT_COVER_INSET_CM` | 4, 4.0, 2.0 (`COVER_INSET_CM`) | count, cm, cm | `robot/retrace.py` | 3.256: the brain's REVERSE's most legs; the least room above the bar a line-up accepts after `LINE_UP_GAIN_CM` finds none (a leg worth its turn), and the gap under which a leg counts as ended at its lane's end; `line_up_deg(..., on_cover=True)` / `_pivot_pose_covered()`: the outline turned by each step and inset by this, its perimeter every `COVER_EDGE_STEP_CM`, all on covered cells. Measured on 3.256's criterion 1 (amendment 1): no check, 2.99 cm outside; 1.5 cm, 16 of 24 backed out; 1.75, 21; 2.0, 24 with 2.3 cm outside. |
| `LEGS_MAX_S`, `LEG_OVERHEAD_S`, `SafetyController.legs_clock` | `VERB_MAX_S` (7.0), 2.0, `time.monotonic` | s, s, -- | `robot/safety.py` | 3.256: the legs of one REVERSE share one verb's time, so the brain's request ends inside `RemoteRobot`'s 10 s (3.89); 3.410: the whole request's time, the first leg's turns and waits included. A later leg starts only with `LEG_OVERHEAD_S` (its waits and turns) to spare and goes at most the asked speed times the rest. |
| `LINE_UP_STILL_S`, `LINE_UP_STILL_DEG`, `LINE_UP_SETTLE_MAX_S`, `LINE_UP_POLL_S` | 0.1, 0.3, 0.5, 0.02 | s, deg, s, s | `robot/safety.py` | 3.253: `_settle_after_line_up()` (`check_and_execute`'s row). A D500 revolution is 0.1 s, so a scan wholly after the turn is about 0.2 s after the heading stops; the limit bounds what a REVERSE request gains: at most three waits (before the search, after each of `LINE_UP_TRIES` turns), 1.5 s in all, typically ~0.2 s each. Noted, not changed: two turns, those waits and a creep REVERSE cut at `VERB_MAX_S` (7 s) can together pass `RemoteRobot`'s 10 s request timeout (the turns and the 7 s already came close before 3.253). In the simulator with the lidar's real timing the corner escape went from 6 to 24 of 24 (`tests/test_corner_reverse.py`). |
| `RetraceTrack.drops`, `last_drop`, `describe(now)`, `best_lane(now, max_deg=LINE_UP_MAX_DEG, step_deg=2)` | -- | count, `(t, reason)`, dict, `(cm, deg)` | `robot/retrace.py` | 3.253: a track that held poses and is cleared counts a drop with its reason (`"unusable wheels or odometry"`, `"a jump in the wheel travel"`, `"unwatched motion (no sample for over 0.5 s)"`, or `reset()`'s); `SafetyController._retrace_sample_locked()` logs each, 3.286: as `retrace track dropped: <reason> [<track_name>, gap <s> s]` (`track_name`: `server`, `fallback`, or `local` for any other controller; `RetraceTrack.last_gap_s` is the silence before an unwatched-motion drop) at INFO -- DEBUG for a controller whose body vets again behind it (`defer_astern_occluded`: the brain's over HTTP, sampled only per vet, so it drops at nearly every ask during a nav2 goal and its track is advisory; the 2026-12-01 runs' 169 and 39 drops were all that controller's, the robot server's track never dropped in any of 400+ refusals). `describe()`: poses, covered cells inside `RETRACE_WINDOW_S`, the oldest one's age, the last drop and how long ago. `best_lane()`: the largest `covered_room_cm()` over turns within `max_deg` (a diagnosis; it ignores the lidar). |
| `RETRACE_MAX_CM`, `RETRACE_WINDOW_S`, `RETRACE_LATERAL_CM`, `RETRACE_HEADING_DEG`, `RETRACE_V_M_S` | 50, 120, 3, 10, 0.10 | cm, s, cm, deg, m/s | `robot/retrace.py` | 3.224: the most track one back-out may use (the room is also cut by how far the body has already backed up from the run's most forward pose, so with the 20 cm bar a back-out covers at most 30 cm); how old a pose may be; how far off the reverse line and how far turned a pose may be and still count; the ROS path's reverse speed cap under `retrace`. `JUMP_M` 0.5 (a larger step in the wheel travel drops the track: a reboot), `GAP_S` 0.5 (motion seen across a longer gap between samples was not watched: the track starts afresh there), `MIN_STEP_M` 0.005, `MAX_SAMPLES` 2000. 3.286: no gap over `GAP_S` is bridged, however little moved across it: net wheel travel and heading do not bound the path (out, pivot, back, pivot back nets to nothing), so a kept track could put the body on floor it is not on (review). Known limits (3.224's reviews), for criterion 6 to watch: the track trusts the wheel encoders, so wheel slip or a stall makes it longer than the ground covered, and the heading's turn gate trusts the body's yaw (on the Rover from the wheels and the unmeasured `track_scrub`); a pose may be 3 cm off the line and 10 deg turned, so a rear corner can swing about 2 cm outside the old footprint; a direct-mode REVERSE verb keeps its asked speed (the bar follows the speed, 3.44), the 0.10 m/s cap is the wheel-velocity path's. |
| `CORRIDOR_SIDE_MARGIN_CM` (`FOOTPRINT_SIDE_MARGIN_CM` until Y8) | 3.0 | cm | `robot/safety_geometry.py` | Starter-house doors are 30 cm against a 23.1 cm chassis. 3 cm less the march's 1.5 cm over-read; larger refuses every door (`tests/chassis_fit.py`) |
| `PIVOT_MARGIN_CM` | 1.3 | cm | `robot/safety_geometry.py` | 1.2 at 3.19. Raised after one guarded turn read 0.96 cm once the lidar moved 4 cm ahead (3.27). Moved after seeing data, as recorded |
| `PIVOT_MIN_LOOKAHEAD_DEG` | 1.0 | deg | `robot/safety.py` | Minimum look-ahead for a slow turn |
| `PIVOT_AGE_SAMPLES` | 4 | | `robot/safety_geometry.py` | Rotations checked across the turn a scan has missed (3.42) |
| `PIVOT_NEAR_CM` | 21.3 | cm | `robot/safety_geometry.py` | `PIVOT_MARGIN_CM` + 20: a return farther from the chassis now is never looked ahead for (as before 3.141) |
| `PIVOT_FILTER_SLACK_CM` | 1e-9 | cm | `robot/safety_geometry.py` | 3.141: the numpy pre-filter's slack; rounding is ~1e-15 cm, so it never hides a blocking return |
| `demo.record`, `demo.dir`, `demo.rate_hz`, `demo.pause_s`, `demo.lead_in_s`, `demo.min_free_mb`; `FREE_CHECK_S`, `LOW_DISK_RETRY_S`, `ERROR_BACKOFF_S` | false, `recordings/demos`, 5.0, 10.0, 10.0, 2000; 1.0, 5.0, 5.0 | -, path, Hz, s, s, MB; s, s, s | `robot/demo_recorder.py` (`settings()`; env `DEMO_RECORD`, `DEMO_DIR`) | 3.335.B: the demonstration recorder (above). Defaults and bounds in `settings()`; `config/schema.py` checks names and types. It only watches: no value here changes what the veto allows |
| `SAFETY_SCAN_RANGE_M` | 0.6 | m | `robot/safety.py` | Scan hint floor. Effective `max(0.6, scan_hint_m())`, about 0.94 m since 3.216 (0.85 m from 3.44): the sim reports beams past the hint as nothing there, so a hint under the top speed's bar made the SIMULATOR blind where the car sees. A real lidar ignores it. Without a hint the sim cast 360 rays to 12 m, about 13 ms a period |
| `CREEP_M_S` / `CREEP_MARGIN_CM` | 0.03 / 3.0 | m/s / cm | `robot/motion.py` (Y8), re-exported by `robot/safety.py` | 3.44: a verb asked this slowly keeps a margin equal to the corridor's side margin. 3.43's wedged robot stood 19.3 cm from what was behind it. **Body-independent** (3.420): safety policy, not body description, so not in body.yaml. Every bar is compared against a distance from the body's leading edge (the scan's through `Geometry`, the depth grid's through `sensor_to_bumper_cm`), so the margin is the gap kept past that edge at any size. It sits with `CORRIDOR_SIDE_MARGIN_CM` (3.278 decision 6: "a margin, not geometry"), `PIVOT_MARGIN_CM`, `DROP_MARGIN_CM`, `T_REACT_S` and `DECEL_M_S2`. `stop_distance_cm()`'s speed term stays under the margin up to about 0.089 m/s; `CREEP_M_S` sits well under it (0.84 cm). A body that differs in range-sensor accuracy or braking moves the whole family together. `tests/test_creep_policy_3420.py` |
| `T_REACT_S` | 0.25 | s | `robot/safety.py` | The longer of two blind times: the live veto's (`LIVE_REACT_S`, 0.15: one control period plus the R4 actuator chain, 40-150 ms) and a dead robot server's (`BOARD_HEARTBEAT_S` + one period: 0.25; 3.216). Excludes the sensor's age, which `_aged()` already subtracts. 0.3 m/s still keeps exactly 20 cm; 0.4/0.5/0.6 m/s keep 29/40.5/54 cm (25/35.5/48 under 3.44) |
| `BOARD_HEARTBEAT_S` | 0.20 | s | `robot/safety.py` | The motor board's heartbeat, copied from `robot/hardware_robot.py`'s `HEARTBEAT_MS` (this module imports no backend); `tests/test_kill_stop.py` keeps them equal |
| `DECEL_M_S2` | 0.5 | m/s^2 | `robot/safety.py` | **[PLACEHOLDER]** braking, until 6.9(d) measures it on the car |
| `Geometry.max_v_m_s` / 2 x `Geometry.step_m` | 0.6 / 0.6 | m/s | the body's `drive.max_v_m_s` and `verbs.step_m` (Y8) | The chassis cap (controllers.yaml), for the scan hint; a verb's speed 100 (`moves_for()`'s two 0.30 m moves a second; `verb_speed_m_s(speed, step_m)`, `speed_limit.cap_verb(..., full_speed_m_s)`) |
| `Geometry.cone_width_cm` / `PATH_REFERENCE_CM` | 16.5 / 30.0 | cm | body.yaml's `cone_width_cm` (Y7, 3.277: kept at 16.5 rather than derived from the footprint -- decision f: derived, the cone's answers would change), per controller since Y8; `robot/safety_geometry.py` | Cone half-angle `Geometry.path_half_angle_deg` = atan(8.25/30), about 15.4 deg. Errs narrow against the 23.1 cm Rover; the corridor covers the gap |
| `PATH_FRACTION` | 0.5 | | `robot/safety_geometry.py` | Only for a grid with no `fov_deg`. Warns above 8 columns |
| `VERB_MIN_MOVE_M` / `VERB_MIN_TURN_DEG` | 0.01 / 0.5 | m / deg | `robot/safety.py` | Under this, a verb is a refusal (3.22 decision 1) |
| `SETTLE_TOLERANCE_DEG` / `SETTLE_TOLERANCE_M` | 0.5 / 0.003 | deg / m | `robot/safety.py` | Same tolerances as `robot/ros_drive.py` |
| `SETTLE_TURN_RAD_S` / `SETTLE_LINEAR_M_S` | 0.1 / 0.02 | rad/s, m/s | `robot/safety.py` | 10 ms late = 0.06 deg / 0.2 mm |
| `SETTLE_WAIT_S` / `SETTLE_PASSES` | 0.15 / 3 | s / count | `robot/safety.py` | Wheels stopped plus three 50 ms feedback frames. Only for `wall_clock` plans with `settle` (fork firmware, 3.29) |

## Procedures

**Run the safety suites** (from `.venv`; the ground-truth ones take a
minute or two):

```bash
.venv/bin/pytest tests/test_depth_veto.py tests/test_footprint_safety.py \
  tests/test_pivot_safety.py tests/test_pan_safety.py tests/test_guarded_verbs.py \
  tests/test_mission_guarded_verbs.py tests/test_wheels_command.py \
  tests/test_ros_verb_safety.py tests/test_mover_safety.py -q
.venv/bin/pytest tests/test_authority.py tests/test_goal_arbitration.py \
  tests/test_ros_fallback.py tests/test_stop_cancels_goal.py tests/test_server.py \
  tests/test_watchdog_integration.py -q
```

A failure names a criterion (`test_criterion_N_...`) and prints the three
worst runs with their house, pose, `T` (travel-to-contact) and `G` (gap).

**Run the full ground-truth sweeps** after any change to `robot/safety.py`,
`robot/safety_geometry.py`, `robot/safety_hold.py`,
`sim/grid_world.py`'s collision, or a chassis constant:

```bash
python -m tests.demo_footprint_sweep              # 40 starts/house x 24 headings x 2 directions
python -m tests.demo_footprint_sweep --unclamped  # no clamp: judges the sim's own collision (no run > 0.5 cm deep)
python evaluations/body-y9-3294/record.py [body ...]  # 3.294: the same sweep (and pivots) per body, on its true outline
python -m tests.demo_verb_sweep
python -m tests.demo_mover_sweep
```

Each prints `PASS`/`FAIL` per criterion and the closest travel-to-contact.
Judge only on these. Never judge on `/depth`'s `veto_cm` or the log line,
which are the readings the vet itself used.

**Diagnose "why is the robot not moving"** from `GET /health`:
`authority_holder` (who holds it, or null once lapsed), `last_refusal`
(`reason`, `detail`, `driver`, `seconds_ago`), `last_stop_reason` and
`watchdog.trip` (3.164: the real reason, and a hung brain), `refusal_counts`,
`seconds_since_last_command`, `drive.ros_up`. Then `GET /depth`'s `path`
gives `blocked`, `veto_cm`, `veto_source` and `clearance_cm`.

- `preempted` with a holder named: wait for `watchdog_timeout_s` of silence,
  or have the holder stop driving.
- `person_stop`: a person pressed Stop; the brain stays out until a mission
  starts (3.84).
- `safety_distance` with `veto_source` `path_not_observed`: the camera is
  panned and there is no scan. Send `LOOK_CENTER`.
- `ros_unavailable`: the container is down. A person can still drive.
- `no_feedback`: the motor board has not reported for
  `FEEDBACK_STALE_S`. Read `/health` `motor_board`: `link_error` set means
  the serial line is gone (cable, USB, udev); `link_error` null with a
  growing `age_s` means the board is heard-but-silent (feedback switched
  off, firmware hung). Nothing moves until frames return.
- `safety_distance` with `ahead_not_observed`: a FORWARD (or a positive
  `/wheels`) on a body with wheels and no usable scan: the lidar has stopped
  or gone stale (`STALE_S`). Read `/health`'s lidar block. Turning is
  refused too on the car (`scan_unusable`, 3.274): nothing moves until the
  scan returns.
- `safety_distance` with `astern_not_observed`: a REVERSE (or a negative
  `/wheels`, or a settle pass astern) on a body with wheels and no usable
  scan. Expected on the car while no lidar is configured or its scan is gone;
  a turn is refused as well (`turn {side} clamped: scan_unusable`, 3.274).
- `wheel_loop.late_ticks` above 0: periods the robot moved unvetted.
  Investigate CPU load before anything else.

**Raise a margin**: change the constant, run the full sweeps, and record the
before/after table in the plan entry. A margin moved after seeing data is
recorded as such (3.27 did this for `PIVOT_MARGIN_CM`).

## Verification

| Test (collected) | Pins |
|---|---|
| `tests/test_depth_veto.py` (31) | Tri-state handling; unusable zones never compared; fallback to the scalar; angle-based zone selection |
| `tests/test_reverse_retrace.py` (27) | 3.224: the track's rules (a straight forward's length back, the cap, a pivot over 10 deg, drift off the line, the 120 s window, a wheel-travel jump and unusable wheels or odometry each end it; backing up uses the room up); 200 seeded wheel-velocity runs in two houses judged on the sim body's true pose: the rear bumper never behind its own track by more than 1.0 cm, at most 31 cm backed up, >= 15 cm after a straight forward of >= 40 cm, nothing after a 20 deg pivot; the ROS path's reverse capped at 0.10 m/s; one verb-path run to the same bar; no box, no track; motion across an unwatched gap starts afresh and an idle gap keeps the track; 3.286: a 1 s gap with 1 cm across it still starts afresh, only an unwatched drop carries a gap, a drop logs its controller and gap (INFO for the server's, DEBUG for a deferring controller); a return the lidar sees astern still binds (tagged `(retrace)`); a failed reading drops the track without raising; the speed cap holds when drop astern is nearer |
| `tests/test_tight_home_3228.py` (21) | 3.228.B: `defer_astern_occluded` only for a body whose `vets_moves_on_server()` is exactly True; then `astern_occluded` and (3.248) a short `retrace` reach the body, an in-process body still refuses a short `retrace`, a forward refusal stays refused; the brain's trip home backs out (mission spec) |
| `tests/test_covered_floor.py` | 3.248: the covered grid (the outline pinned to the safety layer's; 3.311: a body of another size (`tests/fixtures/bodies/large`) covers by its own outline, a controller hands its body to its track, an unread body covers no floor until read (and a sample never asks), a late outline covers the newest pose, a changed outline forgets the floor and a bad one is refused, in `_set_body()` before anything is kept; no track, no room; a start covers only the floor under the body; a straight track's length back, capped; a turn empties the straight room and the line-up finds the way back, at the band's middle, bounded, honouring `also`; aging; the cells clear with the track; one back-out within the cap; the update under 1 ms of quiet CPU time, judged as under 1.64 times the as-built stamp timed beside it, `tests/stamp_yardstick.py`, 3.248.D); criteria 1-3 over `tests/covered_floor_sweep.py`'s 24 corner starts (drive in >= 40 cm, turn 10-45 deg, a brain-asked REVERSE): every one backs out >= 15 cm, true gap >= 1 cm, the outline never more than 2.5 cm outside the floor it truly covered; a REVERSE without `line_up` never turns, and (3.256 criterion 6) a person's REVERSE through `/action` after a D-pad turn lines up and backs out >= 10 cm; no track, no line-up; no box, nothing changes; `line_up` never reaches the body; 3.224's 200-run sweep on the floor it truly covered; the brain's controller over HTTP to a real robot server app backs out of the corner |
| `tests/test_corner_reverse.py` (20) | 3.253: `_settle_after_line_up()` waits for a scan cast after the turn settled, is bounded and commands nothing, does not run for a body without reading ages, a person's REVERSE or a REVERSE with room; runs before the line-up's search and after each turn, not after a refused one; a fresh scan with room needs no turn; a stop in the first wait runs nothing; a refusal names the track's state with the source tag first; `best_lane()`; a drop's reason, logged. Criterion 2 over `tests/corner_reverse_sweep.py` (3.248's 24 corners under `_LidarTimed`, the D500's real timing): all back out >= 15 cm, true gap >= 1 cm, <= 2.5 cm outside covered floor (6 of 24 before the fix) |
| `tests/test_verb_budget_3410.py` (27), `tests/verb_budget_sweep.py` | 3.410: the trip home's escapes through the ROS chain model on a virtual clock, turns at the live rate, answer within 8.0 s (10.6-11.7 s before) and still back out; a request is bounded from its arrival whatever was spent before; a turn that took the time starts no back-out and the next request makes it; a person's REVERSE has no budget; a direct verb and a settle end at the deadline; the server passes the arrival for the brain only; the trip and explore ask again once, only for a time cut that backed out little |
| `tests/test_corner_legs.py` (12) | 3.256 criterion 5: the creep backs out in legs along a nudged track, never more than it asked; legs bounded; one leg is the REVERSE as before; no `line_up`, no legs; a stop after a leg ends them; a later leg's refusal keeps what was won and does not raise; `legs` never reaches the body; a body without plans is asked speed x duration; a chosen turn stays on covered floor, its starting heading untested; the legs share one verb's time, and a later leg's back-out is cut to the deadline after its line-up |
| `tests/test_corner_reverse_sweep.py` (3, slow) | 3.253: criterion 3, a D-pad run-in on a fresh track then explore's REVERSE and creep: 16 of 24 in 3.253 (FAILED), since 3.256's legs pinned at its bar, 24 of 24, with the true gap, the outline and the legs bounded; 3.256 criterion 3, a person's REVERSE (the tap: speed 50, duration 0.5, one leg) after one turn in 3.248's 24 corners, 24 of 24 >= 10 cm; criterion 4, the fork firmware over the fake board, its first 6 starts (23 of 24 recorded; the bar FAILED) |
| `tests/test_lidar_self_box.py` (26) | 3.218: every recorded mast return (92 bins, median and max) inside the Rover's box, and forward then has no target; the box inside the outline and not ahead of the lidar, bad boxes refused; 10,000 seeded scans with nothing in the box give identical forward, astern-corridor and pivot answers with and without it, and every reverse `astern_occluded` with it, a scan that missed the mast included; the brain's controller takes the server's box through `RemoteRobot`, and no box from an unreadable body; the server reports it, an empty variable switches a yaml box off, a bad box stops the start; turns never blocked by the mast; an object 10 cm past the bumper still blocks forward |
| `tests/test_footprint_safety.py` (12) | 3.18: seeded sample of the oblique-approach sweep over three houses. 3.36: the same bars hold on readings `SENSOR_STALE_S` old, and `_aged()` subtracts `v x age` closing and nothing moving away or with no age |
| `tests/test_pan_safety.py` (6) | 3.18 part 2: zones by body bearing; `path_not_observed` |
| `tests/test_stale_scan_forward.py` (8) | 3.144 (FMEA F9): `ahead_not_observed` with the cone seeing open floor; a verb under way stops within 2 cm of true path once the scan goes; through the wheel loop, a standing `/wheels` stops and stays stopped when the scan returns; 3.274: a standing turn is refused too |
| `tests/test_demo_recorder.py` (41) | 3.335.B: off, no thread and no directory; on, every person command through `/action` and `/stop` in exactly one sample with the answer it got (a refused FORWARD kept as refused, a route's 400 as `error`, a 422 never reaches it); the brain alone opens no episode, its lead-in heads a takeover; a stream that fails is marked, never filled; the disk floor refuses a start and ends an episode; a cut last line is skipped; the export's rows and its parquet read back. The criteria's numbers: `tests/demo_record_sweep.py` on the fake body |
| `tests/test_pivot_safety.py` (4) | 3.19: no contact from turning; turns with room complete |
| `tests/test_body_geometry_conformance.py` (11), `_rover.py` (2), `_large.py` (3), `_understated_3cm.py` (2), `_understated_3cm_per_face.py` (2), sharing `tests/body_geometry_cases.py` | 3.294 (Y9), one file per body since 3.414 (the first holds the tests that sweep no body): per body, on its true outline (432 runs, 120 pivots each; pivot progress not judged on fewer than 20 with room): the Rover and a correctly described 320 x 270 mm body pass 3.18's criteria 1-3 and 3.19's 1-2; a body described 3 cm short per dimension and one 3 cm short per face are caught on a safety criterion; the suite's Rover runs are footprint_sweep's own; the sim collides a test body at its size; a test body differing from the simulated Rover in anything but its footprint is refused, as is a fixture that is not a body; the full record (`evaluations/body-y9-3294/*.json`, 5,760 runs and 600 pivots a body) pinned |
| `tests/test_blind_pivot_sweep.py` (7) | 3.271 / 3.274: pivots with the scan dropped part-way, on ground truth (`tests/blind_pivot_sweep.py`): the dropout arm 0 of 600 touching, `min(G0, 1.0 cm)` kept on 600 (518 touched before 3.274), no turn in a blind period, never closer than its never-blind twin; control and blind-throughout arms; the progress pair (criterion-3 starts freed once the scan is back as often as never blind, 91 of 100; all held while blind). `SLOW_FILES` |
| `tests/test_pivot_3141.py` (12) | 3.141: the shared rows give the frozen reference's answers on random scans; five planted bugs caught; rows of another scan are never used; the no-scan answer frozen for a body that expects none, and refused for one that expects a scan (3.274) |
| `tests/test_lidar_safety.py` (4) | 3.42 criterion 4: the 3.18/3.19 samples with the vet reading the D500's timed scan (no depth grid): straight runs pass; pivots 0/120 within 1 cm with the rotation aged, and fail without it |
| `tests/test_guarded_verbs.py` (8) | 3.22: verbs stop at the line; a stop ends a verb within 100 ms on the fake board. 4a judges "clear" against each speed's own bar (3.44 amendment) |
| `tests/test_kill_stop.py` (3) | 3.216: the stop distance holds a dead robot server's blind travel (heartbeat + one period) plus braking at every 0.01 m/s up to 2.0 m/s; safety's heartbeat copy equals the board's; the heartbeat is at least four wheel periods. The ground-truth kill sweep is `evaluations/kill-stop-3216/sweep.py` |
| `tests/test_speed_clearance.py` (15) | 3.44: today's speeds keep 20 cm; the creep margin only when asked; an unasked 0.02 m/s twist and a look-ahead-slowed verb stop at 20 cm; creep sweep samples (verb instant and lidar-timed, wheel loop) never within 2 cm, and the instrument fails with no margin; 0.4/0.5 m/s sweeps; the scan hint covers the top speed's bar |
| `tests/test_drop_guard_3159.py` (45) | 3.159: a stairwell ahead stops the robot >= 15 cm short at 0.1-0.6 m/s with the rule and makes it fall without; reverse toward floor never seen is refused, over driven floor allowed; an unusable block is never clear; a pivot carrying a corner onto an edge is refused and the other way is not; a grid with no `drop` block answers exactly as before; the sim's block is the floor seen and what ended it; a pinned sample of the sweeps; the review fixes (no pose refuses, an edge outlives a thing's end, a centre-line thing hides no edge, each controller's own margin, no extra grid astern without a drop, a fast turn looked at over 0.1 s, a first turn switches the guard on, an arc with a blind lidar folds its own frame, a missing first frame does not spend the probe). `tests/drop_sweep.py` is the sweeps' instrument (ground truth: a fall is the centre over a `v` cell) |
| `tests/test_drop_evidence_3249.py` (26) | 3.249: the driver's evidence block (flat floor none, a lip at 60-150 cm within a row step, unreturned pixels none, the count rule alone red on mismatches, by mode, a stale camera's unusable evidence block, the camera and the factory in evidence mode, `SIM_DROP`); the guard's evidence mode (unseen floor never refuses forward, astern or a turn; a live candidate stops a straight move and lapses; one spot never confirms; two spots 15 cm apart make a sticky edge; a reflection moving with the camera never confirms; noisy flat frames while moving confirm nothing; a block without `mode` keeps 3.159's rules); the simulator's evidence block; the brain's drop points, `DropConfirm` and the `explore_drops` switch; a mission marking drop zones that explore keeps out of and nav2 is told; the E1/E2 records. `tests/drop_evidence_synth.py` is the synthetic stereo instrument, `tests/drop_sweep.py evidence-missions` / `evidence-flat` the sweeps |
| `tests/test_drop_guard_3222.py` (10) | 3.222 amendment 7: a block without per-zone reach folds the memory a block carrying the block's own reach does; a wedge column is judged at its own near and its gap filled (at rest room past the bar), the same wedge without its own near breaks the ring; a wedge past `WEDGE_CM` inside the corridor fails the ring; a block that sees no floor never passes it; columns past the image beside the corridor do not break it; a real edge at a wedge column's own near does; floor to a zone's own far is all it claims; floor remembered past an unreturned run is forgotten |
| `tests/test_tilt_guard.py` | 3.247: the attitude from raw counts (round trip, a still tilt within 0.5 deg, braking not read as a lift, the gyro carrying a fast dip, no gravity and stale unusable); the sim chassis (level, a book under the rear, an edge, settled at rest); the guard (the dip, front and rear trips, backing then holding, the time limit, a person's Stop, no IMU and a quiet one, the baseline on a ramp); the safety paths (`vet_wheel_velocity`, verbs refused, a dip mid-verb, no guard no change); the fake board through `HardwareRobot` within 0.5 deg; through the robot server (red first with the guard unhooked) `/action` from the brain and the D-pad, `/wheels` from the D-pad and nav2, and the wheel loop's trip, back-off, hold and clear; the sweep's record; 3.276's braking allowance (a braking dip does not trip and the same dip at a steady speed does, in proportion and capped, the tail only on a stopped reverse, its time and travel limits, none for a jittering command, a brake after a slowdown judged on the recent drop, coasting not counted and a pivot counted, none without wheels, a resume judged without it through `confirm()` and `vet_wheel_velocity()` (3.276.C); red first with it off); 3.315: the sim's soft edges, a world's drop depth and a wheel on a slope or a step, 3.315.A's recorded before run, option 1's cost and the stairwell on dev, and a step down read as a drop until its wheels land (re-run live). `tests/tilt_sweep.py` is the instrument (3.315's `transition()` and `stair_one()` rows too); `tests/test_ui_tilt.py` the twin's banner |
| `tests/test_tilt_status_3459.py` | 3.459: what `status()` tells of a quiet IMU. On a fake clock: no alert in camera steps of 0.36 to 2.9 s; an IMU that stops before, in or after one is told no later than before 3.459 or 0.30 s after its last frame, once, until it is back; the alert is up whenever the veto refuses for it. On five recordings of a live server's calls (simulator, `evaluations/tilt-alert-camera-step-3459/calls/`), against the guard before 3.459 (`tests/tilt_guard_reference.py`, frozen): every answer and field equal with `status()` put in at random, and with another thread calling it. `status()` writes nothing in any state; a body that raises or answers nonsense leaves the guard's word and `/health` a 200; no IMU and a working one are never asked; a body slow to answer `status()` holds back no vet; no call on the event loop. Red on ten planted faults (the section has them) |
| `tests/test_imu_dies_3461.py` | 3.461: an IMU that dies while frames come. `ImuAlive` on a noisy standing sample (a healthy one never dead with a new sample in every 1, 2 or 4 frames; five deaths seen in 0.35 to 0.5 s and named by a right rule; one axis that repeats says nothing; never a gravity is no death; fewer than 5 frames are none; alive again after 1.5 s, not while it flickers, and a silence of 0.25 s starts it again, one repeated sample does not); `HardwareRobot` on its own clock (dead beside a usable angle, the estimator fed every sample as before, frames without an IMU drive the wheels); the fake board alive standing without noise, a body with none still zeros; the guard (straight refused and a turn not, a dip still trips, no allowance but its history kept, only a usable answer takes a death back, `status()` by the veto's word, one read a judgement, the other end after braking with the old guard's answer beside it); `strict.py` in small with its planted faults; `/health`, `/wheels` and `/action` of the real server. The live bars are `evaluations/imu-dies-frames-come-3461/count.py` |
| `tests/test_tilt_trip_3353d.py` | 3.353.D: the trip stays 0.6 cm and the hard limit 2.0 cm; T3's recorded verdict (`evaluations/tilt-trip-3353D/verdict.json`: falls on 3.315's stairwell rows and the leading axle's overrun at 2.0, 1.8, 1.6 and 1.5 cm against 0.6, all failed; 3.276's braking-at-an-edge rows and 3.315's rug-step rows at 0.6 and 1.5 cm, the steps at 2.0 too); T2's replay of the 12-08 gym frames (`replay.json`); one square 20 cm drop at 0.05 m/s caught at 0.6 cm and gone over at 2.0 cm (ground truth). `tests/tilt_sweep.py`'s `run()` reports the leading axle's farthest point past an edge (`lead_axle_over_cm`) and a hub over the drop after the back-off (`hub_over_at_end`) |
| `tests/test_tilt_record_3331g.py` | 3.331.G's record mode: under the hard limit a would-be trip counted once per end and not acted on (no refusal, no back-off; front and rear; both ends at one read once; a braking dip dev allows is none; a resume through `confirm()`); at or over it the same read, record, back-off, hold and clear as dev's guard, call for call; a dip rising through the band trips on the read it reaches 2.0 cm; a quiet IMU as on dev; off carries no record; the log line; `record_at_start()` (unset touches nothing, a token spent by the start so a restart ends it, a wrong token, hardware only, measured axes only), never in config or a route, a sim server with the key not recording; through the real robot server, `/health` saying recording and counting, every path refused at a 2.5 cm dip as dev's guard, and the wheel loop's back-off, hold and clear while recording; the sweep rows (`evaluations/tilt-record-3331G/pin.py`): with the key unset every guard call and answer dev's to the bit (`dev.json`, written at `origin/dev` before G's code), with it set no read at or over the hard limit untripped and the rows as recorded (`record.json`). Red first: two mutations of `_record()` (acting as dev; never tripping) fail 10 and 18 of them. `tests/test_rover_test_day.py` has `--tilt-record`'s refusals, token and board checks, and 3.390's `restart` (its fake board's start runs the real `record_at_start()` and `TiltGuard`: recording with the flag, not on the restart without it or on a bare restart; every refusal before the lock); `tests/test_ui_tilt.py` the twin saying "recording", and 3.390's header line saying off after a restart drops it |
| `tests/test_veto_source_3291.py` (39) | 3.291: every string the four guards' source builds, swept with prose in each placeholder (as it stands, as a verb's refusal, and a whole one as a clamp's source), reads a code name or none, never an English word; the real messages pin their tags (tilt's five, stairs' pivot and clearances, drop's, safety's); the tilt guard's own messages in BACKING and HOLDING read `tilt`; 3.260's counted tags read as before, tilt not counted unless halted; the real app with its tilt guard tripped and held reports `vetoed.source: tilt` and explore logs `"source": "tilt"` and `refused N s (tilt)`. Red first: 17 of 39 fail on the old reader. The end-to-end test is `timing` |
| `tests/test_speed_limit_3250.py` | 3.250: the cap's clock, body checks, wheel scaling and verb stretching; through the robot server on ground truth (the body's ride speed): brain verbs, `ros` posts straight and on an arc (and the tick after a PUT), the lapse, the mission-end clear, a cap above the speed, a person's verb and standing command, the bar kept (a capped move stops no closer, a wheel command between two bars still clamped), the secret, `drive: ros` (brain capped, person not), and the brain's stairs watch getting the cap through `RemoteNavigator` |
| `tests/test_slowed_line_3447.py` (51) | 3.447: a command sent once stops within 0.15 cm of the line it was sent at (0.1, 0.3 and 0.6 m/s, both stops, both ways; red on `dev`, 20 of the 34); one test for each thing that slows a move and each path that forgets the line, each red with its own rule taken out (`evaluations/slowed-line-3447/mutations.py`); at the server with the simulator's body and the fake motor board, a slowed post ended by `/stop`, a zero post and the watchdog, the line kept before and gone one idle tick after. 3.447.C (17 of the 51): a new command whose vet raises leaves the standing one's line, 11 pairs on an exact clock and at the server with both bodies (red on `dev`); a failed write leaves `HardwareRobot`'s setpoint at zero (a serial error, stale feedback, a stale web route), and a vet that keeps raising stops the wheels within 0.5 s by the board's heartbeat (green on `dev`, each red with its own fault planted, `mutations_c.py`). The harness for the counted runs is `evaluations/slowed-line-3447/` |
| `tests/test_slowed_line_counted_3447.py` (16) | 3.447: the counted runs' reports, made again from the recorded rows, print what the counted run printed with every bar met; the check of `complex_house` at seed 3448. The reports run with a stand-in for `robot/safety.py` that raises on any use, so they read the rows alone |
| `tests/test_stairs_guard.py` (30) | 3.243: the geometry (travel to the line ahead, astern and away; deeper over the zone refused; a turn closing on the line); the states (`none`, `no_pose`, `armed`, `stale`, `lost`, `not_current`); dead reckoning between reads; a stale pose refuses toward within 1.0 m and lets away; kept per map across a new guard, a set without stairs removing the file, a damaged file refusing; never in git, on no upload path; a stairs zone kept by the brain and never left out for the dock. Through the robot server (red first with the guard unhooked): `/action` from the brain and the D-pad, `/wheels` from the D-pad and nav2, and the 20 Hz loop's re-vet of a standing command, each stopped at the line; a restarted server with no brain arms from its own file; an area is still no veto. The sweep's record (`evaluations/stairs-3243/summary.json`) and a slice re-run. `tests/stairs_sweep.py` is the instrument (ground truth: `scaled_house_stairs`' stairwell and the URDF outline, the drop guard off) |
| `tests/test_mission_guarded_verbs.py` (3) | 3.32: in-process missions use guarded verbs through `_HaltGate` |
| `tests/test_wheels_command.py` (8) | R2b's six criteria plus the zero-heartbeat rules |
| `tests/test_ros_verb_safety.py` (7) | 3.24 G2: the same bars through the ROS path |
| `tests/test_ros_ramp_3450.py` (10) | 3.450: a ROS verb whose ramp crosses its asked line ends with at least 4.5 cm of true room, a 0.6 m/s verb with at least 23; the starts catch both planted faults (`evaluations/ros-ramp-3450/mutations.py`) |
| `tests/test_mover_safety.py` (3) | 3.30: a crossing person |
| `tests/test_blind_reverse.py` (5) | 2026-10-02: `HardwareRobot` over the fake board with no sensors refuses a REVERSE verb without moving and clamps a standing reverse to zero; a standing turn (`vet_wheel_velocity()`) is refused (`scan_unusable`, 3.274; it passed before); a teleop body still reverses; a body with a scan is judged by it. Not pinned: a turn VERB, and a settle pass astern (Known gaps) |
| `tests/test_authority.py` (13) | M4: ranks, lapse, stop claims nothing, reasons on the wire, a person's preemption pauses a mission until their authority lapses (3.288.B; it ended it before) |
| `tests/test_wheels_fail_closed_3265.py` | 3.265 (Y1): a body that takes velocities but reports no wheel state is refused `no_feedback` and commanded zero, by the D-pad and the brain (red first on `dev`); a stop passes; a body with no motors still answers `unsupported`; across every contract backend, only a body with no wheel state and no `awaiting_feedback` is refused by the vet |
| `tests/test_review_376a.py` (5) | 3.76 batch A: a verb longer than the watchdog keeps its driver's authority; the wheel loop never writes over a stop; lost feedback under ROS drive is `no_feedback` and stops the robot; a second stop answers while the bridge hangs; a person taking over a ROS verb is not stopped by it, and the cut-off verb reads `preempted` |
| `tests/test_review_376k1.py` | 3.76 K1: a person's `/action STOP` latches and ends the goal, the brain's is never refused; a brain goal or a person's tap landing inside a Stop is not accepted; a Stop whose `robot.stop()` raises still ends the goal; a brain refused on arrival lets go; the floor band never raises (bad fields, non-dict, NaN, `cols` mismatch or Infinity are `floor_band_unusable`), a blind band says so, an open-floor band reads clear; battery outside 6-30 V is no reading and one glitch frame keeps the last pack reading |
| `tests/test_goal_lease_end_3452.py` | 3.452: a release ends the goal in its own request with the bridge failing, is answered with `goal_stop_lock` held, and ends nothing the second time; a goal in flight is ended as it lands, one of a retired id refused; a late beat revives nothing; a person's goal, claim, Stop latch and count survive a release; a silent brain's goal is a lapse before the bridge and as it lands; a release with the first goal's post still out holds nav2 at once, and M146's cases of how that hold ends; a late event loop is no silence; a dead brain's late goal never latches the next mission out; a restarted server leaves the cancel to the brain; 3.452.B: a goal whose post got no clear answer is ended with no release, also when it lands late, and a person's known goal is spared; each row of the refusal table; a Stop, a person's goal, a D-pad, a verb and a shutdown during that loop; a leased goal keeps its lease; an ended goal is never spared; `/health` `nav2_hold` under a hold with no end; the brain releases first, repeats an unanswered release, logs one that got no answer, and sends no cancel once retired, an older server's still |
| `tests/test_goal_lease.py` | 3.145: a beating brain's goal, once its beats stop, is held at zero within the lease plus a period and cancelled, the brain refused `autonomy_lapsed` (a verb, a goal, `RemoteRobot` raising `AutonomyLapsed`) until `/autonomy/resume`; the planted build (`evaluations/goal-lease-3145/robot_plant.py`) drives on; a beating brain keeps its goal 5 s, and its close releases it (ended, no lapse); a never-beating brain's, a person's and an unnamed goal are not leased; a `DELETE /world/goal` keeps the lease; another navigator beating as `brain` does not keep a dead one's lease; a person's latch survives a lapse; a relatch puts a lapse back as a lapse; a frozen explore mission ends `failed` naming `autonomy_lapsed` |
| `tests/test_stop_mark_3399.py` | 3.399.R, in process: which marks let a start through, the check and the lift in one hold of the lock, one tap counted once, a refused start that changes nothing, a start undone by its ID, and the brain's starts over a link that loses the request, the answer or both |
| `tests/test_stop_owed_3448.py` | 3.448.B, in process: whose Stop is owed and what ends it, over a restart of the server; a schedule refused with nothing latched; each wrong file read as owed; a Stop between the thread's look and its rename leaves no file; a stuck disk holds no Stop. The count over real processes is `evaluations/stop-resend-3448/dead_brain.py` |
| `tests/test_stop_outlives.py` | 3.454: a person's command held at each place it can wait (its pool thread, the goal read, after arbitration, `motion_lock`) while a STOP runs does not move the robot, through ROS, direct and on the fallback, for `/action`, `/wheels` and a goal; one after the STOP drives; every way to stop writes its number and nothing else does; the number over a real socket |
| `tests/test_fallback_battery_goal.py` | 3.456: a goal held in its thread, at `goal_stop_lock`, or at the bridge before or after nav2 has it does not outlive a person's tap or press, direct, through ROS and on the fallback, also as a Stop's loop ends an older goal or while the tap still turns; a zero, a camera step, the brain and `ros` leave it; one sent after the move is kept; the brain's lease stays clean; a tap that waited on the fallback or direct is refused at Power-off, and `twin-local-brain`'s at Reserve and in a check too |
| `tests/test_watchdog_waiting_verb.py` | 3.455: under `drive: ros` a person's and the brain's verb held past the watchdog's second is not cut as the plugin pauses, and the stamp never goes back; `/wheels` keeps its arrival stamp; a verb ended unmoved says `stopped`, naming the watchdog or a stop, or the latch's or the ladder's own reason; one that drove, or that a newer tap replaced, is answered as before; the brain's claim lapses and its next verb moves |
| `tests/test_person_stop.py` | 3.84: a person's Stop (`twin-dpad`, unnamed, `teleop-operator`) during explore: nav2 at 0.0 rad/s for 3 s, explore's next goal never reaches the bridge, the mission ends `cancelled`/`stop`; under `drive: ros` a verb arbitrated before a Stop (held between arbitration and the hold lift) leaves its hold set, and a person's verb during the Stop's loop turns > 30 deg, then nav2 is held at 0.0 until the loop ends the goal and lifts it; a brain verb or `brain`-named goal after it is refused `person_stop`; a mission over `RemoteRobot` ends `cancelled`/`stop`; a `brain` or `ros` stop latches nothing; a person's verb and goal, and an unnamed goal, still drive; `/autonomy/resume` and a new mission lift it |
| `tests/test_goal_arbitration.py` (12) | 3.23: a goal is an autonomous driver |
| `tests/test_schedule.py` | 3.163.B: a schedule's start lifts no person's Stop (`{"lift": false}` under a latch opens nothing; a Stop landing between the check and the start is kept); each D3 reason skips with no start; a person's Stop ends a scheduled run `cancelled` 10 of 10 and the latch stays; at most once across a restart and a clock stepped back; `/sim/battery` sim only |
| `tests/test_watchdog_reason.py` | 3.164: a hung brain reads as a trip and a normal end as calm, the reason kept beside the watchdog's record; 3.171: a mission that closes with no final `/stop` reads calm (through `MissionRunner` over `RemoteRobot`); a close for an earlier Start, or by another driver, does nothing; a close keeps a recorded trip and only reports; retries, a refused close and a normal end's one close |
| `tests/test_battery_ladder.py` | 3.137: the ladder's rules on planted samples (one sample never fires; a repeat inside 12 s is one sample; a sag read while driving clears at rest or on recovery; a flat pack read at rest fires; a check that times out never fires on a recovered pack; Reserve's timer; latched levels); the sim pack's sag and refresh; in process, Reserve refuses the brain by name on `/action` and `/wheels`, caps a person's speed, lets go of the brain's claim and stops the wheels; a nav2 goal ends at Reserve and no goal is taken; Power-off refuses everyone, runs its steps in order and the power-off once; Reserve's timer powers off; the stub off the car; the brain ends `out_of_budget` and refuses a start at Low; 3.171: `twin-local-brain`'s non-zero `/wheels` reaches no motor at Power-off (20 of 20), Reserve or a check, nor a person's or a local brain's after a Power-off latched since arrival, with a zero command and the pack-ok case unchanged; 3.225: `GET /battery`'s `at_rest` false within 0.5 s of a wheel command, true after |
| `tests/test_stop_cancels_goal.py` (13) | Handoff 2026-10-02 1b: with an active goal and a fake nav2 that drives while it holds one, the wheels are still at zero `STOP_HOLD_S` + 0.1 s after `/stop`; a new goal can be set afterwards; a hung cancel costs the stop nothing. Spec review 3 V1: the brain's `/stop` spares the goal, and a mission preempted by a goal (`MissionRunner` over `RemoteRobot`) ends `preempted` with the goal still active; a person's stop still ends it. V2, nav2 ticking at 20 Hz from the moment of the stop: zero wheels while a 0.3 s cancel is in flight, through a failing cancel (retried once the bridge returns), and for a goal accepted after the stop; a new goal drives again |
| `tests/test_ros_fallback.py` (10) | 3.24 G3, all four criteria; handoff 1d: a dead bridge behind a live plugin reads `drive.ros_up` false, a person's verb runs direct, an autonomous one is refused `ros_unavailable`, and ROS is back once the bridge answers. Spec review 3 V8-V9: with the bridge down and the plugin alive, the plugin's non-zero `/wheels` post is answered `ros_unavailable` and moves nothing, and `/health` names which half is down |
| `tests/test_watchdog_integration.py` (6) | The watchdog against a live `uvicorn` subprocess with a 0.3 s timeout |
| `tests/test_server.py` (24) | `watchdog_should_stop()`, sensing does not feed the watchdog, safety over HTTP |
| `tests/test_wall_linters.py` | Footprint and the lidar offset equal across the ROS wall; both collars still exist |
| `tests/test_floor_hazards.py` | 3.74: the band vetoes what the scan passes over; no block, no change; unusable zones ignored; a 30 cm corridor's walls never stop the robot; beside the body only inside its width; a null bearing falls back to the zone centre; band and scan points share one frame |
| `tests/test_floor_band_safety.py` | 3.74 B1 and B2a samples (slow tier): a sock ahead stops every run at >= 18 cm, and without the band runs touch it; with nothing low the band changes no run |
| `tests/test_band_hold_3252.py` (101) | 3.252.H on ground truth: off unless asked; a creep collects the travel and FORWARDs at speed 35 then run past the phantoms, the wall still stopping at the bar, while at 40 a passed phantom still holds the robot (the blind-edge bound); a thing put down after the evidence frames (15) and one that goes blind are never driven into; a reverse and unread wheels void; H1 head-on (12, never inside the bar at 35; clean, exactly at it), H3 (a box driven at, 20; a 3.30 mover walking at the robot, 20: no pass of the target's column), H4 (wheel spin, 20: slip voids, nothing passed); H5 (the hold on against off, phantoms unset: a drive and 160 poses identical; the frozen references' hashes); a frozen band never passes the sock and voids; a brain-side controller binds near zones at the blind edge and reads no wheels |
| `tests/test_blind_strip_3431.py` | 3.431: the memory binds a thing that closes on the lens and never a phantom riding with the body or noise on a still robot; clear twice forgets it; a move away, an odometry reset and a turn handled; off by default, one instance shared, none for a remote body; corridor ahead and astern; turn refused toward a point; a raising memory refuses; a pinned sweep sample on ground truth (OFF touches or pushes, ON neither) |

**Recorded numbers** (all on ground truth; plan sections in
`PLAN-ros-alignment.md`):

| Phase | Result |
|---|---|
| R2b (3.10) | Standing 0.1 m/s into a wall stops at 19.5 cm; 0.0 cm with the clamp removed |
| 3.18 | 5760 runs: 0 under 18 cm (closest 19.5), 0 contacts, progress 98.8%. Unfixed: 25 of 1440 under 18 cm, 9 contacts. Panned camera: 0 (unfixed 42 / 43) |
| 3.19 | 360 pivots: 0 within 1 cm (closest 1.02); 83 of 83 with room turned (worst 2.7 deg short). Unfixed: 120 of 120 |
| 3.24 G2 | 1440 ROS-path verbs: 0 under 18 cm (closest 19.73); 0 of 252 tiny verbs unrefused; clear turns 100% within 0.64 deg (worst 0.49) |
| 3.24 G3, live | Mission ended 2.04 s after a container kill; a D-pad verb ran 0.36 s after it |
| 3.27 | 2880 runs: 0 under 18 cm; 120 pivots: 0 touching (worst gap 1.03). With a centred-lidar assumption: 177 under 18 cm (worst 15.7, astern), 56 pivots touching |
| 3.29 | Fork-firmware turns: 120 of 120 within 1 deg (worst 0.84), +0.16 s a turn |
| 3.30 | 2021 crossing runs: 0 under 18 cm, 0 contacts. Clamp off: 1522 failures |
| 3.74 | A 5 cm object ahead, 600 runs at 0.1 and 0.2 m/s: 0 under 18 cm (closest 19.76), 0 contacts; band off 600 / 600 under, 437 contacts. Nothing low, 1920 runs: exact, no run changed; with S5 noise, 10.2% stopped > 3 cm earlier (bar 1%, failed; a property of per-zone noise, see the plan), progress -0.87 points |

Change checklist: confirm each new criterion RED against the old code
first; run the sweeps, not just the pinned samples; run the suite in module
order; record the table in the plan entry.

## Known gaps

- **Stairs zones (3.243).** With no pose since start on the zones' map
  (`no_pose`), or a pose on another map (`not_current`), the guard refuses
  nothing: it cannot place the robot in the zones' frame. The twin says so;
  the drop guard still runs. `DRIFT_PER_M` and the 1.0 m stale reach rest on
  placeholders (braking, `track_scrub`) until the Rover measures them. The
  pose and the wheels are read together, but a ROS pose is up to 0.2 s
  older than its read; the 0.15 m margin covers it, unmeasured on the car.

- **The mover tracker (3.234.B, B2).** A mover that appears where the
  lidar could not see, recedes or stands waits for the free-space test,
  and one seen first while the body turns waits for a third observation
  (both measured in the section above). After a pivot the free-space
  history holds no scan for up to about 1 s (a turning revolution is not
  kept), so a mover first seen then waits for it: C must read "no mover"
  in that window as unknown, not clear. Turning revolutions are placed by
  odometry: yaw lag on the Rover would shift a static object sideways, and
  the confirmed tier (unlike the early one) accepts free evidence from a
  turning revolution; 3.234.D's empty room (D1) is where that is judged.
  Odometry was the
  simulator's truth in B; wheel slip is the Rover's (3.234.D). Bins the
  driver carried from the previous revolution or filled from neighbours
  are stamped as this revolution's (the scan dict does not mark them). A
  mover on the revolution's seam (body bearing -90) is two half clusters,
  and one within about 15 cm of a wall merges with it and is not tracked:
  coverage lost, never a move permitted.

- **The battery ladder (3.137).** With the robot server dead nothing reads
  the pack, and the pack's own cutoff is the backstop (3.135 F14's atomic
  saves). A repeated reading counted after 12 s may have been measured by the
  board before the wheels stopped (its refresh instant is not reported). The
  simulator's pack restarts its drain on a house swap (3.72). Levels are
  placeholders until 3.137.E. A check holds nav2 still (its `ros` wheel
  posts zeroed, the goal not ended) for up to 15 s; nav2's progress checker
  may abort the goal meanwhile, and explore then counts that place failed.

- **The floor band's blind range (3.74).** Inside the depth camera's
  minimum range (about 14 cm past the bumper) the band sees nothing, and
  with 3.431's memory off (the default) nothing carries an earlier sighting
  across it. With it on: a thing first seen nearer than about 25 cm from
  the lens never binds; a thing seen only while turning in place never
  binds; a thing carried or slid with the wheels still stays where the
  odometry put it; the simulator's odometry heading is exact, so heading
  error is not measured; a real phantom that spans more than 5 cm
  would bind; a line-up picks its heading off the scan and the retrace
  alone, so a remembered point astern of it refuses the REVERSE after the
  turn (a stop, never a touch); and the simulator's band has no vertical
  field, so `floor_from_cm` is measured on neither the simulator nor the
  car. A FORWARD at the normal
  bar (20 cm) never gets there; a creep (3 cm bar, 3.44) after the band
  stopped the robot, or a pivot that swings a low object in, can. A hold
  carried by the wheels was built and removed in review: each of the
  robot server's two controllers and the brain's own kept a separate one,
  `/depth` raced it, and it failed open on a feedback blip. Options are in
  `PLAN-ros-alignment.md` 3.74.

- **The band hold's limits (3.252.H).** A mover crossing the corridor at
  the phantoms' ranges was never where it projects back, so it can be
  passed; the simulator's movers never come inside their keep-out, so
  nothing tests a pet darting in. A thin thing in one column, hidden by
  phantoms in every frame that could have seen it, can be passed. A real
  lidar's scan is up to a period older than the wheels' reading, which at
  speed can read as slip and void (the cautious side). The pose is not used
  to confirm travel (the robot server's controller has no world). A passed
  zone binds at the blind edge plus 3 cm, so above speed 35 the hold gains
  nothing in the simulator. Once blind, a thing dead ahead binds at 13.85 cm,
  above speed 35's 12.7 cm bar, so the robot can still drive into it, as it
  can with the hold off (3.74's gap). Any unusable column beside a recently
  passed one binds at the edge (as low as 10 cm at the field's edges), with
  or without a thing there, until 8 cm of travel: stricter than with the
  hold off. `went_blind` sees only `unusable`. A band that has not changed
  keeps its last answer for 6 cm without the lidar check. A band without
  `min_range_cm` passes nothing. Off by default.

- **Drops (3.159).** The mark is held back (B2 and B3 measured it and it failed
  its own bar both times): a seen edge does not reach nav2's keepout, so
  nav2 keeps planning through a stairwell and the veto keeps refusing.
  `DropMarks`, its growth along a marked lip (B3) and `to_house` in `robot/drop_guard.py` are the held mark's
  book, used only by the sweep harness's `missions-marked`; the robot
  server's wiring is `evaluations/drop-3159/mark-held.patch`.
  The memory dead-reckons, so its floor drifts with distance (pruned at
  3 m of travel). The blind band's fill and the wall shadows are geometric
  inferences (a straight edge; a wall stops the body first). Seeding
  assumes the dock is at least 30 cm from any drop. Rugs and thresholds,
  and the real camera's reach on a grazing floor, are the Rover's (3.159.C).
  From B's reviews, left open on purpose: a cell's age is not checked when
  it is read (only pruned), so old floor can drift over a lip until the
  prune; a remembered thing that has left still excuses unseen floor
  behind it (never an edge); an arc is judged as the straight corridor
  plus a pivot in place, not its swept curve; a noisy range that overreads
  paints floor up to the noise past a lip (the margin covers it: S5's
  smallest stop 16.62 cm); the grid and the wheel reading are a period
  apart (~3 cm at 0.6 m/s, inside the margin). The turn check is
  quantised to 5 cm cells: within a cell of an edge it refuses some turns
  that open the gap (D4, failed) and let one step of a turn from under
  1 cm cross 0.17 cm (D2, failed). Round 2 adds: an edge is sticky
  against everything but its own kind, so a wrong edge (drift, one noisy
  frame) blocks that way until its cell is pruned; an edge remembered
  beyond a wall still shortens a move toward the wall; the turn looks
  0.1 s ahead, so a wheel-loop tick that is very late (3.152's 0.95 s inside a memory squeeze, carried into 3.153)
  can turn past its look; the corridor search reads every line out to
  60 cm each tick (no early end), unmeasured on the board.

- **The car does not move at all while it has no usable scan** (3.274;
  turns were allowed blind before it): see "Driving without a lidar"
  above. By decision: 3.274's progress pair found the refusal costs only
  the blind interval (91 of 100 freed once the scan is back, as the
  never-blind control).
- **`tests/test_blind_reverse.py` pins less than the rule.** It covers the
  REVERSE verb, a standing reverse and a standing turn (refused since
  3.274, `test_turns_are_refused_blind`). Nothing there pins that a turn
  VERB is refused blind on the car (`run_verb()`'s limit gets
  `pivot_scale()`'s 0.0, the verb achieves under `VERB_MIN_TURN_DEG`), or
  that a settle pass astern is refused `astern_not_observed` (`_settle()` ->
  `run_verb()` in `robot/safety.py`); both are read from the code, not
  tested.
- **`vet_wheel_velocity()` trusts `awaiting_feedback`.** It passes a command
  through for a body that says it has wheels it cannot measure yet, because
  that body refuses motion itself (`HardwareRobot`, 3.34). A body that set
  the flag and still moved would be driven unvetted. Since 3.265 a body with
  no wheel state and no flag is refused; nothing pins the flag's promise
  for a new backend beyond the contract test there.
- **The wheel loop skips a tick whose wheel state is unusable** (`robot/server.py`,
  `wheel_loop()`'s `usable` check), so a standing command on a body whose
  wheel state turns unusable without `awaiting_feedback` keeps its last
  vetted speed until the watchdog's silence stops it. No shipped body does
  that (`HardwareRobot` says `awaiting_feedback` and zeroes itself, 3.34).
  Found by `/code-review` on 3.265; left for its own step.
- **A refused `/wheels` command still takes authority.** Arbitration claims
  the driver slot and `mission_moved()` before the vet, so a `no_feedback`
  refusal (3.34's, and since 3.265 a body with no wheel state) leaves its
  driver holding the robot and the mission marked moved. Found by both
  reviewers on 3.265; pre-existing, left for its own step.
- **The verb that finds the bridge dead is refused, a person's too.** The
  first failed `RosDriveRobot._send()` raises inside the verb, which
  `/action` refuses `ros_unavailable` after stopping the robot directly
  (`WheelFeedbackLost`, also a `RuntimeError`, is refused `no_feedback`
  instead, after the same direct stop: 3.76 A5); it
  is not retried on the direct path, because some of it may already have
  gone through ROS. Only the next verb sees `ros_up()` false and falls back.
- **A dead `twist_mux` or `diff_drive_controller` behind a live bridge**
  still reads as alive (decided 2026-10-02 to leave it): verbs achieve
  nothing and `_refuse_if_nothing_achieved()` returns `safety_distance`,
  which fails toward stop.
- **Turns on a body with no `verb_plan()`** (the remote body, the ROS
  wrapper) get no pivot check inside `check_and_execute()`. The remote body
  is vetted again by the server, and the ROS path by the wheel vet, so the
  car is covered. An in-process caller holding such a body directly is not.
- **The cone's width (`cone_width_cm`) is 16.5** (the PiCar-X), so the cone errs narrow
  against the Rover's 23.1 cm. The corridor check covers the difference.
  Re-measure on the car.
- **`sensor_to_bumper_cm` is 0.0 and stays there** (3.442). It applies to the
  depth grid's level row and the scalar; the scan's checks place returns with
  the body's lidar offset, and the floor and drop blocks with their own
  origin. On the real Rover it has no effect: no level row, and a scalar of 0.0.
- **Closed 2026-10-05 (handoff 3a):** unnamed, `teleop` and
  `teleop-operator` drivers under ROS drive used to be refused
  `ros_unavailable` (`docs-review/REPORT.md` V10); `robot/ros_drive.py`'s
  `ros_input_for()` now sends every person on the D-pad's `twist_mux`
  input and every other autonomous driver on the brain's. **And a person's
  goal is a person driving (handoff 3b):** `POST /world/goal` with a
  manual-rank `x-driver` arbitrates as that person -- it takes the robot
  from the brain, whose next command is refused `preempted` -- while a goal
  naming no one keeps 3.23's `ros` rank.
- **Until `ROS_SILENCE_S` (0.5 s) of silence after a container dies**,
  `ros_up()` is still true, so a person's verb goes to the dead bridge and
  is refused `ros_unavailable`. That window is inside G3's 2 s bar. The
  bridge-failure rule (built 2026-10-02) shortens it: the first failed send
  marks ROS down, so only that one verb is refused. A command ROS left
  standing drives on through that window (at 0.30 m/s, up to 0.17 m) and
  stops at its end (3.254), no longer at the watchdog.
- **`DECEL_M_S2` is a placeholder** (3.44). Above about 0.34 m/s the bar
  is set by it, unmeasured; raising nav2's speed also waits on 3.42's
  relayed-scan time stamp (6.9).
- **A creep verb plans a whole 30 cm cell**, as every verb does
  (`moves_for()`), so it crawls to the 3 cm line: up to 10 s at 3 cm/s,
  the brain's HTTP timeout. The explore escape creeps only toward an end
  the 20 cm bar already refuses (at most 17 cm, ~6 s). Whether the Rover's
  board holds 0.75 rad/s wheels smoothly is a hardware-day check.
- **Late safety ticks on the Jetson** are measured only against the fake
  motor board: 0 in 14,289 under full load (3.33, with 3.37). With the real
  lidar driver and serial board in the process they are unmeasured.
