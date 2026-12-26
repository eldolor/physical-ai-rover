---
kind: engineering
domain: platform
status: current
verified: 2026-10-04
parent: docs/platform/ARCHITECTURE.md
---

# Platform -- engineering

How the hardware is specified, described in code and brought up today. The
what and the why are in the [architecture spec](../../platform/ARCHITECTURE.md).
This document is true only until the hardware or its description changes.

**Much of this is PLANNED.** On 2026-10-06 the Jetson is in hand, brought
up and kept: `PLAN-ros-alignment.md` 3.33's criteria are met on the board
(both risks, the suite, G4, headroom). The Rover is in hand (the user,
2026-11-21). Every item below is tagged:

- **[built]** exists in the repo and is tested;
- **[in hand]** the part has arrived;
- **[planned]** decided and not done;
- **[unmeasured]** a vendor or CAD number not yet checked on the car;
- **[V]** verified against a primary source (a datasheet, a devkit spec, or
  the vendor's own written answer), but not measured by us;
- **[I]** inferred or estimated (a worked budget, an assumption from
  geometry); treat it as a planning number only;
- **[U]** unverified: reported by a third-party search and not re-checked
  (`JETSON-BOM.md` marks these the same way).

The chassis geometry table also carries the robot description's own tags:
**[BOM]** (a product-page or firmware value), **[CAD]** (Waveshare's
CAD-derived URDF) and **[PLACEHOLDER]** (no source yet).

The motor board's serial protocol, firmware fork and serial backend are
specified by the motor-board domain (docs/engineering/motor-board/ENGINEERING.md).

## Implementation

**Hardware inventory:**

| Item | Part | Status | Source of record |
|---|---|---|---|
| Compute | NVIDIA Jetson Orin Nano Super Developer Kit, 945-13766-0000-000, $399 (Amazon, ordered 2026-09-27) | [in hand] since 2026-09-30; opened 2026-10-02, KEPT 2026-10-05 (the return window no longer applies). JetPack 6.2.1 (L4T R36.4.4, UEFI 36.4.4), at 15 W | `JETSON-BOM.md` section 1, `CLAUDE.md` section 3b |
| Chassis kit | Waveshare UGV Rover PT Jetson Orin ROS2 Kit Acce, SKU 29227, ~$730 delivered (Amazon) | [in hand] ordered 2026-09-30 (expected Oct 19 - Nov 11 when ordered), in hand (the user, 2026-11-21), 30-day return (closes 2026-12-08; this unit's board is to be replaced, below). Bought on Amazon rather than from Waveshare direct, whose returns were reported as 15 days, shipped to China [U] (`JETSON-BOM.md` 9.7, a search not re-checked): too short for the on-arrival checks | `JETSON-BOM.md` 9.1, 9.7 |
| Motor board | Waveshare "ROS Driver for Robots" (ESP32, closed loop), firmware `ugv_base_ros` | [in hand]; seen on the bench (3.140, 2026-11-09): on `/dev/ttyTHS1` at 115200 it sends the `T:1001` feed (119 frames in 6 s; 1,192 in 60 s, every stock field present, p50 period 49.98 ms). Its UART receive acts on nothing the Jetson sends, on either route: no reply to `T:602` or `T:900` over `ttyTHS1` or the USB-C port, and a byte test (3.140, 2026-11-24) ruled the board's RX defective; the ESP32 does obey over Wi-Fi, so commands go that way (3.217, `ROBOT_COMMAND_URL`) and the same kit is to replace this unit by 2026-12-08. It read `mainType` 3 ("UGV Beast Null"); it is set to 2 since 2026-11-23 (3.140). L0.5 is not met; wheels have been driven over Wi-Fi since 2026-11-26 (3.140) | `JETSON-BOM.md` 9.3, motor-board domain, 3.140 status notes, 3.217 |
| Lidar | D500 (LDROBOT STL-19P), 360 degrees, 12 m, 10 Hz | [in hand]; seen on the bench (3.140, 2026-11-08 to 11-10): `/dev/ttyACM0` (CH343 `1a86:55d3`, through the driver board's USB hub) at 230400 baud, 12,483 packets in 30 s with 0 CRC failures at 9.903 Hz. On 2026-11-26 (3.140 L0.6, through `robot/lidar_ld19.py`) the D500 came through the board's left USB-C as `/dev/ttyACM1`: 0 CRC failures in 12,530 packets, 9.90 Hz, a taped wall 182.5 cm against 182.9, a bottle dead ahead at +1.0 deg (bar 0 +/- 2). L0.6 is met in the log | `PLAN-ros-alignment.md` 3.21, 3.140 |
| Depth camera | Luxonis OAK-D Lite (passive stereo) | [in hand]; it enumerates on USB (`03e7:2485`) but is not a V4L device, so the camera check could not judge it; its depth has been read on the car by `robot/oakd_depth.py` (`ROBOT_DEPTH=oakd`; 3.222 C, 2026-11-29: 15 fps), and 3.249.B1 (drop zones from it) FAILED on every bar on 2026-11-30 | 3.21, 3.26, 3.222, 3.249, 3.140 |
| Pan-tilt camera | the kit's pan-tilt module | [in hand]; the servos obey `T:133` (3.220 criterion 6, 2026-11-26) but the board never reads their positions back (3.223), so `ROBOT_GIMBAL` stays off. A USB camera on `/dev/video0` passed L0.8's stale-frame check (6,154 reads, 0 stale, age p90 45.28 ms); the notes do not say it is the pan-tilt module's | 3.26, 3.220, 3.223, 3.140 |
| IMU | ICM-20948 on the motor board | [in hand]; its raw axes ride in every `T:1001` frame and `robot/attitude.py` reads them for the tilt guard (3.247); not checked against a measured tilt on the car (3.247.B) | 3.21, 3.26, 3.247 |
| Jetson battery | e.g. Wheeltec E351S 3S 5100 mAh plus a fused 5.5 x 2.1 to 5.5 x 2.5 mm cable, ~$100-110 | [planned] CONDITIONAL on the arrival stress test | `JETSON-BOM.md` 9.5 |
| microSD | 128 GB A2 | [in hand]; the first boot device, the fallback since 2026-10-05 | `tools/jetson/README.md` |
| NVMe | SanDisk Optimus 5100 500 GB, M.2 2280 | [in hand]; the boot device since 2026-10-05 | `JETSON-BOM.md` 9.1 |

**Files in the repo that describe or serve the platform:**

| File | What it does |
|---|---|
| `tools/jetson/README.md` | The bring-up procedure for 3.33, with every command. **Canonical**: Procedures below links to it and adds only expected outputs and pass rules |
| `tools/jetson/setup.sh` | Run on the Jetson: reads the L4T release and takes one of two paths, or stops. On R36 (JetPack 6.x): the Python 3.10 venv, the Jetson AI Lab CUDA torch, `numpy<2` (that torch wheel is built against NumPy 1.x) [built, run on the board 2026-10-04]. On 39.2.1 (JetPack 7.2.1, 3.385.C): first pins apt with `tools/jetson/apt/picar-jetpack-7.2.1.pref`, because NVIDIA serves 7.2.2 and its TensorRT 11 from the same suite; then a Python 3.12 venv, upstream `cu132` torch, and ultralytics, open_clip and transformers at the versions the 6.2.1 board ran, and ultralytics' `clip` tokenizer [built, run on the board 2026-12-17]. Both print the power mode, install the project requirements pinned against torch, run the shipped pipeline once and ASSERT that it ran (not `unavailable`) with both the detector and CLIP on `cuda` |
| `tools/jetson/bench_perception.py` | Times the shipped perception pipeline per frame, split into GPU and CPU work [built] |
| `tools/jetson/bench_frames.json` | The 60 pinned frames (+3 warm-up) from 20 walks and 7 targets, so laptop and board time the same frames |
| `service/slam/src/picar_description/urdf/picar.urdf.xacro` | The robot description. Every dimension sits in one block, tagged `[BOM]`, `[CAD]` or `[PLACEHOLDER]` |
| `service/slam/src/picar_bringup/config/controllers.yaml` | `diff_drive_controller`'s wheel radius and separation |
| `bodies/rover/body.yaml` | 3.277 (Y7): the Rover's description, the project's one source of the chassis constants below (footprint, lidar mount, wheel radius, track, pulses per rev, speed cap, verb step, gimbal limits), loaded by `robot/body.py` ([body](../body/ENGINEERING.md)); `bodies/rover/calibration/<unit>.yaml` holds a unit's measurements |
| `robot/safety_geometry.py` (re-exported by `robot/safety.py`, 3.438) | `Geometry` (3.278, Y8): the footprint, lidar offset, cone width, chassis cap and verb step of the controller's own robot (`describe()`; in the brain, `GET /body`), and the margins the chassis is vetted with (safety domain). Y7's aliases are gone; `FOOTPRINT_LENGTH_M` / `FOOTPRINT_WIDTH_M` stay for the frozen `tests/pivot_reference.py` alone, read by no live code |
| `sim/mock_robot.py`, `robot/hardware_robot.py` | The same chassis constants in the simulator and in the serial backend (`hardware_robot.py`'s read from body.yaml since Y7; the simulator's move to it in Y8) |

## Interfaces

Physical and host-side interfaces. The board and lidar device names were seen on the Rover (3.140, 2026-11-09); the rest are expected.

| Interface | Value | Status |
|---|---|---|
| Jetson power input | Barrel 5.5 x 2.5 mm, 9-20 V | [V] devkit spec |
| Rover supply to Jetson | DC5525 lead from the kit's UPS board | [unmeasured] |
| Motor board serial | Which device, how it is named (a udev symlink, never enumeration order) and `ROBOT_SERIAL` are owned by the motor-board spec (docs/engineering/motor-board/ENGINEERING.md). The route is `/dev/ttyTHS1` at 115200 (the feed was heard, 3.140 2026-11-09); the name is `/dev/picar-board` | [in hand]; the Jetson hears the board, the board does not act on what the Jetson sends (3.140); commands go over its Wi-Fi web route instead while `ROBOT_COMMAND_URL` is set, feedback still on serial (3.217) |
| Lidar serial | LD19 protocol at 230400 baud (`robot/lidar_ld19.py` `BAUD`), read by the robot process. Opened by `ROBOT_LIDAR` (or `hardware.lidar_port`; `robot/factory.py`): a udev symlink, `/dev/picar-lidar` (3.140, 2026-11-09), never by enumeration order such as `ttyACM0`, the same rule as the motor board's | [built], run on a fake lidar (`sim/fake_lidar.py`) and on the real D500 (3.140 L0.6, 2026-11-26: 0 of 12,530 packets failed CRC, 9.90 Hz); 3.42's own file does not record its criterion 7 |
| Serial permissions | Service user in `dialout`; udev rules for stable names (the motor board's in motor-board ENG §Procedures, docs/engineering/motor-board/ENGINEERING.md; B5 in operations) | [built] on the Rover 2026-11-09 (3.140): `/etc/udev/rules.d/99-picar-rover.rules` gives `/dev/picar-board` -> `ttyTHS1` and `/dev/picar-lidar` -> the lidar's CH343 by serial (`ttyACM0`, then `ttyACM1` since the 2026-11-26 route; 3.140), and `picar` is in `dialout`; the three-reboot check is not done (one reboot held). Service user and B5 units still [planned] |
| SSH | `Host picar-jetson`, user `picar`, key `~/.ssh/id_ed25519_jetson`. `picar-jetson.local` does not resolve from the Mac on this network, so the entry points at the board's LAN address (a DHCP reservation is still to make, 3.33) | [built] on the Mac |
| Code delivery | The Mac pushes over SSH to a non-bare repo on the board (`receive.denyCurrentBranch updateInstead`, a `jetson` remote on the Mac). No GitHub credentials on the robot. One-time setup and the push command: `tools/jetson/README.md` section 2 | [built], used for 3.33 |
| Power mode | `sudo nvpmodel -q` / `sudo nvpmodel -m <id>`; ids from `/etc/nvpmodel.conf`. On this board 15 W is id 0; it shipped in 25 W (id 1) | [built], set to 15 W 2026-10-04 |

**Bench output** (`tools/jetson/bench_perception.py`). Per frame (`rows` in
the `--out` JSON): `total_ms`, `model_ms`, `handling_ms`, `det_pre_ms`,
`det_infer_ms`, `det_post_ms`, `clip_gpu_ms`, `clip_cpu_ms`,
`clip_score_ms`, `clip_ms_per_crop` (null with no crops), `crops`,
`status`, `frame`. `model_ms` is `det_infer_ms + clip_gpu_ms`, the two
networks' own compute; `handling_ms` is the rest of `total_ms`. On the
Jetson both networks run on CUDA, so model is the GPU's share and handling
the CPU's; on a Mac the detector runs on the CPU by default, so read the
devices, not the names. The summary carries `detector_device`,
`clip_device`, `frames`, `warmup`, `frames_with_crops`, `frames_unavailable`, `median` and `p90`
of every key, `budget_ms` and `within_budget` (median `total_ms` against
the budget).

## Parameters and configuration

**Chassis and mounting geometry** (`base_link` at the rotation centre,
0.040 m above the floor; x forward). **This table is the canonical home of
the chassis' physical constants.** Other specs (body, motor-board, ros,
simulator, safety, policy) link here rather than restate values; the
safety spec owns the margins the chassis is vetted with.

**Where the copies live in code, and what holds each one equal:**

| Fact | Copies | Pinned by |
|---|---|---|
| Wheel radius | xacro `wheel_radius`, `controllers.yaml`, `sim/mock_robot.py` `WHEEL_RADIUS_M`, `bodies/rover/body.yaml` `drive.diff.wheel_radius_m` (read per board by `robot/hardware_robot.py` `wheel_radius_m` since Y8), `sim/fake_esp32.py` `MAIN_TYPES[2]` (as the diameter) | `tests/test_wall_linters.py` (xacro, `controllers.yaml`, the sim and `body.yaml`; not the fake board); `tests/test_urdf.py` (xacro, yaml, sim only); `tests/test_ros_driver_board.py` (the fake board's diameter against the sim); `tests/test_body_description.py` (`body.yaml` against 0.040) |
| Wheel separation | the same four, plus `MAIN_TYPES[2]`'s track | as above |
| Encoder pulses per rev | `sim/mock_robot.py` `ENCODER_COUNTS_PER_REV`, `bodies/rover/body.yaml` `counts_per_rev` (read per board by `robot/hardware_robot.py` `counts_per_rev` since Y8), `MAIN_TYPES[2]` | `tests/test_ros_driver_board.py` (criterion 2: the sim, the description and `MAIN_TYPES[2]`); `tests/test_body_description.py` (`body.yaml` against 660); `tests/test_continuous_pose.py` (the sim's state against its constant) |
| Footprint | `bodies/rover/body.yaml` `footprint` (read per robot through `describe()` since Y8: `robot/safety_geometry.py` `Geometry`, `robot/stairs_guard.py`, `sim/grid_world.py` `OUTLINE_*`, the brain over `GET /body`), the xacro body, and three copies in `nav2.yaml`: the local costmap's and the global costmap's `footprint`, and `collision_monitor`'s `FootprintApproach` points | `tests/test_wall_linters.py` |
| Lidar offset | xacro `laser_x`, `bodies/rover/body.yaml` lidar `mount.x_m` (read per robot since Y8: `robot/safety_geometry.py` `Geometry.lidar_x_m`, `sim/mock_robot.py` `LIDAR_OFFSET_M` for the scan origin, the brain's arrival, hazards and inventory over `GET /body`) | `tests/test_cad_geometry.py`, `tests/test_wall_linters.py` |
| Lidar range | `sim/mock_robot.py` `LIDAR_RANGE_M`, `slam.yaml` `max_laser_range` | `tests/test_wall_linters.py` |

The two YAML files are `service/slam/src/picar_bringup/config/nav2.yaml`
and `slam.yaml` beside it.

| Constant | Value | Tag | Where read | Why / source |
|---|---|---|---|---|
| `wheel_radius` / `WHEEL_RADIUS_M` | 0.040 m | [BOM] | xacro, `controllers.yaml`, `sim/mock_robot.py`, `robot/hardware_robot.py`, `sim/fake_esp32.py` (diameter) | 80 mm tyres; firmware mainType 2 `WHEEL_D`. One number (copies table above) |
| `wheel_separation` / `TRACK_WIDTH_M` | 0.172 m | [BOM] | same five | Firmware `TRACK_WIDTH`. CAD's wheel centres are 0.1745 m apart (1.5%); the effective skid-steer track is measured on the car |
| `wheel_separation_multiplier` | 1.0 (set explicitly; the launch file overrides it from `TRACK_SCRUB`) | [PLACEHOLDER] | `controllers.yaml` | 3.35, R8: set from a measured pivot on the car |
| Encoder pulses per wheel rev (`ENCODER_COUNTS_PER_REV`, body.yaml `counts_per_rev`) | 660 | [V] Waveshare support | `sim/mock_robot.py`, `bodies/rover/body.yaml` (read per board by `robot/hardware_robot.py`), `sim/fake_esp32.py` | Two channels, left and right (3.25). Pins: the copies table above |
| `body_length` x `body_width` / body.yaml `footprint` | 0.253 x 0.231 m | [BOM] | xacro; `bodies/rover/body.yaml` (read through `robot/body.py`) | Product page |
| Corner radius from the rotation centre | 17.1 cm | derived | not a constant; follows from the footprint | What a pivot sweeps; the old 2WD chassis was 15.1 cm (3.19, 3.21) |
| `Geometry.lidar_to_rear_bumper_cm` | 16.65 cm | derived | `robot/safety_geometry.py` | Half the length plus the lidar offset: how far astern the body reaches from the scan origin |
| Wheelbase (driven wheels) | 0.171 m | [CAD] | not in the xacro | Rotation centre assumed at its middle [I] |
| `laser_x` / body.yaml lidar `mount.x_m` | 0.040 m | [CAD] | xacro, `bodies/rover/body.yaml` (safety's `Geometry`, the sim's scan origin) | One number (`tests/test_cad_geometry.py`, wall-linter registry) |
| `laser_z` | 0.080 m (0.120 m off the floor) | [CAD] | xacro | The lidar's scan plane. Anything lower is invisible to it |
| Lidar range (`LIDAR_RANGE_M`) | 12.0 m | [V] datasheet | `sim/mock_robot.py`, `slam.yaml` `max_laser_range` | D500 rated range; the sim's scan and SLAM use it |
| Lidar mounting yaw | +90 deg in the URDF (zero faces left); -90 deg in the body's clockwise-positive frame, the value the code uses | [CAD] | not in the xacro or the sim; body.yaml's lidar `mount.yaw_deg` (-90.0, nominal; `robot/lidar_mount.py` `LIDAR_YAW_DEG`), a unit's calibration file or `LIDAR_YAW_DEG` overriding it (Y7), applied in the driver | Checked on the real unit: a bottle on a measured centre line read +1.0 deg (bar 0 +/- 2), 3.140 L0.6, 2026-11-26. The xacro's comment on `laser_x` says it is not modelled there |
| `pan_x` / `pan_z` | -0.009 m / 0.128 m (0.168 m off the floor) | [CAD] | xacro | Pan axis almost over the rotation centre, which is why R3 criterion 4 now passes (1.89 deg at 1 m, was 4.59) |
| `camera_x` / `camera_up` | 0.048 m / 0.042 m (lens 0.210 m off the floor) | [CAD] | xacro | About double the Stage 0 rig height of 10-13 cm |
| `camera_pitch` | 0.2618 rad (15 deg down) | [PLACEHOLDER] | xacro | The mount's tilt is unmeasured |
| `pan_limit` | 1.5708 rad (+/-90 deg) | [PLACEHOLDER] | xacro | Cable reach, not servo range |
| `deck_height` | 0.040 m | [PLACEHOLDER] | xacro | Estimate |
| Depth camera (`3d_camera_link`) | x +0.065 m, 0.102 m off the floor, level | [CAD] | not in the xacro | Waveshare URDF (3.26) |

**Power** (worked budget at peak, `GUIDE-robot-base.md` section 6, [I]
unless tagged):

| Load or limit | Value |
|---|---|
| Jetson at 15 W / 25 W from an 11 V pack | ~1.4 A / ~2.3 A |
| Four drive motors at full effort | up to ~20 W (`GUIDE-robot-base.md`; `JETSON-BOM.md` 9.5 uses ~15 W peak. The two have not been reconciled; the arrival stress test measures it) |
| D500 lidar / OAK-D Lite / pan-tilt servos | ~1.5 W / ~3-5 W / a few W |
| Peak total at 25 W | ~50-55 W, ~5 A at 11 V |
| Typical total at 15 W, all loads | ~40 W, ~3.6 A (`PI-VS-JETSON.md`) |
| Rover UPS board continuous output | "up to 5 A"; overcurrent trip ~7.5-12.5 A [V Waveshare] |
| 3S pack | 12.6 V full, ~11.1 V nominal, ~9 V empty; Jetson floor 9 V |
| 18650 cells in the Rover holder | 4C or better [V Waveshare] |

**Performance budgets and pins:**

| Parameter | Value | Where | Why |
|---|---|---|---|
| Power mode | 15 W | `nvpmodel` | User, 2026-10-01. NVIDIA rates ~40 TOPS at 15 W against ~67 at 25 W, but 25 W caps the CPU lower (1.344 against 1.498 GHz) and bought perception nothing on the board (3.33) |
| Perception budget | 250 ms a frame (4 Hz) at 15 W | 3.33 criterion 3 | Confirmed by the user 2026-10-02. Measured on the board 2026-10-04: median 60.6 ms, p90 109.9 ms (GPU 44.4, CPU handling 18.6) |
| Safety-loop headroom | 0 late ticks at 20 Hz over a 10-minute nav2 run | 3.33 criterion 6, `/health` `wheel_loop` | Safety must not depend on load. Met (3.33): 0 late in 14,289 moving ticks |
| Free memory under full load | at least 1 GB (3.33 criterion 6); the standing floor is 0.5 GB with the local VLM killed first (the user, 2026-10-14, 3.78) | 3.33 criterion 6 | Met with 3.37: MemAvailable min 4253 MB; max 52 C, no throttling |
| JetPack | 7.2.1 (L4T 39.2.1, Ubuntu 24.04) since 3.385.F, never 7.2.2. The way back: 6.2.1 (L4T R36, Ubuntu 22.04) | `tools/jetson/setup.sh` checks `R36` or `39.2.1` | Matches the Jazzy container; 7.2.2 ships TensorRT 11, which Edge-LLM does not support on Orin |
| Devkit firmware | UEFI 36.0 or newer | `HARDWARE-BOM.md` 5.1 | Older cannot boot JetPack 6 |
| Python on the board | 3.10 (JetPack 6); 3.12 (JetPack 7.2.1) | `tools/jetson/setup.sh` | NVIDIA's JetPack 6 CUDA torch exists only for cp310; 3.12 is Ubuntu 24.04's |
| torch / torchvision | 2.8.0 / 0.23.0 from `pypi.jetson-ai-lab.io/jp6/cu126`, plus `libcusolver-12-6`. On JetPack 7.2.1: 2.12.0 / 0.27.0 from `download.pytorch.org/whl/cu132` | `tools/jetson/setup.sh` | A plain `pip install torch` gets a CPU build on aarch64; PyPI's cu126 wheels fail with "no kernel image is available" |
| First-run weights | `yoloe-11s-seg.pt` 28 MB, `mobileclip_blt.ts` 572 MB, plus CLIP | downloaded into the working directory | Gitignored |

## Procedures

**Bring-up before the Rover** (3.33). The canonical procedure, with every
command, is `tools/jetson/README.md`; it is not copied here, because a copy
had already dropped its one-time git setup. Each step is a stop point: a
failure is recorded and decided on, never worked around. What each step
must show:

1. **Image** (README section 0): the JetPack 6.2.1 SD image, written with
   balenaEtcher, with Etcher's verify finished. NVIDIA publishes no
   checksum, so the verify is the check.
2. **First boot** (section 1), on the stock 19 V adapter: UEFI 36.0 or
   newer at the Esc menu. Below 36.0, stop and take NVIDIA's JetPack 6
   update path on the stock adapter. User `picar`, hostname
   `picar-jetson`, and `ssh picar-jetson` logs in without a password.
3. **Code** (section 2): the one-time setup on BOTH sides first (a non-bare
   repo on the board with `receive.denyCurrentBranch updateInstead`, and a
   `jetson` remote on the Mac), then the push and checkout. Without the
   one-time setup the push has nowhere to go. Then `recordings/` by rsync
   (about 450 MB).
4. **Setup** (section 3, `tools/jetson/setup.sh`). Expected: `torch 2.8.0
   on <GPU name> -- OK` (2.12.0+cu132 on JetPack 7.2.1), then `detector crops:yoloe-11s-seg.pt on cuda |
   CLIP on cuda` (it runs the pipeline once on a blank frame, because the
   detector picks its device on its first run). Failure signatures:
   `STOP: expected L4T R36 (JetPack 6.x) or 39.2.1 (JetPack 7.2.1)`,
   `torch.cuda.is_available() is False`, `a requirement replaced torch with
   a CPU build`, `CLIP is not on cuda`, `the detector ran on <device>, not
   cuda`.
5. **Latency** at 15 W (`sudo nvpmodel -m <id>`, record `nvpmodel -q`),
   then at 25 W (MAXN SUPER only on the stock adapter), with
   `python -m tools.jetson.bench_perception --recordings recordings --out
   bench-<mode>.json` from the repo root (`--recordings` is required; run it
   as a module, as the README does). Expected:
   a header line naming host, Python, torch and the CUDA device; `devices:
   detector cuda, CLIP cuda` (anything else fails risk 1, whatever setup
   said); one median / p90 line per key; then `budget 250 ms: WITHIN` or
   `OVER`. The first run downloads about 600 MB of weights.
6. **Suite**: `pytest tests/ -q` from `.venv`, with Chromium installed for
   Playwright first. Without the `playwright` package the UI tests skip (`importorskip`). With the package but no browser binary, `tests/test_ui.py`'s `browser` fixture calls `chromium.launch()` with no handler, so by the code they ERROR; not verified by a run here (the image has Chromium).
7. **G4**: the live chain and nav suites, 5 runs in a row, against the
   fake motor board. The commands are below this list. **A skip is not a
   pass**: a run counts only if pytest's summary reads `18 passed` with 0
   skipped and 0 failed (`pytest --collect-only -q` on the two files
   collects 18 tests: 13 chain, 5 nav). A run with any skip or failure is
   not one of the five; find why and start the count again.
8. **Headroom**: everything at once for 10 minutes, watching `/health`'s
   `wheel_loop` (0 late ticks at the 20 Hz loop), free memory (at least
   1 GB for 3.33; 0.5 GB since 3.78, the local VLM killed first) and `tegrastats` (no throttling).

**G4, the full command set** (on the board, from the repo root). Each
omission below forces a skip or a failure, which is why none is optional:

| Requirement | Without it |
|---|---|
| A brain on :8001 under `ROUTE_PREFIX=/brain` (`service/tunnel/run.sh` starts one) | `test_a_dpad_tap_pauses_a_mission_under_drive_ros_and_stop_ends_it` skips "no brain server" (`tests/test_ros_chain_live.py` reads `PICAR_BRAIN_URL`, default `:8001/brain`) |
| `SIM_BOARD_FIRMWARE=fork` for the robot server | The fake board speaks the stock firmware, whose odometers are whole centimetres: a ROS turn closes on encoders up to ~4-6 deg from the truth and `test_a_verb_through_ros_means_what_it_meant` fails about one run in three (3.33; a 2026-11-01 re-measurement: 11 of 48 turns off by more than 2 deg on stock, 0 of 48 on the fork, median 0.17 deg, `docs/evaluations/BOARD-BENCH.md` (`firmware-turns/`); the "max 0.55 deg" once quoted here is in no record and is dropped). G4 is judged on the fork, the firmware the Rover will be flashed with |
| `SIM_MAP=scaled_house` for the robot server **and** in pytest's own environment | The server's `/health` `sim_map` gates both suites; `tests/test_nav_live.py` also checks `tests/demo_nav_goals.py`'s `HOUSE`, which that module reads from pytest's `SIM_MAP` |
| The container started after the robot server (waiting for `GET /wheels` to report `usable: true` is optional since handoff 2a) | Before 2a, a container that activated before the fake board's first frame lost its wheel plugin for good; now the plugin waits (`service/slam/README.md` section 3) |
| The container named `picar-ros` | `test_killing_the_container_stops_the_wheels_on_the_robots_own_watchdog` runs `docker kill -s KILL picar-ros` with `check=True` and FAILS (`PICAR_ROS_CONTAINER` overrides the name). The user running pytest must be able to run `docker` without sudo |
| The secret in pytest's environment (`LOCAL_SECRET` or `APP_SHARED_SECRET`) | The chain suite skips "the robot server wants a secret" |
| A fresh server and a fresh container for each run | The nav suite's mapping lap is a script from the house's start pose, and SLAM keeps its map for the container's lifetime |

```bash
cd ~/vision-picar
export IMAGE=vision-picar-ros:jazzy                            # a tag of its own, never the desktop's shared :latest
docker build -t "$IMAGE" service/slam                          # once; Jazzy (-f service/slam/Dockerfile.humble is Humble)
set -a; source ~/.vision-picar-local-secrets; set +a           # LOCAL_SECRET (16+ characters, run.sh refuses less); VISION_SECRET is optional
export APP_SHARED_SECRET="$LOCAL_SECRET"

# one run; repeat this block five times
docker rm -f picar-ros 2>/dev/null
SIM_BOARD_FIRMWARE=fork SIM_MAP=scaled_house ROBOT_DRIVE=ros WORLD_MODE=ros ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake \
  bash service/tunnel/restart.sh                               # sim body :8002, sensors :8003/:8004, robot :8000, brain :8001/brain, all on 127.0.0.1
curl -s localhost:8000/health | grep -o '"sim_map": *"[a-z_]*"'   # expect "sim_map": "scaled_house"
until curl -s -H "x-app-secret: $LOCAL_SECRET" localhost:8000/wheels | grep -q '"usable": *true'; do sleep 0.5; done
docker run -d --name picar-ros --restart unless-stopped --network host \
  -e APP_SHARED_SECRET -e ROBOT_URL=http://127.0.0.1:8000 -e BRAIN_URL=http://127.0.0.1:8001/brain \
  "$IMAGE" ros2 launch picar_bringup picar.launch.py
until curl -s localhost:8090/health >/dev/null; do sleep 1; done
SIM_MAP=scaled_house .venv/bin/python -m pytest tests/test_ros_chain_live.py tests/test_nav_live.py -rs

# after the fifth run: `--restart unless-stopped` would bring it back at every boot (3.76 P1)
docker rm -f picar-ros
```

The container line is `service/slam/README.md`'s Linux form (host
networking, because `run.sh` binds the servers to 127.0.0.1; G4 ran exactly
this form on the board, met 2026-10-05 on the fork firmware). `restart.sh` reports `OK: robot and brain
both running <rev>` only once both answer with the checkout's revision.
Expected from pytest: `18 passed`, and the `-rs` summary lists no skips.
`tools/jetson/README.md` section 4 carries the same list and commands;
change both together.

**The fake board runs outside the robot server** (`PLAN-ros-alignment.md`
3.36). With `SIM_MOTOR_BOARD=fake`, `run.sh` (which `restart.sh` calls)
starts `sim/body_server.py` (physics and the board's pty) on :8002 and two
`sim/sensor_server.py` programs on :8003 and :8004 before the robot server,
and exports `SIM_BODY_URL` / `SIM_SENSORS_URL` for it; `restart.sh` frees
those ports too and also waits for the body program to report the
checkout's revision. The commands above need nothing extra. Started by hand
without the two URLs, the robot server refuses at start-up (`ValueError:
SIM_MOTOR_BOARD=fake runs the simulated body as separate programs`). The
in-process simulator was what held the robot server at 98% of a core with
15-20% late wheel-loop ticks on the board. Both live suites also wait up to
35 s for the bridge's `start_truth` before they move the robot, and the
chain suite's first test fails if the bridge has not heard `/odom` within
0.5 s (3.36's bridge fixes, [ros engineering](../ros/ENGINEERING.md)).

**Now that the Rover is in hand** (the user, 2026-11-21) [planned]
(`JETSON-BOM.md` 9.5), this is the work, inside the 30-day window:

1. Stress test at 15 W with the motors working hard, logging the Jetson's
   input voltage. Any sag means buy the separate pack, unplug the kit's
   DC5525 Jetson lead, and never join the two supplies.
2. Read the ESP32 module's shield and note which serial route is wired
   (`/dev/ttyTHS1`, found 2026-11-09, 3.140). Naming the device, permissions and first contact with the board follow
   the motor-board spec (docs/engineering/motor-board/ENGINEERING.md).
3. Confirm the feedback frame carries `odl`/`odr`, and check odometry over
   a measured distance, following motor-board ENG §Procedures
   (docs/engineering/motor-board/ENGINEERING.md).
4. Disable Waveshare's `ugv_jetson` app and any `ugv_bringup` /
   `ugv_driver` service, so only our backend opens the port.
5. Measure the CAD geometry: lidar offset and height, pan axis, lens height,
   and the lidar's zero direction.
6. Expect no motion under the safety layer while there is no usable scan:
   forward and reverse are refused (3.144.A) and so are turns on a body that
   expects a scan (3.274). The rule and its refusals are canonical in the safety spec's
   Known gaps (docs/engineering/safety/ENGINEERING.md). Wheel tests before
   the driver is verified are on the stand, wheels off the floor.
7. The lidar driver is read on the real unit (3.140 L0.6, 2026-11-26); run
   the safety sweep against the real lidar.
8. Before any firmware change, dump the stock ESP32 image. The command and
   the restore path are the motor-board spec's flash procedure; do not
   copy them here.

**Lockfiles and pinned images** (Y20 part A, 3.289). Four hash locks, made
with uv 0.11 (`pip install uv`), each with `--generate-hashes`. The root lock
is `--universal --python-version 3.10` (the lowest Python in use; a name
may be pinned several times under markers, and the test allows it). The
Lambda locks are resolved for the Lambda's own target
(`--python-platform aarch64-manylinux_2_28 --python-version 3.12`), so no
host-marker pin can leak into `build.sh`'s `--platform` install, whatever
machine runs it. The vision_analyze lock is universal for 3.12. The Jetson's
`tools/jetson/setup.sh` installs with its own constraints file and does not
use the root lock. Each lock's
own header holds its command. From the repo root:

```bash
G="uv pip compile --generate-hashes"
L="--python-platform aarch64-manylinux_2_28 --python-version 3.12"
$G --universal --python-version 3.10 -c lock-constraints.txt requirements.txt -o requirements.lock
$G $L service/vision_analyze/requirements.txt service/lambda/requirements-vision.txt -o service/lambda/requirements-vision.lock
$G $L service/lambda/requirements-walks.txt -o service/lambda/requirements-walks.lock
$G --universal --python-version 3.12 service/vision_analyze/requirements.txt -o service/vision_analyze/requirements.lock
```

`lock-constraints.txt` pins `playwright` to 1.63.0, the version the cloud
image ships (`/opt/node-tools/node_modules/playwright-core`; the session-start
hook's `image_playwright()` installs the same), so a locked venv launches the
image's Chromium; desktop sessions run `playwright install` for it. If the
hook later installs another image version, change the constraint and
regenerate in the same commit (a test compares it with the image where the
image exists). Add `-P <package>` to move one pin only; a plain rerun takes the newest of
everything. `tests/test_lockfiles.py` fails when a requirement is missing
from, or ruled out by, its lock. Install with
`pip install --require-hashes -r requirements.lock`. `service/lambda/build.sh`
and `service/vision_analyze/Dockerfile` do; the two service locks sit inside
their build contexts, so those stay self-contained. No lock, by choice:
`requirements-perception.txt` (torch is a per-machine build: CUDA on the
Jetson, MPS on a Mac), the deleted ECS stacks' files (`service/admin`,
`brain`, `twin`), and `.claude/hooks/session-start.sh`, which keeps
`pip install -r requirements.txt` because it installs Playwright by version
fallback; the lock is for a reproducible install by hand or in CI.
Base images (`python:3.12-slim`, `ros:humble-ros-base`,
`ros:jazzy-ros-base`) carry `@sha256:`, the multi-arch index digest the tag
resolved to on 2026-12-02 (Jazzy's: created 2026-12-16), read from
the Docker Hub registry API (`HEAD /v2/library/<name>/manifests/<tag>` with
the index Accept types, header `Docker-Content-Digest`). To move one,
repeat that read and edit every `FROM` and `ARG BASE_IMAGE=` that names it.
`tests/test_lockfiles.py` requires a digest on every one. No image was
rebuilt by 3.289. Part B (open, behind Y8): a `VERSION` file in `/health`
and a versioned twin prefix.

## Verification

| Test or record | What it proves | Status |
|---|---|---|
| `tests/test_urdf.py` | Wheel radius and separation are one number across xacro, `controllers.yaml` and the sim; the xacro is well formed. Live half: tf2 lookups match numpy FK within 1 mm / 0.1 deg (skips with no container) | [built] |
| `tests/test_cad_geometry.py` | Each `[CAD]` value is the Rover's; one lidar offset; every scan beam ends on a surface seen from the laser, on ground truth | [built] |
| `tests/test_wall_linters.py` | Constants defined on both sides of the ROS wall agree; no unlisted copied physical constant | [built] |
| `tests/test_footprint_safety.py`, `tests/test_pivot_safety.py` | 3.18 and 3.19 bars hold for the 253 x 231 mm body with the lidar 4 cm ahead (3.27: 0 of 2880 sweep runs under 18 cm, 0 of 120 close pivots touched) | [built] |
| `tests/chassis_fit.py` | The Rover fits every room the old chassis reached (13 of 13 in the furnished home) | [built] |
| `tests/test_lockfiles.py` | Each lock covers and satisfies its requirements files; every pin has hashes; every base image has a digest (3.289) | [built] |
| Python 3.10 suite in Docker on Arm Linux | 1436 passed, 0 failed, 5 errors (3 browser tests without a browser, 2 needing `pillow-heif`) | recorded 2026-10-02 |
| Laptop bench (M1 MacBook Air), defaults | 119 / 156 ms median / p90; detector inference 108 ms; CLIP 31 ms a crop | recorded 2026-10-02 |
| Laptop bench, both models on MPS | 36 / 66 ms; detector 22 ms | recorded 2026-10-02 |
| 3.33 criteria 1-7 on the Jetson | Firmware and OS (UEFI 36.4.4, JetPack 6.2.1); torch 2.8.0 on GPU, parity 63/63; latency 60.6 / 109.9 ms median / p90 at 15 W, 64.2 / 120.4 at 25 W; suite 1728 passed, 0 failed, 56 skipped; G4 met on the fork firmware (3.36); headroom met with 3.37; reversibility moot, the board was kept 2026-10-05 | recorded 2026-10-04/05 |

## Known gaps

The open design questions (which camera feeds perception, depth below the
lidar's plane, skid-steer slip, the battery cutoff, the 15 W result) are
the [architecture spec's open questions](../../platform/ARCHITECTURE.md#open-questions)
and are not repeated here. These are the implementation gaps:

- **The battery ladder's thresholds are placeholders.**
  `robot/battery_ladder.py` (3.137.A-B) reads the board's pack voltage and the
  twin shows a banner; the levels (10.5 / 10.2 / 10.0 V) wait on the Rover's
  discharge curve (3.137.E: run 1, 2026-12-01, proposed levels, none applied;
  3.137.D's plug/unplug cycles are owed). A real power-off ran on the board
  (3.137.C run 2, 2026-11-29). The ladder is in the safety spec's domain.
- **The lidar driver in the robot process is built** (`robot/lidar_ld19.py`,
  with `sim/fake_lidar.py` on a pty; 3.42), **and read on the real D500**
  (3.140 L0.6, 2026-11-26; 3.42's own file does not record criterion 7). What the safety layer refuses with no usable
  scan is canonical in the safety spec's Known gaps
  (docs/engineering/safety/ENGINEERING.md).
- **The lidar's +90 degree yaw is not modelled** in the xacro or the sim;
  the driver applies it (`LIDAR_YAW_DEG`; read on the real unit, 3.140 L0.6).
- **Every `[CAD]` value is unmeasured**, and three geometry values are
  still `[PLACEHOLDER]`.
- **On-board latency is measured only for the shipped YOLOE + CLIP
  pipeline** (60.6 / 109.9 ms median / p90 at 15 W, 3.33). The ~205 ms
  Orin figure in `PI-VS-JETSON.md` was projected for OWLv2 and was never
  measured on the board.
- **`HARDWARE-READINESS.md` and `HARDWARE-BOM.md` describe the 2026-09-19
  build** (General Driver board, IMX219, a single pan servo). The Rover kit
  replaced those parts. Use `JETSON-BOM.md` section 9 for the kit.
