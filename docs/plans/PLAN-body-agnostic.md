# Plan: a body-agnostic, config-driven platform

Status: **Final, 2026-12-01: decisions D-1 to D-10 settled by the user. Not started; nothing here is built, claimed or merged.**

* Date: 2026-12-01.
* Phase IDs: `Y1`-`Y21`. `Y` is unused elsewhere in `docs/plans/`.
* Source: the architecture audit of 2026-12-01 at `f570d6a`. Its evidence, `file:line` throughout,
  is in `docs-review/architecture-audit-2026-12-01.md` (D-10). This plan cites the audit's finding IDs (E4,
  C1, ...) rather than repeating the evidence.

**Scope (D-1):** Tiers 0-1 and 3 are scheduled. Tier 2 (a second, different body) is recorded,
not scheduled, until a body is chosen. Section 8 records every decision; D-2 and D-3 open with
Tier 2.

---

## 1. Why

The platform is built well for **one** body. Its walls hold:

* the brain is an HTTP client;
* ROS is sealed in its container;
* one conformance suite runs over every backend;
* the fake board and fake lidar run the real driver code.

But everything that describes **what the body is** lives in code, in core, and in copies:

* **The chassis is core code.** The footprint, the lidar mount and the speed cap are module
  constants in `robot/safety.py`.
  * They are imported by five `brain/` modules and the simulator.
  * They are copied into `robot/stairs_guard.py`, `robot/mover_tracker.py`, `world/nogo.py`, the
    xacro, `nav2.yaml` and `controllers.yaml` (E4).
* **The contract is skid-steer.** The verbs are FORWARD/REVERSE/LEFT/RIGHT, the velocity is
  `(left_rad_s, right_rad_s)`, and there is no twist and no capability model (E2, E3, E5).
* **The simulator is one differential-drive class.** The ROS stack is one Rover profile (E10,
  E11).
* **Safety fails open in one corner.** A body that accepts wheel velocities but reports no wheel
  state is driven **unvetted** (E6, `robot/safety.py:1571-1573`).
* **Config is strict only in the `brain:` block.** A misspelled `safety.min_distance_cm` is ignored
  and the 20 cm code default is used (C1, confirmed by running `get_robot()`).

**Today:** adding a quadruped or a holonomic base touches about 30 files in 6 packages, and
re-derives the safety proofs.

**Target:** about 5 files, all new and all the body's own. No edit in `brain/`, `control/`,
`world/`, `robot/safety.py` or `robot/server.py`.

## 2. Goal and non-goals

**Goal.** A new body is a description file, a backend, a sim kinematics model and a ROS profile.
The core reads the description; nothing in the core names the Rover.

**Non-goals:**

* **No behaviour change for the Rover.** Any phase that moves a number the Rover uses must leave
  the frozen references and the ground-truth sweep identical (section 3).
* **No new hardware work.** This plan is code and simulation only. The Rover's own open items
  (3b) are untouched, and no phase waits on the Rover.
* The brain stays an HTTP client; ROS stays in `service/slam/`. The walls are kept, not moved.
* No reopening of decided hardware (Jetson, no Hailo).
* Learned components (the goal ranker, CLIP gates) are not retrained here. A body with a different
  camera height may need that later; it is recorded as a consequence, not a phase.

## 3. Invariants every phase keeps

The rules every phase obeys, restated so a worker does not have to infer them:

1. **The frozen references answer identically:** `tests/frontier_reference.py`,
   `goal_features_reference.py`, `pivot_reference.py`, `vet_reference.py`, `tiered_reference.py`,
   `walk_reference.py`, `room_cut_reference.py`, `room_features_reference.py` and
   `oakd_geometry_reference.py`.
2. **Ground truth, not readings.** Any phase touching the veto re-runs `tests/footprint_sweep.py`
   and reports the minimum true clearance, before and after. Any decrease fails the phase.
3. **The wall linter stays green.** `tests/test_wall_linters.py` may lose registered duplicates
   (`MAX_DUPLICATES = 14`), never gain them.
4. **CLAUDE.md rules 1-6 hold.**
5. **Specs change in the same commit as the code** (decision 0001). The affected spec pairs are
   body, safety and ros, plus any new pair section 4 creates.
6. **Every phase is claimed first** (`plan_section.py claim`), on its own branch and worktree.
   It gets `/code-review`; a phase on the safety or motion path also gets the Thermos bug pass.
   Those phases are marked **[risky]** below.
7. **Acceptance criteria are copied into the phase's section file before work starts.** A failed
   criterion is recorded as failed (CLAUDE.md section 7).

## 4. Target architecture

```
bodies/
  rover/                     # the Waveshare UGV Rover: today's body, moved, not changed
    body.yaml                # the description (geometry, drive, sensors, actuators, verbs)
    calibration/<unit>.yaml  # per-unit measurements: lidar yaw, track_scrub, self box (D-5)
  _template/                 # Y21
robot/
  body.py                    # BodyDescription (frozen dataclass) + loader + validation
  interface.py               # RobotInterface + describe(); capability mixins (Y10)
  safety.py                  # reads a BodyDescription; vets a twist against a polygon (Y12)
  kinematics/                # diff_drive.py (left/right <-> twist), later holonomic.py
sim/kinematics/              # DiffDrive, Holonomic: the sim body's motion model (Y13)
service/slam/profiles/rover/ # xacro, controllers.yaml, nav2.yaml; footprint generated (Y14)
config/schema.py             # one typed, strict loader for config/robot.yaml (Y2)
```

**`BodyDescription`** holds:

* `name`;
* `footprint` (a polygon in the body frame, metres) and `rotation_centre`;
* `drive`: kind (`diff` / `holonomic` / `legged` / `none`), `max_v`, `max_vy`, `max_w`, and its
  kind's parameters (for `diff`: wheel radius, track, counts/rev);
* `sensors[]`: kind (`lidar2d`, `depth`, `rgb`, `imu`, `wheel_odom`), a mount pose, FOV and rate;
* `actuators[]`: e.g. `gimbal`, with limits and signs;
* `verbs`: the supported subset and the step quantum (`step_m`, today 0.30).

It is **served by the robot server** as `GET /body`. The brain and the twin read it there, never by
import.

**Selection (Tier 2; D-3 deferred).** `config/robot.yaml` gains `body: rover`, separate from `mode:`. Until then, Tier 1 loads `bodies/rover/` with no key. `mode` stays
the deployment kind (sim / hardware / teleop / replay); `body` picks the description, and with it
the backend's drive and the sim kinematics.

---

## 5. Phases

Each phase is meant to merge to `dev` on its own and leave the project coherent. Sizes are
working days for one session.

### Tier 0: worth doing for the Rover alone

#### Y1: Fail closed on unvetted motion [risky]

**Done 2026-12-01 as section 3.265:** every criterion met (`ros-alignment/3.265-y1-velocity-fail-closed.md`).

* **Finding:** E6.
* **Change:**
  * `SafetyController.vet_wheel_velocity` refuses a non-zero command when
    `get_wheel_state()` is not usable. It returns `(0, 0)` with the reason
    `wheel_state_unusable`.
  * `/wheels` and the wheel loop already apply whatever the vet returns.
* **Acceptance:**
  * **a.** A stub body that implements `set_wheel_velocity` but reports `unusable_wheels()`:
    `POST /wheels` with (1.0, 1.0) applies (0, 0) and the response names the reason.
  * **b.** `vet_reference` and `pivot_reference` are identical.
  * **c.** `footprint_sweep`'s minimum true clearance is unchanged.
  * **d.** *Progress pair:* the in-process mission sweep (the starts `tests/test_mission_ends.py`
    uses) gives the same outcome on every start.
  * **e.** A new contract test fails today on the stub and passes after: "a body that accepts
    velocities either reports wheel state or is refused".
* **Out of scope:** pivots with no usable scan stay allowed in Y1 (D-4). Y1B measures them.
* **Enforcing tests:** `tests/test_safety_fail_closed.py`; the new contract test.
* **Size:** 1 day.

#### Y1B: Measure blind pivots, then decide [risky]

**Done 2026-12-01 as section 3.271:** bar NOT met (contact 518/600 under dropout); the follow-up is Y1C (`ros-alignment/3.271-y1b-blind-pivots.md`).

* **Finding:** E6. Pivots with no usable scan are never refused (`robot/safety.py:962`).
* **Decision D-4, 2026-12-01 (the user):** measure first, decide later.
* **Change (measurement only):** a sweep that drops the scan at random points during pivots, over
  `footprint_sweep`'s starts, recording the true chassis clearance. No code change to the veto.
* **Acceptance (the bar is written before measuring):**
  * **Proposed bar, confirmed in the section file before the run:** no contact on any start, and
    true clearance ≥ `PIVOT_MARGIN_CM` (1.3 cm) on ≥ 95% of starts.
  * Met: the current design is recorded as final.
  * Not met: a follow-up phase refuses blind pivots. Its progress pair is the share of starts that
    can still turn away from a wall.
* **Enforcing test:** the sweep is pinned as `tests/test_blind_pivot_sweep.py` with the measured
  numbers.
* **Size:** 1.5 days.

#### Y1C: Refuse closing pivots when an expected scan is unusable [risky]

**Done 2026-12-02 as section 3.274:** contact 518 -> 0/600; turning away blind stays refused (P1 91% = control) (`ros-alignment/3.274-y1c-blind-pivot-refusal.md`).

* **Finding:** E6; Y1B's measurement (3.271): with the scan dropped mid-pivot the chassis touched on
  518 of 600 runs, from 0.1 s blind; 97% of dropouts longer than the car's `STALE_S` (0.3 s) touched.
* **Decision (the orchestrator, under the user's delegation, 2026-12-01):** scheduled after Y6 and
  before Y7. For now "a scan is expected" is a `RobotInterface` fact the backend reports; Y7 later
  moves it into `BodyDescription`.
* **Change:** in `SafetyController.pivot_blocked()` (so `pivot_scale()`), a body that expects a
  scan but whose scan is unusable now refuses a non-zero rotation (`pivot clamped: scan_unusable`).
  A body that expects none (teleop, replay, scan-less test doubles) keeps today's rule, as 3.265 split
  "no wheel state" from `awaiting_feedback`. The phase decides, on its progress number, whether a
  turn **away** from the last usable scan's returns may still go ahead blind.
* **Acceptance (written in its section before its run):**
  * **Bar:** on Y1B's dropout arm (`tests/blind_pivot_sweep.py`), no contact on any run, and true
    gap >= `min(G0, 1.0 cm)` (`G_BAR_CM`) on 100%.
  * **Input to the bar:** with a usable scan the true gap keeps 1.3 cm (`PIVOT_MARGIN_CM`) on only
    30.5% of runs (minimum 1.01 cm; the margin is kept against 1-degree returns, not the true
    rectangle), so the bar is written against 1.0 cm, not 1.3.
  * **Progress pair:** the share of starts that can still turn away from a wall: over the sweep's
    starts with gap < 3 cm and >= 30 degrees of room one way (3.19 criterion 3's set), the share
    that turn >= 30 degrees away once the scan is back; and how many are held still while it is not.
  * `tests/pivot_reference.py` identical; `test_pivot_safety.py`, `test_footprint_safety.py`
    unchanged; `test_blind_pivot_sweep.py`'s numbers re-pinned.
* **Enforcing test:** `tests/test_blind_pivot_sweep.py`, re-pinned.
* **Size:** 1.5 days.

#### Y2: One strict, typed config loader

**Done 2026-12-01 as section 3.269:** criteria a-c met; d met for its stated scope (`robot/server.py`'s fallbacks gone, grep 0), with one default pair, `brain.tick_timeout_s`, kept and pinned because the robot server may not load `control/`; it and two other items go to Y3 (`ros-alignment/3.269-y2-config-schema.md`).

* **Finding:** C1.
* **Change:**
  * `config/schema.py` loads `config/robot.yaml` once into typed blocks.
  * Unknown keys raise in **every** block, not just `brain:`.
  * Safety numbers are range-checked.
  * `robot/factory.py`, `world/factory.py` and `robot/server.py` read from it.
  * `load_brain_config()` keeps its own validation; the schema delegates the `brain:` block to it.
* **Acceptance:**
  * **a.** A misspelled key in each of `safety`, `sim`, `hardware`, `battery`, `server`, `drive`,
    `world`, `teleop`, and at top level, raises at start, naming the key.
  * **b.** `min_distance_cm` outside [5, 100] and `watchdog_timeout_s` outside (0, 5] raise. The
    bounds are written into the section file before work.
  * **c.** The shipped `robot.yaml` loads unchanged.
  * **d.** No default is defined twice: `robot/server.py:553-556`'s fallbacks are deleted, and a
    grep for them returns 0.
* **Enforcing tests:** `tests/test_config_schema.py`, parametrised over the blocks; an extension
  to `tests/test_config_and_factory.py`.
* **Size:** 2 days.

#### Y3: Config single-source and parity

**Done 2026-12-01 as section 3.273:** criteria a-c met. The yaml `brain:` block is full and equal to `DEFAULTS` but for `tick_interval_s` (0.25 runs; listed with its reason); 121 variables in a generated `docs/guides/ENV.md`; `""` is unset but for seven named exceptions. `brain.tick_timeout_s` and the brain's `server.allowed_origins` parse stay two definitions, pinned equal (one would make `control/` import `config/`). `ros-alignment/3.273-y3-config-parity.md`.

* **Findings:** C2, C5.
* **Change:**
  * Resolve `brain.tick_interval_s` (0.25 in yaml, 0.0 in code).
  * Keep the yaml `brain:` block full and pin it equal to DEFAULTS (D-6, decided 2026-12-01). A
    deliberate difference is listed by name in the test with its reason; `tick_interval_s` is the
    first to be resolved or listed.
  * One rule for an empty environment variable (`""` is unset), with listed exceptions.
  * A generated `docs/guides/ENV.md`.
  * Pin the unpinned pairs: `MOVE_M` in `hardware_robot.py` and `ros_drive.py`; `HOLD_*` in
    `app.js` and `ros_drive.py`.
* **Acceptance:**
  * **a.** A parity test lists every yaml/default divergence and passes with none unexplained.
  * **b.** Every `os.environ` read in `brain/ control/ robot/ world/ sim/` appears in `ENV.md` (an
    AST scan).
  * **c.** The empty-value rule holds for every variable not on the exception list.
* **Enforcing tests:** `tests/test_config_parity.py`, `tests/test_env_registry.py`.
* **Size:** 2 days.

#### Y4: A graceful shutdown commands a stop [risky]

**Done 2026-12-01 as section 3.268:** criteria a-c met; scope widened to a signal-time stop + SHUTTING_DOWN latch, measured max 2.1 ms (`ros-alignment/3.268-y4-shutdown-stop.md`).

* **Finding:** factor 9.
* **Change:**
  * The robot server's lifespan `finally` calls `robot.stop()` then `close()` (each guarded),
    before cancelling its loops.
  * Add a SIGTERM drill to `control/drills.py`.
* **Acceptance:**
  * **a.** In process: after app shutdown, the backend has recorded a stop.
  * **b.** Live, under `SIM_MOTOR_BOARD=fake`: SIGTERM while driving. The fake board reads zero
    setpoints within 100 ms of the signal (today: up to the 200 ms heartbeat). This is measured
    over 20 runs and the maximum is reported.
  * **c.** The exclusive desktop lock is held for (b) (rule 7).
* **Enforcing tests:** `tests/test_shutdown_stops.py`; the drill's log.
* **Size:** 1 day.

#### Y5: A layering test for every package

**Done 2026-12-01 as section 3.266:** every criterion met (`ros-alignment/3.266-y5-layering-test.md`).

* **Findings:** L1, L2, L3.
* **Change:**
  * An AST import-graph test with one table of allowed package edges.
  * Fix `robot/server.py:3244-3253` by moving the house swap's sim imports behind a factory
    function.
  * Fix `robot/lidar_ld19.py:53` → `hardware_robot` (move `open_serial` to `robot/serial_port.py`).
  * Fix `robot/mover_tracker.py:37` → the lidar driver.
* **Acceptance:**
  * **a.** The test fails at `f570d6a` on those three edges and passes after.
  * **b.** `brain → robot.safety` is listed as *allowed until Y8*, with that note in the table.
  * **c.** Lazy imports are checked as well as top-level ones.
* **Enforcing test:** `tests/test_layering.py`.
* **Size:** 1 day.

### Tier 1: the geometry seam, with no behaviour change

#### Y6: Shared safety types out of `robot/safety.py`

* **Status:** Done 2026-12-01 as section 3.270: (a) not met for FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M, CREEP_MARGIN_CM (brain/felt.py, dock.py, explore.py); they move with Y7/Y8. The types went to `robot/motion.py`.
* **Change:**
  * Move `SafetyViolation`, `scan_points_cm` and `verb_speed_m_s` to `robot/interface.py` (or
    `robot/motion.py`), with re-exports kept.
  * Today the brain and control import these (`brain/explore.py:69`, `dock.py:203,760,840`,
    `inventory.py:127`, `agent.py:30`, `control/mission_runner.py:95`, `remote_robot.py:52`).
* **Acceptance:**
  * **a.** No import in `brain/` or `control/` names `robot.safety` except `brain/agent.py`'s
    `SafetyController` (the in-process rule-based agent; D-7, decided 2026-12-01).
  * **b.** The suite and the references are identical.
* **Enforcing test:** `tests/test_layering.py`, with the allowed-edge table narrowed.
* **Size:** 0.5 day.

#### Y7: `BodyDescription`, Rover only [risky]

**Done 2026-12-02 as section 3.277:** criteria a-f met (sweep and cone digests identical); "a scan is expected" stays a backend fact (decision 1); `robot/tilt_guard.py` `HALF_TRACK_M` and `hardware_robot.py` `MOVE_M` are left for Y8 (`ros-alignment/3.277-y7-body-description.md`).

* **Change:**
  * Add `robot/body.py` and `bodies/rover/body.yaml`, holding today's numbers exactly: footprint
    0.253 × 0.231, lidar at x 0.040, wheel radius 0.040, track 0.172, 660 counts/rev, max_v 0.6,
    step 0.30, and the gimbal limits.
  * Add `RobotInterface.describe()` and `GET /body`.
  * `robot/safety.py` reads its geometry from the description. The old constant names stay as
    aliases until Y8 (D-8, decided 2026-12-01).
  * **Calibration (D-5, decided 2026-12-01):** per-unit measurements (lidar yaw, `track_scrub`,
    the lidar self box) move to `bodies/rover/calibration/<unit>.yaml`.
    * The unit is named by `hardware.unit` / `PICAR_UNIT`.
    * Precedence: env > calibration file > `body.yaml`'s nominal values.
    * The file starts with today's values, `[PLACEHOLDER]`s kept as such.
* **Acceptance:**
  * **a.** Every frozen reference is identical.
  * **b.** `footprint_sweep` is unchanged.
  * **c.** `describe()` is in the contract suite for all 8 backends.
  * **d.** The wall linter checks `body.yaml` against the xacro, `nav2.yaml` and
    `controllers.yaml`: one source, the same agreement.
  * **e.** Today's overrides (`LIDAR_YAW_DEG`, `TRACK_SCRUB`, `ROBOT_LIDAR_SELF_BOX_CM`) still win,
    each pinned by a test. A missing unit file on `mode: hardware` raises, naming the path; sim
    and teleop use the nominal values.
  * **f.** `CHASSIS_WIDTH_CM = 16.5` is either derived from the footprint or kept, but the cone's
    width now has a stated source. The decision is recorded, and the cone's answers stay
    identical (the reference pins it).
* **Enforcing tests:** `tests/test_body_description.py`; `test_wall_linters.py` re-pointed.
* **Size:** 3 days.

#### Y8: Consumers read the description; copies deleted [risky]

**Done 2026-12-02 as section 3.278:** (a) FAILED by exactly the two names kept for the frozen `tests/pivot_reference.py` (the user's decision), every other hit gone; (b), (c) (sweep, cone and mission digests identical) and (d) met. `robot/tilt_guard.py` `HALF_TRACK_M` and `hardware_robot.py` `MOVE_M` done; `HALF_BASE_M`, `hazards.KEEPOUT_R_M` and the sim's tilt limits are recorded for later (`ros-alignment/3.278-y8-description-consumers.md`).

**Follow-up 3.420 (2026-12-24): `CREEP_M_S` and `CREEP_MARGIN_CM` are body-independent** and stay in `robot/motion.py`, not body.yaml. Every clearance is turned into a distance from the body's leading edge before a bar is compared (the scan through `Geometry`, the depth grid through `safety.sensor_to_bumper_cm`), so the creep margin is the gap kept past that edge at any size. It took its 3 cm from `CORRIDOR_SIDE_MARGIN_CM`, which this phase kept in the safety layer as "a margin, not geometry" (decision 6); it sits with that one, `PIVOT_MARGIN_CM`, `DROP_MARGIN_CM`, `T_REACT_S` and `DECEL_M_S2`. What could set them per body (a range sensor's accuracy, braking) is not in the description; a second body that differs there moves the whole family together (`ros-alignment/3.420-creep-into-body.md`).

* **Change:**
  * These read the description: `brain/explore.py`, `arrival.py`, `hazards.py`, `dock.py` and
    `felt.py` (over `GET /body` via `RemoteRobot`); `world/nogo.py`; `robot/stairs_guard.py` and
    `robot/mover_tracker.py`; `sim/grid_world.py`, `sim/mock_robot.py` and `sim/fake_lidar.py`.
  * `brain/explore.py`'s `VERB_STEP_M` comes from `verbs.step_m`.
  * The aliases from Y7 are removed.
  * Removes `brain/felt.py`, `dock.py` and `explore.py` from `SAFETY_ALLOWED_UNTIL_Y8` in `tests/test_layering.py` (3.270 left them there for FOOTPRINT_LENGTH_M, FOOTPRINT_WIDTH_M and CREEP_MARGIN_CM).
* **Acceptance:**
  * **a.** `grep -rE "FOOTPRINT_|LIDAR_X_M|VERB_STEP_M|HALF_WIDTH_M"` outside `robot/body.py`,
    `bodies/` and `tests/` returns 0.
  * **b.** In `brain/` and `control/`, only `brain/agent.py` imports `robot.safety` (D-7). The
    layering test names that one edge.
    * `robot.safety` stays in the brain process's `sys.modules` allow-list
      (`tests/test_brain_server.py`), because `control/mission_runner.py:58` loads `brain.agent`
      for the `frontier` policy.
    * The agent's in-process `SafetyController` gets its geometry from `RemoteRobot.describe()`
      (`GET /body`), never from a constant: a test pins that it matches the robot server's.
  * **c.** The references, the sweep and the in-process mission sweep are identical.
  * **d.** One live sim mission through the brain's HTTP API (rule 7.2) ends as it did before.
* **Enforcing tests:** `test_layering.py` (no geometry import outside the body module);
  `test_brain_server.py`.
* **Size:** 3 days.

#### Y9: Geometry conformance, per body [risky]

* **Change:** generalise `tests/footprint_sweep.py` into a suite that runs per body. It drives the
  body at obstacles in the sim and checks the true clearance against **that body's** footprint.
* **Acceptance:**
  * **a.** The Rover passes with today's minimum clearance.
  * **b.** A test body whose `body.yaml` understates its footprint by 3 cm **fails**: the suite
    catches a wrong description.
  * **c.** It runs in the fast tier, or the timing tier if over its budget (3.255).
* **Enforcing test:** `tests/test_body_geometry_conformance.py` (since 3.414, each body's sweep is in
  `tests/test_body_geometry_<body>.py`).
* **Size:** 2 days.

**Done 2026-12-02 as section 3.294:** (a) met (the Rover passes, closest approach 19.7 cm = footprint_sweep's own), (b) met in both readings (1.5 cm a face is caught by the pivots alone: straight runs still stop at 18.16 cm), (c) per test met and the file's 150 s serial bar FAILED (176 s; kept in the fast tier, xdist spreads it), plus (d) a correct 320 x 270 mm body passes, (e) the sim collides a test body at its size, (f) the Rover's sweep digests identical. Test bodies under `tests/fixtures/bodies/`, no registry (`ros-alignment/3.294-y9-geometry-conformance.md`).

### Tier 2: recorded, not scheduled (D-1, decided 2026-12-01: no second body yet)

#### Y10: Capabilities

* **Change:**
  * The description declares capabilities.
  * The server and safety gate on them instead of on `getattr` or `unusable`.
  * `look_*` become non-abstract, refused without a gimbal.
  * Capability mixins go in `robot/interface.py`.
* **Acceptance:**
  * **a.** A stub body with no gimbal, no wheels and a twist drive passes the contract with no
    stub methods.
  * **b.** A route for a capability the body lacks answers 409 `capability_missing`.
  * **c.** The Rover's capabilities are identical to today's behaviour.
* **Enforcing test:** the contract suite, with capability-parametrised skips.
* **Size:** 3 days.

#### Y11: Body registry, and a registry-driven contract suite

* **Change:**
  * `body:` is read separately from `mode:`.
  * Bodies are found in-tree (`bodies/*`) and through entry points (`vision_picar.bodies`)
    (D-2, deferred with Tier 2).
  * The contract fixture is built from the registry; the `if/elif` goes.
* **Acceptance:**
  * **a.** A toy body in a test-only package is registered and run by the contract and geometry
    suites, with no edit under `tests/` or `robot/`.
  * **b.** Every registered body is in the conformance run (a test fails if one is skipped).
* **Enforcing tests:** `tests/test_body_registry.py`; the registry-driven
  `test_robot_contract.py`.
* **Size:** 2 days.

#### Y12: Twist in the safety core [risky]

* **Change:**
  * The swept-region and pivot vets take (vx, vy, wz) and the footprint polygon.
  * The diff-drive `left/right ↔ twist` conversion moves to `robot/kinematics/diff_drive.py`.
  * `POST /twist` sits beside `/wheels`, under the same arbitration and the same vet.
* **Acceptance:**
  * **a.** For the Rover, every frozen reference and the sweep are identical.
  * **b.** A holonomic stub's strafe toward a wall stops with a true clearance ≥ `min_distance_cm`
    over the geometry-conformance starts.
  * **c.** *Progress pair:* the same stub still closes distance to an open goal (the share of
    starts that reach it is written before the run).
  * **d.** `/wheels` behaves as before for diff bodies.
* **Enforcing tests:** `tests/test_twist_veto.py`; the references.
* **Size:** 5 days.

#### Y13: Simulator kinematics plug-in

* **Change:** `MockRobot(kinematics=...)` with `DiffDrive` (today's maths, moved) and `Holonomic`.
  The body server and sensor server take the body name.
* **Acceptance:**
  * **a.** The Rover sim is identical (the references, `test_robot_contract`).
  * **b.** A holonomic sim body passes the contract and the geometry conformance.
* **Enforcing tests:** the contract suite; Y9.
* **Size:** 3 days.

#### Y14: ROS body profiles

* **Change:**
  * Add `service/slam/profiles/<body>/` and a `body:=rover` launch argument.
  * Generate the xacro's geometry and nav2's footprint from `body.yaml` at image build or at
    launch.
  * Rebuild the image under its own tag (never `:latest` from a branch).
* **Acceptance:**
  * **a.** Under `body:=rover`, nav2's G1-G4 on `scaled_house` give the same verdicts as the last
    recorded run (3.211.C).
  * **b.** The wall linter has one fewer registered duplicate per generated value.
* **Enforcing tests:** `test_wall_linters.py`; the G1-G4 harness.
* **Size:** 4 days.

#### Y15: The brain's verbs and the cloud prompts from the description

* **Change:**
  * `brain/navigate.py`'s `ACTIONS`, `brain/tiered.py`'s direction map, and the cloud prompt enum
    come from `verbs`.
  * The camera height in the prompts comes from the `rgb` sensor's mount.
  * `service/vision_analyze/` gets the vocabulary in the request, not in its copy.
* **Acceptance:**
  * **a.** For the Rover, the prompts are byte-identical.
  * **b.** A body with `STRAFE_L`/`STRAFE_R` gets them in the enum.
  * **c.** The mirror tests (`test_review_376h2.py`) still pass.
* **Enforcing test:** `tests/test_verb_vocabulary.py`.
* **Size:** 2 days.
* **Cost:** a paid prompt check is *not* part of acceptance. Real-model behaviour for a new
  vocabulary is a later, separately approved spend.

### Tier 3: independent, in any order

#### Y16: Mission policy registry

**Done 2026-12-02 as section 3.295:** criteria a and b met, plus c-f (no name comparison left, mission sweep and live mission identical, messages unchanged). The brain server's own `CLOUD_POLICIES` is a follow-up after 3.285 (`ros-alignment/3.295-y16-policy-registry.md`).

* **Finding:** D1.
* **Change:** a `MissionPolicy` protocol and a registry. `POLICIES` is derived from it, and the
  `policy ==` sites in `control/mission_runner.py` become methods.
* **Acceptance:**
  * **a.** `tiered_reference` and the mission-end tests are identical.
  * **b.** A toy policy registered in a test runs a mission end to end through `MissionRunner`.
* **Enforcing test:** `tests/test_policy_registry.py`.
* **Size:** 3 days. **[risky]**: it touches the `MissionRunner` loop.

#### Y17: Models in one config file

**Done 2026-12-02 as section 3.284:** criteria a-c met, plus d-g (values byte-identical, both Lambda zips ship the file, a missing file fails at import). Nothing deployed (`ros-alignment/3.284-y17-models-config.md`).

* **Finding:** C3.
* **Change:** `config/models.json` holds the IDs, regions, prices and choices. It is read by the
  brain, the Lambda and the admin, and the CloudFormation defaults are checked against it.
* **Acceptance:**
  * **a.** No model-ID literal remains outside `models.json` and `tests/` (grep).
  * **b.** The `serverless.yaml` defaults equal `models.json`.
  * **c.** No deploy is part of this phase; a deploy is asked for separately.
* **Enforcing test:** `tests/test_models_parity.py`.
* **Size:** 2 days.

#### Y18: One mission ID end to end; logging always on

* **Findings:** O1, O2.
* **Change:**
  * An `x-mission-id` header goes from the brain to the robot server, the local VLM and the cloud,
    and is logged on every hop. The robot's counter is joined to it.
  * A stderr handler at INFO is always installed; `LOG_FORMAT=json` is optional.
  * The `print(` calls in server code are replaced.
* **Acceptance:**
  * **a.** In one sim mission, every log line from both servers and every recorded cloud call
    carries the same ID.
  * **b.** The vision service logs it.
* **Enforcing test:** `tests/test_trace_header.py`.
* **Size:** 2 days.

**Done 2026-12-02 as section 3.309:** a and b met in the simulator (every line of both servers and all 15 cloud calls carried the ID; the vision service logs it, shipping with its next Lambda deploy). Follow-up 3.375 carried the ID to the ROS bridge; its live check on the real ROS stack is open (`ros-alignment/3.309-y18-mission-trace.md`, `3.375-y18-ros-mission-id.md`).

#### Y19: Security hardening

**Done 2026-12-01 as section 3.267:** every criterion met (`ros-alignment/3.267-y19-security.md`). **The stack change is NOT deployed:** deploying `cloudformation/serverless.yaml` is the user's decision. Five follow-ups are open in the section file.

* **Findings:** S1-S5.
* **Change:**
  * `hmac.compare_digest` in both `require_secret`s.
  * The brain's CORS comes from config.
  * `mode: hardware` refuses to start without `APP_SHARED_SECRET` unless `PICAR_INSECURE=1`.
  * `run.sh` checks that the secrets file's mode is 600.
  * Scope `bedrock:InvokeModel` to the inference-profile and foundation-model ARN patterns.
* **Acceptance:**
  * **a.** Each change has a test that failed first.
  * **b.** cfn-lint passes.
  * **c.** The stack change is not deployed by the phase.
* **Enforcing tests:** `tests/test_auth_gate.py`; `test_cfn_templates.py`.
* **Size:** 1.5 days. **[risky]**: CloudFormation.

#### Y20: Release hygiene

* **Findings:** factors 2 and 5.
* **Change:**
  * Lockfiles with hashes (root, Lambda, vision_analyze), and base images pinned by digest.
  * A `VERSION` file carrying the release tag, reported in `/health`.
  * A versioned twin prefix.
* **Acceptance:**
  * **a.** `pip install --require-hashes -r requirements.lock` in a fresh venv passes the suite.
  * **b.** `/health` reports the tag.
* **Enforcing test:** `tests/test_lockfiles.py`.
* **Excluded:** the Jetson's release directories (a symlink flip with offline rollback). They
  change how the board is updated, which is the user's call (3b), so they are a separate,
  approved phase.
* **Size:** 2 days.
* **Status:** part A done 2026-12-02 as section 3.289 (a FAILED as written, no lock regression); part B 3.310.

#### Y21: A new-body guide and template (after Y11)

* **Change:** `docs/guides/NEW-BODY.md` and `bodies/_template/`.
* **Acceptance:** following the guide, the toy body from Y11 passes the contract and geometry
  suites with no core edit. Y11's test is the proof.
* **Enforcing tests:** spec_lint E5/E8; `test_body_registry.py`.
* **Size:** 1 day.

---

## 6. Order and dependencies

```mermaid
flowchart LR
    Y1 --> Y7
    Y1 --> Y1B --> Y1C
    Y6 --> Y1C --> Y7
    Y2 --> Y3
    Y2 --> Y7
    Y5 --> Y6 --> Y7 --> Y8 --> Y9
    Y9 --> Y10 --> Y11 --> Y21
    Y9 --> Y12 --> Y13 --> Y14
    Y10 --> Y15
    Y4
    Y16
    Y17
    Y18
    Y19
    Y20
```

**Sequence (D-1: no second body chosen yet):**

1. **Tier 0:** Y1, Y4, Y5, Y2, Y3, then Y1B (and Y1C, after Y6 and before Y7). About 8.5 days. Each is worth having for the Rover.
2. **Tier 1:** Y6, Y7, Y8, Y9. About 8.5 days. The seam, with no behaviour change. **Done 2026-12-02** (3.270, 3.277, 3.278, 3.294).
3. **Stop and review.** Tier 2 starts only when a second body is chosen; until then it is
   recorded, not scheduled.
4. **Tier 3** phases are taken when convenient. Y18 and Y19 are cheap and high-value.

**Total:** Tiers 0-1 are about 17 days. Tier 2 is about 19 days. Tier 3 is about 10.5 days.

## 7. How this maps onto the section workflow

* **Each `Y` phase becomes one plan section when it starts:** `python tools/plan_section.py new
  <slug> "<title>"` reserves the number, and the section file cites its `Y` ID and copies its
  acceptance criteria verbatim before any work (D-9, decided 2026-12-01).
* This plan file keeps a status line per phase, updated at merge, like the other `PLAN-*.md`
  files.
* **Merge order follows section 6.** A phase that changes the veto never shares a branch with one
  that changes config.

## 8. Decisions

| ID | Question | Answer |
|---|---|---|
| D-1 | Is a second, different body planned, and which kind? | **Decided 2026-12-01 (the user): none yet. Tiers 0-1 are scheduled; Tier 2 is recorded, not scheduled.** |
| D-2 | Body plugins in-tree (`bodies/`) or as separate pip packages (entry points)? | *Deferred with Tier 2 (D-1).* Default when it opens: in-tree first |
| D-3 | A new `body:` key beside `mode:`, or fold it into `mode:`? | *Deferred with Tier 2 (D-1).* Tier 1 loads `bodies/rover/` with no key. Default when it opens: a new `body:` key |
| D-4 | Should a wheeled body with no usable scan be refused pivots too (today allowed by design, `robot/safety.py:962`)? | **Decided 2026-12-01 (the user): measure first, decide later.** Not in Y1; Y1B measures. |
| D-5 | Per-unit calibration (lidar yaw, `track_scrub`, self box): where? | **Decided 2026-12-01 (the user): `bodies/<body>/calibration/<unit>.yaml`; env still overrides.** In Y7. |
| D-6 | Y3: yaml `brain:` block vs the code defaults? | **Decided 2026-12-01 (the user): keep it full, pinned equal to DEFAULTS; deliberate overrides listed by name.** |
| D-7 | The rule-based agent (`brain/agent.py`) runs `SafetyController` in process. Keep it as the one allowed `brain → robot.safety` import? | **Decided 2026-12-01 (the user): yes, the one named exception.** It keeps `robot.safety` in the brain process, so Y8(b) is worded for that. |
| D-8 | Y7: keep the old `robot.safety` constant names as aliases until Y8, or a clean break? | **Decided 2026-12-01 (the user): aliases until Y8, then removed.** |
| D-9 | Where does this plan live? | **Decided 2026-12-01 (the user): its own file, `docs/plans/PLAN-body-agnostic.md`; each phase becomes a 3.N section when started.** |
| D-10 | Commit the audit so the plan's citations resolve? | **Decided 2026-12-01 (the user): yes, as `docs-review/architecture-audit-2026-12-01.md`, alongside the plan.** |
