---
kind: engineering
domain: body
status: current
verified: 2026-10-04
parent: docs/body/ARCHITECTURE.md
---

# Body -- engineering

How the body contract and its backends are built today. The what and why
(one contract, body vs world, honest defaults, wheel velocities as the
primitive) are in the [architecture spec](../../body/ARCHITECTURE.md). This
document is true only until the implementation changes, and is updated in
the same commit that changes it.

## Implementation

| File | What it holds |
|---|---|
| `robot/secret_gate.py` | The `x-app-secret` gate's rules for the gates that are not the robot server's or the walks service's (3.267 open work 7): `secret_matches()` (the robot server's `_secret_matches`, pinned identical), `encodable()`, `gate_admits(header, expected)` (unset or `""` inert; blank or unencodable closed; else either form), `refuse_unusable_secret(environ)` (a `RuntimeError` at start for a secret with no UTF-8 bytes). Used by the two sim programs and the local VLM, and by the robot server for `encodable()` and `refuse_unusable_secret()` (3.267 open work 8; it keeps its own `_secret_matches`, pinned); the brain keeps its own `_encodable` and `refuse_unusable_secret` (it loads no robot module beyond its contracts) |
| `robot/interface.py` | `RobotInterface` (ABC), the honest defaults (`unusable_grid()`, `unusable_odometry()`, `unusable_wheels()`, `unusable_scan()`), zone statuses, `NO_SENSOR_CM`, the driver-rank table used by [safety](../../safety/ARCHITECTURE.md) (`DRIVER_PRIORITY`, `driver_priority()`, `Preempted`), the refusal names and their `Preempted` subclasses (`StoppedByPerson` 3.84, `AutonomyLapsed` 3.145, `BatteryReserve` 3.137), `WheelFeedbackLost` (3.34), `scan_expected_of()` (3.274: fails closed for a duck-typed body), and `carry_out_verb()`, the one loop every guarded or unguarded plan-based verb runs through |
| `config/schema.py` | 3.269 (Y2): the one loader of `config/robot.yaml`. `load(path, brain=False)` / `from_dict()` return a frozen `RobotConfig`: typed `safety`, `drive`, `world`, `server` blocks and `mode`, whose defaults are defined there only; the dict-read blocks (`sim`, `teleop`, `hardware`, `battery`, `sim_map`) checked for key names and value types, their defaults left in their one consumer; `raw`, the file as read (read-only). An unknown key at any level, a value of the wrong type, `safety.min_distance_cm` outside [5, 100], `safety.watchdog_timeout_s` outside (0, 5] or `safety.sensor_to_bumper_cm` under 0 (3.442) raise `ConfigError` (a `ValueError`) naming the dotted key. A key left empty (`min_distance_cm:` with no value) is refused too, except where its consumer reads None as unset (the ports and devices, `world.bridge_url`, `hardware.unit`, `hardware.command_url`, `hardware.gimbal`, `hardware.camera_tilt_deg`, the `hardware.depth*` settings, `depth_mount.*`, `battery.shutdown_steps`, `battery.poweroff_cmd`, `sim_map`); `hardware.track_scrub` and `safety.lidar_self_box_cm` are refused by name with where they went (`MOVED_TO_CALIBRATION`, Y7: a unit's calibration file); an empty block (`sim:`) is `{}` in `raw`. `config/` is a regular package (`__init__.py`), so nothing named `config` elsewhere on the path shadows it. `brain=True` hands the `brain:` block to `load_brain_config()` (never in the robot server: no `control` module loads there); without it only `brain.tick_timeout_s` is read (`BRAIN_TICK_TIMEOUT_S`, pinned equal to the brain's default; two definitions on purpose, 3.273: one would need a module-level `control/` -> `config/` import, which 3.267's lazy edge is not, and `config/schema.py` in the walks Lambda). `server.allowed_origins` refuses an origin with spaces around it (3.273); `allowed_origins(data, path=)` returns that block's list, built by `_server()`, the one parser `from_dict()` also builds `server` with; called, lazily, by the brain's `load_allowed_origins()` (3.267 item 3: `control/brain_config.py` is the one file in `control/` that reaches `config/`, inside a function). A leaf: yaml and the standard library. `python -m config.schema [path]` checks a file, the brain block included |
| `robot/factory.py` | `get_robot()`: picks the backend (`_backend()`), builds the simulated house (`_sim_world()`), and wraps it for ROS drive if asked (`_with_drive()`). Builds the car's devices (`_lidar()`, `_camera()`, `_depth()`; a failed `HardwareRobot` closes them, `_close_all()`), its body description (`real_board_body()`, `fake_board_body()`, 3.277) and gimbal settings (`_gimbal()` 3.220, `_camera_tilt()` 3.239); `build_fake_body()` is the fake board's body for `sim/body_server.py` (3.36); `plain_sim_house_swapper()` is `/sim/house/random`'s sim half (3.266). Takes a path or a loaded `RobotConfig` (the robot server loads once); `load_config()` returns the schema-checked dict; a dict handed to `_backend()` is checked too; `robot_mode()` is the one `ROBOT_MODE`-over-yaml resolution, also `/health`'s `mode` |
| `sim/mock_robot.py` | `MockRobot`: the sim body. Wheel velocities integrated by `step()` with exact differential-drive kinematics, sub-stepped against the grid world's collision. Camera via `sim/renderer.py`, an 8-column depth grid with the floor band and drop block (3.74, 3.159), a 360-beam scan from the lidar's mount point, a pan that steps within +/-90 deg and a tilt kept as a reading (3.220.B-C), an IMU (3.247), an optional pack (3.137) |
| `control/remote_robot.py` | `RemoteRobot`: the contract over `robot/server.py`'s HTTP API, sending `x-driver` (default `brain`) and `x-app-secret`. `RobotTransportError` for "nobody heard it"; its subclass `RobotUnreachable` (3.208) for "no answer came back", counted in its `LinkHealth`. 3.434.F: `door`, a `MoveDoor` every verb and look passes right before its request; shut once the brain is told to stop, it raises `MissionHalted`. `stop()` does not pass it |
| `sim/replay_robot.py` | `ReplayRobot`: a directory of images, one frame per movement verb; `loop=True` wraps at the end. Open loop. Not selectable from the factory; constructed directly, by `tests/demo_replay_mission.py` and the tests |
| `sim/teleop_robot.py` | `TeleopRobot`: the latest frame pushed through `POST /teleop/frame`, stamped `captured_at` on arrival (3.90); the last `FRAME_BUFFER` (16) kept for `frames_after()` / `GET /teleop/frames`, a recorder's read (3.90 E), with `boot_id` so a restart is seen; verbs are acks; `TeleopStall` once the last push is older than the stall timeout |
| `robot/hardware_robot.py` | `HardwareRobot`: the motors over the ESP32 board's serial line (protocol: [motor-board engineering](../motor-board/ENGINEERING.md)). Sensing comes from an optional `sensors` body; without one, the defaults (and `get_distance()` 0.0). An optional `lidar` (3.42) is THE scan when present, an optional `camera` (3.90 A) THE frame, an optional `depth` (3.222) adds its floor band and drop block to the grid; `sensor_age_s()` is the oldest of the lidar's, the depth camera's (3.74 B4) and the sensors' ages, `turn_since_scan()` the encoder heading change since the scan's oldest point. `command_url` (3.217, a stopgap) sends commands over the board's web route (`robot/board_http.py`), feedback still on serial; `gimbal` (3.220) drives the pan-tilt through the board and stamps frames with its measured angle; `camera_tilt_deg` (3.239, gimbal off only) points the camera once, open loop, and stamps frames with the commanded angle (`tilt_source: "commanded"`). The lidar's scan carries `capture_unix` (3.221), which the robot server stamps `/scan` with. With a lidar the safety cone reads its forward beams, so the 0.0 scalar no longer vetoes every forward move |
| `robot/lidar_ld19.py` | 3.42: the D500 (LDROBOT STL-19P). The LD19 protocol from LDROBOT's MIT driver (47-byte packets, CRC-8 table), `Parser` (resync, split reads, CRC drops counted), `Assembler` (revolutions at the 360 wrap; a list past `MAX_REVOLUTION_POINTS`, 1,800, that never wrapped is dropped and counted in `revolutions_dropped`, 3.76 B5), `bin_scan()` (1-degree body bins, nearest return, mounting yaw `LIDAR_YAW_DEG` -90 `[CAD]`; a bin with no data carries the previous revolution's value or its neighbours', never reads as clear; more than 18 uncovered bins is no scan), `Ld19Scanner` (each packet stamped by its own `timestamp_ms` behind the read's last packet, clamped to the time since the previous read, 3.76 B4; age = oldest point; each scan's `capture_unix` = its own revolution's midpoint on the `wall` clock, fixed at completion (carried bins age it for the veto, not its stamp), for `/scan`'s stamp, 3.221; unusable after `STALE_S` 0.3 s without packets or revolutions) and `Ld19Lidar` (opens the port with `open_serial(port, baud, read_only=True)` from `robot/serial_port.py` (3.266), 3.238.C: an `O_RDONLY`, `O_NONBLOCK` open and one `TCSANOW` set, so it never waits on the line, where `tty.setraw()`'s `TCSAFLUSH` hung on a port left at the wrong baud with echo on, which the fd's read-only mode does not prevent; a serial reader thread at 230,400 baud; it ends, with `link_error`, on a read error or an empty read from a hung-up line, 3.76 B3) |
| `robot/serial_port.py`, `robot/lidar_mount.py` | 3.266 (Y5, audit L2): `open_serial` (moved from `hardware_robot.py`, still importable there) and `LIDAR_YAW_DEG` (moved from `lidar_ld19.py`, still importable there; since Y7 body.yaml's nominal lidar yaw), so the two drivers and `mover_tracker.py` import neither a driver nor each other |
| `robot/body.py`, `bodies/rover/body.yaml`, `bodies/rover/calibration/<unit>.yaml` | 3.277 (Y7): `BodyDescription` (frozen dataclasses: `Footprint` with its `polygon`, `rotation_centre_m` (must be [0, 0] until Y12), `Drive` with `DiffDrive` (wheel radius, track, counts per revolution and, since 3.312, `axle_x_m`: each axle's x front to rear, at least two, strictly decreasing, within the footprint's half length; `front_axle_x_m`, `rear_axle_x_m`, `wheelbase_m`; the Rover's 0.0855, 0, -0.0855), `sensors` (the `lidar` property: the first `lidar2d`), the `Gimbal`, `Verbs`, `cone_width_cm`, `Calibration`), `to_dict()` / `from_dict()` (raises `BodyError`, a `ValueError`). `nominal(name)` is body.yaml as written, parsed once; `describe_file(path)` reads one from any path the same way (3.294: Y9's test bodies under `tests/fixtures/bodies/`; no body registry, D-1). Since Y8 (3.278) every consumer reads its own robot's description (`describe()`; the brain over `GET /body` through `RemoteRobot`) and Y7's module aliases are gone (D-8); `nominal()` is what the simulator's module numbers, `lidar_mount.py` and the frozen references' defaults read. `load_body(name, unit=None)` resolves the calibration (lidar yaw, track scrub, lidar self box) env > the unit's file (only when `unit` is given; a missing file raises `FileNotFoundError` naming the path; unknown keys or another unit's `unit:` raise `BodyError`) > nominal, reading the env on every call, and says per key where each value came from (`sources`: `env`, `calibration`, `nominal`; `constructor` for a `HardwareRobot` built without a description). Env values are held to the file's checks (finite; scrub > 0); a unit is a plain name, never a path; a yaw or scrub line left empty in a unit file is refused. The lidar yaw's nominal value is its sensor mount's `yaw_deg` (one number). `sim_body()`: what a simulated chassis (sim, fake board, teleop, replay) runs as, `load_body()` with the track scrub kept nominal (3.35: the sim does not scrub). `unit_from(hardware)`: `PICAR_UNIT`, else `hardware.unit`. `description_of(robot)`: `robot.describe()`, or `sim_body()` for a duck-typed double. Imports yaml and the standard library only, so the brain may build one from `GET /body` |
| `tests/test_layering.py` | 3.266 (Y5): the import graph of `robot/`, `world/`, `brain/`, `control/`, `sim/` and `config/`, lazy imports included, against one table of allowed package edges. `robot/` and `world/` name `sim.*` only in their `factory.py` (the house swap's sim half is `robot.factory.plain_sim_house_swapper`); drivers (`hardware_robot`, `lidar_ld19`, `ros_drive`) are imported only by the factory (and `sim/fake_lidar.py`, which fakes the D500's wire format); `brain/control -> robot.safety` is a list that may only shrink (until Y8), with `brain/agent.py` the one permanent exception (D-7) |
| `robot/camera_stream.py` | 3.90 A: `CameraStream`, the car's camera as a stream. A reader thread keeps only the newest frame (newest wins, nothing queues), stamps it `captured_at` (wall-clock seconds) and, separately, its monotonic arrival, and reopens the source every `reopen_s` after an open or read error (one log line per new reason). `get_camera_frame()` raises `CameraStale` (the server's 503) once the newest frame is older than `stale_s` on the MONOTONIC clock, so a wall-clock step at boot never makes a frozen frame current. A JPEG from the source is passed through; any other picture is encoded only when read, and the base64 is cached per frame. `OpenCvSource` asks V4L2 for MJPEG and passes the camera's own bytes through only when MJPG was negotiated (`CAP_PROP_FOURCC`); a non-JPEG buffer is dropped, and `BAD_FRAMES` (5) in a row switch to decoding if the backend accepts it (cv2 imported there only). `close()` does not release a source stuck in a hung read (releasing a V4L2 capture under a blocked read can crash the process); that device stays held until the read returns, a known limit. A failed `HardwareRobot` closes the camera and lidar it was given (`robot/factory.py` `_close_all`). `status()` is `/health`'s `camera` (description) |
| `robot/oakd_depth.py` | 3.222: the OAK-D Lite's stereo depth as the floor band and the drop block, in the simulator's shape (96 columns over 73 deg, band 20-150 cm, `pan_deg` 0: the camera is body-fixed; the drop walked to `DROP_WALK_CM` 70, the sim's 100). `DepthGeometry` (numpy, built once per intrinsics): each pixel (every `stride`-th, 2, of a full frame; 1 of a device-decimated one) into the body frame by the `Mount` (lens height, pitch down-positive, ahead of centre, to the right); floor within `floor_tol_cm` (1.5) + `tol_per_m_cm` (1.0) per metre of range, a thing above it up to `max_height_cm` (40), a drop below by `drop_cm` (4). Band: per column the `min_points`-th (4) nearest thing in range, with its bearing; the block carries `floor_from_cm`, the geometry's `near_cm` (3.431: a low thing nearer may sit under the lowest ray, so the blind-strip memory sees nothing clear nearer); `min_points` things nearer than 20 cm, or fewer than `min_seen` (half) of the column's floor-region pixels returned, is `unusable`; else `no_target`. Drop (3.222 amendment 7): each column's floor rows walked outward from `near_cm` to its OWN farthest floor, capped at `DROP_WALK_CM` (70: the guard follows the corridor 63-65 cm from the lens; past that a column is a row or two a centimetre, and edges are sticky), leaving out the stereo's **blind wedge**: with `Intrinsics.baseline_cm` (the calibration's, `OakdSource._baseline_cm()`, 7.5 cm when the calibration cannot say; 0 models none) a pixel whose floor's match in the left image, u + fx B / z, lies within `wedge_margin` (5% of the width) of that image's right edge or past it never returns on any floor (the board's frames: 0.00 returns under 20 px of slack), so it is unseen, never an edge. A row is none (under half returned), else the commonest of floor, thing, below. Floor ends only at a run of two or more non-floor rows covering >= `end_cm` (4) of range; a shorter run is speckle the floor runs through. The run is judged on its pixels together: mostly unreturned, or with more than `end_floor` (20%) of its returned pixels reading floor (a glossy floor's reflection beside the floor, or a lip crossing the column at a slant: review), it is unseen (`no_target`, floor to the row before it, `unseen_to_cm` where the run ends: never a lip, never walked through, M3); else `edge` (below at least as many as the rest of the returned pixels that are not floor, anything above the plane counting as a thing, a tie an edge: `run_b * 2 >= run_v - run_f`) at its first row's floor range, or `thing` at the thing's range. Each zone carries its own `near_cm` / `far_cm` (its first and last floor row before the end; None: no floor to see), `no_target` meaning floor to its own far; no floor row before the end is `unusable`. Known gap: a reflection with no floor pixel in it reads as a lip's below run (amendment 7 (d)). `near_cm` is the WORST column's first floor (~31 cm from the lens at the measured mount; the centre's is 25.3) and the band's `max_range_cm` the nearest farthest floor of the columns the image's top (or the horizon) stops, not its side (`column_reach()`, 3.222 amendment 4: on the board's 69.7 deg off-centre camera pitched 2.9 deg down the worst-column rule gave 40.1 cm, set by outer columns that meet floor only in the image's bottom corners), capped at 150; a band column whose own farthest floor falls short of it may read a thing there but never `no_target` (`unusable`). The block's drop `far_cm` stays the worst column's farthest floor (capped at 70 since amendment 7; 40.1 cm on the board's camera at 2.9 deg): the simulator's blocks carry no per-zone reach and the guard reads the block's for them; the car's zones carry their own. Neither block claims floor the camera cannot see. Since 3.222 amendment 2 the classes are found per frame by integer compares on the raw millimetres: each is an interval of depth along a pixel's fixed ray, so its whole-millimetre bounds are built once (`_bounds()`; the tolerance's range is the range from the lens, which off an offset lens differs from the centreline's by at most 0.01 x `lateral_cm` cm); floats are made only for the pixels that stand as things (bearing precomputed off a centred lens), and the drop walk counts one class code a walk pixel in one `bincount` over the (column, row)s it has. `tests/oakd_geometry_reference.py` freezes the per-pixel classification K6/K7 were measured with (with its own copy of amendment 4's band reach): the same band zone for zone and the same row labels on its walk rows (`row_labels()`; amendment 7 changed the drop walk's reach and ends) on the suite's scenes (exact in real arithmetic; the reference's float32 compares can fall the other way for a pixel within rounding of a threshold, and a bearing by one ulp), at <= 150% of its time a frame (amendment 7's longer walks; x86 ~1.05; on the board 3.16-3.17 ms a frame on the saved frames, A7.3, was 1.39, against amendment 2's 12.3 ms budget; the test's docstring says 3.04). A frame that is not uint16 is refused (a bad frame), never cast; a host stride the source's decimation does not divide is refused at open. `Mount` refuses a non-finite field, a height <= 0 or a pitch past 80 deg where it is built. `DepthCamera`: a reader thread computes each frame's blocks; freshness is judged on the frame's ARRIVAL, its age on the device timestamp (never after arrival, at most `stale_s` past it); it reopens after `REOPEN_S` (2 s) on an open or read error, after `STALL_S` (2 s) with no frame, or after `BAD_FRAMES` (10) unusable frames in a row (one is skipped). The floor block carries `frame` (the reader's frame number) and, while fresh, `age_s` (`sensor_age_s()`'s rule, read with the block under one lock; 3.431). Older than `STALE_S` (0.5 s): both blocks present with every zone `unusable` (never omitted: an omitted `drop` switches the guard off), and `sensor_age_s()` None. `OakdSource` (depthai 2.x, imported there only): the mono pair at 480P and `fps` 15 (amendment 2: at 10 the band's age failed K7, at 15 the old geometry failed K6), extended disparity, left-right check, 7x7 median, depth aligned by `align` (`right`, `CAM_C`, the default; or `rectified_right`, amendment 5) and decimated on the device by `decimation` (1 by default; 2 only under `rectified_right`, where depthai keeps it; pixel skipping, after the median: depthai's default `filteringOrder` is MEDIAN, DECIMATION, ...; the host stride's pixels, a quarter of the bytes; its `decimation` attribute takes it off the host stride in `DepthCamera`), the right camera's calibrated intrinsics divided by it (`decimated()`; whether the device skips from (0, 0) is checked on the board by `evaluations/oakd-3222/oakd_bench.py decim` before K6/K7, amendment 2 item 5). A frame of another size fails as a bad frame (10 in a row reopen), so a device that ignores the decimation reads unusable with `last_error` naming the size. The drop walk works in one padded outward matrix (a pad row that reads floor, at least two wide; each walk row's place in it built once, `_ukey_pos`), runs found with cumulative counts, pinned to a per-column loop by `tests/test_oakd_depth.py`. `status()` is `/health`'s `depth` (description). **Evidence block** (3.249, `DepthCamera(drop="evidence")`; `blocks(depth, drop=...)` computes the walk only for `on`, the evidence block for `evidence`, neither for `off`): the pixels whose ray meets the floor inside the band's field at a crossing (`_floor_range`) in [20, `EVIDENCE_FAR_CM` 200] cm are sorted once by (column, crossing), with whole-millimetre bounds for "more than `evidence_cm` (4) below the plane" and each pixel's window end (its crossing plus `max(evidence_span_cm 5, 2 row steps)`, a row step `(c^2 + H^2) * stride / (H fy)`). A frame: per column, the nearest below pixel whose window holds at least `evidence_points` (4) below pixels and at least `evidence_share` (0.5) of the window's returned pixels (amendment 1: scattered mismatches never reach half) is `ZONE_RANGE`, `kind: edge`, `below: true`, `distance_cm` its crossing; else `ZONE_NO_TARGET` (no evidence, never floor seen). A frame with returns on fewer than `BLIND_SHARE` (2%) of its strided pixels (a covered lens) has every zone `ZONE_UNUSABLE`, which the guard takes as blind; judged on the whole frame, so a featureless floor under walls that return is unseen floor, never blind (third review). The block: `mode: evidence`, `far_cm` 200, `frame` the reader's frame number (the guard folds a frame once); stale, every zone unusable with the same `mode`. ~0.9 ms a frame on x86 (the walk 1.4) |
| `robot/ros_drive.py` | `RosDriveRobot`: wraps any backend under `drive: ros`. Verbs become `POST /cmd_vel` twists closed on the wrapped body's encoders; reads go to the wrapped body. Marks itself `drives_by_velocity = True`. `stop()` is described below |
| `control/mission_runner.py` | `_HaltGate`: wraps the mission's body and raises `MissionHalted` on any motion once the mission has ended. Owned by [mission](../../mission/ARCHITECTURE.md) and listed here because the conformance suite runs it |
| `tests/conftest.py` | `RecordingRobot`, a test double, and the `robot_over_asgi` fixture (a `RemoteRobot` over an in-process robot server) |

### The lights and the speakers (3.252.D)

`POST /lights {"base", "head"}` (`LightsRequest`: strict integers 0-255,
no other key) calls `robot.set_lights()`; any driver, no rank, no
watchdog touch. `GET /health` `lights` is `robot.lights_status()`. The
lifespan's `shutdown_stop()` calls `lights_off()` right after
`robot.stop()` and the nav2 goal's end, before `close()`: `set_lights(0, 0)`,
guarded, so a light that raises never keeps the body open; on the web route
`close()`'s flush carries it to the board.

`POST /sound {"sound"}` (`SoundRequest`: a name in `robot/audio.py`
`SOUNDS`: `test_tone`, 0.3 s at 880 Hz, `robot/sounds/test_tone.wav`, and
since 3.252.G the eight chirps below)
calls `Audio.play()`: under its lock it reaps the last player, answers
`busy` if one still runs, answers `no_audio` if the device is absent
(`device_absent()`: the card the name gives, `CARD=<id>` or `hw:<n>`,
`hdmi:<n>`, `default:<n>` and their kin, `plug:` stripped, missing under
`/proc/asound`, or a bare kernel PCM such as `default` or `sysdefault` with
no card at all; `pulse`, `bluealsa` and other names need no kernel card and
go to the player; a file-system read, every request, so an
unplugged speaker reads absent; the second-opinion review), else
`subprocess.Popen`s the player (no stdin or output, its own session) and
returns. `GET /health` `audio` is
`Audio.status()`; the lifespan's `audio.close()` terminates a sound still
playing (`CLOSE_WAIT_S` 0.5 s, then a kill). A player still running after
`PLAY_MAX_S` (10 s) is hung on its device: the next reap kills it and
counts it failed, so it never answers every later sound `busy`. Reaps run
only on a `/sound` or `/health` call, so a hung player with neither called
holds its device until one comes.

### The chirps (3.252.G)

`tools/audio/chirps.py` writes `robot/sounds/chirp_01.wav` to
`chirp_08.wav` from seed 3252 (16 kHz mono 16-bit, the test tone's format;
standard library only): each phrase is 3-7 elements, each a sine sweep,
one to three beeps, or a warble, 700-3600 Hz, faded 5 ms at both ends, at
most 1.5 s, peak 0.45 of full scale. Its `--check` compares the bundled set
with what it would write, one step of rounding allowed per sample (a board
whose `sin()` differs in its last bit); `tests/test_chirps_3252.py` runs it.
Never edit the WAVs by hand: change the script or the seed and commit both.
The eight names are `robot/audio.py` `CHIRPS`, also in `SOUNDS`, so
`POST /sound` can play one to audition it.

`audio_mod.chirp_settings()` reads `ROBOT_CHIRPS` and `ROBOT_CHIRP_GAP_S`
in `create_app()`, before the backend is built; a value it cannot read is a
`ValueError` that refuses the start. `Chirper` is the schedule alone, on the
clock it is handed. `tick(now, moving)` credits drive time only between two
polls that both read moving, each interval capped at two polls (0.5 s),
draws each gap uniform in [low, high - 0.5] of drive time, and answers a
name when the gap is crossed, never the last one twice running. Parked
time adds nothing, and the drive time carries over a park. `played(out)`
counts what `Audio.play()` answered: a chirp that met a sound is skipped
(`skipped.busy`), never queued, and the next gap is drawn anyway.

The robot server builds the `Chirper` enabled only when the setting is on
AND `audio.enabled`; otherwise its `reason` says which (`ROBOT_CHIRPS
unset`, `no audio: <why>`), and the lifespan starts no `chirp_loop` task.
On, `chirp_loop` sleeps `CHIRP_POLL_S` (0.25 s), then runs `chirp_tick` in
`asyncio.to_thread`: `robot.get_wheel_state()` (moving is `usable` and a
commanded `velocity_rad_s` over `CHIRP_MOVING_RAD_S` (0.1 rad/s, 3.252.J)
on either wheel, `audio_mod.wheels_moving()`; a direct verb's speeds
read moving too, which the wheel loop's own count skips while a verb holds
`motion_lock`), `chirper.tick()`, and a pick played through `audio.play()`.
It takes no lock the wheel loop or a verb holds, and a poll that raises is
logged and the loop goes on. Shutdown cancels the task first; a poll
already in its thread may still start a sound, which `audio.close()` then
ends. `GET /health` `chirps` is `Chirper.status()`, description in
`control/health.py`.

A chirp is a sound like any other to `Audio.play()`: one that starts just
before the wheels stop plays to its end (up to 1.3 s), and a `/sound` of a
named sound in that time answers `busy` with `playing: chirp_NN`. A spoken
line cuts it short instead (below). A commanded speed at or under
`CHIRP_MOVING_RAD_S` reads as parked, so a body that reports a tiny
non-zero setpoint at rest never chirps while parked (3.252.J, closing G's
Thermos note).

### Spoken lines (3.252.J)

`robot/audio.py` `LINES` is the one table of words for the four events
(`start`, `found` as `Found the {target}.`, `stuck`, `low_battery`;
`found` with no target says `Found it.`). `speech_settings()` reads
`ROBOT_SPEECH` (unset: off; a value it cannot read refuses the start) and
`ROBOT_SPEECH_ENGINE` (default `espeak-ng`) in `create_app()` beside the
chirps'. `Audio` is built with them: speech is on only when the setting is
on, `audio.enabled`, and the engine is found on the path; otherwise
`speech_off_reason` says which, and every say answers `no_audio` with it as
`detail`.

`POST /sound {"say", "target"}` (`SoundRequest`: exactly one of `sound` and
`say`; `say` a name in `LINES`; `target` a string of at most 200
characters and only with `say`) calls `Audio.say()`. `clean_target()`
drops control characters, square brackets (`espeak-ng`'s `[[...]]`
phoneme input) and lone surrogates (no UTF-8 form; the words are encoded
with `errors="replace"` too, Thermos), makes runs of spaces one, and cuts to `TARGET_MAX_CHARS`
(40). Under the lock: reap; a chirp playing is terminated
(`_cut_locked`: `CLOSE_WAIT_S`, then a kill; one that outlives the kill is
never spoken over, and the say answers `busy`), counted `cut_chirps`; for
`start` a line playing is cut the same way, its engine killed too, counted
`cut_lines` (review: a previous mission's end line must not cost the next
mission its warning); any other sound or line playing answers `busy`; the device
check as `play()`. Then two `Popen`s, each in its own session: the engine
`[engine, "--stdout", "--stdin"]` with pipes on stdin and stdout, and the
player `[player, "-q", "-D", device]` reading the engine's stdout. The
words go to the engine's stdin and it is closed: never argv, never a
shell. The player is the one sound in flight (`_proc`), the engine its
`_feeder`; a reap that ends the player kills and waits the engine, and the
hung-player kill (`PLAY_MAX_S`) and `close()` end both.

Every sound started, named or spoken, takes the next `id` (`_seq`), in its
answer. `GET /sound` is `Audio.now_playing()`: a reap, then `id`,
`playing` (`say:<event>` for a line) and `playing_s`, cheap enough to poll
every 50 ms; the brain waits on it for the start line. `GET /health`
`audio.speech` is `enabled`, `reason`, `engine`, `events`, `spoken`,
`cut_chirps`, `cut_lines` and `last` (the event, never the words): description in
`control/health.py`. The robot server never speaks on its own: only a
`say` does, and only the brain sends one (`RemoteRobot.say`).

On the serial line a light is written at once and never coalesced: a
flood of `/lights` puts its bytes in the port ahead of a later stop, 2.6 ms
a light at 115200 baud (computed: 30 bytes each). The web route keeps one
light queued, never lets a queued light age the route, and drops a light
the board does not answer in `LIGHT_TRIES` (2) tries (`robot/board_http.py`); `lights_status()`'s `dropped` counts
those, and its `sent` reads False when the web route dropped the newest
light (`newest_light` in its `status()`; an older light dropped behind a
newer one does not count), which the next set or a reboot's set-up resends. Both blocks are description
in `control/health.py`, never verdict.

### The ROS drive stop

`RosDriveRobot.stop()`, since 2026-10-02 (`docs-review/SPEC-REVIEW.md`
finding 1), in order:

1. Bumps the verb generation, so any verb in flight stops streaming twists,
   and arms a **stop hold** until `time.monotonic() + STOP_HOLD_S`.
2. Calls `inner.stop()`, the wrapped body's own stop, and keeps its result.
   Nothing before this step touches the network.
3. If no zeroing is already running (a non-blocking `threading.Lock`),
   starts one daemon thread named `ros-stop-zero` that posts a zero
   `/cmd_vel` for `twin-dpad`, `brain` and `ros`, each with
   `STOP_ZERO_TIMEOUT_S`, swallowing every error. The watchdog calls
   `stop()` every 0.1 s poll while the robot is silent, so this
   single-flight rule is what keeps a hung bridge from accumulating threads.
4. Returns step 2's result. The thread has been started, not waited on.

While the hold is in force (same generation as the stop, and before its
deadline), `set_wheel_velocity()` turns any **non-zero** command into a zero
on the wrapped body. That is the stopped verb's last twist still on its way
through `twist_mux`, `diff_drive_controller` and the plugin's `POST /wheels`.
The next verb (`_begin()`, a new generation) lifts the hold at once, unless a
stop has landed since the robot server last checked for a person's: that verb
is superseded before it moves and the stop keeps its hold (3.84).

A verb's twists and the stop's zeros share `_send_lock`: a verb checks its
generation and posts under it, and each zero is posted under it, so a zero
always lands after a twist already on its way and no twist follows a stop
(3.76 B8). A verb cut off by a newer verb or a stop reports `superseded:
true`, which the safety layer does not judge as a failed verb (3.76 T1).

`STOP_HOLD_S` is 0.6 s because a stale twist can reach the wheels for
0.55 s when the zeros never arrive: `twist_mux` holds a silent input for its
0.25 s timeout, and only then does `diff_drive_controller` start its own
0.25 s `cmd_vel_timeout` on the last command (the two add; see
`service/slam/src/picar_bringup/config/twist_mux.yaml` and
`service/slam/src/picar_bringup/config/controllers.yaml`), plus one 0.05 s
plugin period. The margin covers scheduling jitter. History of the change:
`docs-review/SPEC-REVIEW-2.md` (M1).

**The body's stop does not cancel a nav2 goal; the server's does.**
`RosDriveRobot.stop()` zeroes `twist_mux`'s inputs and holds non-zero
commands for `STOP_HOLD_S`. Ending the goal is `POST /stop`'s job, after
the body has stopped ([safety engineering](../safety/ENGINEERING.md),
"Stop ends a nav2 goal").
`RosDriveRobot.wheel_drives` counts the wheel commands but zero that reached the
body through it, not one held at zero after a stop; the server reads it (3.455).

### The hardware body's feedback rule

Since 3.34 (`PLAN-ros-alignment.md`), `HardwareRobot` moves its wheels only
while it is measuring them: a `T:1001` frame arrived within
`FEEDBACK_STALE_S` (`_fresh()`, on the host's arrival clock). Otherwise:

| Call | Answer |
|---|---|
| `get_wheel_state()`, `get_odometry()` | `unusable_wheels()` with `awaiting_feedback: true` (handoff 2a: wheels it cannot measure, not none), `unusable_odometry()` |
| `get_battery()` | `unusable_battery()` (a stale `v` is no reading) |
| `get_attitude()` | `unusable_attitude()` (3.247: a stale frame's IMU is no reading) |
| `set_wheel_velocity()` non-zero | sends a zero, raises `WheelFeedbackLost` (it also raises, with the command zeroed, if the serial write of a non-zero command fails) |
| `set_wheel_velocity(0, 0)`, `stop()` | always succeed; `_send()` returns False on `OSError` (or, on the web route, an undelivered command, 3.217) instead of raising, and records `link_error` |
| `verb_plan()` for a motion verb | raises `WheelFeedbackLost` |
| a standing command | zeroed by `_zero_if_stale()`, which the reader thread runs every pass (at most 0.1 s apart), also when the web route is stale (3.217); counted in `stale_zeroed`. A reader that ends (a read error, or an empty read from a hung-up line) zeroes it on the way out (`_link_lost()`, 3.76 B3) |

This applies before the first frame too. A verb already running when
feedback stops ends `no_feedback` in `carry_out_verb()`, and
`SafetyController.check_and_execute()` then stops the body and raises
`WheelFeedbackLost` (the settle pass returns `no_feedback` the same way).
Feedback lost on the loop's own last read, after the verb was stopped or
completed, keeps that end with the last tick's `done` (3.76 N1; it raised,
and a mission a Stop ended read `failed`). A short end (`clamped`,
`stalled`, `timeout`) with its last read lost is `no_feedback`: read as a
block it would be steered around.
`RosDriveRobot._encoders()` raises it when the wrapped body's wheels are
unusable. The robot server answers `no_feedback` from `/action` and
`/wheels` (unlogged for driver `ros`), and `/health`'s `motor_board` is
`feedback_status()`: `fresh`, `age_s`, `stale_after_s`, `frames`,
`board_reboots`, `stale_zeroed`, `frames_dropped` and `last_drop` (lines that were not a usable frame -- not JSON, not an object, a missing or non-finite speed -- and why the last was not; 3.76 B2), `fork_firmware`, `imu_frames`, `imu_dropped`, `last_imu_drop` (3.247), `track_scrub` (3.35), `link_error`, `command_route` (`serial` or `http`) and `command` (the web route's status, 3.217), `gimbal` (the measured pan and tilt, 3.220; None with the gimbal off). It is
description, not part of `control/health.py`'s verdict.

The rule lives in the body rather than in the safety layer because the
safety layer reads usable wheels as "this body really moves":
`_has_wheels()` gates the blind-reverse rule, and `vet_wheel_velocity()`
passed commands through from a body without wheels. Answering unusable
without refusing motion would have let a silent board drive unvetted.
Since 3.265 `vet_wheel_velocity()` itself refuses a non-zero command
(`WheelFeedbackLost`) from a body with no wheel state, except one that is
`awaiting_feedback`, which refuses motion itself (this rule).

**Stalls on the wall clock** (3.35): `carry_out_verb()` keeps a progress
mark; progress beyond `_VERB_STALL_M` (1 mm) or `_VERB_STALL_DEG`
(0.125 deg) moves it, and `VERB_STALL_S` without that ends the verb
`stalled`, wheels zeroed. Until the verb's first progress the window is
`VERB_START_STALL_S` (1.5 s) from its first command, ended only by progress
the plan's way (a blip backwards does not count), so a slow start (the
Rover's Wi-Fi route took up to 0.9 s to the first pulse, 3.353.H) is not
a stall and a board that never moves still ends `stalled` ("it never
started") at 1.5 s; `RosDriveRobot._run()` keeps the same two windows.
A plan may shorten the start window (`start_stall_s`): the settle's
floor-rate corrections (`_settle`) keep `VERB_STALL_S`, so three of them
cannot add 4.5 s to an `/action` the brain reads for 10 s.
The sim's path (`advance()`) keeps its exact check: a step that moves the
encoders nothing ends the verb `stalled` ("the body did not move"). A plan
that carries `sim_stall_windows: True` (3.402.B; `MujocoRobot`'s, whose
board PID moves nothing until its integral clears `THRESHOLD_PWM`) uses the
two windows above on simulated time, the sum of the `advance()` steps. Its
loop is bounded by simulated time too: the period count's budget plus the
start window, at most `VERB_MAX_S` (then `timeout` with the cap's reason).
Against something the vet cannot see it pushes for up to the start window
of simulated time before it ends `stalled`, where the exact check ended it
after one step.

**A wall-clock verb's time is capped** (3.89): `carry_out_verb()` ends a
wall-clock verb `timeout` (reason "cut at 7s (VERB_MAX_S)") once
`VERB_MAX_S` has passed since it began, wheels zeroed, whatever is left of
it; `robot/ros_drive.py` caps its own deadline at the same number and
reports such a verb `stopped_short: "timeout"`. The caller is waiting:
`RemoteRobot` reads each `/action` for `DEFAULT_TIMEOUT_S` (10 s), and a
verb past it failed the mission while the robot still moved (3.88 A's live
run 2, a creep FORWARD that nav2's collision_monitor had slowed to half).
Only verbs planned longer than ~1.3 s can reach it (a creep plans 10 s);
speed-50 verbs and turns up to 90 degrees keep their own deadlines, and on
the ROS path only a verb the cap itself cut reports `timeout` -- one that
runs out its own `3 x planned + 3 s` reads as before 3.89, so
`brain/agent.py`'s `SHORT_MOVES` sees nothing new there. Sim-time verbs
never reach it. Known limits (3.89 review): the bound assumes a bridge that
answers each twist post quickly (each may wait the client's 2 s, checked
only between twists); a person's direct-mode verb that completes near the cap
still runs its settle corrections (3.29, real board only), each with a budget
of its own; on ROS any verb planned over 4/3 s (`3 x planned + 3 s > 7`: a
FORWARD below speed ~37, one of two or more moves at speed 50, a turn over
~92 degrees) now gets 7 s where it had `3 x planned + 3 s`, and if cut reads
`timeout`, which `brain/agent.py`'s `SHORT_MOVES` counts as a move that fell
short. The policies send none today (their default 0.5 s at speed 50 plans
1 s; only explore's creep passes a speed), a person's slow D-pad verb is cut
by design. The cap's cut is marked by `VERB_MAX_TAG` in its reason
(`VERB_MAX_REASON`), which the brain matches whatever cap a robot server
runs; direct mode also ends `timeout` (reason none) when a verb runs out its
planned periods, which is not a time cut. `cut_by_time(result)` is that test.

**An autonomous request's verbs share one such time** (3.410):
`REQUEST_DEADLINE` (a contextvar in `robot/interface.py`, set by
`SafetyController.check_and_execute()`) ends a wall-clock verb the same way,
with the same reason, when it comes before the verb's own cap. See
[safety engineering](../safety/ENGINEERING.md), "One request's time".

**The skid-steer scrub** (3.35; its source since Y7, 3.277): `HardwareRobot(track_scrub=)` sets
`_track_m = TRACK_WIDTH_M * track_scrub`, used for pivot wheel speeds
(`verb_plan()`, `_pivot()`), the odometry heading, and the published
`track_width_m` (so `carry_out_verb()`, the settle pass and
`vet_wheel_velocity()` convert with it). `robot/factory.py`'s
`real_board_body()` resolves it with the rest of the unit's calibration
(`TRACK_SCRUB`, else `bodies/rover/calibration/<unit>.yaml`, else body.yaml's
1.0) and passes the description too (`HardwareRobot(body=)`, which refuses a
description whose scrub differs, so `GET /body` never describes another
chassis); the fake board is built with 1.0 (`fake_board_body()`). The ROS
container's launch applies the same env var as
`wheel_separation_multiplier` ([ros engineering](../ros/ENGINEERING.md)).
`feedback_status()` reports it.

**A short move is not a move** (`brain/agent.py`, `SHORT_MOVES`): a result
whose `stopped_short` is `timeout` or `stalled` reaches the mission as
`executed: false`, so it counts toward `stuck_after`. `clamped` stays
executed.

## Interfaces

### Methods

Every backend implements the abstract ones. The non-abstract ones have the
default shown.

| Method | Returns | Default |
|---|---|---|
| `drive_forward(speed, duration)` / `reverse(speed, duration)` | dict with `action` named after the method | abstract |
| `turn_left(angle)` / `turn_right(angle)` | dict with `action` | abstract |
| `look_left()` / `look_right()` / `look_center()` | dict with `action` | abstract. `HardwareRobot` with the gimbal off and no `sensors` (the Rover's default) answers `{"action", "pan": None, "sent": False, "reason"}` (3.293.B; before it, `{"pan": None}` with no `action`); `tests/test_robot_contract.py` `test_a_car_with_no_gimbal_and_no_sensors_still_names_its_look` |
| `look_step(degrees)` | dict with `action`, `pan` (None: this body cannot) | default says it cannot. 3.220.B: the camera `degrees` clockwise from the last goal, within the body's limits (+/-90); `MockRobot` (the sim's pan), `HardwareRobot` (the gimbal, else its `sensors'`), `RosDriveRobot` (its inner robot); `RemoteRobot` and `_HaltGate` keep the default (the twin's `LOOK_STEP` goes to `/action` directly) |
| `tilt_step(degrees)` | dict with `action`, `pan` (None: this body cannot) | default says it cannot. 3.220.C: tilt `degrees` (up positive) from the last tilt goal, within -30..+30; the pan stays. `MockRobot` keeps it as a reading only (the render is level, `tilt_deg` in its frame; look-center levels it); `HardwareRobot`; `RosDriveRobot` |
| `stop()` | dict; zeroes any standing wheel command and increments `stop_count` where the backend keeps one | abstract |
| `get_camera_frame()` | `{"image_base64", "media_type", "room", "metadata", ...}`, plus `captured_at` where the pixels come from a real camera (3.90); `HardwareRobot` adds the gimbal's measured `pan_deg`/`tilt_deg` (3.220; an unknown pan raises) or, gimbal off, the commanded open-loop angle (3.239), `MockRobot` its `tilt_deg` (3.220.C); may raise | abstract |
| `get_distance()` | float, cm | abstract |
| `get_depth_grid()` | `{"rows", "cols", "fov_deg"?, "pan_deg"?, "zones": [{"status", "distance_cm"}], "floor"?}`, row-major. `floor` (3.74) is an optional block, a depth camera's floor band as its own sensor: `cols`, `fov_deg`, `pan_deg`, `origin_x_cm`, `min_range_cm`, `max_range_cm`, `zones`, `floor_from_cm`? (where the camera's lowest ray meets the floor, 3.431) (`robot/safety.py` `floor_clearance()` reads it); `drop` (3.159) is another, the floor seen per column and what ended it (`robot/drop_guard.py` reads it); `MockRobot` publishes both (`SIM_FLOOR_BAND=0` withholds the band, 3.237.A; `SIM_DROP` picks the drop block, 3.249), and `HardwareRobot` with a depth driver (3.222, `robot/oakd_depth.py`) adds both to its body's grid -- a stale camera's present with every zone `unusable` | `unusable_grid()`: 1 x 8, all `unusable`, no `fov_deg` |
| `get_odometry()` | `{"usable", "distance_m", "heading_deg"}`. Path length, never decreasing. Heading is degrees turned since start, clockwise-positive, in [0, 360), on every body that measures it (handoff 2d, 2026-10-03; `MockRobot` used to report its compass bearing). `tests/test_robot_contract.py` pins it on all six backends: 0 at start, 90 after a RIGHT 90 | `unusable_odometry()` |
| `get_wheel_state()` | `{"usable", "left": {"position_rad", "velocity_rad_s", "counts"}, "right": {...}, "wheel_radius_m", "track_width_m", "counts_per_rev"}` | `unusable_wheels()` |
| `get_battery()` | `{"usable", "v"}`, volts (3.70 E4). `HardwareRobot`: the last `T:1001` frame's `v` / 100 while frames are fresh; `RemoteRobot`: `GET /battery` (a 404 reads as no battery), which since 3.137 adds the robot server's ladder `level` (`ok`/`low`/`reserve`/`poweroff`) and a `ladder` block, and since 3.225 `at_rest`; `RosDriveRobot` and `_HaltGate` pass it through; `MockRobot` reads a `sim/battery.py` pack when it has one (the factory gives one only when `SIM_BATTERY_V` is set, on the simulator's clock); every other backend has no board | `unusable_battery()`: `{"usable": false, "v": null}` |
| `get_attitude()` | `{"usable", "pitch_deg", "roll_deg", "pitch_rate_dps", "roll_rate_dps", "age_s"}`, pitch nose up and roll left up positive (3.247). `HardwareRobot`: `robot/attitude.py`'s complementary filter (`FILTER_TAU_S` 0.5 s) over each `T:1001` frame's raw `ax..gz` (`ACCEL_LSB_PER_G` 8192, `GYRO_LSB_PER_DPS` 16.4, the board's axes mapped by `IMU_AXES`, a `[PLACEHOLDER]`), the wheels' own acceleration (from `L`/`R` over `ACCEL_WINDOW_S`) taken off the forward reading; a sample without plausible gravity (0.6-1.4 g: a bench board's zeros) moves the angle by the gyro only, and with none ever the answer is unusable; unusable while frames are stale; one key more, `dead` (3.461): None, or the rule by which the IMU counts as dead though its frames come (`ImuAlive`; safety's ENGINEERING, "The tilt guard"), beside an angle that is still told; `/health`'s `motor_board.imu_deaths` counts them. `MockRobot`: the same filter over `sim/chassis_tilt.py`'s IMU, sampled every `IMU_PERIOD_S` (0.05 s) of simulator time, `age_s` on that clock; noise opt-in (`imu_noise`, `SIM_IMU_NOISE=1`). `RosDriveRobot` passes it through; `RemoteRobot` and `_HaltGate` keep the default (no route: its one reader is the robot server's tilt guard, `robot/tilt_guard.py`); teleop and replay have no IMU | `unusable_attitude()`: every field null |
| `get_scan(max_range_m=None)` | `{"usable", "angle_min_deg", "angle_increment_deg", "range_min_m", "range_max_m", "ranges_m"}`, plus an optional `capture_unix` (3.221, the real lidar's revolution midpoint; `/scan` is stamped with it). Angles relative to the body, clockwise-positive, 0 ahead; `None` per beam = no return. `max_range_m` is a hint (3.18): the sim honours it, a real lidar ignores it | `unusable_scan()` (`ranges_m: None`) |
| `describe()` | `robot.body.BodyDescription` (3.277, Y7): what the body is; `GET /body` serves it. `HardwareRobot` the one `robot/factory.py` calibrated for its unit (or `load_body()`); `RosDriveRobot`, `_HaltGate` their inner body's; `RemoteRobot` the robot server's `GET /body`, kept once read, a failure raised (never guessed) and asked again next call | `robot.body.sim_body()`: the Rover, nominal values under the env overrides, track scrub nominal (Tier 1 has one body, D-1). `HardwareRobot` built without a description: its own track scrub and lidar yaw (source `constructor`) |
| `scan_expected()` | bool (3.274, Y1C; Y7 kept it a backend fact, not a `BodyDescription` field: the same Rover description under teleop or replay has no lidar feeding it; Y10's capabilities can take it): True when the body carries a lidar, so an unusable scan is a sensor that is out and the safety layer refuses its turns (`scan_unusable`). Every shipped backend states it: `MockRobot`, `HardwareRobot` True; `TeleopRobot`, `ReplayRobot` False; `RosDriveRobot`, `_HaltGate` their inner body's; `RemoteRobot` the robot server's `/health` `scan_expected`, True when unreadable | `True`: fails closed. A lidar-less body defaulted True only loses turns it could not vet anyway (it is already refused straight moves blind, 3.144); a lidar body defaulted False would pivot blind |
| `set_wheel_velocity(left_rad_s, right_rad_s)` | dict; a standing command | raises `NotImplementedError` |
| `set_lights(base, head)` | `{"ok", "base", "head"}` as sent (3.252.D; `base` the board's `IO4`, `head` `IO5`, 0-255; the caller checks the range, a backend never clamps). `HardwareRobot`: `{"T":132,"IO4":base,"IO5":head}` through `_send()` (serial, or the web route, where a stop submitted after it goes first), sent as `(0, 0)` by the first `_set_up()` and again after a board reboot when either is on, `"reason": "not_sent"` if the line refused it (`ok` and `lights_status()`'s `sent` mean written to the serial line, or queued on the web route: not proof the board obeyed); `MockRobot` keeps the two values; `RosDriveRobot` its inner body's (never through ROS); remote, teleop and replay keep the default | `{"ok": False, "reason": "no_lights"}` |
| `lights_status()` | `{"base", "head", "sets", "route"}` (`HardwareRobot` adds `sent`), the lights as last set; `/health` `lights` (description) | `None` |
| `advance(dt)` | lets `dt` s of the standing command elapse (the sim integrates; the hardware body re-sends it) | no-op |
| `verb_plan(action, speed, duration, angle)` | `{"kind": "straight"|"turn", "left_rad_s", "right_rad_s", "target", "wall_clock", "settle"?}` or `None` | `None` |
| `verb_done(action, plan, outcome, **kwargs)` | the dict the backend's own verb would have returned | raises |

Zone statuses: `ZONE_RANGE` (`"range"`, a number), `ZONE_NO_TARGET`
(`"no_target"`, `None`), `ZONE_UNUSABLE` (`"unusable"`, `None`). Column `i`
of `cols` points at `-fov/2 + fov*(i+0.5)/cols` degrees.

`carry_out_verb(robot, plan, limit=None)` returns `{"done", "ended",
"reason"}`, where `ended` is one of `complete`, `clamped`, `stopped`,
`stalled`, `timeout` or `no_feedback` (the wheels went unusable mid-verb,
or were at the start). Each period it checks `stop_count` against the
verb's baseline (`verb_stop_baseline()`: the count the robot server read
before it last checked a person's Stop, 3.84), reads the encoders, asks
`limit(amount)` (the safety layer's hook), commands the wheels, checks
`stop_count` again (handoff 2c), then sleeps (`wall_clock`) or calls
`advance()`.

### Which backend implements what

| | sim | remote | replay | teleop | hardware | ROS wrapper |
|---|---|---|---|---|---|---|
| pixels | rendered JPEG | server's | file | pushed | `camera` stream, else `sensors`, else raises | wrapped |
| `get_distance()` | free cells, rounded down, x 30 cm (or sensor model) | server's | `NO_SENSOR_CM` | `NO_SENSOR_CM` | `sensors` or 0.0 | wrapped |
| depth grid | 1 x 8, 60 deg, `pan_deg`, plus `floor` and `drop` | `/depth` (404 -> unusable) | default | default | `sensors` or default, plus the OAK-D's `floor` and `drop` with `depth` | wrapped |
| odometry / wheels | integrated | `/odometry`, `/wheels` (404 -> unusable) | default | default | board feedback | wrapped |
| scan | 360 x 1 deg, 12 m | `/scan` (404 -> unusable) | default | default | `lidar`, else `sensors`, else default | wrapped |
| `set_wheel_velocity` | yes | not overridden (raises) | raises | raises | `T:1` | wrapped |
| `verb_plan` | yes, `wall_clock: False` | `None` | `None` | `None` | yes, `wall_clock: True`, `settle` on fork firmware | `None` |
| `scan_expected()` (3.274) | True | `/health`'s, True when unreadable | False | False | True | wrapped |

### Remote body: refusal mapping

`RemoteRobot._action()` reads `{"executed": false, "reason"}` from
`POST /action`: `preempted` raises `Preempted`; `person_stop` raises
`StoppedByPerson` and `autonomy_lapsed` raises `AutonomyLapsed` (3.84, 3.145);
`battery_reserve` and `battery_poweroff` raise `BatteryReserve` (3.137), all
three subclasses of `Preempted` that end the mission; `battery_check` raises
`SafetyViolation` (`robot/motion.py`'s since 3.270, re-exported by
`robot/safety.py`) with the reason in front of its detail (a veto for that move
only); `ros_unavailable` raises
`RobotTransportError("ros_unavailable: ...")`, which ends a mission
`failed`; `no_feedback` (3.34) raises `RobotTransportError("no_feedback:
...")`, likewise; anything else, including no reason (a pre-M4 server), raises
`SafetyViolation`. HTTP 400 raises `ValueError`; any other status of 400 or
above raises `RobotTransportError`. Sensing routes catch only `HTTP 404`. A request that got no
HTTP answer (3.208: `is_unanswered()` -- `httpx.TransportError`: refused,
reset, a read or write error, a timeout, a protocol error -- but
`UnsupportedProtocol` and `LocalProtocolError`) raises
`RobotUnreachable(method, path, msg)`, a `RobotTransportError` subclass with
the same `"<METHOD> <path> failed: <error>"` message, and is counted in
`RemoteRobot.link` (`LinkHealth`: `answered` for any HTTP answer, any
status; `unanswered`; `last_error`), which `RemoteWorld` shares when the
world is on the robot's server (`brain_server.remote_world_for`; it raises
`WorldUnreachable`, a status-less `WorldTransportError`). MissionRunner
budgets both. `RemoteRobot` never retries a request.

## Parameters and configuration

### Selection (read by `robot/factory.py`)

Every key below is checked by `config/schema.py` before it is read (3.269): a key the schema does not list, at any level, refuses the start by name.

| Key / variable | Default | Effect |
|---|---|---|
| `mode` / `ROBOT_MODE` | `sim` | `sim`, `teleop` or `hardware`; anything else is a `ValueError`. The env var wins |
| `drive.mode` / `ROBOT_DRIVE` | `direct` | `ros` wraps the backend in `RosDriveRobot` |
| `drive.bridge_url` / `ROS_BRIDGE_URL` | `http://127.0.0.1:8090` | Where the ROS wrapper posts twists |
| `SIM_MAP` / `sim_map` | `starter_house` | Which house `sim/maps/` builds; the environment variable overrides the yaml key (handoff 4f) |
| `SIM_MOVERS` | unset | People/pets scenario added to the house; disc movers (`approach:<m/s>`, 3.234.A) are refused with `SIM_MOTOR_BOARD=fake` or `SIM_LIDAR=fake` (they live in one process only) |
| `SIM_DROP` | `on` | The simulated depth camera's drop block (3.249): `on` (3.159's walk), `evidence`, `off` (no block); anything else raises at build. "" is unset |
| `sim.realtime` | `false` | Sim verbs sleep their declared duration (S4) |
| `sim.sensor_noise.*` | `enabled: false` | `DistanceSensorModel`: `stddev_cm` 3.0 in the shipped yaml (code default 0.0 when the key is absent), `dropout_rate` 0.0, range 2-400 cm, `read_latency_s` 0.0 (S5) |
| `sim.odom_drift.*` / `SIM_ODOM_DRIFT` (`"left,right"`) | `enabled: false`, right 1.03 | Encoder scale per wheel, for SLAM tests (R5) |
| `teleop.stall_timeout_s` | 15.0 s | Teleop staleness window |
| `ROBOT_SERIAL` / `hardware.serial_port` | none (required) | The board's serial device under `mode: hardware` |
| `ROBOT_COMMAND_URL` / `hardware.command_url` | none | 3.217, a stopgap for a board whose serial receive is dead: commands go to the board's web route (`robot/board_http.py`), feedback stays on `ROBOT_SERIAL`; a command undelivered for `COMMAND_STALE_S` refuses motion as stale feedback does. Real board only |
| `ROBOT_GIMBAL` / `hardware.gimbal` | off on a real board, on under `SIM_MOTOR_BOARD=fake` | 3.220: the robot server drives the pan-tilt through the board and reads its measured angle (`1`/`true`/`yes`/`on` or `0`/`false`/`no`/`off`; anything else raises). Off on the Rover: its board never reads the servos (3.223) |
| `ROBOT_CAMERA_TILT_DEG` / `hardware.camera_tilt_deg` | none | 3.239: with the gimbal off, the tilt (degrees, up positive, whole degrees within -30..+30) the camera is pointed at once, at set-up and after a board reboot; never read back. Refused with the gimbal on. Real board only |
| `ROBOT_LIDAR` / `hardware.lidar_port` | none | The D500's serial device under `mode: hardware` (3.42); without it the scan stays the `sensors`' (or unusable) |
| `ROBOT_CAMERA` / `hardware.camera_device` | none | The camera the brain sees, under `mode: hardware` (3.90 A): a udev name or V4L2 index, read by `robot/camera_stream.py`. Without it the frame stays the `sensors'` (or raises) |
| `ROBOT_DEPTH` / `hardware.depth` | none | `oakd` turns on the OAK-D depth driver under `mode: hardware` (3.222, `robot/oakd_depth.py`); any other value raises at build. The mount defaults to the user's tape (2026-11-26: `height_cm` 14.0, `pitch_deg` 0.0, `x_cm` 9.5, `lateral_cm` 0.0, `Mount()` in `robot/oakd_depth.py`); an optional `hardware.depth_mount` block overrides any field (not in `config/robot.yaml`, which is 3.140.B's), and each is overridden by `DEPTH_HEIGHT_CM`, `DEPTH_PITCH_DEG`, `DEPTH_X_CM`, `DEPTH_LATERAL_CM`. Unset: no driver, and the grid stays the `sensors'`. `ROBOT_DEPTH_FPS` / `hardware.depth_fps` (15, 1-30), `ROBOT_DEPTH_DECIMATE` / `hardware.depth_decimate` (1: host-side striding; 2: the device decimates) and `ROBOT_DEPTH_ALIGN` / `hardware.depth_align` (`right`, `CAM_C`; or `rectified_right`) set the rate, the decimation and the frame the depth is aligned to (3.222 amendments 2 and 5); a value out of range, a boolean, a decimation other than the integer 1 or 2, an unknown align, or decimation 2 with `right` (depthai sends full-size frames there: the old default, refused since amendment 5's review) raises at build. Amendment 5 on the board: `rectified_right` failed both its bars (decimated pixels 77.5% against the stride's, bar 90; the floor 0.56 deg off, bar 0.5), so `right` with 1 is the setting. `ROBOT_DEPTH_DROP` (env only, never yaml; `on` by default, `off`, `evidence`, anything else raises at build, and `off` or `evidence` without `ROBOT_DEPTH=oakd`; 3.222 amendment 8, 3.249): `off` publishes the floor band and no drop block, fresh or stale, so the drop guard reads `no_drop_sensor`; a WARNING at start and `depth.drop: off` in `/health`; attended K1-K3 runs only. `evidence` publishes the evidence block (above) in place of the walk, so the guard stops only at points seen below the floor and floor not seen is no veto; a WARNING at start, `depth.drop: evidence` |
| `PICAR_UNIT` / `hardware.unit` | `rover-1` (the yaml) | 3.277 (Y7, D-5): which Rover this is; names `bodies/rover/calibration/<unit>.yaml`, read on a real board only. Unnamed, or no file for it, refuses a real board's start (the file's path in the message); the simulator, the fake board, teleop and replay never read one |
| `LIDAR_YAW_DEG` | -90 | The lidar's mounting yaw (`[CAD]`, verify on the car: a box dead ahead must read 0 +/- 2 deg); wins over the unit's file, which wins over body.yaml's nominal (Y7). Set but empty is unset (3.76 N1), as for `TRACK_SCRUB` |
| `SIM_LIDAR=fake` | unset | `service/tunnel/run.sh` starts `sim/fake_lidar.py` and points `ROBOT_LIDAR` at its pty |
| `SIM_CAMERA=fake`, `SIM_CAMERA_FPS` | unset; 30 | With `SIM_CAMERA` equal to `fake` exactly (any other value is off), `robot/factory.py`'s `_camera()` builds the car's camera stream from `sim/fake_camera.py` instead of `ROBOT_CAMERA`'s device (3.90 A; `ROBOT_CAMERA` is then not read). `SIM_CAMERA_FPS` is its frame rate (a float; unset or empty is `fake_camera.DEFAULT_FPS`, 30; a non-number raises `ValueError` at build). The pictures are noise, so a mission sees nothing: for the stream's own measurements only. `tests/test_camera_stream.py` |
| `TRACK_SCRUB`, else the unit's file `track_scrub` | 1.0 | Skid steer's effective/geometric track for a real board (3.35; the yaml key moved to the unit's calibration file in Y7); ignored for the fake board. Set the env var for the ROS container too. `[PLACEHOLDER]` |
| `SIM_MOTOR_BOARD=fake` | unset | `mode: hardware` against `sim/fake_esp32.py` on a pty, the board and its sim body in **another program** (`PLAN-ros-alignment.md` 3.36): `sim/body_server.py` for physics and the board, `sim/sensor_server.py` for the sensors, read through `sim/body_client.py`'s `SimBodyClient` as `sensors`. Requires the two URLs below; a `ValueError` without them. The in-process build is gone from the factory |
| `SIM_BATTERY_V`, `SIM_BATTERY_DRAIN_V_PER_S`, `SIM_BATTERY_REFRESH_S`, `SIM_BATTERY_SAG_V`, `SIM_BATTERY_SAG_S`, `SIM_BATTERY_CHARGE_V_PER_S` | 12.0 / 0 / 0 / 0 / 1.0 / 0 | The simulated pack (`sim/battery.py`, 3.70 E4, 3.137): start volts, a straight-line drain, the board's refresh period (0 measures every read; the Rover's board is 10 s), a sag under motor start (for `SAG_S` after the wheels start, while they turn), and 3.156.D's charge stand-in (at rest on its pad the pack rises at `CHARGE_V_PER_S`). The fake board always has one; `mode: sim` only when `SIM_BATTERY_V` is set, on the simulator's clock |
| `ROBOT_AUDIO` | unset (no audio) | 3.252.D: the ALSA device the speakers play on (`default`, `plughw:CARD=...,DEV=0`). Unset or empty, or naming a card that is absent: every sound answers `no_audio`. Read by `robot/audio.py`, not the factory |
| `ROBOT_CHIRPS` | unset (off) | 3.252.G: `on` (or `1`, `true`, `yes`) plays a chirp now and then while the wheels are commanded to move; `off`, `0`, `false`, `no` or unset: none. Any other value refuses the start. Needs `ROBOT_AUDIO`: without it `/health`'s `chirps` reads `no audio` |
| `ROBOT_CHIRP_GAP_S` | `20,60` | 3.252.G: the gap between chirps, low and high, in seconds of drive time; needs 0 < low <= high - 0.5, else the start is refused |
| `ROBOT_AUDIO_PLAYER` | `aplay` | 3.252.D: the player program, called as `<player> -q -D <device> <file>`; not found on `PATH`: `no_audio` |
| `SIM_BODY_URL` | none (required with `SIM_MOTOR_BOARD=fake`) | The body program; `service/tunnel/run.sh` defaults it to `http://127.0.0.1:8002` |
| `SIM_SENSORS_URL` | none (required with `SIM_MOTOR_BOARD=fake`) | One or more sensor programs, comma-separated: the FIRST serves the 20 Hz safety bundle, the LAST full scans (ROS) and camera frames. `run.sh` defaults to `http://127.0.0.1:8003,http://127.0.0.1:8004` |

### Constants

| Constant | Value | Where | Why |
|---|---|---|---|
| `NO_SENSOR_CM` | 999.0 cm | `robot/interface.py` | Far above any `min_distance_cm`, so a photograph body is never vetoed |
| `DEPTH_COLS_DEFAULT` | 8 | `robot/interface.py` | A VL53L5CX row; the twin's strip width |
| `VERB_PERIOD_S` | 0.05 s | `robot/interface.py` | One wheel-loop period (`robot/server.py`) |
| `VERB_TURN_STEP_DEG` | 5.0 deg | `robot/interface.py` | Most a turn rotates between checks; the sim's collision sub-step |
| `CELLS_PER_SECOND_AT_FULL_SPEED` / `MOVES_PER_SECOND_AT_FULL_SPEED` | 2.0 | sim, hardware, ROS wrapper | `speed` 0-100 as a fraction of 2 moves/s; `duration` rounds to whole moves, at least one |
| `DEFAULT_CELL_M` / body.yaml `verbs.step_m` | 0.30 m | same | One move (`HardwareRobot.move_m`, `RosDriveRobot` and explore read the description since Y8; `MockRobot`'s verbs since 3.312, `verb_step_m`, at speed 100 two moves a second; `DEFAULT_CELL_M` stays the grid's cell). Every step budget is in these |
| `DEFAULT_TIMEOUT_S` | 10.0 s | `control/remote_robot.py` | Per-request timeout |
| `DEFAULT_STALL_TIMEOUT_S` | 15.0 s | `sim/teleop_robot.py` | Teleop staleness |
| `DEFAULT_STALE_S` | 0.5 s | `robot/camera_stream.py` | Newest frame older than this is not served: 3.90 criterion 2 (503 within 1.0 s), with margin |
| `DEFAULT_REOPEN_S` | 0.5 s | `robot/camera_stream.py` | Between attempts to open a camera that is not answering: criterion 2 (frames again within 3 s of a replug) |
| Hardware verb turn rate | 1.2 rad/s body | `robot/hardware_robot.py` | Same as `TURN_RATE_RAD_S` in `robot/ros_drive.py` |
| `VERB_MAX_S` | 7.0 s | `robot/interface.py` | 3.89: the most wall-clock time a verb runs before it ends `timeout`; shared by direct mode and `robot/ros_drive.py`. With the settle (0.15 s) and the reply it stays 2 s inside `RemoteRobot`'s 10 s (`tests/test_escape_creep_389.py` pins the sum) |
| `VERB_STALL_S` | 0.6 s | `robot/interface.py` | No encoder progress this long while commanded: the verb has stalled. Shared by direct mode and `robot/ros_drive.py` (3.35). `[PLACEHOLDER]` until the board's low-speed deadband is measured |
| `VERB_START_STALL_S` | 1.5 s | `robot/interface.py` | The stall window before a verb's first encoder progress, timed from its first command (3.353.H): 1.7x the largest start lag on the Rover's Wi-Fi route (0.90 s, 12-08); a board that never moves ends `stalled` here. Shared by direct mode and `robot/ros_drive.py` |
| `HEARTBEAT_MS` | 200 ms | `robot/hardware_robot.py` | Board-side deadman for a dead robot server: four wheel periods (3.216; 1500, above the watchdog, before it). Not ordered against the 1.0 s watchdog, which watches the brain |
| `FEEDBACK_STALE_S` | 0.25 s | `robot/hardware_robot.py` | No frame for this long and the wheels are not measured (3.34). Five of the board's 50 ms feedback intervals, below the 1 s watchdog, so it acts first; it watches board-to-host and the heartbeat host-to-board, so those two are not ordered (3.216) |
| `RosDriveRobot` client timeout | 2.0 s | `robot/ros_drive.py` (`timeout_s`) | Every bridge call except the stop's zeroing posts |
| `STOP_ZERO_TIMEOUT_S` | 0.5 s | `robot/ros_drive.py` | Per zeroing post after a stop; a hung bridge costs the background thread at most 1.5 s and the caller nothing |
| `STOP_HOLD_S` | 0.6 s | `robot/ros_drive.py` | `twist_mux`'s 0.25 s input timeout plus `diff_drive_controller`'s 0.25 s `cmd_vel_timeout` (they add) plus one 0.05 s plugin period = 0.55 s, with margin: how long the stopped verb's last twist can keep reaching the wheels if the zeros never arrive (see "The ROS drive stop") |
| `BRIDGE_PROBE_S`, `BRIDGE_PROBE_TIMEOUT_S` | 0.5 s, 0.5 s | `robot/ros_drive.py` | After a send marks the bridge down, how often `bridge_up()` may start a background `GET /health` probe, and how long a probe may take; the first 200 marks it up. Never on a request's path. What marks it down, and what the server does with it: [safety engineering](../safety/ENGINEERING.md), "ROS liveness" |

**Chassis constants.** Since Y8 (3.278) every chassis number is read from
`bodies/rover/body.yaml`: `HardwareRobot` per instance from the description
it is handed (`wheel_radius_m`, `counts_per_rev`, `move_m`,
`pan_limits_deg`, `tilt_limits_deg`; the track times the scrub as before),
`RosDriveRobot`'s verb step from what it wraps, and the simulator's module
numbers (`WHEEL_RADIUS_M`, `TRACK_WIDTH_M`, `ENCODER_COUNTS_PER_REV`,
`LIDAR_OFFSET_M` in `sim/mock_robot.py`) from `nominal()`; `LIDAR_RANGE_M`
is the sensor's, not the body's, and stays. Their values and
sources are not repeated here: the canonical table is
[platform engineering](../platform/ENGINEERING.md), "Parameters and
configuration". The copies are kept equal across the sim, the hardware
body, the xacro and `controllers.yaml` by `tests/test_wall_linters.py` and
`tests/test_urdf.py`.

## Procedures

**Run the conformance suite** (eight bodies: `mock`, `replay`, `teleop`,
`remote`, `halt_gate`, `hardware` over an in-test fake board,
`hardware_remote_body` over the split simulator's programs (3.36, started
by `tests/conftest.py`'s `SimPrograms`), and `ros_drive`):

```bash
.venv/bin/pytest tests/test_robot_contract.py -q
```

Expected on 2026-12-02: `208 passed, 6 skipped` (214 collected: 26 tests on each of the eight bodies, 6 run once), about two and a half minutes. The
skips are the three odometry-motion tests on replay and teleop ("backend
reports no odometry, which this suite allows"). A `hardware` fixture
failure that times out waiting for frames means the pty fake board did not
start; a `hardware_remote_body` one that times out in `_wait_for` means
`sim/body_server.py` or `sim/sensor_server.py` did not come up.

**Start the robot server on a given body:**

```bash
uvicorn robot.server:app --port 8000                                  # sim, starter house
SIM_MAP=scaled_house uvicorn robot.server:app --port 8000             # sim, 90 cm doors
ROBOT_MODE=teleop WORLD_MODE=none uvicorn robot.server:app --port 8000
# the fake board: start the body and sensor programs first (run.sh does all of this)
SIM_BODY_SHM=picar_sim_body uvicorn sim.body_server:app --port 8002 &
SIM_BODY_SHM=picar_sim_body uvicorn sim.sensor_server:app --port 8003 &
SIM_BODY_SHM=picar_sim_body uvicorn sim.sensor_server:app --port 8004 &
ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake WORLD_MODE=ros \
  SIM_BODY_URL=http://127.0.0.1:8002 \
  SIM_SENSORS_URL=http://127.0.0.1:8003,http://127.0.0.1:8004 \
  uvicorn robot.server:app --port 8000
ROBOT_MODE=hardware WORLD_MODE=none ROBOT_SERIAL=/dev/serial/by-id/<the board> \
  uvicorn robot.server:app --port 8000
```

`curl -s localhost:8000/health` reports `mode`, and `sim_map` names the
house that was built for any body standing in a sim house (the sim, and
`mode: hardware` with `SIM_MOTOR_BOARD=fake`, whose house is in the body
program); it is null otherwise. Under the fake board `WORLD_MODE=sim` is
refused too (the house is in another process; use `ros` or `none`).
`SIM_MAP`, `SIM_MOVERS`, `SIM_BOARD_FIRMWARE` and `SIM_BOARD_SILENT_S` are
read by the body program, so set them where it starts. Every simulator
variable set but empty is unset (3.273: `SIM_BODY_SHM`, `SIM_BOARD_FIRMWARE`,
the fake lidar's and `SIM_HAZARD_*` once took "" literally or crashed);
`docs/guides/ENV.md` lists them all. A body
with no sim house behind it (`mode: teleop`, or `mode: hardware` on a real
board) fails at start-up under the shipped `world.mode: sim`: the world
factory refuses a sim world for a body with no grid. Set `WORLD_MODE=none`
(see [world](../world/ENGINEERING.md)). On the car, `ROBOT_SERIAL` names a
stable device (a `/dev/serial/by-id/` path or a udev symlink), never
`/dev/ttyUSB0` by enumeration order: the board and the lidar can both
enumerate as CP210x (`HARDWARE-BOM.md` 4.2). `EACCES` from `os.open` means
the user is not in `dialout`.

**Add a sensing method to the contract:**

1. Add it to `RobotInterface` with an `unusable_*()` default. Do not make it
   abstract.
2. Override it in every body that has the sensor, and in every wrapper
   (`RemoteRobot` with the 404 rule, `RosDriveRobot`, `_HaltGate`,
   `HardwareRobot` delegating to `sensors`).
3. Add a route to `robot/server.py` (see
   [control-api](../control-api/ENGINEERING.md)).
4. Add a shape test to `tests/test_robot_contract.py`, plus a "wrapper
   reports what it wraps" test.

**Add a backend:** add a branch to `robot/factory.py`'s `_backend()`, add it
to `BACKENDS` in `tests/test_robot_contract.py` (with a fixture branch that
builds it), and run the suite. Expected: 26 more tests collected (one per
parametrized contract test) and all of them passing, or skipping only with
"backend reports no ..., which this suite allows". A failure naming a shape
key means the new body returns something the contract does not allow.

## Verification

| Test | What it pins |
|---|---|
| `tests/test_body_description.py` (45) | 3.277 (Y7): body.yaml holds today's numbers exactly; 3.278 (Y8): Y7's aliases and the copies are gone, and the two names kept for `tests/pivot_reference.py` are read by no live code; the cone width's source; the JSON round trip; env > unit file > nominal for each of the three calibration values, in the loader and at the factory's lidar yaw and `HardwareRobot.track_scrub`, the empty-value meanings kept; `PICAR_UNIT` over `hardware.unit`; a real board with no unit or no file refuses (the path named); sim, teleop and the fake board read no unit file; the server's self box and `GET /body` are the robot's description; `RemoteRobot.describe()` never guesses; the moved config keys refused by name |
| `tests/test_robot_contract.py` (214 collected) | Over eight backends (`RosDriveRobot` over a fake ROS chain joined the six in handoff 2e, `hardware_remote_body` in 3.36): return shapes, units, `stop()` idempotency, decodable pixels plus media type, depth tri-state, odometry monotonic and pivot-invariant, odometry heading 0 at start and clockwise-positive (2d), wheels/scan shapes, wrappers reporting what they wrap; 3.274: every backend states `scan_expected()` in its own class, and a blind turn is refused exactly on those expecting a scan; 3.277: every backend's `describe()` is the Rover's description (round-tripping as JSON), and a wrapper's is what it wraps |
| `tests/test_remote_robot.py` (10) | The same mission gives an identical action sequence in-process and over HTTP (and over a real socket); return shapes; a veto raises `SafetyViolation`, an unknown action `ValueError`, an unreachable server or a bad secret `RobotTransportError`; the `/depth` 404 rule (the other refusals are pinned beside their sections: `no_feedback` in `test_wheel_feedback.py`) |
| `tests/test_teleop_robot.py` (8) | Staleness, the non-blocking read, push/pull |
| `tests/test_config_and_factory.py` (33) | Mode and drive selection, env overrides, errors on an unknown mode, the world factory's refusals; a misspelled key refused by `get_robot()` and `get_world()`, a dict handed to `_backend()` checked, one loaded config taken by both factories (3.269) |
| `tests/test_ros_drive.py` (28) | The ROS wrapper's verbs, encoder closure, reads to the wrapped body; the stop: direct and under 0.1 s against a bridge that hangs, all three ROS inputs zeroed in the background, no thread pile-up over 20 stops, a stale ROS command held at zero, and the hold lifted by the next verb or by `STOP_HOLD_S`; a 4xx from the bridge does not mark it down, a 5xx or a transport error does; each driver rides its rank's `twist_mux` input (`ros_input_for()`, handoff 3a) |
| `tests/test_verb_stop_race.py` (2) | Handoff 2c: a `stop()` injected between `carry_out_verb()`'s `stop_count` check and its re-command (a body that stops itself on the third command) leaves the wheels at zero, FORWARD and LEFT; `carry_out_verb()` re-checks `stop_count` after each re-command and zeroes if it changed |
| `tests/test_startup_race.py` (4) | Handoffs 2a-2b: `HardwareRobot` before its first frame answers `awaiting_feedback: true` (a teleop body does not); `POST /wheels` then is refused `no_feedback` and vetted as usual after the first frame; the live half (skips without the stack) starts a container inside `SIM_BOARD_SILENT_S` and drives a LEFT 45 through ROS once frames arrive |
| `tests/test_blind_reverse.py` (5) | `HardwareRobot` with no sensors refuses reverse, and (3.274) turns; a body without wheels still reverses (rule in [safety engineering](../safety/ENGINEERING.md)) |
| `tests/test_wheel_feedback.py` (15) | 3.34: silence makes wheels and odometry unusable within 0.35 s; the body zeroes a standing command within 0.4 s; motion refused and stop never raising, on a dead port too; a verb losing feedback ends within 0.5 s; clean recovery; `/action` and `/wheels` answer `no_feedback`, `/health` `motor_board` describes the link, `RemoteRobot` raises; a `timeout` or `stalled` FORWARD is not executed and five end a mission `blocked` |
| `tests/test_stall_start_3353h.py` (14, `timing`) | 3.353.H: both wall-clock paths (`carry_out_verb()`, `RosDriveRobot._run()`): a board that never moves ends `stalled` at `VERB_START_STALL_S` (-0.05/+0.2 s), wheels zeroed; a start 1.0 s late completes; a verb that moved and then snagged keeps `VERB_STALL_S` from its last progress; a plan's `start_stall_s` keeps the short window (the settle); a blip the wrong way does not end the start window; late starts reversing and turning either way complete (the signed way); a wrong-way blip in direct mode and on a ROS reverse keeps the 1.5 s window |
| `tests/test_sim_stall_windows_3402.py` (8) | 3.402.B: a plan without `sim_stall_windows` still ends at once on a step that moved nothing; with it a body that never moves ends `stalled` ("it never started") between `VERB_START_STALL_S` and one period more of simulated time, wheels zeroed; a start 0.3 s late completes (straight and turn); a turn starting 0.1 s inside the window still completes; one that moves and stops dead ends `VERB_STALL_S` after its last progress; a vet that shrinks every step still ends `stalled`, not `timeout`; a long verb ends `timeout` at `VERB_MAX_S` of simulated time |
| `tests/test_stall_and_scrub.py` (11) | 3.35: a snagged wall-clock verb ends `stalled` within `VERB_STALL_S` + 0.2 s; a pivot blocked by furniture on the fake board ends `stalled` (was `timeout`); clear fake-board verbs complete; one stall constant; the scrub sizes pivots, scales heading and is published; the fake board ignores `TRACK_SCRUB`, a real board reads it |
| `tests/test_escape_creep_389.py` (16) | 3.89: a creep FORWARD from the 20 cm bar through the ROS chain with nav2's collision_monitor slowdown modelled answers within `VERB_MAX_S` + 0.5 s (it took 11.7 s before 3.89, past `RemoteRobot`'s 10 s), says `stopped_short: "timeout"`, and a second reaches the 3 cm line; a REVERSE creep is not cut; a slow wall-clock verb in direct mode ends `timeout` at the cap; a ROS verb that runs out its own deadline carries no `stopped_short`; the escape's creep pieces, only after the cap's cut and with room past the line (policy engineering spec) |
| `tests/test_chirps_3252.py` (18) | 3.252.G: the bundled chirps are what the script writes, an edited file is found; the settings default off and refuse what they cannot read, also at the start; nothing is due while parked and drive time carries over a park; a chirp that meets a sound is skipped; a 30-minute drive on a fake clock, three seeds: chirps only while moving, gaps in [20, 60] s (G1); through the server, chirps while `/wheels` holds a command and none after the stop; a poll that raises does not end the loop; DS2's run with chirps and sounds, no late tick and no overlap (G2, `timing`); a due chirp never cuts a sound short; off by default with no loop running, and no speakers said in `/health` (G3) |
| `tests/test_lights_audio_3252.py` (58) | 3.252.D: a light the board never answers is dropped after two tries and the speeds go (0 of 60 refused; 55 before), a route that dies after an answer reads stale under lights, a dead route stays stale after its only light is dropped, a route used only for lights recovers after a drop, no speed repeat goes on a dead route after a drop, the newest light dropped reads not sent (also when a full set-up queue pushes it out) and an older one dropped behind it does not, `pulse` needs no kernel card, a named sound device that is absent answers `no_audio` and the server stays healthy (the second-opinion review); a flood of 100 lights on the web route leaves one queued and drops no set-up (the review); a failed light never lands after a newer one, a stream of lights starves no speed, the start switches lit lamps off, a hung player is killed (the Thermos pass); a dead route still reads stale under a light stream, a player that outlives its kill is given up on (the second review; its 1.2 s bar on the status calls `timing`, 3.437); `T:132` exactly on the fake board's line and its web route, in process and through `POST /lights`; out of range, non-integers, a bool, a missing or an extra key refused 422 and nothing sent (DL1); a stop after a light reaches the board first in 50 of 50 queued trials, and a light already on the wire holds a stop under 150 ms (DL2, the 150 ms bar `timing`, 3.437); the shutdown sends `IO4` 0 `IO5` 0 after the wheels' stop on both routes and in the sim, and a light that raises still closes the body (DL3); a board reboot gets the lights again; `POST /sound` under 50 ms with the fake player sounding (`timing`, 3.437), `busy` beside it, `no_audio` with no device or no player and the server healthy by `control/health.py` (DS1); the wheel loop's late ticks with a sound playing (DS2, `timing`) |
| `tests/test_health_sim_map.py` (4) | `/health` `sim_map` names the house the factory built, including `mode: hardware` with the fake board |
| `tests/test_fake_esp32.py`, `tests/test_ros_driver_board.py` | The hardware body against the fake board (detail in [motor-board](../motor-board/ENGINEERING.md)) |
| `tests/test_sim_body_process.py` | 3.36's split simulator: the robot server's process imports no simulator module, the factory refuses an in-process fake board, sensors follow the body and furniture moves reach both programs, the physics program dying stops the wheels, a dead sensor program blinds the vet within the stale bound, the vet never touches the network, and the safety stream and heavy reads land on different programs |
| `tests/test_continuous_pose.py` | The sim's wheel kinematics; a straight line independent of the track width |
| `tests/test_brain_server.py` | The brain imports no backend (a subprocess `sys.modules` check) |
| `tests/test_wall_linters.py` | Chassis constants and the lidar offset agree across the ROS wall; since Y7 the project's side is `bodies/rover/body.yaml`, and a body.yaml planted 1 mm off fails its entry |

Change checklist: the contract suite passes for all eight bodies. A new field
is added to the remote body and every wrapper. No body returns a number it
did not measure.

## Known gaps

- **The camera driver has met one real camera, not the Rover's cameras.**
  `robot/camera_stream.py` (3.90 A) is measured on a fake source; on the
  Rover a USB camera on `/dev/video0` passed 3.140 L0.8's stale-frame check
  (620 s, 6,154 reads, 0 stale served, age p90 45.28 ms, 2026-11-09). The
  OAK-D is not a V4L device and was not judged; the CPU cost and the MJPEG
  pass-through wait for 3.90 C. `ROBOT_CAMERA` unset
  leaves the frame as before.
- **The depth driver is measured on the board, not judged in motion**
  (3.222). On the board, no motion (C, 2026-11-29): the dropout (K5), the
  cost on the Jetson (K6) and the age at the vet (K7) met, the blind range
  (K4) recorded. The false-veto rate and stops on low things (D, K1-K3)
  are not run: on polished hardwood the stereo returns no depth over most
  of the near floor, so the drop guard refused every forward move
  (`ROBOT_DEPTH_DROP=off` for attended runs, amendment 8; `evidence`,
  3.249). Its tolerances are guesses until K2. Two open questions from review:
  the intrinsics are the right camera's calibrated ones, which C checks
  against the floor plane (rectified ones may differ by pixels); and a
  frame is folded at the pose NOW, so a turn during its 0.1-0.5 s age
  misplaces its bearings (the lidar has `turn_since_scan()`; the depth has
  no such correction yet, `robot/drop_guard.py` is unchanged).
  `HardwareRobot` without `sensors`
  answers 0.0 for `get_distance()`. What the car may then do is the
  lidar-less driving rule in [safety engineering](../safety/ENGINEERING.md)
  ("Driving without a lidar"); since 3.274 it says `scan_expected()` True
  whatever its drivers, so with no running lidar driver it cannot turn,
  the D-pad included. The lidar has its driver
  (`robot/lidar_ld19.py`, 3.42) and the camera its stream (3.90 A).
- **Wheel slip is not modelled**: sim encoders count what the body
  achieved (`PLAN-ros-alignment.md` section 4), except 3.263's opt-in
  (`SIM_SLIP_LOW=1`): a translation held by a low cell counts the
  commanded travel.
- **The Rover's pan-tilt angle is not read.** The sim's pan steps within
  +/-90 deg (`look_step()`, 3.220.B) and its depth grid swings with it
  (`pan_deg`); the fake board's gimbal reports a measured angle that
  frames carry (3.220). The real board never reads its servos (under module
  type 2 every frame reads servo position 0 and its loop slows to ~219 ms,
  3.223), so `ROBOT_GIMBAL` stays off there: its
  looks are the `sensors'` (with none, `{"action", "pan": None, "sent": False, "reason"}`, 3.293.B) and the camera is at
  most pointed once, open loop (`ROBOT_CAMERA_TILT_DEG`, 3.239).
- **Two placeholders the car must replace** (3.35). `VERB_STALL_S` (0.6 s,
  `robot/interface.py`; 1.5 s before the first progress since 3.353.H)
  ends a verb with no encoder progress while
  commanded -- on the wall clock (`carry_out_verb()`, and
  `RosDriveRobot._run()`, which shares it); the board's low-speed deadband,
  which decides whether a slow pivot or settle pass can stick that long, is
  unmeasured. `track_scrub` (1.0) is skid steer's effective/geometric
  track; nothing is corrected until the Rover's effective track is measured.
- **`RemoteRobot` does not override `set_wheel_velocity()`**, so the brain
  cannot send a standing command over HTTP. Nothing needs it today.
