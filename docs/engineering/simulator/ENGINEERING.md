---
kind: engineering
domain: simulator
status: current
verified: 2026-12-26
parent: docs/simulator/ARCHITECTURE.md
---

# Simulator -- engineering

How the simulator is built today. The what and the why are in the
[architecture spec](../../simulator/ARCHITECTURE.md). This document is true
only until the implementation changes, and it is updated in the same commit
that changes it.

## Implementation

Everything lives under `sim/`. Under `mode: sim` it runs in the robot
server's process (or in a test's process). Under `mode: hardware` with
`SIM_MOTOR_BOARD=fake` it runs in **separate programs** and never in the
robot server's process (`PLAN-ros-alignment.md` 3.36): one physics program
(`sim/body_server.py`) and one or more sensor programs
(`sim/sensor_server.py`), joined by a shared-memory snapshot. On the Jetson
the in-process simulator held the robot server at 98% of one core and its
20 Hz wheel loop ran late on 15-20% of ticks; in one separate program the
sensor reads queued behind the board loop. See "The split simulator" below.

| File | What it does |
|---|---|
| `sim/grid_world.py` | `GridWorld`: the house layout (list of strings, `#` wall, `.` floor, `D` door), rooms, objects, movers and the sim clock. Holds the **continuous pose** `x`, `y` (cell units, fractional) and `theta` (radians). `robot_x` / `robot_y` / `heading` are views of it: the getters floor, the setters snap to the cell centre. `translate()` and `rotate()` are the motion primitives and return what the geometry allowed; each takes an optional `solid` set in place of `solid_cells` for that one move (3.230.B's low step, the only caller that passes one). `move_object()`, `add_mover()` and `advance_time()` are 3.30's moving world. `frame_description()` and `_detections()` produce simulated perception |
| `sim/renderer.py` | The raycaster. `cast_ray()` (fixed-step march), `cast_ray_exact()` (Amanatides and Woo grid traversal, 3.18), `wall_profile()`, `visible_bearing()` (3.32), `render()` / `render_jpeg()` / `render_world_base64()`. Carries the fidelity note at the top of the file |
| `sim/mock_robot.py` | `MockRobot`, the sim backend of the body contract. Wheel primitive `set_wheel_velocity()` / `step()` / `get_wheel_state()`. Verbs `drive_forward()` / `reverse()` / `turn_left()` / `turn_right()` via `verb_plan()` + `carry_out_verb()` + `verb_done()`. Sensors `get_camera_frame()`, `get_depth_grid()`, `get_scan()`, `get_odometry()`, `get_distance()`. Time: `pass_time()` and `advance()`. 3.220: `look_step()` and `tilt_step()` (the tilt clamped to the description's gimbal tilt limits, `tilt_limits_deg`, +/-30 deg on the Rover; 3.312, was `TILT_LIMITS_DEG`). 3.312: a straight verb moves `verbs.step_m` a move (`verb_step_m`; was the grid's `DEFAULT_CELL_M`, equal on the Rover) and the chassis model is the body's (`BodyParams.from_body(describe())`). 3.72: `load_house()` puts the body in another house at its start, stopped, odometry zeroed (the `/sim/house/random` route). 3.156.B: `exact_verbs` (harnesses only; the factory never sets it) moves a straight verb the distance its speed and duration ask, not whole cells. 3.263: with `slip_low` (or `SIM_SLIP_LOW=1`) a translation sub-step held by a low cell (`_held_by_low()`: with the low cells taken away the centre line has `SLIP_PROBE_CELLS`, 6 mm, more room and the chassis there touches no wall or tall thing) counts the commanded travel on the encoders and the odometry; `slip_m`, `slip_fwd_m` (signed) and `slip_s` count the truth. Off by default (every house's encoders as before). 3.230.B: the low step -- with `low_steps` (or `SIM_LOW_STEP`) a low cell marked as a step is left out of the solid set a translation sub-step moves against (`_step_solids()`, `GridWorld.translate(solid=)`) when the commanded speed is at or above its `hold_below_m_s` or the body is already on it (`_mounted`: crossed by such a push and still under the chassis); below, it holds the body and the encoders stop, `slip_low` or not (`_step_after()`, `STEP_PROBE_CELLS`). A turn never meets a step (`GridWorld.rotate(solid=)`): the Rover's turns at the mat ran. `step_hold_s` (held, commanded at least `STEP_MIN_V_M_S`) and `step_crossings` count the truth. The fake board turns the same body, so `SIM_MOTOR_BOARD=fake` gets the same answer (`tests/low_step_sweep.py`, B3). Off by default. 3.252.H: with `wheel_spin` (or `SIM_WHEEL_SPIN=1`) every translation sub-step counts its commanded travel on the encoders and the odometry and moves the body none of it (turns untouched); counted in `slip_m`, `slip_fwd_m`, `slip_s`. Off by default |
| `sim/sensors.py` | `DistanceSensorModel` (S5): Gaussian noise, dropout, range clamp and read latency on `get_distance()`, plus per-zone dropout on the depth grid |
| `sim/movers.py` | `Mover` (a named solid object on a closed path of 4-adjacent cells), `MOVER_KEEPOUT_M`, `point_to_cell_cells()`. 3.234.A: `DiscMover`, a continuous 0.15 m disc that walks straight legs at the robot and across its route (`SIM_MOVERS=approach:<m/s>[:<seed>]`), and its constants |
| `sim/body_server.py` | 3.36's physics program (FastAPI app `sim.body_server:app`). Builds the house, `MockRobot` and `FakeEsp32` with `robot.factory.build_fake_body()`, so it reads `SIM_MAP`, `SIM_MOVERS`, `SIM_DROP` (3.249), `SIM_BOARD_FIRMWARE`, `SIM_BOARD_SILENT_S` and the `SIM_BATTERY_*` pack, plus what `MockRobot` reads itself (`SIM_LOW_STEP`, `SIM_SLIP_LOW`, `SIM_WHEEL_SPIN`, `SIM_IMU_NOISE`, `SIM_RENDER`). Not the yaml's `sim:` block: no sensor noise, `realtime` or odometry drift under the fake board. Owns kinematics, collision, movers, furniture moves, the camera pan and the board's pty. A thread publishes the body state every `PUBLISH_S`, under the board's lock, so a snapshot is one instant |
| `sim/body_state.py` | The shared-memory snapshot, `StateWriter` (the body program, the one writer) and `StateReader` (each sensor program). Pose, pan, sim clock, house name and the objects (re-encoded only when the dict is replaced). A sequence number (odd mid-write) and a CRC32 of the payload: a reader retries until both sides of its copy show the same even sequence and the CRC matches, which is what makes it safe on the Jetson's weakly ordered Arm cores without a cross-process lock. Attaches without the resource tracker (`track=False` on 3.13, an unregister on 3.10), so a sensor program exiting never unlinks the body's block |
| `sim/sensor_server.py` | 3.36's sensor program (`sim.sensor_server:app`). Each process keeps a replica `MockRobot` of the house, moves it to the latest snapshot, and casts with the same methods the in-process sim uses, so a reading is the reading the body would have produced at that pose. Stateless apart from the snapshot, so several run side by side |
| `sim/fake_lidar.py` | 3.42: the D500 on a pty. `Emitter` casts every point at its own instant (`cast_ray_exact()` from the lidar's position, 450 points a revolution, 10 Hz) and encodes LD19 packets; `world_caster()` (its default yaw is the nominal `LIDAR_YAW_DEG`, as the in-process decoders' is; the program mounts its fake at `program_yaw_deg()`, the simulated body's calibrated yaw, `robot.body.sim_body()` with the `LIDAR_YAW_DEG` override, which is what the robot server's driver de-rotates by under the fake board, read before the pty opens, 3.293.B; `tests/test_fake_lidar_yaw.py`); `LossyLine` drops and corrupts bytes; the program reads the body state from shared memory, builds the world of the house it names and, when that house changes (`POST /sim/house/random`, 3.72/3.266), gives the one emitter a caster over the new world so the scan never keeps the first house (3.297.4; its clock and point count run on; `tests/test_fake_lidar_yaw.py`), and links `--link` (`ROBOT_LIDAR`) to its pty. Shared with `tests/footprint_sweep.py`'s `_LidarTimed` |
| `sim/fake_camera.py` | 3.90 A: `FakeCameraSource(fps)`, a stand-in for the Rover's USB camera, for `robot/camera_stream.py`. JPEG bytes at `fps` (`DEFAULT_FPS` 30; `SIM_CAMERA_FPS` sets it, read by `robot/factory.py`), 1280x720, paced on the wall clock as a UVC camera delivers MJPEG, cycling `PICTURES` (30) distinct pre-encoded images so no two reads are the same bytes and no CPU is spent per frame. Its pictures are noise and a frame number, not a house: a mission run with it sees nothing. Built by `robot/factory.py`'s `_camera()` when `SIM_CAMERA=fake` (under `mode: hardware`; see the body spec's `SIM_CAMERA` row), for the stream's own measurements (frame age, reader CPU, the wheel loop beside it). `tests/test_camera_stream.py` (`test_the_factory_builds_the_fake_camera_under_sim_camera_fake`) and `tests/test_rover_tools.py` (`test_the_camera_check_reads_the_fake_camera_through_the_stream`) |
| `sim/body_client.py` | The robot server's side: `SimBodyClient`, handed to `HardwareRobot` as `sensors`, and `RemoteGrid` (its `world`: the house's name, its objects, moving one, the truth). Imports nothing of the simulator, so the robot server's process holds no `GridWorld` (`tests/test_sim_body_process.py`) |
| `sim/maps/__init__.py` | `build_world(name)` and `build_movers(house, scenario)`: the only map registry. `build_world()` stamps the name it was given on the world it returns (`world.map_name`), which is how the server reports the house it built |
| `sim/maps/starter_house.py` | 13 x 10 cells, 30 cm doors. Robot at cell (2, 2) facing east, backpack at (10, 7). The default house. Its rooms cover every free cell once (3.76 M2: the hallway took kitchen and wall cells, and the bottom-left was in no room) |
| `sim/maps/scaled_house.py` | 27 x 14 cells, 90 cm doors (R6). Robot at (6, 4) facing east, backpack at (23, 5). The only house with named mover scenarios: `hallway_crossing` (3.30) and `kitchen_door_sitter` (3.31: a person in the kitchen door for 60 s, then into the kitchen) |
| `sim/maps/complex_house.py` | 3.46's test house: 60 x 44 ft, a loop (living room - kitchen - hall), an L-shaped hall, three dead ends (study, closet, ensuite), an L-shaped bedroom, 33 pieces of furniture and 16 one-cell small things on the floor. Exposes `INSTANCES` (cells grouped by piece, so a table's four legs are one table) and `SMALL_NAMES` for scoring. Its variant `complex_house_hazards` (3.74) adds six hazards on the routes (`HAZARDS_FT`) and heights (`LOW_HEIGHTS_M`) that put them and ten of the small things under the lidar |
| `sim/maps/__init__.py` `STAIRS` | 3.159: `scaled_house_stairs` (a 0.9 m stairwell 60 cm inside the bedroom door, cells x 6-8, y 10-12) and `home_first_floor_stairs` (1.2 m along the living room's south wall, x 4-7, y 39-40): the base house with `v` cells stamped over empty floor (`_stamp_stairs` refuses anything else); movers are the base house's |
| `sim/maps/hazard_course.py` | 3.358.A: `hazard_course`, one synthetic 4.2 x 4.8 m room (no house's layout). Four dumbbells in a row, 60 cm gaps edge to edge between them and to each wall (three at 0.18 m, the left one lying at 0.08 m, under the lidar); "blue running shoes" at 0.12 m 1.8 m beyond the row before an armchair; a ball; two rack feet at 0.06 m by the right wall; the start beside the right-hand dumbbell. `build_hazard_course_world(pitch_sigma_deg=1.0, seed=0)` turns on the camera's two stand-ins for the dumbbells (`detect_as`, `CameraRangeError`); SIM_MAP gives seed 0, a sweep passes its own. Limits: a dumbbell is a whole 30 cm cell, three times its size, its true place the cell's centre |
| `sim/clutter/catalogue.py` | 3.369.A: `CATALOGUE`, the floor objects a clutter layout draws from (56: gym, home, flat), each an `ObjectSpec`: footprint, height, what the lidar, the depth camera and the camera see of it, the labels YOLOE is likely to give it, whether it may be crossed, and where the figure comes from. `missing_fields()` names what an entry lacks |
| `sim/clutter/layout.py` | 3.369.A: `generate(tier, seed)`, a seeded layout of tier T1-T5 (`TIERS`) in a 3.0 x 4.5 m room, drawn again until `Planner` solves it; the same tier and seed give the same bytes (`Layout.to_json()`). It raises `Capped` with the seed's counts after `MAX_BUDGET_HITS` draws the planner ran out of budget on, or `MAX_DRAWS` draws in all. The caps count draws and expansions, never seconds, so a layout does not depend on the machine. `gym_1209()` is 3.358.A's course as a layout; `to_grid_world()` draws a layout in 30 cm cells, so it is exact only for one drawn in cells |
| `sim/clutter/planner.py` | 3.369.A: `Planner(layout).solve()`, hybrid A* for the chassis' rectangle over x, y and 32 headings, forward and astern, a pivot only where the 34.2 cm circle clears. Conservative: it never passes a layout the rectangle cannot drive, and may refuse a gap under about chassis + 2.2 cm. None with `exhausted` True is out of `MAX_EXPANSIONS`, not "no path" |
| `sim/clutter/honesty.py` | 3.369.A: `Honesty`, the knobs that make a run behave as the Rover (`ON`; `OFF` is ground truth): `detect_as` from the catalogue, `camera_range_error`, `turn_shortfall`, `command_drop` |
| `sim/clutter/metrics.py`, `sim/clutter/geometry.py` | 3.369.A: `RunMeter` (contacts, closest approach, path ratio, turn share, hazards per object, from the layout's own shapes) and `judge_tier()` against the tier bars; the plane geometry they share with the generator |
| `sim/maps/procthor.py`, `sim/maps/procthor_data/` | 3.66: ProcTHOR-10K's 1,000 `val` houses (Apache-2.0, `LICENSE` beside the data) as `procthor:val:<index>`. `convert(index)` returns the world and what a judge needs (ProcTHOR's own room joins, source areas, object counts); `usable()` is the pinned list of houses with three or more rooms that the Rover reaches in full (`tests/chassis_fit.py`). The data is `val.json.gz`, written by `tools/procthor_import.py` from sha256-pinned sources; the suite never fetches. Two more splits use the same converter: `procthor:test:<n>` (3.65 amendment 3: 1,000 houses kept out of every tuning run) and `procthor:train:<n>` (3.88 B's fresh test houses; `train.json.gz` now holds 10,000, so `n` runs to 9,999). Each split has its own `usable_<split>.json` (570 val, 613 test, 6,097 train houses) and `usable(split)`. `parse_split_name()` accepts exactly `procthor:(val\|test\|train):<digits>`; an index past the split's length is the same `unknown SIM_MAP` `ValueError` as any other bad name. No ProcTHOR house has movers |
| `sim/maps/home_first_floor.py` | A realistic furnished test house, not a replica of the user's (3.39): one real home's measured outside walls (an appraisal sketch), the interior inferred and made realistic, rasterised from feet and furnished with solid objects. Tables are four legs |

**The simulated battery** (`sim/battery.py` `SimBattery`, 3.70 E4, 3.137). A
straight-line drain in time, not a discharge curve, with the two things that
make a real board's reading harder to trust than the true voltage: a refresh
period (the Rover's board measures every 10 s and repeats that value in each
frame between; 0 measures on every read) and a sag, `SIM_BATTERY_SAG_V` lower
for `SIM_BATTERY_SAG_S` after the wheels start turning, only while they turn.
`charging(True)` raises the pack at `SIM_BATTERY_CHARGE_V_PER_S` up to
`FULL_V` (12.6 V), the charger stand-in for `MockRobot` at rest on its pad
(3.156.D); `set_v()` puts it at a given voltage (3.163.B). `FakeEsp32` always
has one (12.00 V and no drain unless told) and reports it as `v` in the
`T:1001` frame; `MockRobot` has one only when it is given one (`robot/factory.py` sets `body.battery` after construction; the in-process
factory does so when `SIM_BATTERY_V` is set, `_backend()`, on the
simulator's clock; the split body's `MockRobot` has none, its board does). The variables, defaults and effects are in the body
spec's selection table (`SIM_BATTERY_*`, docs/engineering/body/ENGINEERING.md).

Owned by other domains but built on this one: `sim/mock_world.py` (world),
`sim/fake_esp32.py` (motor-board; since 3.36 it runs only in the body
program), `sim/replay_robot.py` (`ReplayRobot`: a recorded walk, one frame per movement
command, open loop) and `sim/teleop_robot.py` (`TeleopRobot`: a live phone
camera, a person as the motor); neither has a grid.

**How the backend is built.** `robot/factory.py`'s `_sim_world()` reads the
house name from `SIM_MAP` (the only place outside `tests/` that reads it),
passes it to `build_world()` and adds any movers. The same `_sim_world()`
builds the house for `build_fake_body()`, which `sim/body_server.py` calls
under `SIM_MOTOR_BOARD=fake`; the robot server itself then builds only a
`SimBodyClient` (and refuses to start without `SIM_BODY_URL` and
`SIM_SENSORS_URL`), handed to `HardwareRobot` with the gimbal on unless
`ROBOT_GIMBAL=0` (3.220). Each sensor program's replica is a plain
`MockRobot(build_world(house), drop_mode=SIM_DROP)`: no S5 noise model. Under `mode: sim`, `_backend()` builds a `MockRobot` with the `sim:` block's `realtime`, `sensor_noise` and
`odom_drift` settings. The house is `SIM_MAP`, else `config/robot.yaml`'s
top-level `sim_map` (a map name; read since handoff 4f), else the starter
house.

**One tick of motion** (`MockRobot.step(dt)`). With wheel speeds
`v_left`, `v_right` (m/s), `v = (v_right + v_left) / 2` and
`omega = (v_right - v_left) / track`, counter-clockwise positive (REP-103).
`set_wheel_velocity()` caps a command as the car's board does (both wheels
by one factor into `BOARD_MAX_WHEEL_M_S`, 2.0 m/s) and reads a non-finite
one as zero (3.76 M1: unbounded, a large command ran its substeps on the
event loop `/stop` needs). The grid's `theta` increases clockwise, so
`step()` is the one place the sign flips. The tick is split into sub-steps of at most 0.1 cell and 5
degrees. Each sub-step rotates (`GridWorld.rotate()`), then translates
along the new heading (`GridWorld.translate()`), then advances the
encoders from what was **achieved**. A blocked wheel does not count. After
the motion, `GridWorld.advance_time(dt)` lets due movers hop -- never onto
a cell under the chassis rectangle where it stands (3.76 M1: a cell no
nearer the centre can lie under a corner, and an overlapping pose switches
the footprint's checks off).

**Disc movers (3.234.A).** `GridWorld.disc_movers` is apart from `movers`
and `objects`. `advance_time()` advances each `DiscMover` in 20 ms sub-steps
and rebinds `_discs`, the placed discs as one tuple. A disc stops 1 cm
short of the chassis rectangle (its leg ends) and never overlaps a wall or
object cell, so it never walks into the robot; it does not slow for it
either. While a disc is placed, `solid_cells` (and `lidar_solid_cells`)
return a `renderer.SolidWithDiscs`: the same cells, plus `.discs`.
`cast_ray()`, `cast_ray_exact()` and `cast_ray_drop()` take the nearer of
their cell answer and `ray_disc_hit()`, and `footprint_overlaps()` checks the
rectangle against each disc, so the scan, the depth grid, the drop cast and
collision all see it with no code of their own. With no disc mover every
one of them takes the old path, to the bit. Four things do not see a
disc: the camera (`_visible_objects` reads `objects`), the twin's
`GET /sim/objects` (`describe_objects()` lists `objects`), `MockWorld`'s map
(`_observe()` marches its own rays against cells), and the split body
(3.36), which publishes cells only -- so `robot/factory.py` refuses a disc
mover with `SIM_MOTOR_BOARD=fake` or `SIM_LIDAR=fake`. Speed is capped at
`MAX_SPEED_M_S` (5 m/s), under one radius a sub-step. `GridWorld.log`, the event lines tests read,
keeps the last `LOG_KEEP` (2,000).

**Collision.** `translate()` caps travel with a head-on ray from the centre
(the half-cell body reach) and checks the chassis rectangle (the URDF
footprint from `robot/safety.py`, less a 0.2 cm skin) at the end of every
stretch of at most half a cell, and `step()` already splits every tick into
sub-steps (`MAX_SUBSTEP_CELLS`, `MAX_SUBSTEP_RAD`), so an arc cannot cut a
corner between checks. `rotate()` stops where a corner would first touch
(3.19). A pose already in contact is exempt, so a robot against something
can still move away. `GridWorld.objects` is replaced as a whole on every
change and never mutated, because the scan is read on another thread.

**Two ray casts.** The picture, SLAM's full scan and collision use `cast_ray()`, a fixed-step march (`FPV_STEP`); `MockWorld`'s
discovered map marches its own rays at the same step. The safety layer's
short scan (`get_scan(max_range_m=...)`), the depth grid's level row and the
scalar (3.446), the floor band and the fake lidar
use `cast_ray_exact()`, an exact grid traversal (3.159's `cast_ray_drop()`
is the same traversal, ending at a `v` cell too): the march slipped past diagonal cell corners on 0.1-0.2% of
beams, and the exact cast took that scan from about 13 ms to 0.4 ms (3.18).
The march stays where it is because the golden image and the pinned
traces depend on it.

**Simulated perception.** `frame_description()` returns `room`,
`objects_visible` (objects within 3 cells, for the rule-based policy) and
`detections`: every object a ray can reach past walls and other objects, at
the bearing of its visible part (`visible_bearing()`, 9 rays across the
object), nearest first, with `label`, `bearing_deg` and `distance_m`.
`get_camera_frame()` adds `image_base64`, `media_type` and
`metadata.source = "sim"`. The source tag is what makes
`brain/perceive.py` choose `FrameReportedPipeline` rather than a real
detector.

**The split simulator** (3.36). Under `SIM_MOTOR_BOARD=fake`:

- The **body program** advances the body with the board loop (~100 Hz)
  and publishes the snapshot every 5 ms. It serves the sim extras the robot
  server's routes forward: the pan, the truth and the object table.
- Each **sensor program** casts from the newest consistent snapshot.
  `GET /safety?max_range_m=` returns the hinted scan, the depth grid and the
  distance cast from ONE snapshot, so the vet never mixes two instants.
- **`SIM_SENSORS_URL` is ordered.** The FIRST program serves the safety
  bundle, polled at the wheel loop's 20 Hz by a background thread in
  `SimBodyClient`; the LAST serves the heavy reads, ROS's unhinted full
  scans and camera frames. The two loads then land on different cores by
  construction: uvicorn workers sharing one socket did not share the load
  (on the Jetson one of three took 61% of a core and two sat idle).
- **The safety layer's reads never touch the network.** `get_scan()` with
  the vet's range hint, `get_depth_grid()` and `get_distance()` answer from
  the latest bundle. Only a hint of at most `BUNDLE_MAX_HINT_M` (2 m) names
  the bundle's range; a read at another range (the inventory's 4.5 m) is a
  direct one (3.76 M2: it replaced the vet's bundle, the vet waited inside
  `motion_lock` and the inventory got the vet's short scan). The first build made the vet an HTTP round trip inside
  `motion_lock`, and the wheel loop skipped most of its ticks.
- **A bundle older than `SENSOR_STALE_S` (0.15 s) is not a reading:** the
  scan answers `usable: false`, the zones unusable and the distance `0.0`,
  the existing fail-safe path, so a dead sensor program stops forward motion
  within the bound plus one wheel-loop period. The client never raises into
  the wheel loop. `sensor_age_s()` reports the bundle's age, counted from the
  sensor program's `captured_at` (its snapshot, on the one host's monotonic
  clock) when that lies inside the request, else from the ask (3.76 M2: from
  the reply, a slow one read as fresh; from the ask alone, every other window
  read stale under load), and the safety
  layer takes the way covered since off the clearance (`SafetyController._aged()`,
  safety engineering).
- The robot server opens the board's pty (`board_path` from the body
  program's `/health`) as a serial device, as on the car, and waits up to 30
  s for every program's `/health` before it does.

### The chassis' attitude (3.247)

`sim/chassis_tilt.py`: a rigid chassis on sprung wheels (the Rover's six), so the nose
dips when the front wheels lose the floor and lifts on a doormat. Its
geometry is the body description's (3.312, `BodyParams.from_body`; left
unset, the Rover's nominal body): a wheel of `drive.diff.wheel_radius_m`
half the track either side of each axle in `drive.diff.axle_x_m`, each
carrying its share of the weight, and the belly over the footprint; the
mass, springs and noise are the model's own `[PLACEHOLDER]`s.
`MockRobot` rides it on every `step()` and `pass_time()` (`_ride()`), and
reads its IMU into `robot/attitude.py`'s filter every `IMU_PERIOD_S` (0.05 s)
of simulator time; `get_attitude()` answers from that, `imu_raw()` gives the
raw counts the fake board sends, `com_xy_m()` the centre of mass over the
floor (the sweeps' truth).

* **Geometry:** wheels of radius 0.04 m at x = +0.0855, 0, -0.0855 m and
  y = +/-0.086 m (3.27's CAD, the firmware's track); the belly plate at
  `belly_z_m` over the URDF outline.
* **Integrated:** heave, pitch and roll of the centre of mass at
  `SUBSTEP_S` (2 ms, semi-implicit Euler). Horizontal motion is the body's
  own kinematics, unchanged. Each wheel is a disc against the floor
  (`WHEEL_SAMPLES` 17 points across it, and the corner between two samples at
  different heights found by bisection, the floor's own height either side
  of the point found counting (3.315): at a step its corner, exactly, so
  the support moves continuously as a step passes; on a slope nothing past
  the profile, within 0.2 mm under it: `_support()`), on a spring that carries a sixth of
  the weight at exactly its `travel_m` of droop, with as much bump travel
  then a `K_STOP_N_M` stop; the belly is three rows of points every 1 cm at
  `K_BELLY_POINT_N_M`. Damping is on each contact's own vertical speed,
  never on the compression's change (a step in the floor is no speed). The
  drive's acceleration acts at the floor, below the centre of mass, as a
  pitch torque of `mass * a * com_z_m`: braking dips the nose.
  Past `FALLEN_RAD` (60 deg) it has gone over and integration stops.
* **The drive's ramp (3.261):** the body changes speed in one step; the
  chassis does not. A ramp moves toward the body's speed at no more than
  `accel_max_m_s2` (default `DRIVE_ACCEL_MAX_M_S2`, 1.0 m/s^2,
  `[PLACEHOLDER]` for the board's ramp; a change within it lands that step
  exactly), and the chassis' own speed (`speed_m_s`) follows the ramp
  through a first-order lag of `DRIVE_LAG_S` (0.10 s, `[PLACEHOLDER]` for the
  board's PID response), integrated per substep: the felt acceleration rises
  and falls with finite jerk and integrates to the whole step. An instant
  switch at the ramp's ends rocked the sprung chassis and tripped the guard
  (3.261's amendment 2). `MockRobot.step()` gives `_ride()` the speed the body achieved
  (`moved_m / dt`), and `_ride()` hands the estimator `speed_m_s` as the
  wheels' reported speed, so the accelerometer and the
  speed the host subtracts describe one motion (before 3.261 a step was one
  clamped tick against a whole windowed change: a nose dip the chassis never
  had). A harness whose car already shapes the body's speed
  (`tests/tilt_sweep.py`'s lag and bounded braking) sets `accel_max_m_s2` to
  its braking and `lag_s` to 0, so the chassis feels exactly that motion and
  it is not smoothed twice. What stays inexact: the body's position,
  odometry and encoders still move at the stepped speed (every pinned
  trajectory stands); a body stopped by a wall is felt to brake at the ramp;
  the estimator gets one speed per `step()` (a staircase at coarse ticks);
  and under `SIM_MOTOR_BOARD=fake` the frames' `L`/`R` are the fake board's
  ideal PID (stepped) while the IMU rides the ramp (measured: no false trip,
  3.261 S-fake).
* **The floor's height:** 0, `-DROP_DEPTH_M` (0.20 m; a world's
  `drop_depth_m` instead, 3.315's 15 cm stair) over a `v` cell, plus
  `world.bumps` strips (`add_bump()`, `add_doormat()`; `THRESHOLD` 2 cm x
  5 cm, `CABLE` 1 cm, `MAT_LIP` 1.5 cm x 2 cm, a doormat 1.5 cm thick; a
  strip's `bevel_m` tapers its edges linearly, a carpet's soft edge, 3.315);
  a strip laid over a `v` cell adds nothing (`Terrain.height()`).
* **At rest** it starts and snaps to the springs' static answer (a centre
  of mass off the middle axle pitches it by `-1.5 * com_x * travel / a^2`,
  `a` the axle offset 0.0855 m: `_rest()`, `_settled()`), and a settled body
  at a steady speed on floor with nothing but floor within `FLAT_REACH_M`
  (0.25 m) takes a fast path that integrates nothing.
* **The IMU** (`imu_sample()`): gravity's reaction and the centre of mass's
  acceleration in the body's axes, the rates, and noise when on (driving and
  standing figures apart; off unless `SIM_IMU_NOISE=1` or
  `MockRobot(imu_noise=True)`, seeded by `imu_seed`).
* `[PLACEHOLDER]`s, each a Rover measurement (3.247.B): mass, centre of mass,
  suspension travel and damping, belly clearance, IMU noise.

### The MuJoCo body (3.329.B-1, B-2, B-3)

`sim/mujoco_body/` is the Rover as a MuJoCo 4.1.0 body (3.329's design A,
`docs/plans/ros-alignment/3.329-mujoco-contact-body.md`). Since B-2 it is a
backend, `mode: mujoco` (below); `robot/factory.py` is the only file outside
the package that names it (`tests/test_mujoco_body_3329.py` pins that). It
needs `requirements-mujoco.txt`; its tests and its contract row skip without it.

* **`params.yaml`:** every physical value with no CAD or BOM source, each
  tagged `[PLACEHOLDER]` and the 3.329 D item that settles it; the starts
  are 3.247's (`sim/chassis_tilt.py` `BodyParams`). `params.py` loads it and
  refuses an unknown section or key. **A named fitted set** (3.354) is a file
  in `fits/` that a run loads explicitly, `params.load_fit(name)`: its
  `overrides` replace params.yaml entries (whose defaults a fit never
  changes) and its `harness` holds the command route's values
  (`route_latency_s`), which are the run's, not the body's; an unknown
  section, key or harness value, or a `fit:` that is not the file's name, is
  refused. `sim/mujoco_body/fits/hardwood_fit.yaml` is 3.329 E1's fit-only slice on 3.352's
  hardwood runs: mass 2.903 kg (D7), the firmware's PID (kp 20, ki 2000,
  kd 0), friction 0.21 (fitted on the pivots alternately with the latency
  until both repeat, and failing them: a value the
  body uses to compensate, not hardwood's friction) and a route latency of
  0.055 s (fitted on D1 at 0.40 m/s; the board loop reads a setpoint every
  10 ms, so latencies inside one loop tie). `sim/mujoco_body/fits/hardwood_fit_v2.yaml`
  (3.355) is the same set with the three pivot structures on (middle axle
  share 0.40, crowned tyre, lateral stiffness 1,000 N/m), friction 0.40 and
  latency 0.085 s: E1's pivots inside 8 % (worst -7.1 %), at friction's
  floor and stiffness's soft bound, and by a chassis/wheels ratio (0.49-0.50)
  above the Rover's (0.44-0.47); fitted on hardwood pivots only (the crowned
  tyre's ellipsoid tapers at its edges, so a threshold or rug edge meets it
  differently from the cylinder). **Three options, off by default** (3.355;
  off, the model's XML is B's to the byte): `suspension.middle_load_share`
  (null = equal springs; else that share of the sprung weight on the middle
  axle, the outer two split so the centre of mass still balances,
  `model.middle_share_loads()`, built as each wheel's `springref` so all
  rest at mid-travel), `tyre.profile` (`cylinder`, whose MuJoCo contact
  sits at the two rim edges, or `crowned`: an ellipsoid of the same radius
  and width, one contact mid-tread) and `tyre.lateral_stiffness_n_m` (null
  = rigid; else a slide joint `lat_<wheel>` along the axle that moves the
  whole wheel, a lumped tyre-and-mount compliance critically damped on the
  wheel's mass, with no range: small deflections only); `model.tyre_shape()` refuses
  another profile or a stiffness that is not a positive number. A
  wheel-frame anisotropic friction cannot be expressed: MuJoCo 4.1 frames a
  plane contact in the world. Geometry is not there: `model.py` reads
  `bodies/rover/body.yaml` (`robot.body.nominal()`) and the xacro's
  `wheel_width` and `deck_height`.
* **`model.py`:** the MJCF. A chassis box (the xacro's base_link collision:
  footprint by `deck_height`, one wheel radius up) on a free joint, carrying
  the mass less the six wheels with its centre of mass placed so the whole
  Rover's is `params`' (`mass_model()`); massless CAD shapes for the top
  plate, lidar puck and pan-tilt; six cylinder wheels, each on a vertical
  slide joint (k = sprung m g / 6 / travel, damping 2 zeta sqrt(k m / 6),
  `springref` from its static load so it rests mid-travel, the range as the
  bump stop) and a hinge; the outer four driven by a `general` actuator that
  is a DC motor (torque tau_s u - tau_s w / w_nl, clamped). The CAD URDF's
  meshes (`evaluations/rover-cad-sim/drake/`) are visual only (`visuals=`).
  `house_boxes()` turns a `sim.maps` house into boxes as A1's
  `export_walls.py` did: each row's run of wall cells, each object one cell
  (tall unless the house gives it a 3.74 height). A geom with no class
  (terrain or obstacle) is refused. Geom groups: 0 terrain, 1 Rover visual,
  2 obstacle, 3 Rover collision.
* **Frames:** world x east, y north; a grid point (gx, gy) is world
  (gx * 0.30, -gy * 0.30) and a grid `theta` is yaw `-theta`
  (`grid_to_world`, `world_to_grid`, the only conversion).
* **`motor.py`:** the board's speed loop every `board_loop_s` (10 ms, 10
  physics steps): a side's speed from whole encoder counts (660 a turn) on
  one wheel (`encoder_wheel`, the rear by default), a PID to a PWM of +/-255,
  the `THRESHOLD_PWM` deadband, the same PWM to both driven wheels of the
  side. Its gains are the firmware's since 3.402 (kp 20, ki 2000, kd 0,
  `ugv_base_ros` @ `2e7df97` `ugv_config.h:315-317`, read 2026-12-06; B-2's
  placeholders were kp 200, ki 2000, kd 0). The PID's form (the integral
  clamped to keep the output within +/-255) is still ours, not read from the
  firmware, and PID_v2's sample time is unverified: the firmware never calls
  `SetSampleTime`, and the library's default has not been checked.
* **`body.py`:** `MujocoBody(house, params=, pose=, visuals=, settle=)`:
  `set_wheel_velocity()` (a standing setpoint in rad/s), `step()` /
  `advance()`, and the ground truth: `pose_world()` / `pose_grid()` from the
  free joint, `wheel_angles()`, `contacts()` (Rover against obstacle geoms,
  `dist` <= 0), `max_penetration()` (any pair), `state_bytes()` (MuJoCo's
  full physics state plus the speed loop's, for B5). Every body settles
  `settle_s` (1 s) at rest before its clock reads 0. Solver: 1 ms,
  `implicitfast`, elliptic cone, `impratio` 10, Newton, one thread.
  `world=` builds from a GridWorld already made (the backend's own);
  `scene=` and `start_z=` (3.329.C) add a scene's MJCF and start the chassis
  on a layer (`model.mjcf`'s `scene`: asset, world and contact text).
* **`robot.py` (B-2): `MujocoRobot(MockRobot)`, `mode: mujoco`.** In process
  (3.329.AU): `robot/factory.py` `_mujoco_body()` builds it in the house
  `SIM_MAP` (or `sim_map`) names, with `sim.realtime` and `SIM_BATTERY_V`
  as under `mode: sim`; it refuses MuJoCo missing, `sim.sensor_noise`,
  `sim.odom_drift` / `SIM_ODOM_DRIFT`, `SIM_SLIP_LOW`, `SIM_LOW_STEP`, `SIM_IMU_NOISE`, movers
  (`SIM_MOVERS`) and a house with a drop cell, rather than drop them
  silently. `world.mode` stays `sim`: the GridWorld takes the body's pose
  (`pose_grid()`) after every advance, so `MockWorld` maps from where the
  physics put the Rover. From `MockRobot` it keeps the camera (the grid's
  render at that pose), the gimbal, the verbs' plans and the battery; the
  rest is MuJoCo's:
  * **Time:** `advance(dt)` / `step(dt)` / `pass_time(dt)` run whole 1 ms
    steps, the remainder carried; a positive `dt` under one step runs one
    (borrowed from the next call). `pass_time` steps physics too, so a body
    coasts after a stop. `set_wheel_velocity()` keeps `MockRobot`'s cap and
    passes the setpoint to the speed loop; `stop()` zeroes it.
  * **A verb in process ends at rest:** `verb_done()` runs physics under the
    zero command until the chassis is under 1 mm/s and 0.5 deg/s with both
    odometers unchanged for 50 ms (at most 1 s; `rest_s` in the reply).
    Without it, the next verb's `carry_out_verb` counted the coast as
    progress (it measures |progress|).
  * **A verb's start is a window, not one step** (3.402.B): `verb_plan()`
    is `MockRobot`'s plus `sim_stall_windows: True`, so `carry_out_verb`
    keeps the wall clock's start and stall windows on simulated time. At
    the firmware's kp 20 the PID's first short step sits under
    `THRESHOLD_PWM` and the wheels do not move; the exact one-step check
    ended every pivot `stalled` there.
  * **Scan:** the D500, 450 points a revolution at 10 Hz, point k cast at
    t0 + k/4500 s from the `lidar` site in that step (one `mj_multiRay` a
    step), in the chassis' plane, terrain and obstacle groups seen, the
    Rover's never, 0.02-12 m; device angle k x 0.8 deg plus the description's
    `lidar_yaw_deg`. Each revolution is binned by the car's own
    `robot.lidar_ld19.bin_scan()` (nearest per 1-degree beam, the previous
    revolution's carry): 360 beams, -180..179. `max_range_m` is ignored, as
    the car's lidar ignores it. `sensor_age_s()` is the oldest point's age on
    the sim clock, the previous revolution's when a bin was carried from it
    (the safety layer's `_aged()` reads it); a revolution `bin_scan` finds
    unusable leaves no scan. `last_points` is the revolution's raw points.
  * **Depth grid, on call:** the level row's 8 zones over 60 deg from the
    lens (the xacro's `pan_x` + `camera_x` ahead, panned by the world's pan,
    0.210 m up), level in the chassis' plane (the 15 deg camera pitch is the
    picture's, not the row's), obstacles only, reach 4.2 m; a range is from
    the bumper line (the lens-to-bumper distance at pan 0, 8.75 cm, taken
    off), a miss is no-target. `floor`: 96 columns over 73 deg from 6.5 cm
    ahead at `floor_band_threshold_m` (1 cm) off the floor, obstacles only
    (terrain faces are C's), the grid's band rules (20-150 cm, `bearing_deg`,
    `SIM_DEPTH_PHANTOM`). No `drop` block. `get_distance()` is the row's
    centre ray, capped at 300 cm as `MockRobot`'s.
  * **Encoders and odometry:** whole counts on each side's encoder wheel
    (from 0 at t = 0); positions from the fork's 0.1 mm odometers (truncated
    toward zero); `get_odometry()` as `HardwareRobot`'s: path the odometers'
    mean, |delta| per 20 Hz feedback frame, heading at body.yaml's nominal
    track (track_scrub 1.0, A.3), so a turn reads about 4.3 times what the
    body turned (B-1's fit).
  * **IMU:** MuJoCo `accelerometer` and `gyro` on the `imu` site
    (`params.yaml` `sensors`), each 50 ms sample the mean of its steps,
    through `raw_from_body` and the host's `AttitudeEstimator`, on the
    world's clock (the settle's samples fall before 0).
  * **One lock** (`RLock`) around everything that steps or reads `MjData`:
    the server reads sensors on its threadpool while the wheel loop steps.
    `stop()` takes no lock (it touches no `MjData`): it zeroes the speed
    loop's setpoint, the command and bumps `stop_count`, in that order, so
    `/stop` and the watchdog never wait behind a step. Every step zeroes the
    setpoint whenever the command is zero (only ever toward zero), so no path
    that zeroes the command fields alone, nor a write racing a stop, leaves
    the wheels driving.
* **Not yet:** movers, drops, the heartbeat, sensor noise; scenes inside
  `mode: mujoco` (the scenes below are built by the library only).
* **`scenes/` (3.329.C): the terrain scenes.** `scenes.yaml` holds every
  physical value of a scene, each a `[PLACEHOLDER]` naming the 3.329 D item
  that settles it (or "not in D"); the starts are A1's bake-off scenes and
  3.332's harness. Builders return MJCF fragments for `MujocoBody(scene=)`:
  `slab()` (an edge: a slab whose near face is the edge, rigid, or soft
  through `soft_box()`), `corner()` (3.248 S5: a step under the scan plane
  ahead, a wall alongside), `board()` (the balance board: a free body, a deck
  on a convex arc rocker as an inline mesh, one density so the mass is the
  file's, priority 1 so its friction meets the floor and the Rover). Edge
  slabs and shag are terrain (group 0); the corner and the board are
  obstacles (group 2). A soft layer is its own static body, excluded from the
  Rover's bodies, with an explicit `<pair>` per Rover geom carrying its
  `solref`; `calibrate_sink()` bisects the time constant so the Rover rests
  the file's sink lower than on a rigid slab of the same height (A1's way).
  `merge()` joins fragments and does not repeat an asset two pieces share
  (their materials, visual only). Placement is 3.263's seeded rule
  (`open_cells()`: the admitted set computed once a house, the seeded order
  per call), and `place()` takes a cell and heading only when the scene's
  footprint (`slab_rect`, `corner_rects`, `board_rect`) stands clear of the
  house's walls and objects (`footprint_clear()`, sampled every 5 cm) and
  A.4's T from the Rover's start (`HouseLanes`, on the house's own MuJoCo
  geometry) covers the run's travel; a lane longer than the check's 3 m cap
  (`LANE_CAP_M`) is refused with a `ValueError`, never read as blocked.
  `calibrate_sink()` refuses a sink outside what its time-constant range
  (2 steps to 0.5 s) can give. 3.329.C2 adds `board_rocked()` (C2's deck on a
  narrow half-cylinder rocker, `board_rocked`'s radius and width, so its centre
  of mass sits over the rocker's axis and it rests on its far end, tilted
  asin(2R / L), `board_rocked_tilt()`; `board_rocked_rect()` its plan),
  `rug_under_board()` (a soft slab, `rug`, whose explicit pairs carry its
  solref to the Rover's geoms and to the board's, `rug.board_friction`) and
  `board(z=)` (the board on a layer's top).
* **`truth.py` (B-3): `Truth(body)`, A.4's ground truth for the footprint
  sweep.** `measure(direction)` gives (T, G, penetration) in cm, as
  `tests/footprint_sweep.py`'s `truth()` does on the grid. Each reading
  copies the live state into a scratch `MjData` and recomputes kinematics
  (after `mj_step` the live positions are the step's start). T: the chassis'
  free joint translated along its heading (astern for -1), dynamics off,
  `mj_kinematics` + `mj_collision` at every 1 mm lattice point, bisection to
  under 0.1 mm, capped at 75 cm (the grid's 2.5 cells); the first
  Rover-obstacle contact with `dist` <= 0 ends it. G: the least
  `mj_geomDistance` over Rover-obstacle pairs inside their bounding spheres.
  `contact_depth(d)` reads a state's own contact list (every physics step,
  by the sweep). Nothing reads a contact force (it chatters, 3.351).

The bars' scripts are `evaluations/mujoco-3329/B/` (B-1: `bars.py` for S1,
B2, B5; `drive.py` the scripted drive and its video; `results_page.py`;
`upload.py` to the console's shelf) and `evaluations/mujoco-3329/B2/` (B-2:
`bars.py` for B1, B3, B6) and `evaluations/mujoco-3329/B3/` (B-3:
`b4_sweep.py`, the footprint sweep on this body; `b7_survey.py`, one `explore`
survey through the brain's HTTP API, which needs nav2: `ROBOT_MODE=mujoco` beside
the ROS container, `tests.demo_explore.stack()`; `b7_video.py`, its pose replay)
and `evaluations/mujoco-3329/C/` (3.329.C: `runs.py`, C1 at rest and the C2, C3,
shag and corner tables, driven at the board's T:1 level with no veto;
`board_run(variant=)`) and `evaluations/mujoco-3329/C2/` (3.329.C2: `runs.py`,
the board rocked back and on the rug through C's `board_run`, R1 at rest)
and `evaluations/mujoco-3329/fit/` (3.354: `fit.py`, E1's fit-only slice:
the Rover's values and CVs from 3.352's `runs.csv`, the body driven with the
run-book's commands -- a 1.00 m odometry run-up then a stop, a pivot held by
the stock rule's time, 2.00 m at 0.2 m/s -- through a `Route` that delays
each command by the set's latency, the friction and latency grids, E5's
proposed constants, `evaluations/mujoco-3329/fit/results/fit.json`; 3.355:
`pivot_structure.py`, `fit.py`'s commands and Rover values reused, each
structure's joint grid with friction alternating with the latency, run on
every core, `evaluations/mujoco-3329/fit/results/pivot_structure.json` keeping each grid's 25 best rows).
Videos are never committed.

Each harness's `results/` holds the records measured at B-2's kp 200, kept as
they are; `results-kp20/` beside it holds the same harness's records at the
firmware's kp 20 (3.409). Every record header stamps `_pid`, the gains it
ran on. Each harness refuses to write a record into `results/` on gains
other than kp 200 (`refuse_frozen`), so a kp 20 run names its folder:
`--out` in the two `bars.py` and `b4_sweep.py`; `--results` in `drive.py`
(its `--out` is the video folder), `b4_lag.py` and the two `runs.py`.
`b4_lag.py` reads its lag sweep from the folder it is given. Tests re-running a kp 200 record use `recorded_gains`
(`tests/mujoco_records.py`); `tests/test_mujoco_kp20_3409.py` re-runs the
kp 20 records on the defaults.

## Interfaces

The simulator implements the body contract (`robot/interface.py`). What
follows is the sim-specific shape of each answer. The routes are served by
`robot/server.py` (control-api).

| Call | Returns (sim) |
|---|---|
| `get_wheel_state()` | `usable: true`; `left` / `right` each with `position_rad`, `velocity_rad_s` and `counts` (660 per rev); `wheel_radius_m`, `track_width_m`, `counts_per_rev`. Positions are scaled by `encoder_scale` (drift) |
| `step(dt)` | `moved_m`, `moved_cells`, `turned_deg`, `blocked` (something in the way cut the move short; a lost command, 3.369.A, is not one), plus the wheel state |
| `get_depth_grid()` | `rows: 1`, `cols: 8`, `fov_deg: 60`, `pan_deg`, `zones[]` of `{status, distance_cm}`. Status is range, no-target (ray reached the horizon) or unusable (dropout, only with a sensor model). Cast along the **view** angle, against `camera_level_cells` (a low object is under the level row, and a `SIM_LIDAR_GRAZE` top, 3.374.A). A zone is one exact ray at its center (3.446): range times the cosine of its angle, less half the described body's length (`footprint.length_m`), rounded down to 0.1 cm, so it is the room to the front bumper and never overstates its own ray (a sensor model then adds its noise, rounds to nearest and reads no less than 2 cm). The angle is off the body's nose for a zone within 30 deg of it, else off the camera's axis (a peek: the room after facing there). A corner between two rays can be missed; the lidar's swept corridor covers it (3.18). Plus `floor` (3.74): the depth camera's floor band, `{cols: 96, fov_deg: 73, pan_deg: 0, origin_x_cm: 6.5, min_range_cm: 20, max_range_cm: 150, zones[]}`, cast from the lens (6.5 cm ahead of centre) along the **body** heading against every solid cell, low ones included. A zone is one exact ray (0.76 deg apart), with its `bearing_deg` (clockwise-positive); range from the lens; nearer than `min_range_cm` is unusable, nothing within `max_range_cm` (noise included) is no-target; S5's model, on its own random stream, drops and perturbs each zone |
| `GridWorld.low_cells`, `lidar_solid_cells` | 3.74. Cells whose object's height (`object_heights`, by label) is under `LIDAR_Z_M`; and `solid_cells` less those. The scan, the fake lidar and `MockWorld`'s map cast against `lidar_solid_cells`; the level depth row and `distance_ahead()` against `camera_level_cells` (the same set unless `SIM_LIDAR_GRAZE` names a label, 3.374.A); collision and the floor band against `solid_cells`. A low object does not occlude detections (the camera is above it) |
| `CELL_DROP` (`v`) and the `drop` block | 3.159. A drop cell is open space to the scan, the fake lidar, the map and every planner that tests for walls, never solid, and not passable (no object or mover stands on one); `translate()` and the footprint ignore it, so the chassis rolls over a drop as the car would. `get_depth_grid()` carries `drop` when the house has a `v` cell (or `MockRobot(drop_sensor=True)`): `{cols: 96, fov_deg: 73, pan_deg: 0, origin_x_cm: 6.5, near_cm: 20, far_cm: 100, zones[]}`, one `renderer.cast_ray_drop()` per column from the lens along the body -- `cast_ray_exact()`'s traversal, ending `edge` at a `v` cell, `thing` at a wall or solid cell. A range zone is `{distance_cm, kind}` (floor's run from the lens); floor to `far_cm` is no-target; an end inside `near_cm` or a dropout is unusable; S5's model on its own stream (seed 3159). Houses without a `v` cell carry no block, so their fingerprints hold. **3.249:** `MockRobot(drop_mode=)` -- `on` (default, the above), `off` (no block), `evidence` (`_drop_evidence_block()`: per column, a `v` cell met within `DROP_EVIDENCE_REACH_CM` (150: 3.249 E2's measured reach for a stairwell seen from its side) before a wall or solid cell is `{distance_cm, kind: edge, below: true}` at the lip; with S5's model on (the body's `sensor`, or a harness's `_drop_model`) plus a uniform `[0, row step]`, `(d^2 + 13.6^2) * 2 / (13.6 * 459.3)`, and the model's noise and dropout; anything else `no_target`; the block carries `mode: evidence`, `far_cm` 150 and `frame` = `int(sim_time * 15)`, the OAK-D's rate on the simulator's clock, so the guard folds a sim frame once and ages candidates as on the car). `SIM_DROP` (env: `on`, `off`, `evidence`; `robot/factory.py` `_sim_drop_mode()`) picks it for the in-process body, `build_fake_body()` and `sim/sensor_server.py`'s replica (review: the split body's depth comes from there) |
| `GridWorld.low_detector` | 3.74. `None` (ground truth) or a `LowObjectDetector`: each detection of a low object survives with probability `recall`; each frame adds one spurious low-object detection with probability `false_positive`. Seeded |
| `GridWorld.floor_in_view(px, py)`, `camera_tilt_deg`, `camera_mount_pitch_deg` | 3.237.A. The camera's pitch is the mount (15 deg down) less the commanded tilt (up positive; `MockRobot.tilt_deg` reads and writes `camera_tilt_deg`; `look_left`, `look_right` and `look_center` level it, `look_step` does not; a house change keeps it). A low thing is in `detections` and `objects_visible` only where the floor at its centre lies inside the vertical field at that pitch: depression atan(h / f) from the lens, f its distance along the camera axis (the lens `pan_x` + `camera_x` from the xacro); tall things are not gated (they reach past the horizon) |
| `get_scan(max_range_m=None)` | 360 beams, 1 degree apart, `angle_min_deg: -180`, clockwise-positive, zero dead ahead, cast from the **lidar** 4.0 cm ahead of centre along the **body** heading. `range_max_m: 12.0`. A beam with no return is `null`. With a range hint (the safety layer's short scan) the beams use `cast_ray_exact()` and stop at the hint. `scan_expected()` is True: a lidar body (3.274) |
| `get_odometry()` | `usable: true`, `distance_m` (path length actually covered, reverse included), `heading_deg` (body, degrees turned since the robot was built, clockwise-positive, continuous; the compass bearing is `MockWorld.get_pose()`'s) |
| `get_distance()` | Free cells ahead of the bumper, or of the robot's own half cell if that is further out, rounded DOWN, times 30.0 cm (3.446): never above the true room, up to 32.4 cm under it inside its 300 cm cap. Through `DistanceSensorModel.read()` when noise is on; a dropout reads `0.0` (fail-safe: always trips the veto) |
| `get_camera_frame()` | `room`, `pan_deg` (3.46; clockwise, as `get_depth_grid()` publishes it), `objects_visible`, `detections`, `image_base64` (320 x 200 JPEG), `media_type: image/jpeg`, `tilt_deg` (3.220.C: a reading; the render stays level), `metadata`. With `render=False`, only the first four |
| `GridWorld.move_object(src, dst)` | Raises `ValueError` when there is no object at `src`, for a mover, onto a cell that is not floor, onto another object, or inside the robot's turning circle |

Sim-only routes on the robot server (the object routes answer 501 on a backend with no house):

| Method, path | Body | Response |
|---|---|---|
| `GET /sim/objects` | -- | `{sim_time_s, objects: [{x, y, name, mover}]}` |
| `POST /sim/objects/move` | `{src: [x, y], dst: [x, y]}` | The same listing; 409 naming the reason for an impossible move; 422 for a malformed cell |
| `POST /sim/battery` | `{v}` (0 to 30) | `{v}`: the simulated pack (`SimBattery.set_v()`, 3.163.B) is put at that voltage and drains or charges from there; 404, not 501, on a robot with no simulated pack |
| `POST /sim/house/random` | -- | `{sim_map, previous}`: the plain in-process simulator moves, in place, to a random one of the first `RANDOM_HOUSES` (100) usable `procthor:val` houses, not the current one (3.72; `robot/factory.py` `PlainSimHouseSwapper`, 3.266): `MockRobot.load_house()` and `MockWorld.load_house()` (the map starts unknown). 409 `not_sim` on any other body, `driving` while a driver or verb holds the wheels, `mission` within `MISSION_QUIET_S` (30 s) of the brain driving |

Routes of the split simulator's programs (3.36; all but `/health` behind
`APP_SHARED_SECRET` when it is set: `robot/secret_gate.gate_admits()`, a
non-ASCII secret in either form, a blank one admits no one, and `create_app()`
refuses a secret with no UTF-8 bytes; `sim/body_client.py` sends the secret's
UTF-8 bytes; 3.267 open work 7):

| Program, method, path | Response |
|---|---|
| body, `GET /health` | `{ok, identity, board_path, sim_map, state_shm, board_frames_out, state_publishes}` |
| body, `POST /look/{side}` | Pans the camera (`left`, `right`, `center`; 404 otherwise) and publishes at once, so the next sensor read sees the pan. Once the fake board has had a gimbal command (3.220: the robot server's default under `SIM_MOTOR_BOARD=fake`) the board's pan servo sets the pan every loop instead |
| body, `GET /board/setpoints?after=N` | 3.268: the fake board's setpoint transitions (3.257) after sequence `N`, as `[{seq, t, left, right, cause}]`. `t` is `time.monotonic()`, one clock for every process on the host; `cause` is `T:1` (a command), `heartbeat` or `boot`. Read by the SIGTERM drill (`control/drills.py`) |
| body, `GET /truth` | `MockWorld.get_truth()` over the body's house: what the robot server's `/world/truth` answers with |
| body, `GET /sim/objects`, `POST /sim/objects/move` | As on the robot server (both compute it with `GridWorld.describe_objects()`) |
| sensors, `GET /health` | `{ok, pid, house, seq}`; `ok: false` while no consistent snapshot is readable |
| sensors, `GET /scan`, `/depth`, `/distance`, `/frame` | One reading each, cast from the latest snapshot |
| sensors, `GET /safety?max_range_m=` | `{captured_at, scan, depth, distance_cm, state_seq, pid}` from one snapshot: the bundle `SimBodyClient` polls |

`GET /health` on the robot server carries `sim_map`: the `map_name` of the
world the factory built, read as `robot.world.map_name` (the ROS-drive
wrapper forwards `world`). It is right for every body standing in a sim
house, including `ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake` (read off
`RemoteGrid`, from the body program's `/health`), and `null` when
no sim house stands behind the robot (teleop, replay, the real board).
Changing `SIM_MAP` after start-up does not change it; `POST /sim/house/random`
does (3.72). Until 2026-10-02 it
re-read `SIM_MAP` only under `mode: sim`, so the fake-board configuration
reported `null` and the live suites skipped. `tests/test_health_sim_map.py`
pins both.

## Parameters and configuration

"Default" is the code default; where the shipped `config/robot.yaml`
differs, both are given.

| Key or constant | Default | Unit | Read in | Why that value |
|---|---|---|---|---|
| `SIM_MAP` (env) | `starter_house` | name | `robot/factory.py` (`_sim_world()`); the live suites and sweeps in `tests/` read it too | Most tests were measured in the starter house. `scaled_house` for nav2 and R1 sweeps; `home_first_floor` for the furnished house; `complex_house` for 3.46's inventory sweep; `hazard_course` for 3.358's course of low hazards; `procthor:val:<0-999>` for sweeps across many generated houses (3.66); `procthor:test:<n>` and `procthor:train:<n>` for houses a tuning run has not seen, and for a large training set (`sim/maps/procthor.py`) |
| `SIM_MOVERS` (env) | unset | scenario name | `robot/factory.py` | Off means off (3.30 criterion 4). Only `scaled_house` defines named ones (`hallway_crossing`, `kitchen_door_sitter`). `approach:<m/s>[:<seed>]` works in any house (3.234.A) |
| `SIM_LIDAR_DROP`, `SIM_LIDAR_CORRUPT` (env) | 0, 0 | probability per byte, 0-1 | `sim/fake_lidar.py` `parse_args()`, as the defaults of `--drop` and `--corrupt` (set but empty is unset, 3.273; a flag wins; `service/tunnel/run.sh` passes neither, so the variables reach it through the inherited environment) | `LossyLine`, the UART the fake D500 writes through (3.42 criterion 3): each byte is dropped with probability `drop`, else (`drop` + `corrupt` together) has one random bit flipped with probability `corrupt`, from a seeded `random.Random` (`--seed`, default 0). 0 and 0 pass every byte unchanged. Both unset, the fake lidar is clean. `tests/test_lidar_ld19.py` drives `LossyLine` directly (1% drop and 1% corrupt) against the driver |
| `PROCTHOR_CACHE` (env) | `~/.cache/vision-picar/procthor` | path | `tools/procthor_import.py` `main()` (a hand-run tool, never the suite) | Where the importer keeps the pinned ProcTHOR source files it downloads (the split's and the asset database's, named by their URLs' basenames; made if missing). A cached file is reused, and checked against its pinned sha256 on every run; a file that fails is deleted and the run raises `ValueError`, so a truncated download is fetched again. The output, `sim/maps/procthor_data/<split>.json.gz`, is written where `OUT_DIR` says, not here. `tests/test_procthor_houses.py` pins the fetch's sha check |
| `SIM_START_TURN_DEG` (env) | unset | degrees, clockwise | `sim/maps/__init__.py` `_start_turn()`, from `build_world` | 3.197: turns the robot's start heading, so SLAM's map frame (the robot's start) and every no-go zone the bridge draws lie at a slant to the costmap's lattice, as the Rover's start heading will put them. A test hook for live runs; unset changes nothing |
| `SIM_HAZARD_RECALL`, `SIM_HAZARD_FP`, `SIM_HAZARD_SEED` (env) | unset (ground truth), else 0.8 / 0.05 / 0 | fraction, fraction, int | `build_complex_hazards_world()` | 3.74's stand-in hazard detector, on when either rate is set (set but empty is unset, 3.273). The plan's placeholder rates until C1 measures a real detector |
| `SIM_LOW_SCATTER` (env) | unset | `<count>:<seed>` | `sim/maps/__init__.py` `build_world` (`scatter_low()`) | 3.237.A: lays that many low things (3.74's labels and heights) on any house's open floor (the cell and its eight neighbours plain floor with nothing on them), the same cells for the same seed: never within 1 m of the start, never where one would cut off floor it does not cover; a label the house already uses is skipped, so on `complex_house_hazards` it raises. Unset, nothing changes |
| `SIM_LIDAR_GRAZE`, `SIM_LIDAR_GRAZE_SEED` (env) | unset, `0` | labels, comma-separated; any string | `sim/grid_world.py` `graze_cells`, `lidar_beam_solid()`, `camera_level_cells`; `MockRobot.get_scan()` | 3.374.A: a named label's top meets the lidar's plane. It is never low (whatever `object_heights` says): solid to the body, the planner and the SLAM ring; under the level depth row and `distance_ahead()`; seen by the camera as a tall thing. In `get_scan()` only, per scan its top is in the plane with `GRAZE_SCAN_P` (0.5) and each beam reaching it returns with `GRAZE_BEAM_P` (0.7), else passes over; one seeded stream on the world, drawn in call order (repeats in process, not under a server's threadpool). The fake lidar (`SIM_LIDAR=fake`) refuses it. Unset, nothing changes |
| `SIM_DETECTION_BOX` (env) | unset (off) | `on`, `off` | `sim/grid_world.py` `detection_box_on()`, `_detection_box()`, `frame_description()` | 3.374.B: `on` gives each detection a pixel `box` `[x1, y1, x2, y2]` on a `SIM_BOX_IMAGE` (640x480) frame, and the frame `image_size`. A pinhole (the sim camera's 60 deg field, square pixels) pitched the mount less `camera_tilt_deg`, from the lens: the bottom is the floor under the cell's point nearest the lens, clamped to the frame (nearer than the nearest floor in view reaches the bottom row); the top the object's height (`object_heights`, else `SIM_BOX_DEFAULT_H_M` 0.30 m; a grazing label `LIDAR_Z_M`) at the near point or the cell's farthest corner, whichever is higher in the picture; the sides the visible bearing plus or minus the cell's half-width at its near point. A sim object fills its 30 cm cell, so boxes are larger than a shoe's. Any other value raises. Unset, frames as before |
| `GridWorld.detect_as`, `GridWorld.camera_range_error` | `{}`, None | label -> reported label; a `CameraRangeError` | `sim/grid_world.py` `_detections()` | 3.358.A: the detector's mislabel (the gym's dumbbells read as "toy car") and the floor cast's range error, set by `hazard_course`. For a label the error names, `distance_m` is re-cast as h / tan(atan(h / r) - e), h `CAMERA_Z_M`, e drawn from N(0, `pitch_sigma_deg`) a frame, so the error grows with range (a few cm at 0.5 m, tens at 2 m); a cast past `FLOOR_RANGE_REACH_M` (1.8 m) or above the horizon drops the detection, as the floor eye reports none, and no `floor_range_m` is added beside it. Sorted by the range reported. One seeded stream drawn in call order: repeats in process, not on a server whose frames several callers ask for. Cast from the robot's centre, not the lens. The 1.0 deg sigma is a stand-in until 3.357's gym frames measure it. Empty and None, nothing changes |
| `GridWorld.turn_shortfall` | 1.0 | fraction in (0, 1] | `sim/grid_world.py` `rotate()` | 3.369.A: the body turns this share of the turn asked, while the encoders and the odometry count all of it. `Honesty` sets 0.45, the share the Rover turns while `track_scrub` is 1.0. At 1.0 nothing changes |
| `GridWorld.command_drop` | None | a `CommandDrop(p, period_s=0.05, seed)` | `sim/mock_robot.py` `step()`; `sim/grid_world.py` `translate()`, `rotate()` for a caller that moves the world itself | 3.369.A: sim time is cut into `period_s` windows, and in one drawn as lost the body does not move. `MockRobot.step()` asks once, at the step's start, and runs a lost step as a tick with no command: the encoders stop, the clock moves, and that step's `blocked`, `slip_m` and `step_hold_s` do not count it. **Known fault (3.369.J):** that holds for `step()` only. `carry_out_verb()` (`robot/interface.py`) reads one period without motion as a stall on the simulator's path, so a lost period ends the whole verb `stalled`; the safety layer returns such a verb as executed with `stopped_short`, not as a refusal. On the Rover a lost frame leaves the last setpoint running until the next one or the 200 ms heartbeat, so this is a stand-in, and so is `Honesty`'s 2 %. None, nothing changes |
| `MAX_EXPANSIONS`, `MAX_DRAWS`, `MAX_BUDGET_HITS` | 200,000, 60, 5 | expansions a search, draws a seed, budget hits a seed | `sim/clutter/planner.py`, `sim/clutter/layout.py` | 3.369.A: 54 draws at seeds outside the counted ones took at most 71,794 expansions, and about 70 % of T3's draws break the tier's own rules before the planner sees them. Changing one can change what a seed gives |
| `SIM_OBJECTS_VISIBLE` (env) | unset | `on`, `off` (any case; anything else raises) | `sim/grid_world.py` `frame_description()` | 3.374.A: `off` empties `objects_visible` (the 0.9 m found list, which a real camera has none of), so a find on perception's sightings ends `found` only by arrival; `detections` are kept. Unset, nothing changes |
| `SIM_FLOOR_BAND` (env) | unset (on) | `0` withholds | `sim/mock_robot.py` `get_depth_grid()` | 3.237.A: `0` publishes no `floor` block, as a body without a depth driver (the Rover today), so the safety layer reads `no_floor_band`. 3.237's lidar-only arm |
| `SIM_SLIP_LOW` (env), `MockRobot(slip_low=)` | unset (off) | `1` on | `sim/mock_robot.py` `step()`, `_held_by_low()` | 3.263: the tracks slip against a low thing -- a translation held by a low cell (under `LIDAR_Z_M`) advances the encoders and the odometry by the whole command while the body stays. A wall or a tall thing still stops them (3.35's stall). Read when the body is built. `tests/felt_sweep.py` runs with it on |
| `SIM_WHEEL_SPIN` (env), `MockRobot(wheel_spin=)` | unset (off) | `1` on | `sim/mock_robot.py` `step()` | 3.252.H: the wheels turn and the body does not move, anywhere -- every translation advances the encoders and the odometry by the whole command and moves the body none of it. Turns are untouched. Read when the body is built. `tests/test_band_hold_3252.py` H4 runs with it on |
| `SIM_LOW_STEP` (env), `MockRobot(low_steps=)` | unset (off) | `1`/`on` (every low cell a step at `HOLD_BELOW_M_S`), `inf` (never yields), a threshold in m/s; the argument also takes `{cell: m/s}` | `sim/mock_robot.py` `low_step_setting()`, `_steps()`, `step()` | 3.230.B: a low step holds a push under its threshold and lets one at or above it across (3.230.A2: 0 of 5 creeps at 0.03 m/s crossed the mat's lip, 7 of 7 speed-50 forwards did). Read when the body is built (so the fake board's body program takes it too); a value it cannot read is refused. `tests/low_step_sweep.py`, `evaluations/mat-stall-3230/held_baseline.py --steps inf` |
| `SIM_RENDER` (env), `MockRobot(render_width=, render_height=)` | unset (320x200) | `WIDTHxHEIGHT`, 64-1920 px each; anything else refused; an argument wins | `sim/mock_robot.py` `render_setting()`, `render_cast_size()` | 3.308: the camera picture's size, so the board's VLM sees the Rover's 1280x720 (its image tokens). Read by `MockRobot` itself, so the split body's replica follows it. A size wider than 320 is cast at 320 columns (height in proportion) and scaled up bilinearly, `metadata.render.cast` naming the cast size: a ray per column at 1280 took 0.33-0.48 s a frame on the desktop, over the brain's 0.25 s tick (3.308.A amendment 1). The detail is a 320-column picture's |
| `SIM_IMU_NOISE` (env), `MockRobot(imu_noise=)` | unset (off) | `1` on | `sim/mock_robot.py` `__init__` -> `ChassisTilt(noise=)` | 3.247: the IMU's noise (`BodyParams`' driving and standing figures, `[PLACEHOLDER]`s). Read when the body is built, so the body program takes it too |
| `HOLD_BELOW_M_S` | 0.10 | m/s | `sim/mock_robot.py` | 3.230.B's step threshold. `[PLACEHOLDER]` anywhere in 0.03-0.30 m/s until the Rover's 3.230.E0 measures it; read no narrower bound from it |
| `SIM_DEPTH_PHANTOM` (env) | unset (off) | `<share 0-1>[,<near_cm>,<far_cm>]`; `0` off | `sim/mock_robot.py` `_floor_band()`, `phantom_setting()`, `_add_phantoms()` | 3.252: the Rover's near-field garbage (D-4). Each frame, each band column, with probability `share`, reads a thing at a range drawn in `[near, far]` (default 20-23.5 cm) at the column's centre bearing, riding with the body; a real thing nearer in that column wins. Its own stream (seed 3252), read at call time, so the split body's sensor process follows the env too. The veto and the hazard path both see it. A real thing nearer wins and an unusable zone stays unusable (code review). A value it cannot read raises when `MockRobot` is built (bug pass), not per read. The stream advances per band read, so the phantoms repeat only for the same read pattern. Unset, `_add_phantoms()` never runs |
| `LIDAR_Z_M` | 0.120 | m | `sim/grid_world.py` | The xacro's `laser_z` off the floor (Waveshare CAD, 3.27). An object lower than it is under every beam |
| `CAMERA_Z_M`, `CAMERA_MOUNT_PITCH_DEG`, `CAMERA_VFOV_DEG` | 0.210, 15, 46.8 | m, deg down, deg | `sim/grid_world.py` | 3.237.A. The xacro's `wheel_radius` + `pan_z` + `camera_up` (CAD); its `camera_pitch` wedge, `[PLACEHOLDER]` (10-20 deg, unmodelled); the sim camera's 60 deg horizontal on a 4:3 frame, `[PLACEHOLDER]` until 3.231.A1 measures the view |
| `FLOOR_BAND_FOV_DEG`, `FLOOR_BAND_ORIGIN_X_CM`, `FLOOR_BAND_MIN_CM`, `FLOOR_BAND_MAX_CM` | 73, 6.5, 20, 150 | deg, cm, cm, cm | `sim/mock_robot.py` | The OAK-D Lite's horizontal field; its mount ahead of `base_link` (Waveshare URDF); its ~20 cm MinZ at 400P with extended disparity, from the lens; a near-field guard's reach (section 6.8's vendor reading, 3.74) |
| `FLOOR_BAND_COLS`, `FLOOR_BAND_RAYS_PER_COL` | 96, 1 | | `sim/mock_robot.py` | One exact ray per column, 0.76 deg apart. One ray per 9 deg zone let a sock's corner fall between rays (3.74 B1: two of 100 runs at 17.7 cm); the nearest of several rays per zone let a nearer return just outside the corridor hide a farther one inside it (3.74 review) |
| `SIM_ODOM_DRIFT` (env) | unset | `left,right` scales | `robot/factory.py` | Overrides the yaml, as `ROBOT_DRIVE` does |
| `sim.realtime` | `false` | bool | `robot/factory.py` -> `MockRobot._settle()` | Every `sim.*` key here is read under `mode: sim` only (`_backend()`); `build_fake_body()` passes none of them (3.36). S4. On, a move sleeps its declared `duration` so the watchdog readout climbs mid-move. Off keeps the suite fast |
| `sim.sensor_noise.enabled` | `false` | bool | `robot/factory.py` | S5. Off keeps `get_distance()` a multiple of 30 cm, which existing tests depend on |
| `sim.sensor_noise.stddev_cm` | `0.0` in code, `3.0` in the yaml | cm | `robot/factory.py` -> `DistanceSensorModel` | With the 20 cm collar, 3.3 sigma clear of one cell (`CLAUDE.md` section 7, S5 row) |
| `sim.sensor_noise.dropout_rate` | `0.0` | fraction | `DistanceSensorModel` | Raise it to show M3's tri-state; 0.2 is the twin demo |
| `sim.sensor_noise.min_range_cm` / `max_range_cm` | `2.0` / `400.0` | cm | `DistanceSensorModel` | HC-SR04's datasheet range |
| `sim.sensor_noise.read_latency_s` | `0.0` | s | `MockRobot.get_distance()` | Only slept when `sim.realtime` is also on |
| `sim.odom_drift.enabled` / `left_scale` / `right_scale` | `false` / `1.0` / `1.0` in code; the yaml sets `right_scale: 1.03` | ratio | `robot/factory.py` | R5: a right encoder 3% long. Odometry then ends up to 99 cm / 54 deg off over a lap while SLAM stays within 1-4.5 cm (3.14) |
| `WHEEL_RADIUS_M`, `TRACK_WIDTH_M`, `ENCODER_COUNTS_PER_REV` | see platform | m, m, counts | `sim/mock_robot.py` | Chassis constants. Values and sources are canonical in the platform engineering spec's chassis table (docs/engineering/platform/ENGINEERING.md), which also lists what pins each copy: radius and track by `tests/test_wall_linters.py` and `tests/test_urdf.py`, the encoder count only by `tests/test_ros_driver_board.py`. In the sim, the track scales pivot rate only: a straight line does not depend on it |
| `CELLS_PER_SECOND_AT_FULL_SPEED` | 2.0 | cells/s | `sim/mock_robot.py` | Keeps a default `drive_forward()` at one cell. `WHEEL_MAX_RAD_S` (15 rad/s here) is derived from it, not from motor rpm |
| `DEFAULT_CELL_CM` | 30.0 | cm | `sim/mock_robot.py`, `sim/sensors.py` | One grid cell. Every verb, collar and step budget is measured against it |
| `LIDAR_RANGE_M` | 12.0 | m | `MockRobot.get_scan()` | D500 and RPLidar C1 rated range. The renderer's 4.2 m horizon left SLAM mapping almost nothing in the home |
| `LIDAR_OFFSET_M` | see platform | m | `sim/mock_robot.py`, read from the body description (`nominal().lidar.x_m`, Y8 3.278; `sim/fake_lidar.py` imports it) | The scan origin, ahead of the rotation centre. Canonical value in the platform chassis table |
| `FPV_FOV` | 60 | deg | `sim/renderer.py` | The twin's original camera. The depth grid publishes it as `fov_deg` |
| `FPV_MAX_DIST` | 14 | cells (4.2 m) | `sim/renderer.py` | Camera horizon. A depth zone past it is no-target |
| `FPV_STEP` | 0.05 | cells (1.5 cm) | `sim/renderer.py` | March step. The depth grid subtracts it; collision does not (subtracting it there would log walls never touched, 3.1) |
| `DEFAULT_WIDTH` x `DEFAULT_HEIGHT`, `JPEG_QUALITY` | 320 x 200, 82 | px, quality | `sim/renderer.py` | The twin's canvas defaults. Fixed so the golden image is reproducible. A whole `get_camera_frame()` costs with the house: about 6 ms in the starter house, 11 ms in the scaled house and 42 ms in the furnished home (laptop, 2026-10-02) |
| `COLOR_CEILING` / `COLOR_FLOOR` | (198, 203, 211) / (128, 120, 110) | RGB | `sim/renderer.py` | Lit room. The old near-black UI colours made the model report "a blank gray wall" (2026-09-02) |
| `VISIBLE_EXTENT_RAYS` | 9 | rays | `sim/renderer.py` | Rays across an object for its visible bearing (3.32) |
| `MAX_SUBSTEP_CELLS` / `MAX_SUBSTEP_RAD` | 0.1 / 5 (stored as radians) | cells / deg | `sim/grid_world.py` | Bounds travel between two collision checks, so an arc cannot cut a corner |
| `FOOTPRINT_SKIN_CM` | 0.2 | cm | `sim/grid_world.py` | Sized for the 2WD chassis pivoting in a 30 cm gap. The Rover's 17.1 cm corner radius cannot pivot there at all |
| body.yaml `footprint` (`OUTLINE_HALF_LENGTH` x `OUTLINE_HALF_WIDTH` in cells, less `OUTLINE_SKIN_CM`; `FOOTPRINT_*` until Y8) | see platform | m | `sim/grid_world.py`, read from the body description (`nominal().footprint`, Y8 3.278) | The chassis outline the sim collides with. Canonical value in the platform chassis table. Per world since 3.294 (`outline_half_length`/`outline_half_width`, the module values unless `GridWorld.set_outline(length_m, width_m)` gives a harness's world another body's: Y9's conformance suite) |
| `PAN_ANGLE_RAD` | 90 (stored as pi/2 radians) | deg | `sim/grid_world.py` | What `look_left()` / `look_right()` swing the camera by |
| `SIM_PERCEPTION_RANGE_CELLS` | 3.0 | cells | `sim/grid_world.py` | Arrival radius for `objects_visible` only. Detections go to the horizon |
| `MOVER_KEEPOUT_M` | 0.20 | m | `sim/movers.py`, `sim/grid_world.py` | Beyond the chassis turning circle. Same as `min_distance_cm`, so a mover never appears inside the stop line |
| `Mover.hop_s` | 1.0 | s of sim time | `sim/movers.py` | One 30 cm hop a second, a walking person |
| `DISC_RADIUS_M` | 0.15 | m | `sim/movers.py` | 3.234.A: a pet's body, or a person's two legs as one |
| `LEG_START_M` | 1.0-3.0 | m from the robot's centre | `sim/movers.py` | Where a disc's leg starts: someone coming round a corner |
| `CROSS_AHEAD_M`, `CROSS_MAX_COS` | 0.5 m, cos 45 deg | -- | `sim/movers.py` | A crossing leg aims this far ahead along the heading, from within 45 degrees of square to it |
| `DWELL_S`, `CONTACT_M` | 1.0 s, 0.01 m | -- | `sim/movers.py` | Standing between legs; a disc stops this short of the chassis |
| `MAX_SPEED_M_S` | 5.0 | m/s | `sim/movers.py`, `sim/maps/__init__.py` | A 20 ms sub-step stays under the disc's radius |
| `SIM_BODY_URL`, `SIM_SENSORS_URL` (env) | none; `service/tunnel/run.sh` sets `http://127.0.0.1:8002` and `http://127.0.0.1:8003,http://127.0.0.1:8004` | URL | `robot/factory.py` -> `SimBodyClient` | 3.36. Required with `SIM_MOTOR_BOARD=fake`. Sensors comma-separated: the first serves the safety bundle, the last full scans and frames |
| `SIM_BODY_SHM` (env) | `picar_sim_body` | name | `sim/body_server.py`, `sim/sensor_server.py` | The shared-memory block. Every program of one stack uses the same name; tests use a unique one per `SimPrograms` |
| `PUBLISH_S` | 0.005 | s | `sim/body_server.py` | Twice the board loop's rate, so a sensor never casts from a state more than one board step old |
| `SIZE` | 1 MiB | bytes | `sim/body_state.py` | The furnished home's objects fit many times over |
| `SENSOR_STALE_S` | 0.15 | s | `sim/body_client.py` | Three wheel-loop periods; the real lidar's period is 0.1 s. Fed bundles this old, 3.36's sweep (2880 runs) kept the 3.18 bars: worst travel-to-contact 19.0 cm with `_aged()`, 18.2 cm without (`tests/test_footprint_safety.py` pins it, and asserts the bound is three periods) |
| `POLL_S` | 0.05 | s | `sim/body_client.py` | The wheel loop's period |
| `READ_TIMEOUT_S`, `FRAME_TIMEOUT_S`, `START_TIMEOUT_S` | 0.5, 3.0, 30.0 | s | `sim/body_client.py` | A poll (staleness, not this, is the safety bound); a rendered frame; how long the robot server waits for the programs at start-up |

## Procedures

**Run the robot server on the simulator** (local, port 8000):

```bash
SIM_MAP=scaled_house uvicorn robot.server:app --port 8000
curl -s http://127.0.0.1:8000/health | python -m json.tool | grep sim_map
```

Expect `"sim_map": "scaled_house"`. An unknown name fails at start-up
with `ValueError: unknown SIM_MAP '...' (` and the valid names (the full list
is `sim/maps/README.md`; the code is `sim/maps/__init__.py`). There is no reset route: restart the server to put the
robot back at its start pose. If another session owns port 8000, use the
parallel-session ports in the operations spec
(docs/engineering/operations/ENGINEERING.md).

**With a person crossing the hallway:**

```bash
SIM_MAP=scaled_house SIM_MOVERS=hallway_crossing uvicorn robot.server:app --port 8000
curl -s http://127.0.0.1:8000/sim/objects
```

`sim_time_s` keeps climbing while the robot is parked, because the wheel
loop's idle ticks call `pass_time()`. A scenario the house does not define
fails with `unknown SIM_MOVERS '...' for <house>`.

**Move a piece of furniture live:**

```bash
curl -s -X POST http://127.0.0.1:8000/sim/objects/move \
  -H 'content-type: application/json' -d '{"src": [2, 2], "dst": [3, 2]}'
```

This example moves the scaled house's sofa, so it works only with
`SIM_MAP=scaled_house`; take a `src` from `GET /sim/objects` for any other
house. A 409 names why (`no object at (x, y)`, a mover, not floor,
occupied, or inside the turning circle). Add `-H "x-app-secret: ..."` when `APP_SHARED_SECRET` is set.

**Run the split simulator** (3.36, the fake motor board). `service/tunnel/run.sh`
with `SIM_MOTOR_BOARD=fake` starts the body program, then the sensor
programs, then the robot server, on the defaults above; `restart.sh` stops
ports 8002-8004 too and checks the body program's git revision. By hand:

```bash
export SIM_BODY_SHM=picar_sim_body SIM_MAP=scaled_house
uvicorn sim.body_server:app --host 127.0.0.1 --port 8002 &
uvicorn sim.sensor_server:app --host 127.0.0.1 --port 8003 &
uvicorn sim.sensor_server:app --host 127.0.0.1 --port 8004 &
ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake WORLD_MODE=ros \
  SIM_BODY_URL=http://127.0.0.1:8002 \
  SIM_SENSORS_URL=http://127.0.0.1:8003,http://127.0.0.1:8004 \
  uvicorn robot.server:app --port 8000
```

`SIM_MAP` and `SIM_MOVERS` belong to the body program; the robot server
reports the house it reads from there. `WORLD_MODE=sim` is refused with a
remote body (the world would need the grid in-process); use `ros` or
`none`. In tests, `tests/conftest.py`'s `sim_programs` fixture
(`SimPrograms`) starts the programs, each in its own process group, on free
ports with a unique `SIM_BODY_SHM`.

**Ground-truth sweeps** (the acceptance instruments, not unit tests):

```bash
python -m tests.demo_footprint_sweep [--starts 40] [--seed 0] [--unclamped]   # 3.18
python -m tests.demo_mover_sweep [starts_per_house] [seed]                     # 3.30, defaults 20 and 0
python -m tests.chassis_fit                                                    # 3.21
```

Expected output:

- `demo_footprint_sweep`: a first line `<n> runs in <s>s (<starts> starts x
  24 headings x 2 directions x 3 houses)`, then one `<criterion>: PASS --
  <detail>` line per 3.18 bar, the closest approach after a move, and one
  line per house with mean travel and how many eligible runs covered the
  progress distance. Any `FAIL` is a regression. `--unclamped` prints only
  `4 sim collision: PASS -- 0 runs deeper than ...`, judging the sim's own
  collision with no safety clamp.
- `demo_mover_sweep`: an `== clamp ON: <n> runs, <s> s ==` block with `PASS` or
  `FAIL` per bar (travel-to-contact after a robot move >= 18 cm, no
  contact, no penetration, and `exercised`: a mover came within reach) and a line per house, then the same block for
  `== clamp OFF ==`. Clamp ON must PASS every bar; clamp OFF must FAIL at
  least one, or the sample never put the mover in the way.
- `chassis_fit`: for each house at 0 cm and 3 cm margin, a table of rooms
  with `old reached`, `new reached` and the floor where each body can turn
  right round (m^2). A room the Rover loses is flagged `<-- LOST`. Today
  none is: 3 of 3 in the starter house, 5 of 5 scaled, 13 of 13 furnished
  home.

**A paid closed-loop vision mission in the sim** (every step is a real
call; see the script's docstring for the environment it needs):

```bash
python -m tests.demo_sim_mission "red backpack" 20
```

Expected: a header naming the target, the model, the wording, whether the
sensor is noisy, the start pose and the target's true room; one line per
paid step with the action and the model's reasoning; then `Outcome:`,
`Steps/calls:`, `Wall clock:`, `Ended at:`, whether the model ever reported
`target_reached`, and `Actually:` judged on ground truth. A run that ends
without a step line failed before its first call: read `Error:`.

**Re-bless the golden image** after a deliberate render change, and look at
the result before committing. The command is in `tests/test_renderer.py`'s
docstring. It renders the starter house from (5.5, 7.5) facing east to
`tests/golden/fpv_hallway_east.png`.

## Verification

| Test | What it pins |
|---|---|
| `tests/test_robot_contract.py` | `MockRobot` against the body contract, alongside every other backend: shapes, units, a decodable image, a pivot covers no ground |
| `tests/test_world_contract.py` | The body/world split, and that the sim body and world agree about one `GridWorld` |
| `tests/test_explore_three_sensors.py`, `tests/test_explore_three_sensors_a2.py` | 3.237.A: the hazard house senses what it did before A (A1); the scan unchanged by low things, the floor band against an exact traversal, the camera's low detections exactly the vertical rule's (A2, 500 poses in six houses); a level camera misses the floor at its feet (A3, red on `dev`); the scatter seeded and closing no doorway (A4); `SIM_FLOOR_BAND=0`; the tilt on the world |
| `tests/test_continuous_pose.py` | R0: a non-cardinal pose exists and survives a read-back; the cell view still answers; a straight line does not depend on track width and a pivot does; encoders agree with the pose; the robot's cell is never a wall |
| `tests/test_renderer.py` | The golden image byte for byte (raw RGB, not JPEG), determinism, doors pass rays, objects behind walls or under the robot are not drawn |
| `tests/test_frame_source.py` | The twin shows real pixels or says it has none (browser test; skips without Chromium) |
| `tests/test_sensors.py` | S5: noise, dropout as 0.0, range clamp; `min_distance_cm` is load-bearing at a non-multiple of 30 |
| `tests/test_solid_objects.py` | 3.9: collision, scan, distance, depth and map all see objects; the forward beam from (8.5, 7.5) reads the backpack face at 0.41 m (the face is 0.45 m from the centre, less `the lidar offset`); the picture is unchanged |
| `tests/test_bearing_turns.py` | R1: sized turns, against quarter turns, on RELATIVE bars: sized turns close more than 2 cells more on average, with fewer than half the reversals. It does not pin the absolute numbers (R1 recorded 4.06 cells / 0.6 reversals against -1.23 / 4.8 in the starter house on 2026-09-25), so those can drift without failing it. Quote a fresh run, not the R1 figures |
| `tests/test_floor_hazards.py` | 3.74 A2: a 5 cm object is absent from the scan, the level row, the scalar and the map, and in the floor band at its true range +/- one cell from MinZ to 1.5 m (unusable inside MinZ); the band is body-fixed; a low object is still a contact; heights follow a moved object; the stand-in detector's rates; the hazard house's contents, and the Rover reaches every room of it |
| `tests/test_sim_fingerprint.py` | 3.74 A1 (slow tier): over a seeded 500-step drive in each of the four houses, scans, the fake lidar, the level depth row, the scalar, detections and the map digest to what `dev` gave before 3.74. A deliberate change to how the sim senses re-pins it in the same commit |
| `tests/test_sim_depth_to_bumper_3446.py` | 3.446: against a slab-test truth of its own, in four houses with the camera swung: the level row and the scalar are never above the room to the bumper along their rays, the row is at most 0.15 cm under it; a longer described body moves both; the zones on one wall agree; a disc mover dead ahead; a seeded noisy run's draws |
| `tests/test_review_376m1.py` (9) | 3.76 M1: the event log is bounded; a non-finite `/wheels`, `/action` or `/world/goal` value is a 422, and the car reads a non-finite wheel command as a stop; a mover never hops under the chassis (a pose search over the crossing person's next cell), and a chassis clipping a wall freezes no mover; a wheel command is capped as the board caps it and a non-finite one is zero |
| `tests/test_review_376m2.py` (15) | 3.76 M2: an inventory read leaves the safety bundle and gets its own range; a slow reply is aged from its snapshot (or its ask without one); every house's room cells are floor and in one room, and every free cell of the default house has one; an overlapping teleop push returns its own number, and the teleop log is bounded; a replay plays frames by number; the fake board keeps reading after a bad line and refuses a boolean speed |
| `tests/test_movers.py` | 3.30 criteria 1 and 4: a move is seen at once by scan, collision and map; movers are deterministic and keep out; with no movers the object table is untouched by time |
| `tests/test_mover_safety.py` | 3.30 criterion 2 on a sample (scaled house, 2 starts, 8 headings), and that the same sample FAILS with the clamp off |
| `tests/test_disc_movers.py` | 3.234.A: a disc mover approaches and crosses, never overlaps the chassis or a wall, is seen by the scan, the depth grid and collision, and is deterministic; with none, `solid_cells` is a plain frozenset; the travel-to-contact instrument on hand-built cases; A3's sweep numbers pinned |
| `tests/test_footprint_safety.py`, `tests/test_pivot_safety.py` | 3.18 and 3.19 bars on ground truth, run through the sim's rectangle collision |
| `tests/test_cad_geometry.py` | 3.27: the scan is cast from the lidar 4 cm ahead, judged on beam endpoints against the layout |
| `tests/test_home_map.py` | The home's outline and garage still match the appraisal (1483.05 and 428.24 sq ft); every room is reachable around the furniture |
| `tests/test_procthor_houses.py` | 3.66 criteria 1-4 and 6 on a fixed sample: topology, outline, furniture, the target's placement, determinism, build time, the pinned usable list, the importer's sha256 refusal |
| `tests/test_procthor_sweep.py` | 3.66 criterion 5: `explore` over the first 100 usable houses (on `SLOW_FILES`; `python -m tests.procthor_sweep`) |
| `tests/test_r2_routes.py` | R2: every scan beam equals the renderer's ray; truth equals the pose |
| `tests/test_complex_house.py` | 3.46: every room of `complex_house` reachable by the chassis, the loop, the dead ends, the small things where the robot can see them |
| `tests/test_random_house.py` | 3.72: `/sim/house/random` swaps the house in place and refuses (changing nothing) when unsafe or not the plain simulator |
| `tests/test_tilt_guard.py`, `tests/test_sim_drive_ramp_3261.py` | 3.247: the chassis on level floor, a book under the rear wheels, the front wheels over an edge, a centre of mass off the middle axle starting settled, the fake board's IMU reaching `HardwareRobot`; 3.261: the drive's ramp, no nose dip from a speed step |
| `tests/test_low_step_3230.py`, `tests/test_felt_3263.py` | 3.230.B: a low step holds a slow push and passes a fast one, a turn is never held; 3.263: `slip_low`'s encoders against a low cell |
| `tests/test_clutter_3369.py` | 3.369.A: the catalogue is whole; a seed gives the same bytes; the planner against gaps of known width; a capped seed is a row with its counts and a stopped run resumes; the gym course equals `hazard_course`; each honesty knob, and that a `MockRobot.step()` whose command was lost is not `blocked`, a slip or a step's hold; G1-G5 pinned from the rows in `evaluations/clutter-3369/` |
| `tests/test_drop_guard_3159.py`, `tests/test_drop_evidence_3249.py`, `tests/test_near_field_3252.py` | The `drop` block in its two modes (3.159, 3.249) and `SIM_DEPTH_PHANTOM` (3.252), each with the guard that reads it |
| `tests/test_sim_body_process.py` | 3.36: the robot server's process imports no simulator module; readings follow the body across the boundary and equal what the body measured; furniture moves reach physics and sensors; the physics program dying stops the wheels; a dead sensor program blinds the vet in time; the vet never touches the network; safety stream and heavy reads are different programs; the factory refuses an in-process fake board |

Recorded acceptance numbers (from the plan sections, measured through the
real mission path):

- **3.9 solid objects:** 69 of 69 starts stop at (9.5, 7.5), in front of
  the backpack. Arrival 98.3% +/- 1.0 at 90% and at 80% detection, over 690
  missions per rate.
- **3.30 movers:** 2021 runs in three houses, 0 under 18 cm of
  travel-to-contact after a robot move (worst 19.7 cm), 0 contacts, 0
  penetration. With the clamp off: 1522 under the bar. nav2 with a person
  crossing: 6/6 and 6/6.
- **R5 drift:** odometry up to 99 cm / 54 deg off, SLAM within 1-4.5 cm.

**Checklist for a change here:**

1. Write the metric and the bar in the plan entry before measuring.
2. Run `pytest tests/ -q` from `.venv`. With realism off, every pinned
   trace must pass unchanged, including `tests/data/frontier_trace_centred.json`.
3. If a chassis constant changed, `tests/test_wall_linters.py`,
   `tests/test_urdf.py` and `tests/test_ros_driver_board.py` must agree
   across sim, xacro, the fake board and the backend.
4. For anything touching collision or sensing, run the ground-truth sweep
   and record its numbers, never the veto's own readings.
5. If the picture changed, re-bless the golden image and look at it.

## Known gaps

The open design questions (wheel slip, low obstacles in a 2D world, sim
time against ROS time, the home's interior, whether the lit renderer helps
a vision run) are the
[architecture spec's open questions](../../simulator/ARCHITECTURE.md#open-questions)
and are not repeated here. These are the implementation gaps:

- **The split sim does not carry the tilt** (3.237.A). `sim/body_state.py` shares the pan, not the tilt, so under `SIM_MOTOR_BOARD=fake` the sensor programs detect as if the commanded tilt were 0 (the camera on its 15 deg mount).

- **3.30's movers hop whole cells** and never approach the robot. 3.234.A's disc movers do, but the camera and `MockWorld`'s map do not see them, and the split body (3.36) refuses them.
- **The D500's mounting yaw (90 deg to the left) is not in `MockRobot`'s
  scan.** `get_scan()` publishes zero dead ahead (3.27, a hardware-day
  item). Only `SIM_LIDAR=fake` models it (3.42): `sim/fake_lidar.py` emits
  the lidar's own angles at the simulated body's calibrated yaw (nominal
  -90, or the `LIDAR_YAW_DEG` override; 3.293.B), which the driver turns
  back with the same value.
- **The starter house's doors are tight for the UGV Rover.** The body
  fits every room (3 of 3, `python -m tests.chassis_fit`), but a 30 cm door
  leaves a few centimetres a side: nav2's costmap seals it whenever SLAM
  draws a jamb one 5 cm cell thick, and the guarded verbs refuse on about
  0.5 deg of heading error (G1, 3.24). Use the scaled house for nav2, the
  ROS chain suite and anything else that must pass a door reliably.
