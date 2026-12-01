# Architecture audit: robot-agnostic, config-driven, 12-factor?

Audited 2026-12-01 at `dev`-based HEAD `f570d6a`. Read-only: nothing was edited, claimed or committed.

**Method.** Six reviewers ran on Sonnet, one per dimension, over the code. I then re-checked every
finding that only one reviewer raised against the source. Each one below that carries a
`file:line` was re-read; where I could not confirm a finding it is marked *unverified*. Two
checks were run, not read:

* an import graph built with `ast` over `brain/ control/ robot/ world/ sim/ service/`;
* `get_robot()` on a copy of `config/robot.yaml` with misspelled keys, which built a robot
  with no error.

**Labels.**

* **Enforced:** a named test fails if the rule is broken.
* **Convention:** true today, but nothing guards it.
* **Violated:** an example is shown.

**Severity** is how hard the finding makes adding a new body (quadruped, tracked chassis,
holonomic base, arm):

* **H:** core rewrite.
* **M:** edits in several core files.
* **L:** local.

---

## 1. Executive summary

| Dimension | Grade | Top risk | Top fix |
|---|---|---|---|
| 1. Extensibility (pluggable body) | **D**: a second *skid-steer* plugs in; anything else is a cross-cutting rewrite | The body's geometry and kinematics are module constants in core `robot/safety.py`, imported by 5 `brain/` modules, the sim and copied into ROS. `vet_wheel_velocity` **fails open** for a body with no wheel state. | A `BodyDescription` (footprint polygon, sensor mounts, drive kind, capabilities) supplied by the backend and read by safety, the brain, the sim and the xacro |
| 2. Code vs config | **C** | Only the `brain:` block is validated. A typo in `safety:` silently restores the 20 cm default. | One strict typed loader for every block of `robot.yaml` |
| 3. Twelve factors | **C+** (4 Compliant, 6 Partial, 2 near Non-compliant) | Unpinned dependencies, no immutable release, and no explicit motor stop on shutdown | Lockfiles with hashes; release tags; `robot.stop()` in the lifespan `finally` |
| 4a. Layering | **B+** | One core-to-sim import (`robot/server.py:3244`). Layer rules are tested only for `control.brain_server`'s import closure and for `rclpy`. | One AST layering test over all packages |
| 4b. Vendor coupling | **B** | Model IDs scattered over 8+ places with no parity test | `models.json` plus a parity test against `serverless.yaml` |
| 4c. Domain assumptions | **C** | Policies are a closed tuple with about 10 `policy ==` branch sites; no floor or level in the world contract | A policy registry |
| 4d. Conformance for a new backend | **B-** | The contract proves the *shape*, not *safe geometry*. Adding a backend means editing the test's `if/elif`. | A registry-driven fixture, plus a geometry-conformance suite |
| 4e. Observability | **C-** | No correlation ID across robot, brain and cloud; logging is off unless `PICAR_LOG_LEVEL` is set | A mission ID header on every hop; an always-on stderr handler (JSON optional) |
| 4f. Security | **B-** | Non-constant-time compare on the movement gate; brain CORS `*` hard-coded; Bedrock `Resource: "*"` | `hmac.compare_digest`, configurable CORS, ARN-scoped IAM |
| 4g. Developer experience | **D+** | Two paragraphs of guidance, no scaffold, no body-type key | A `docs/guides/NEW-BODY.md` checklist plus a template backend |

**What is genuinely good.** Keep these:

* the "honest unusable" defaults on `RobotInterface`;
* the fail-closed straight-move rule for a wheeled body with no scan;
* the ROS wall and its duplicate registry (`tests/test_wall_linters.py`), which is the best guard
  in the repo;
* the brain as a pure HTTP client;
* dev/prod parity through `SIM_MOTOR_BOARD=fake` and `SIM_LIDAR=fake`, which run the real
  driver code;
* atomic state writes (`control/nogo_store.py:149-152`);
* `ROBOT_DEPTH_DROP` being env-only, so a config file can never switch the drop guard off.

---

## 2. Findings by dimension

### 2.1 Extensibility: is the Rover pluggable?

#### The seam

* **E1. Choosing among existing backends is config; adding a backend is a code edit.** (Convention, M)
  * `robot/factory.py` `_backend()` is an `if/elif` on `mode` (`sim` / `teleop` / `hardware`) ending
    in `raise ValueError("Unknown robot mode")`. `world/factory.py` has the same shape.
  * There is no registry, entry point or plugin package (grep: none).
  * `mode` names a *deployment* (sim / teleop / hardware), not a *body*. There is no `body:`
    key anywhere.
  * The `hardware` branch is the Rover. It hard-wires `HardwareRobot(port, track_scrub=, gimbal=,
    lidar=, camera=, depth=)` and the D500/OAK-D/pan-tilt helpers `_lidar`, `_depth`, `_gimbal` and
    `_camera_tilt`. `_depth` refuses anything but `"oakd"` (`robot/factory.py:~84`).
* **E2. The abstract contract is a differential-drive, pan-head contract.** (Violated for a
  non-wheeled body, H)
  * Abstract methods: `drive_forward`, `reverse`, `turn_left(angle)`, `turn_right(angle)`, `stop`,
    `look_left`, `look_right`, `look_center` (`robot/interface.py:446-468`).
  * Defaults that encode two wheels: `get_wheel_state()` (left/right, `wheel_radius_m`,
    `track_width_m`, `counts_per_rev`; `:655`), `set_wheel_velocity(left_rad_s, right_rad_s)`
    (`:679`), and `verb_plan()` (`left_rad_s`/`right_rad_s`, kind straight|turn; `:695`).
  * There is no twist (vx, vy, wz) method anywhere. `POST /wheels` takes
    `WheelsRequest(left_rad_s, right_rad_s)` (`robot/server.py:205-207`).
* **E3. No capability model.** (Convention, M)
  * A body's abilities are inferred from per-method `unusable_*` dicts (`robot/interface.py:203-263,
    434`) and from `getattr` duck-typing in the server (`robot/server.py:584, 905, 1445, 3313, 3373`).
  * The `unusable` shapes are Enforced by `tests/test_robot_contract.py`.
  * A body cannot say "I strafe", "I have legs", "my lidar is 3D" or "I have no pan head".
    `look_*` being abstract forces no-op stubs.

#### Rover assumptions in core

**The single biggest finding.**

* **E4. The chassis geometry lives in core `robot/safety.py` as module constants.** (Violated, H)
  * The constants: `LIDAR_X_M = 0.040` (`:79`), `FOOTPRINT_LENGTH_M = 0.253` and
    `FOOTPRINT_WIDTH_M = 0.231` (`:99-100`), `CHASSIS_WIDTH_CM = 16.5` (`:311`, a legacy PiCar-X
    width the comment says errs narrow by about 6.6 cm), `PIVOT_MARGIN_CM = 1.3` (`:201`), and
    `MAX_LINEAR_M_S = 0.6` (`:169`).
  * `SafetyController.__init__` takes only `min_distance_cm`, `sensor_to_bumper_cm` and
    `self_box_cm` (`:667`).
  * They are imported by:
    * `brain/explore.py:69` (the chassis rectangle at `:317`);
    * `brain/dock.py:203`, `brain/felt.py:35`, `brain/arrival.py:44` and `brain/hazards.py:36`;
    * `sim/grid_world.py:66`, `sim/mock_robot.py:60` and `sim/fake_lidar.py:101`.
  * They are copied in:
    * `robot/stairs_guard.py:102-104`, pinned by `tests/test_stairs_guard.py`;
    * `robot/mover_tracker.py:39`, **unpinned**;
    * `world/nogo.py:41,51` (`HALF_WIDTH_M = 0.12`), pinned across the wall;
    * the xacro, `nav2.yaml:75,106` and `controllers.yaml:22,29`, pinned by
      `tests/test_wall_linters.py` and `tests/test_cad_geometry.py`.
  * **Consistency for *this* body is Enforced; the existence of a *second* body is impossible
    without editing all of these.**
* **E5. The veto is skid-steer.** (Violated, H)
  * The verb set is `_VERBS = {"FORWARD","REVERSE","LEFT","RIGHT"}` (`robot/safety.py:68`).
  * `vet_wheel_velocity(left, right)` decomposes to `v, ω` through radius and track
    (`:1580-1581`); there is no `vy`.
  * The swept corridor (`_corridor_room`, `:463-490`) is a rectangle swept along the heading.
  * The pivot guard assumes rotation about the centre.
  * A legged gait (body sway, steps, foot clearance) or a strafe would need a new veto path.
* **E6. SAFETY: the wheel-velocity veto fails OPEN for a body without wheel state.** (Violated, H)
  * `robot/safety.py:1571-1573`: `if not wheels.get("usable"): return left_rad_s, right_rad_s,
    None`.
  * `POST /wheels` (`robot/server.py:2147-2151`) and the wheel loop (`:1481-1491`) then call
    `robot.set_wheel_velocity()` with the unvetted values.
  * Today every body that implements `set_wheel_velocity` also reports wheel state, so this is
    latent.
  * But it is exactly the trap a new body falls into: implement velocity, defer feedback.
  * The pivot guard also allows any turn with no usable scan (`:962`, "never refused").
  * By contrast, straight verbs fail closed with no scan (`forward_clearance` returns
    `"ahead_not_observed"`, `:1144`).
  * **I recommend this be fixed regardless of the multi-body goal**, as a one-line refusal plus
    a contract test.
* **E7. Verb execution and stall detection assume encoders.** (Convention, M)
  * `carry_out_verb` stalls on "no encoder progress for 0.6 s" (`robot/interface.py:291, 305-306,
    358-383`).
  * A body with no odometry gets no closed loop and no stall check.
  * Felt-stall detection (`brain/explore.py:2655-2674`) and astern detection (`:2685`) read
    `left+right`; they degrade honestly.
* **E8. The brain's vocabulary assumes turn-in-place.** (Convention; M for a quadruped, H for a holonomic base)
  * `brain/navigate.py:86` has `ACTIONS = {"FORWARD","LEFT","RIGHT","REVERSE","STOP"}`.
  * The same enum is in the cloud prompts (`service/vision_analyze/vision_core.py:185, 557, 694,
    770`) and the tiered map (`brain/tiered.py:229, 356`).
  * `brain/explore.py:179` has `VERB_STEP_M = 0.30`, which mirrors both backends' verb quantum and
    predicts hazard paths (`:3400-3410`); unpinned.
* **E9. A body without a 2D lidar never finds anything.** (Convention, H)
  * `brain/arrival.py:181-183, 202-204` returns `_not_judged("no range sensor")`.
  * Arrival is defined as lidar range ≤ 0.40 m.
  * explore's `approach` returns None without a scan (`brain/explore.py:3544-3548`).
  * Frontiers need slam_toolbox's map, which is lidar-fed.
  * No test pins the brain's behaviour on a scan-less body.
  * *Unverified:* the exact mission outcome; by analogy with phone walks it is `out_of_budget`.

#### Simulator and ROS

* **E10. The simulator is one differential-drive class.** (Violated for pluggability, H)
  * `sim/mock_robot.py:97,110` define `WHEEL_RADIUS_M` and `TRACK_WIDTH_M`.
  * Kinematics are ω = (v_r − v_l)/track (`:439-443`).
  * The collision footprint is the Rover rectangle (`sim/grid_world.py:154-162`).
  * There is no body-model seam.
* **E11. ROS is fixed to the Rover.** (Violated for pluggability, H)
  * `picar.launch.py:55-63` hard-wires `picar.urdf.xacro`, `nav2.yaml` and the controllers. Its
    only argument is `robot_url`.
  * `controllers.yaml:14` is `DiffDriveController`.
  * `picar_sim_hardware.cpp:50` errors with "expected 2 wheel joints".
  * nav2 uses RegulatedPurePursuit with Spin and BackUp behaviours and the Rover footprint.

#### The twin

* **E12. The twin's D-pad is wheel maths with an honest fallback.** (Convention, L)
  * `web-twin/app.js:~1971-2011` computes the hold speeds from `wheel_radius_m` and
    `track_width_m`.
  * A body without `/wheels` falls back to taps.

#### Quadruped touch list: today against minimal

| Today (must touch) | Minimal (should touch) |
|---|---|
| `robot/factory.py` (new branch) | a new package `bodies/quadruped/` (backend + `body.yaml`) |
| `robot/interface.py` (twist or gait verbs, capabilities) | `config/robot.yaml` (`body: quadruped`) |
| `robot/safety.py` (geometry constants, veto kinematics, verbs) | the body's own sim model and ROS profile (`service/slam/profiles/quadruped/`) |
| `robot/server.py` (`/wheels` shape) | its row in the contract-suite registry |
| `robot/stairs_guard.py`, `robot/mover_tracker.py` (copies) | its spec section in `docs/body/` |
| `brain/explore.py`, `arrival.py`, `hazards.py`, `dock.py`, `felt.py`, `navigate.py`, `tiered.py` | |
| `world/nogo.py` | |
| `sim/mock_robot.py`, `grid_world.py`, `fake_lidar.py`, `body_server.py`, `body_state.py` | |
| `service/slam/` xacro, `controllers.yaml`, `nav2.yaml`, `twist_mux.yaml`, `picar.launch.py`, `picar_sim_hardware.cpp` | |
| `service/vision_analyze/vision_core.py` prompts (camera height, verb enum) | |
| `tests/test_robot_contract.py`, `test_wall_linters.py`, `test_cad_geometry.py`, `footprint_sweep.py` | |
| **About 30 files across 6 packages** | **4-5 files, all new or the body's own** |

#### Target abstraction

1. **`BodyDescription`** is a frozen dataclass loaded from `bodies/<name>/body.yaml` and returned
   by `RobotInterface.describe()`. It holds:
   * `footprint` (a polygon in the body frame), `rotation_centre`, `height_m`;
   * `drive` (`diff` | `holonomic` | `legged` | `none`) with `max_v`, `max_vy` and `max_w`;
   * `sensors` (each with kind `lidar2d`/`depth`/`rgb`/`imu`/`wheel_odom`, a mount pose, FOV and
     rate);
   * `actuators` (`gimbal` with limits, `arm`, ...);
   * `verbs` (which of FORWARD/REVERSE/LEFT/RIGHT/STRAFE are supported, and the step quantum).
2. **Capability-gated contract.** Keep `RobotInterface` but split it into mixins (`Drivable`,
   `TwistDrivable`, `WheelFeedback`, `Gimbal`, `RangeScan`, `DepthGrid`). The server, safety and
   the brain check `describe().capabilities` instead of `getattr` or `unusable`.
3. **Safety parameterised by the description.**
   * The swept-region and pivot checks take the footprint polygon and a *twist* (vx, vy, wz).
   * The diff-drive `left/right → twist` conversion moves into the diff-drive backend.
   * A gait-specific margin, if needed, is a backend-supplied *inflation*, never a bypass.
   * A body without velocity feedback is refused velocity commands: fail closed.
4. **Plugin registry.**
   * `importlib.metadata.entry_points(group="vision_picar.bodies")`, plus an in-tree dict for the
     built-ins.
   * The factory reads `body:` and `mode:` separately (mode = sim / hardware / teleop / replay).
5. **The sim reads the same description.** `MockRobot(kinematics=DiffDrive(desc) | Holonomic(desc))`;
   the footprint comes from the description.
6. **ROS profiles.**
   * `service/slam/profiles/<body>/{urdf.xacro, controllers.yaml, nav2.yaml}`, selected by a
     launch argument.
   * The xacro and nav2 footprint are *generated* from `body.yaml`, so the wall linter checks one
     source instead of N copies.

### 2.2 Code vs config

* **C1. Only the `brain:` block is strict.**
  * Enforced for brain: `control/brain_config.py:540-545`, `tests/test_config_and_factory.py:29`.
  * **Violated elsewhere.** I ran `get_robot()` on a copy with `safety.min_distnace_cm`,
    `sim.realtme` and an unknown top-level key, and it built a MockRobot. `robot/server.py:555`
    then uses its own `20.0` fallback, **so a misspelled safety threshold is silently ignored.**
    That breaks the principle the test itself states ("a typo in config must not silently do
    nothing").
  * There are three loaders for one file: `robot/factory.py:22`, `world/factory.py:37` and
    `brain_config`.
* **C2. Duplicate defaults without parity tests.** (Convention)
  * `robot/server.py:553-556` re-defaults `watchdog_timeout_s` 1.0, `tick_timeout_s` 30.0,
    `min_distance_cm` 20.0 and `sensor_to_bumper_cm` 0.0.
  * `brain.tick_interval_s` is **0.25 in yaml (`config/robot.yaml:622`) and 0.0 in code
    (`brain_config.py:397`)**: the one yaml/default divergence of 107 keys, unpinned.
  * `MOVE_M` and `MOVES_PER_SECOND_AT_FULL_SPEED` are defined in both `hardware_robot.py:128-129`
    and `ros_drive.py:62-63`.
  * `HOLD_*` in `app.js:1939-1940` mirrors `ros_drive.py`, unpinned.
* **C3. Model IDs, regions and prices are scattered.** (Convention)
  * `brain/vision.py:41` (`claude-sonnet-5`), `brain/room_prior.py:53`, `vision_core.py:74,82,89,
    149-154,220-221`, `serverless.yaml:57,65`, `admin_server.py:106` and `admin_prices.py:27-31`.
  * The CloudFormation default and the code default agree only by hand (the `serverless.yaml:69`
    comment).
  * The mirrors of `rooms_core`/`vision_core` are only partly Enforced
    (`tests/test_review_376h2.py:64,74`).
* **C4. The ROS wall is the model to copy.** Enforced: `tests/test_wall_linters.py` registers up
  to 14 duplicated physical constants and fails on an unregistered copy.
* **C5. About 110 environment variables, with no registry.**
  * The empty-value rules are inconsistent:
    * `""` means unset in `factory.py`;
    * `"LOCAL_VLM_URL" in os.environ` means set-but-empty is off;
    * `ROBOT_LIDAR_SELF_BOX_CM` uses `is None`, so empty switches the yaml box off
      (`server.py:560-562`).
* **C6. Can one config describe a different body? No.**
  * Geometry, kinematics, mounts and the verb quantum are code (see E4 and E10).
  * The yaml carries only `depth_mount`, `track_scrub`, the self-box and the camera tilt.

#### Top 30 values that should move

The ordering below reflects how much each move helps a new body or deployment, safety first.

| # | Value | Now | Target |
|---|---|---|---|
| 1 | Chassis footprint (L×W, polygon) | `robot/safety.py:99-100` (+ 6 copies) | `bodies/rover/body.yaml: footprint` |
| 2 | Lidar mount `LIDAR_X_M`, yaw | `robot/safety.py:79`, `mover_tracker.py:39`, `lidar_ld19.LIDAR_YAW_DEG` | `body.yaml: sensors.lidar.mount` |
| 3 | Wheel radius, track, counts/rev | `hardware_robot.py:94-100`, `mock_robot.py:97,110`, `controllers.yaml` | `body.yaml: drive.diff` |
| 4 | `CHASSIS_WIDTH_CM` 16.5 (stale) | `robot/safety.py:311` | derive from `footprint`; delete |
| 5 | `MAX_LINEAR_M_S` 0.6 | `robot/safety.py:169` | `body.yaml: drive.max_v` (and a `safety.speed_cap`) |
| 6 | Verb quantum `MOVE_M` / `VERB_STEP_M` 0.30 | `hardware_robot.py:128`, `ros_drive.py:62`, `brain/explore.py:179` | `body.yaml: verbs.step_m` |
| 7 | `PIVOT_MARGIN_CM`, `CREEP_*`, `FOOTPRINT_SIDE_MARGIN_CM` | `robot/safety.py:120,150-151,201` | `robot.yaml: safety.*` (validated) |
| 8 | Safety fallbacks (watchdog 1.0, min_distance 20, bumper 0) | `robot/server.py:553-556`, `safety.py:340` | one typed `SafetyConfig` default |
| 9 | `world/nogo.py` `HALF_WIDTH_M`, `GOAL_CLEAR_M` | `world/nogo.py:41,51` | derive from `footprint` + nav2 inflation |
| 10 | Pan/tilt limits, signs, settle | `hardware_robot.py:136-166` | `body.yaml: actuators.gimbal` |
| 11 | Board heartbeat 200 ms, feedback stale 0.25 s | `hardware_robot.py:120,126`, `safety.py:166` | `body.yaml: drive.board` |
| 12 | Lidar quality gates (`STALE_S`, `MAX_UNCOVERED_BINS`) | `lidar_ld19.py:68-70,242` | `body.yaml: sensors.lidar` |
| 13 | Battery poweroff floor 9.5 V, poll/rest/timeouts | `robot/server.py:336-366`, `battery_ladder.py:50-52` | `robot.yaml: battery` (chemistry is per body) |
| 14 | `WHEEL_LOOP_INTERVAL_S`, `ROS_SILENCE_S`, `TRIP_FRACTION` | `robot/server.py:308-316` | `robot.yaml: server` |
| 15 | ros_drive gains, turn rate 1.2 | `robot/ros_drive.py:62-122` | `robot.yaml: drive` |
| 16 | Navigate / room / judge model IDs | `vision_core.py:74-89`, `room_prior.py:53`, `admin_server.py:106`, `serverless.yaml:57,65` | `config/models.json` + parity test |
| 17 | Brain-side model `claude-sonnet-5` | `brain/vision.py:41` | `brain.vision_model` |
| 18 | `MODEL_REGIONS` | `vision_core.py:220-221` | `models.json` |
| 19 | Price table | `control/admin_prices.py:27-31` | `config/prices.json` |
| 20 | Prompts (+ verb enum) | `vision_core.py:171,526-641` | `service/vision_analyze/prompts/*.txt`, enum from `body.yaml: verbs` |
| 21 | Bedrock timeouts | `vision_core.py:254` | env/models.json (keep the fit test) |
| 22 | AWS region `us-east-2` | `service/lambda/build.sh:36`, `service/static/sync.sh:23` | `deploy.env` / stack output |
| 23 | `VISION_URL` default (CloudFront host) | `service/tunnel/run.sh:60` | the secrets/env file |
| 24 | Ports 8000/8001/8080/8090 | `run.sh:171-183`, `health.py:64-65`, `brain_config.py:27`, both factories | `robot.yaml: ports` |
| 25 | Bridge URL fallback | `robot/factory.py:191`, `world/factory.py:123` | one `ros.bridge_url` |
| 26 | YOLOE / CLIP defaults | `brain/perceive.py:202,211` (yaml keys blank) | fill `brain.perception_detector` / `perception_clip_model` |
| 27 | `tick_interval_s` drift | `robot.yaml:622` vs `brain_config.py:397` | pick one; add a parity test |
| 28 | Twin hold speeds | `web-twin/app.js:1939-1940` | `GET /wheels` or `GET /config` from the server |
| 29 | Twin poll and timeout constants (~33) | `web-twin/app.js` | one `TWIN_CONFIG` block |
| 30 | Brain CORS origins | `control/brain_server.py:1446-1449` (hard-coded `*`) | `brain.allowed_origins`, as the robot server already does |

### 2.3 The twelve factors

| # | Factor | Grade | Evidence | Smallest fix |
|---|---|---|---|---|
| 1 | Codebase | Partial | One repo, many deploys. Deliberate copies: `service/vision_analyze/{vision_core,rooms_core}.py`, only partly pinned (`test_review_376h2.py:64,74`). | Build-time vendoring from one source, or a full AST-parity test |
| 2 | Dependencies | **Partial → Non-compliant** | `requirements.txt` is unpinned except `pytest-xdist==3.8.0` and `py_trees==2.6.0`; `scipy>=1.11`; `ultralytics>=8.3.0`. Floating base images: `ros:humble-ros-base` (`service/slam/Dockerfile:14`), `python:3.12-slim`. Good: the Jetson's `torch==2.8.0` + constraints (`tools/jetson/setup.sh:30-31,70-72`); `GEOMETRY2_SHA` and `SLAM_TOOLBOX_SHA`. | `uv pip compile --generate-hashes` lockfiles; pin images by digest |
| 3 | Config | Partial | Env wins over yaml wins over code, consistently. But about 110 env vars with no registry, three empty-value semantics, and no validation outside `brain:` (C1, C5). | A typed settings module that fails fast and logs the effective config without secrets |
| 4 | Backing services | Partial | By URL: robot, vision, local VLM, ROS bridge, metrics, recordings and inventory buckets. In code: the Bedrock Converse coupling and `MODEL_REGIONS`. ngrok is reached only through scripts. | Model and region into config (C3) |
| 5 | Build/release/run | **Partial → Non-compliant** | No CI (`.github/` absent; only the local pre-push gate). The twin overwrites objects in place. The Jetson deploys by `git push jetson dev` + `checkout -f`. `robot/identity.py` reports `git_revision` at runtime, which is good. | Release tags with a `VERSION` file; a versioned twin prefix; on the Jetson, release dirs + a symlink flip for offline rollback |
| 6 | Processes | Partial | State is spread over `recordings/*` (anchored to `__file__`), `~/.cache/vision-picar` (`brain/text_encoder.py:70`) and the `picar-maps` volume. Writes are atomic. The live mission is in memory, which is safe. | One `PICAR_STATE_DIR` root, documented as the backup set |
| 7 | Port binding | Compliant | uvicorn per service; `ROUTE_PREFIX`; per-section ports | Ports into config (row 24) |
| 8 | Concurrency | Compliant for a robot | A process per concern; one motor owner by design; the cloud scales per request | State "one brain per body" in ARCHITECTURE |
| 9 | Disposability | **Partial** | The lifespan `finally` (`robot/server.py:1543-1549`) cancels the loops but **never commands `robot.stop()` or `close()`**. Motors stop on SIGTERM only by silence: the 200 ms board heartbeat or the 1 s watchdog. The brain flushes its reports (`brain_server.py:1425-1436`). `run.sh` traps INT and TERM. | `robot.stop()` then `close()` in the `finally`, plus a SIGTERM drill test |
| 10 | Dev/prod parity | **Compliant** (the strongest) | Fake board and fake lidar run the real drivers; one conformance suite | Keep the parity ledger in `HARDWARE-READINESS.md` |
| 11 | Logs | Partial | stderr only, good, but **no handler unless `PICAR_LOG_LEVEL`** (`robot/identity.py:83-95`); plain text; uvicorn at `warning`; about 39 `print(` calls | Always-on INFO handler; optional `LOG_FORMAT=json`; mission ID in each record |
| 12 | Admin processes | Compliant | Same repo, venv and config (`control.health`, `walk_eval`, `drills`, `board_lock`) | A `tools/README` index |

**Where the factors fit a robot poorly, and the robot-appropriate version:**

* **6 (stateless).** A robot must remember a map, an inventory and no-go zones. The robot version
  is *explicit, atomic, relocatable state, separate from code*.
  * Per-unit calibration (lidar yaw, `track_scrub`, the self box) is **state, not config**, and
    belongs in `bodies/<name>/calibration/<serial>.yaml`.
* **9 (disposability).** The robot version is *fail safe on any death*: `kill -9` of any one
  process leaves the wheels stopped within a bounded time.
  * The board heartbeat and the three failsafes give that by silence.
  * An explicit stop on graceful shutdown is belt and braces, and testable.
* **8 (concurrency).** One body means one owner of the motors. Scale out by more *simulated
  robots*, never by replicas.
* **5 (releases).** Rollback must work with no network: keep the previous release on the
  device.

### 2.4 Further dimensions

#### 4a. Layering

* **The core graph is a DAG:** control → brain → {world, robot}. There is no brain→control,
  robot→brain/control, or world→robot/brain/control edge.
  * Edge counts from the AST graph (top-level/lazy): control→brain 132/46, brain→robot 25/12,
    robot→sim 0/32, sim→robot 34/4.
* **Runtime-only cycles exist through lazy imports:** robot↔sim and world↔sim. They come from the
  factories, by design.
* **L1. A core-to-sim import.** (Violated, L)
  * `robot/server.py:3244-3253` imports `sim.mock_robot`, `sim.mock_world` and `sim.maps` inside
    `/sim/house/random`. It is guarded by `type(robot) is MockRobot`.
* **L2. Driver-to-driver coupling.** (Violated, L)
  * `robot/lidar_ld19.py:53` imports `open_serial` from `robot.hardware_robot`.
  * `robot/mover_tracker.py:37` (core) imports `LIDAR_YAW_DEG` from the lidar driver.
* **L3. The guards are narrow.**
  * Enforced:
    * `tests/test_brain_server.py:239-277`, but only for the import-time closure of
      `control.brain_server`. Its allow-list includes `robot.safety`, which is how the
      geometry leak in E4 is *sanctioned*.
    * `tests/test_ros_containment.py`, which covers `rclpy` only.
  * Convention: no test keeps `robot/server.py`, `robot/safety.py`, `world/` or `brain/` off
    `sim.*` or the drivers.

#### 4b. Vendor coupling

| Vendor | Where | Behind an interface? | Swap cost |
|---|---|---|---|
| Anthropic SDK | `brain/vision.py:37` only | Mostly: the brain takes a `vision_fn` callable (Convention, not a Protocol) | About 3 files, plus the hand-mirrored `vision_core.py` and the price table |
| Bedrock | `service/vision_analyze/vision_core.py`; `control/admin_server.py:174`; `control/label_assist.py:159,166` | No | Rewrite the Converse calls in 3 places |
| S3 | `control/walk_store.py:322` (`WalkStore(ABC)`, `:101`), `control/inventory_store.py:155` | Walks yes; inventory no | Walks: one subclass. Inventory: inline. |
| Lambda/CloudFront | `cloudformation/serverless.yaml`, `service/lambda/`, `service/static/sync.sh` | No (by nature) | Deploy-layer only; core untouched |
| YOLOE/CLIP | `brain/perceive.py` (lazy imports; Protocols `Detector`, `CropScorer`, `TextScorer`, `RegionProposer` at `:379,637,648,654`) | **Yes** | A new class, plus config and wiring in `control/brain_server.py:571` |
| NVIDIA/Jetson/TensorRT | `tools/jetson/`, `tools/trt/`, `service/local_vlm/`; the core has comments only | Yes (process boundary, by URL) | Low |
| OAK-D (depthai) | `robot/oakd_depth.py`; the factory refuses any other kind | Half: a `DepthCamera` wrapper, but the factory's `kind != "oakd"` | A new source, plus a factory edit |
| ngrok | `service/tunnel/*.sh`; the `app.js` header for ngrok hosts | Yes (the code is vendor-neutral) | Scripts + one JS branch |

#### 4c. Domain assumptions

* **D1. Mission type is closed.** (Violated for pluggability, M)
  * `POLICIES = ("frontier","vision","tiered","explore")` (`control/mission_runner.py:214`).
  * About 10 `policy ==` branch sites (`:951, 1197, 1257, 1291, 2322, 2402, 2502, ...`).
  * The schedule keys name policies (`brain_config.py:285-286`).
  * An inspection or delivery mission edits `mission_runner`, `brain_config` and
    `brain_server`'s request model.
* **D2. One target per mission:** `target_object`, `target_room` (`brain_server.py:173-174`).
  Survey is the no-target case.
* **D3. Single floor.**
  * `get_pose` and `get_map` carry no level (`world/interface.py:158, 212`).
  * Stairs are a no-go hazard (`robot/stairs_guard.py`).
  * Multi-floor is a *contract* change.
* **D4. Indoor rooms.** `brain/room_*.py`, `explore_goal_rooms.json`, and
  `explore_goal_policy: rooms` by default (`brain_config.py:371`). Outdoors needs a new
  vocabulary and a retrained ranker. The grid map itself is resolution-agnostic.
* **D5. Single robot:** one `robot_url` (`brain_config.py:27`); a second mission gets a 409
  (`brain_server.py:1536`). This is by design and acceptable.

#### 4d. Conformance for a new backend

* **T1. Adding a backend means editing the suite.** (Convention, M)
  * `BACKENDS` (`tests/test_robot_contract.py:89-90`), plus an `elif kind ==` branch in the
    fixture (`:100-196`).
  * Nothing checks that every factory mode appears in `BACKENDS`.
  * `docs/engineering/body/ENGINEERING.md:372-377` documents the steps, which helps.
* **T2. What the suite assumes.**
  * Required:
    * the eight verbs, including `look_*`;
    * a decodable JPEG with a `room` key (a camera-less body cannot pass);
    * odometry heading clockwise-positive, with turn-in-place to 90 ± 6°
      (`:434-457`; fair for a quadruped);
    * a 360° scan length when the scan is usable (`:558-563`).
  * Skippable: odometry, depth, wheels, scan.
  * The minimum fake for a new body: a JPEG, 8 verb dicts, a scalar distance.
* **T3. The suite proves the shape, not the safety.**
  * No test asks "does the veto use *this* body's footprint?"
  * A quadruped could pass all 243 contract tests and be vetted against the Rover's rectangle.
  * Together with E6, this is the dangerous gap.
  * `tests/footprint_sweep.py` and `tests/test_cad_geometry.py` are Rover-only.

#### 4e. Observability

* **O1. No end-to-end trace.** (Convention, M for operations)
  * The brain's mission ID is a timestamp string (`brain_server.py:1217-1235`).
  * The robot's is an int counter (`robot/server.py:679, 2398`).
  * The two are never joined.
  * The headers are only `x-driver` and `x-app-secret` (`control/remote_robot.py:176-178`,
    `brain/navigate.py:165-179`, `brain/local_vlm.py:146`).
  * Cloud CORS allows only `Content-Type, x-app-secret` (`vision_analyze/app.py:302`).
  * grep for `x-request-id|traceparent|correlation`: none.
* **O2. Logging is off by default** (`robot/identity.py:83-95`), plain text, with about 39
  `print(` calls.
* **O3. Metrics** are per-run summaries (`control/metrics_routes.py`); there are no live counters.
* **O4. Health.** `control/health.py`'s "blameable conditions only" rule is well designed but
  documented, not tested (Convention).

#### 4f. Security and secrets

* **S1. Timing-unsafe compare on the gate for every movement route.** (Violated, M)
  * `robot/server.py:167` and `control/brain_server.py:158` use `x_app_secret != expected`.
  * `hmac.compare_digest` is already used in `require_shutdown_secret` (`robot/server.py:1189`) and
    in `vision_analyze/app.py:227`.
* **S2. Fail-open when `APP_SHARED_SECRET` is unset.** (by design for dev, M)
  * `service/tunnel/run.sh:50-56` refuses a secret under 16 characters. That is Convention, in a
    script.
  * A hardware robot started by hand without the script is open on the LAN.
  * Fix: refuse to start `mode: hardware` without a secret, unless an explicit `PICAR_INSECURE=1`
    is set.
* **S3. Brain CORS `allow_origins=["*"]` is hard-coded** (`brain_server.py:1446-1449`). The robot
  server's is configurable.
* **S4. IAM.** `bedrock:InvokeModel` on `Resource: "*"` (`cloudformation/serverless.yaml:170, 189`).
  It is justified for cross-region profiles but could be scoped to inference-profile and
  foundation-model ARN patterns. No `Action: "*"`.
* **S5. Secrets hygiene is good.**
  * `git grep` for AKIA, sk-ant-, ghp_ and private-key headers: none.
  * No tracked `.env` or `.pem`.
  * Secrets live in `$HOME`.
  * `run.sh` checks the secrets file exists but **not that its mode is 600** (Convention).
* **S6. Serial.** `tools/rover/install_udev.sh` uses `dialout`, with sudo only for installing the
  rules. *Unverified:* the systemd units' `User=`.

#### 4g. Developer experience

* The only guidance for a new body is two paragraphs (`docs/engineering/body/ENGINEERING.md:360-377`).
* There is no template backend and no `body:` key.
* Under decision 0001 a new backend edits the existing body spec pair; a new domain needs a new
  pair (`tools/spec_lint.py` E5, E8).
* The count in that doc is stale: it says 186 contract tests per backend; 243 are collected across
  both contract files now.
* **Onboarding estimate today:**
  * another skid-steer: about 1-2 weeks (geometry edits + sim + ROS + sweeps);
  * a quadruped or holonomic base: a multi-section project touching about 30 files and the safety
    proofs.

---

## 3. "Adding a quadruped": a walkthrough

Assume a small quadruped with an SDK that takes a body twist (vx, vy, wz), reports odometry and
IMU, and carries a 2D lidar and a fixed RGB-D camera, with no gimbal.

### Today

1. **Factory.** Add a `mode: quadruped` branch. But `mode` is also how sim, hardware and teleop
   are chosen, so "quadruped in sim" needs a second axis that does not exist (E1).
2. **Interface.**
   * Implement `drive_forward`/`turn_left` as gait commands, and `look_*` as no-ops (E2).
   * `set_wheel_velocity(left, right)` has no meaning. Either fake a track width (lying to safety
     and the twin) or leave it unimplemented and lose `/wheels`, the wheel loop, ROS drive and the
     D-pad hold.
3. **Safety.** The Rover's 0.253 × 0.231 m rectangle and `LIDAR_X_M = 0.04` would vet a body that
   is, say, 0.55 × 0.30 m (E4).
   * Making them per-body edits `robot/safety.py`, and its 7+ importers and copies.
   * If the backend reports no wheel state, **velocity commands pass unvetted** (E6).
   * No strafe can be vetted (E5).
4. **Brain.**
   * `explore.py`'s chassis rectangle, `VERB_STEP_M`, hazard-path prediction and astern detection;
   * `arrival.py`'s lidar offset;
   * `dock.py`'s corner radius (a charger dock for a dog?);
   * `nogo.py`'s half-width.
5. **Simulator.** Write a second MockRobot or generalise it; change `grid_world`'s footprint and
   `fake_lidar`'s mount (E10).
6. **ROS.** A new URDF, a new controller (not `DiffDriveController`), nav2 retuned (no Spin/BackUp
   assumptions; footprint), and a new hardware plugin or a cmd_vel bridge. The launch file has no
   argument to select any of it (E11).
7. **Cloud.** The prompts assume a floor-level camera and the FORWARD/LEFT/RIGHT/REVERSE enum.
   They are mirrored by hand into the brain.
8. **Tests.** Contract fixture edit; the wall linter's registered duplicates; the CAD geometry and
   footprint sweeps rewritten per body.
9. **Docs.** The body spec pair.

**Cost:** about 30 files across `robot/ brain/ world/ sim/ service/ tests/`. The safety proofs
(`footprint_sweep`, the pivot and vet references) are re-run and re-derived. A risky change in
every review category in CLAUDE.md section 6.

### After the roadmap below

1. `bodies/quadruped/body.yaml`: footprint polygon, `drive: legged` with
   `{max_v, max_vy, max_w}`, sensors with mounts, no gimbal, `verbs: [FORWARD, REVERSE, LEFT,
   RIGHT, STRAFE_L, STRAFE_R]`, step quantum.
2. `bodies/quadruped/backend.py`: implements `Drivable` + `TwistDrivable` + `RangeScan` +
   `DepthGrid`; registered through an entry point.
3. Its sim kinematics: `Holonomic(desc)`, reused from the library.
4. `service/slam/profiles/quadruped/`: the controller and nav2 params. The footprint and URDF links
   are generated from `body.yaml`.
5. Its row in the conformance registry, and the geometry-conformance suite runs on it
   automatically.
6. A section in `docs/body/`.

**Cost:** about 5 new files and no core edits. Safety, the brain, the sim and the twin read the
description; the swept-region check vets a twist against the polygon. A missing capability is
refused, not silently allowed.

---

## 4. Roadmap: small, independently mergeable steps

Each step is written as a candidate plan section, with acceptance criteria to be **written into
the section file before any work** (CLAUDE.md section 7). Numbers are not reserved; `plan_section.py
new` would assign them. They are ordered so that each step is useful alone. Steps 1-4 are worth
doing even if a second body never comes.

| # | Step | Acceptance criteria (written before work) | Enforcing test |
|---|---|---|---|
| **1** | **Fail closed on unvetted velocity.** `vet_wheel_velocity` refuses (returns 0, 0 with a reason) when wheel state is unusable, and the pivot vet refuses a turn on a body with wheels and no usable scan. | (a) `/wheels` on a backend whose `get_wheel_state()` is unusable applies (0, 0) and returns a reason. (b) All existing safety tests and the frozen `vet_reference`/`pivot_reference` keep their answers for usable bodies. (c) `footprint_sweep` ground truth unchanged. | `tests/test_safety_fail_closed.py`: a stub body with velocity but no feedback; a contract test "a body that accepts velocity must report wheel state or be refused" |
| **2** | **Strict config for every block.** One `config/schema.py` (dataclasses or pydantic) loads `robot.yaml` once; unknown keys raise in every block; the safety numbers are range-checked. The server and both factories read from it. | (a) A misspelled key in each of `safety`, `sim`, `hardware`, `battery`, `server`, `drive`, `world`, `teleop` raises at start with the key's name. (b) `min_distance_cm` outside [5, 100] raises. (c) No default is defined twice: `server.py`'s fallbacks deleted. | `tests/test_config_schema.py` parametrised over blocks; extend `test_config_and_factory.py` |
| **3** | **Config parity.** The yaml `brain:` equals DEFAULTS or is reduced to overrides; resolve `tick_interval_s`; one empty-value rule for env vars; a generated env registry `docs/guides/ENV.md`. | (a) The test lists every divergence and passes with zero unexplained ones. (b) Every `os.environ` read in core appears in `ENV.md`. (c) `""` means unset for every variable, or is listed as an exception. | `tests/test_config_parity.py`; `tests/test_env_registry.py` (AST scan vs the doc) |
| **4** | **Shutdown stops the motors.** The lifespan `finally` calls `robot.stop()` then `close()`; a SIGTERM drill. | (a) In-process: after app shutdown the backend has received a stop. (b) Live: SIGTERM to the robot server under `SIM_MOTOR_BOARD=fake`; the fake board reads zero setpoints within 100 ms (today: up to 200 ms by heartbeat). | `tests/test_shutdown_stops.py`; a drill in `control/drills.py` |
| **5** | **Layering test.** An AST import-graph test over all packages, encoding the allowed edges; fix L1 (move `/sim/house/random`'s sim import behind the factory) and L2. | (a) The test fails on today's `robot/server.py:3244` and passes after. (b) Allowed edges are listed in one table in the test. (c) `brain → robot.safety` is listed as allowed-for-now, with a note naming step 7. | `tests/test_layering.py` |
| **6** | **`BodyDescription`, Rover only, no behaviour change.** `robot/body.py` (frozen dataclass) + `bodies/rover/body.yaml`; `RobotInterface.describe()`; `robot/safety.py`'s geometry constants become reads of the Rover description (the names kept as aliases). | (a) Every frozen reference (`vet_reference`, `pivot_reference`, `frontier_reference`, ...) gives identical answers. (b) The wall linter checks `body.yaml` against the xacro and nav2 (one source). (c) `describe()` is in the contract suite for all 8 backends. | `tests/test_body_description.py`; `test_wall_linters.py` re-pointed |
| **7** | **Consumers read the description.** `brain/explore.py`, `arrival.py`, `hazards.py`, `dock.py`, `felt.py`, `world/nogo.py`, `robot/stairs_guard.py`, `robot/mover_tracker.py` and `sim/*` read `describe()` (the brain over `GET /body`); delete the copies. | (a) `grep FOOTPRINT_\|LIDAR_X_M` outside `robot/body.py` and `bodies/` returns 0. (b) The brain's `sys.modules` allow-list drops `robot.safety`. (c) The sweep and reference results are unchanged. | `tests/test_layering.py` (no geometry import); `test_brain_server.py`'s narrowed allow-list |
| **8** | **Capabilities.** The description declares capabilities; the server and safety gate on them, not on `getattr` or `unusable`. `look_*` become non-abstract (refused without a gimbal). | (a) A stub body with no gimbal, no wheels and a twist drive passes the contract with no stubs. (b) A route for a missing capability answers 409 `capability_missing`. | Contract suite: capability-parametrised skips |
| **9** | **Backend registry and a body axis.** `body:` separate from `mode:`; entry points `vision_picar.bodies`; the contract fixture is built from the registry. | (a) An out-of-tree test package registers a toy body and the contract suite runs it with no edit to `tests/`. (b) Every registered body appears in the conformance run. | `tests/test_body_registry.py`; the registry-driven `test_robot_contract.py` |
| **10** | **Geometry conformance.** A suite run per body that drives toward obstacles in the sim and checks ground-truth clearance against **that body's** footprint (generalising `footprint_sweep`). | (a) The Rover passes with today's numbers. (b) A body with a deliberately wrong footprint in `body.yaml` fails. | `tests/test_body_geometry_conformance.py` |
| **11** | **Twist in the safety core.** The swept-region and pivot vets take (vx, vy, wz) + the footprint polygon; diff-drive `left/right → twist` moves to the diff-drive backend; `/twist` beside `/wheels`. | (a) The frozen references are identical for the Rover. (b) A holonomic stub's strafe into a wall is clamped at `min_distance_cm` on ground truth. (c) `/wheels` still works for diff bodies. | `tests/test_twist_veto.py` + the references |
| **12** | **Sim kinematics plug-in.** `MockRobot(kinematics=...)` with `DiffDrive` and `Holonomic`. | (a) The Rover sim is identical (references). (b) The holonomic sim passes the contract and the geometry conformance. | Contract + step 10 |
| **13** | **ROS profiles.** `service/slam/profiles/<body>/`, a launch argument `body:=rover`; xacro and nav2 footprint generated from `body.yaml`. | (a) `scaled_house` nav2 G1-G4 unchanged for the Rover. (b) The wall linter has one fewer registered duplicate per generated value. | `test_wall_linters.py`; G1-G4 harness |
| **14** | **Policy registry.** `MissionPolicy` protocol + a registry; `POLICIES` derived; the `policy ==` sites become methods. | (a) `tiered_reference` and the mission-end tests are unchanged. (b) A toy policy registered in a test runs a mission end to end through `MissionRunner`. | `tests/test_policy_registry.py` |
| **15** | **Models config.** `config/models.json` (IDs, regions, prices, choices) read by the brain, Lambda and the admin; CFN parameters checked against it. | (a) No model-ID literal outside `models.json` and tests (grep). (b) `serverless.yaml` defaults equal `models.json`. | `tests/test_models_parity.py` |
| **16** | **Trace ID.** One `x-mission-id` header from the brain to the robot, the local VLM and the cloud; logged on every hop; the robot's counter joined to it. | (a) One sim mission: every log line and every recorded call carries the same ID. (b) The vision Lambda logs it. | `tests/test_trace_header.py` |
| **17** | **Security hardening.** `hmac.compare_digest` in both `require_secret`s; brain CORS from config; `mode: hardware` refuses to start without a secret unless `PICAR_INSECURE=1`; `run.sh` checks the secrets file is 600; scope the Bedrock ARNs. | (a) Each line has a failing-first test. (b) cfn-lint passes. | `tests/test_auth_gate.py`; `test_cfn_templates.py` |
| **18** | **Release hygiene.** Lockfiles with hashes; base images by digest; a `VERSION` file with the release tag; a versioned twin prefix; Jetson release directories with a symlink flip. | (a) `pip install --require-hashes -r requirements.lock` reproduces the suite. (b) `/health` reports the release tag. (c) Rollback on the Jetson works offline in under 30 s. | `tests/test_lockfiles.py` (each requirement pinned in the lock) |
| **19** | **New-body guide and template.** `docs/guides/NEW-BODY.md` + `bodies/_template/`. | (a) Following the guide, a toy body passes the contract and geometry suites without core edits (the step 9 test is the proof). | spec_lint E5/E8; `test_body_registry.py` |

**Suggested order:**

* **1 → 2 → 4 → 5** first: safety and hygiene, each about a day, valuable even with only the
  Rover.
* Then **6 → 7 → 10**: the geometry seam, with no behaviour change.
* Then **8, 9, 11, 12, 13**, but only when a second body is decided.
* **14-18** are independent; **3, 16 and 17** are cheap.

Steps 1, 4, 6, 7 and 11 touch the safety or motion path, so per CLAUDE.md section 6 they need the
Thermos bug pass beside `/code-review`.

---

## 5. Open questions (to be asked one at a time)

1. Is a second body actually on the horizon, and which kind (quadruped, holonomic, arm)? That
   decides whether steps 8-13 are worth their cost, or whether to stop after step 10.
2. Should step 1 (fail closed on unvetted velocity) be raised as a plan section now, ahead of the
   rest?
3. Body plugins: in-tree `bodies/` packages, or separate pip packages through entry points?
4. Is it acceptable for step 6 to keep the old `robot.safety` constant names as aliases during the
   migration, or should the rename be a clean break?
