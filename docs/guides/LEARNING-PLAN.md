# Learning plan: the robotics and AI inside Rover

Written December 21, 2026, from `docs/ARCHITECTURE.md`, `docs/plans/ROADMAP.md`
and the section files under `docs/plans/ros-alignment/`.

Each module names the concept, where it lives in our code, what to read, and
one exercise you run in this repo. The exercises use the simulator only. None
needs the Rover, the Jetson or a paid call.

Pace: one module a week, about four hours. Modules 1 to 4 come first because
everything else sits on them. After that, pick by interest.

---

## Track A. The body and how it moves

### 1. Differential-drive kinematics and odometry

Built. The Rover is skid-steer, modeled as a differential drive.

- Concept: two wheel speeds become a forward speed and a turn rate. Integrate
  encoder ticks into an (x, y, heading) estimate. Odometry drifts and never
  jumps.
- Ours: `sim/mock_robot.py` (R0's continuous pose), `robot/hardware_robot.py`
  (the ESP32's `odl`/`odr`, 660 pulses per rev), `diff_drive_controller`
  inside `service/slam/`.
- Read: Lynch and Park, "Modern Robotics", chapter 13 (wheeled mobile robots).
  Thrun, Burgard and Fox, "Probabilistic Robotics", chapter 5 (motion models).
- Exercise: drive a square in the simulator through the twin's D-pad. Compare
  `GET /odometry` with ground truth at the end. Explain the gap.
- Check yourself: why does skid-steer slip more on a turn than on a straight?

### 2. Coordinate frames and the TF tree

Built (R3).

- Concept: `map`, `odom`, `base_link` and the sensor frames. Egocentric
  against allocentric. The `map` to `odom` offset is the drift SLAM corrected.
- Ours: `RobotInterface` against `WorldInterface` (CLAUDE.md rule 2),
  `tests/test_world_contract.py`, the URDF in `service/slam/`.
- Read: the ROS 2 tf2 concepts page. `docs/world/ARCHITECTURE.md`.
- Exercise: read `tests/test_world_contract.py`. For each assertion, say which
  frame the answer is in and why it belongs on that side of the wall.
- Check yourself: why would a mapper's pose jump on loop closure while
  odometry does not?

### 3. Motor control, feedback and timing

Built (R4, R7, 3.34, 3.35, 3.216).

- Concept: velocity commands, ramps, closed loops on encoder feedback, stall
  detection, heartbeats. Variable delay (40 to 150 ms in our chain) changes
  how you stop.
- Ours: `robot/ros_drive.py` (ramp down as the target nears), the 20 Hz
  `/wheels` loop in `robot/server.py`, the firmware fork under `firmware/`.
- Read: any introduction to PID control. Then `docs/motor-board/ARCHITECTURE.md`.
- Exercise: run `sim/fake_esp32.py` under `SIM_MOTOR_BOARD=fake`. Kill the
  host mid-move and watch the 200 ms heartbeat stop the wheels.
- Check yourself: what does the board's `T:0` do, and why does the host never
  send it?

---

## Track B. Sensing

### 4. Lidar and range sensing

Built (3.42).

- Concept: a 360-degree scan of ranges at about 10 Hz. Each point is cast at
  its own instant, so a turning robot sees a skewed scan.
- Ours: `robot/lidar_ld19.py`, `sim/fake_lidar.py`, the swept corridor in
  `robot/safety.py`.
- Read: "Probabilistic Robotics", chapter 6 (sensor models, the beam model).
- Exercise: run `SIM_LIDAR=fake`, plot one scan while pivoting and one while
  still. Measure the skew.
- Check yourself: why does the lidar driver live in the robot server and not
  in ROS?

### 5. Depth cameras and the floor

Built, partly switched off (3.159, 3.249.B failed on real frames).

- Concept: stereo depth, a depth grid by bearing, a floor band for things
  under the lidar plane. Where stereo fails: glossy floors, sunlight.
- Ours: `get_depth_grid`, the cone in `robot/safety.py`, the `unusable` zones
  (M3).
- Read: `docs/safety/ARCHITECTURE.md`, then 3.249's file for why drop zones
  failed.
- Exercise: in a test, mark one depth zone `unusable` and trace how the veto
  treats it. Then explain both wrong answers M3 prevents.

### 6. IMU and tilt

Planned on the Rover (3.247, 3.315.C failed its bar).

- Concept: accelerometer and gyro, pitch and roll, complementary or Madgwick
  filters, why a threshold on raw tilt fires on rugs.
- Ours: the tilt guard in 3.247's file.
- Exercise: read 3.315.C's result and write down what a better bar would have
  had to measure.

---

## Track C. Mapping and localization

### 7. Occupancy grids

Built (N1).

- Concept: cells that are unknown, free or occupied. Ray casting a scan into
  the grid. Why unknown must never look like free floor.
- Ours: the tri-state map from `get_map`, the 5 cm ROS grid.
- Read: "Probabilistic Robotics", chapter 9.
- Exercise: write a 30-line ray caster (Bresenham) that turns one simulator
  scan into a grid. Compare with what `world/` returns.

### 8. SLAM: pose graphs and loop closure

Built (R5, `slam_toolbox`). Long sessions planned (3.360).

- Concept: scan matching, a graph of poses, loop closure, relocalization on a
  saved map. Drift over long runs.
- Ours: `service/slam/`, the map lifecycle in `docs/ARCHITECTURE.md` ("The
  map"), 3.360's soak plan.
- Read: Grisetti and others, "A Tutorial on Graph-Based SLAM" (2010). The
  `slam_toolbox` README.
- Exercise: run the ROS stack on `SIM_MAP=complex_house` (it has a loop).
  Record `map` to `odom` before and after the loop closes.
- Check yourself: what does 3.360 measure that no simulator number can?

---

## Track D. Planning and navigation

### 9. Global and local planning in nav2

Built (R6, gates G1 to G4).

- Concept: costmaps and inflation, a grid planner (NavFn, `GridBased` in our
  config), a path follower (Regulated Pure Pursuit, `FollowPath`), goal and
  progress checkers.
- Ours: the nav2 yaml in `service/slam/`, judged on `SIM_MAP=scaled_house`.
- Read: the nav2 documentation's concepts and tuning guides.
- Exercise: change the inflation radius, send the same goal through a 90 cm
  door, and compare path length and clearance.

### 10. Frontier exploration

Built (the `explore` policy).

- Concept: frontiers between known and unknown space, reachability, choosing
  where to look next.
- Ours: `brain/explore.py`, `brain/frontier.py`, `brain/goal_policy.py`, the
  frozen `tests/frontier_reference.py`.
- Read: Yamauchi, "A Frontier-Based Approach for Autonomous Exploration"
  (1997).
- Exercise: run a survey on `starter_house` and on one
  `procthor:val:<n>` plan. Count goals and meters to full coverage.

### 11. Predicting movers

Planned (3.234).

- Concept: tracking people and pets in the scan, short-horizon prediction,
  constant-velocity and Kalman filters, false tracks.
- Ours: `sim/movers.py`, 3.234's plan.
- Read: "Probabilistic Robotics", chapter 3 (the Kalman filter).
- Exercise: with `SIM_MOVERS` on, log a mover's scan clusters and fit a
  constant-velocity track by hand.

---

## Track E. Safety engineering

### 12. Layered vetoes and arbitration

Built (M4, 3.18, 3.19, 3.22, B3).

- Concept: defense in depth. Each layer may only slow or stop. Driver rank,
  authority that lapses on silence, a latched Stop. Three failsafes that each
  see a different failure.
- Ours: `robot/safety.py`, `robot/server.py`, `docs/safety/`,
  `control/drills.py`.
- Read: `docs/ARCHITECTURE.md` ("Safety", "One move, end to end").
  `AGENT-HARNESS.md`.
- Exercise: run each drill in `control/drills.py` and match every log line to
  the failsafe that caught it.
- Check yourself: why does `collision_monitor` run in approach mode and not as
  a stop zone?

### 13. Measuring safety on ground truth

Built (`tests/footprint_sweep.py`). Braking and speed by clearance planned
(3.236).

- Concept: stopping distance as a function of speed, judging a veto against
  truth instead of its own readings.
- Exercise: run the footprint sweep, then reread 3.17's "flaky 18.0 cm"
  story and explain why it was a reading and the truth was 25 cm.

---

## Track F. Perception and models

### 14. Open-vocabulary detection and CLIP

Built (P22 to P24). On the Jetson at 15 W: median 61 ms, p90 110 ms a frame
(3.33).

- Concept: detectors that take words as classes (YOLOE), segmentation crops,
  image and text embeddings in one space (CLIP), a match gate (P >= 0.8),
  precision and recall.
- Ours: `brain/perceive.py`, `brain/perceive_lab.py`,
  `control/perception_eval.py`.
- Read: Radford and others, "Learning Transferable Visual Models From Natural
  Language Supervision" (CLIP, 2021).
- Exercise: score one pinned frame set with `control/perception_eval.py` at
  two gate values. Keep GPU and CPU rows apart (P24).

### 15. Vision-language models and the tier ladder

Built (3.80).

- Concept: VLMs answer questions about images. Cheapest answer first: YOLOE
  and CLIP, then local Qwen2.5-VL-3B, then Claude on Bedrock. A lower tier
  never undoes a higher one. Calibration and when to ask.
- Ours: `brain/tiered.py`, `brain/local_vlm.py`, `brain/arrival.py`,
  `service/vision_analyze/`.
- Read: `docs/perception/ARCHITECTURE.md`. 3.91's file on answers that
  disagree over time.
- Exercise: replay one recorded walk under another model with
  `control/walk_replay.py` and compare the scorecards from `walk_eval`.

### 16. Running models on the edge

Built (TensorRT Edge-LLM, 4-bit Qwen).

- Concept: quantization (INT4, AWQ), ONNX and TensorRT engines, unified 8 GB
  memory, latency budgets, a kill order under memory pressure.
- Ours: `tools/trt/`, `tools/jetson/`, the "Budgets" table in
  `docs/ARCHITECTURE.md`.
- Read: the AWQ paper (Lin and others, 2023). NVIDIA's TensorRT developer
  guide, overview chapter.
- Exercise: explain each slice of the 8 GB pie and which process dies first.

---

## Track G. Decision making

### 17. Behavior trees

Built (py_trees in the tiered policy).

- Concept: sequences, fallbacks, ticks, success and failure. Rules that must
  never bend stay outside the tree.
- Ours: `brain/tree.py`, the "Decisions" section of `docs/ARCHITECTURE.md`.
- Read: Colledanchise and Ogren, "Behavior Trees in Robotics and AI" (2018),
  chapters 1 and 2.
- Exercise: print the "whom to ask" tree from the code and walk one frame
  through it by hand.

### 18. Mission state machines and failsafes

Built (B0 to B3).

- Concept: a mission's states and outcomes (`found`, `arrived_unconfirmed`,
  `exhausted`, `out_of_budget`, `cancelled`), timeouts, failure budgets.
- Ours: `control/mission_runner.py`, `control/brain_server.py`.
- Exercise: unplug the cloud in a simulated mission and confirm the arrival
  ends `arrived_unconfirmed`, never `found`.

### 19. A planning model for the search

Planned, mocked (3.307).

- Concept: a slower deliberation tier above the reactive one.
- Exercise: read 3.307's bars and say which ones a mock can and cannot prove.

---

## Track H. Learning

### 20. Behavior cloning from an oracle

Built (the learned goal ranker, stage 1).

- Concept: supervised learning of an expert's choices, distribution shift.
- Ours: `evaluations/goal-learn-396/`, `tests/goal_features_reference.py`.
- Read: Ross, Gordon and Bagnell, "A Reduction of Imitation Learning to
  No-Regret Online Learning" (DAgger, 2011).
- Exercise: list the ranker's input features and say which ones a real map
  could get wrong.

### 21. Reinforcement learning with PPO

Built (the ranker, stage 2, over about 1,000 ProcTHOR plans).

- Concept: policy gradients, advantage estimation (GAE), clipping, reward
  shaping (+1 found, -0.02 a goal, -0.01 a meter). Learning ranks only what
  the rules allow.
- Read: Schulman and others, "Proximal Policy Optimization Algorithms"
  (2017). OpenAI's "Spinning Up" PPO page.
- Exercise: change one reward weight in a short training run and compare
  goals and meters per find.

### 22. Learning from people

Recorder built in the simulator (3.335). Person taps parked (3.112).

- Concept: teleop demonstrations, behavior cloning then DAgger, a person's
  corrections as data.
- Exercise: record a short D-pad drive in the simulator and read what the
  recorder kept.

### 23. Distilling a large model into a small one

Planned (3.206).

- Concept: a frontier model labels frames, a small model is fine-tuned on
  them (LoRA).
- Read: Hu and others, "LoRA" (2021).
- Exercise: read 3.206's plan and write down where its labels could be wrong.

---

## Track I. Simulation

### 24. Grid simulators and sim-to-real

Built (four houses, ProcTHOR, noise S5, time in the loop S4).

- Concept: what a simulator must be honest about (timing, noise, contact),
  ground truth, the sim-to-real gap.
- Ours: `sim/`, the sim-honesty section (3.76 M1.5 to M1.11).
- Exercise: compare 3.342's finds on the Jetson (10 of 19) with the
  simulator's 39 of 40. List three causes you could test in the simulator.

### 25. Physics simulators and contact

Paused (3.329, 3.332: MuJoCo chosen in round 1, the comparison paused
December 6).

- Concept: rigid-body contact, friction, calibration against a real chassis,
  domain randomization. World models are deferred.
- Read: the MuJoCo documentation's "Overview" and "Computation" chapters.
- Exercise: read 3.332's criteria and say which need the Rover.

---

## Track J. The method

### 26. Data-driven engineering

How every module above got built.

- Write the metric and bar before measuring. Pair a stability metric with a
  progress metric. Record a failure as a failure.
- Read: CLAUDE.md section 7, then the "Tried, failed" table in ROADMAP.md.
- Exercise: pick one failed row and write the bar you would set for its next
  attempt.

---

## Order if you want one

Weeks 1 to 4: modules 1, 2, 4, 7.
Weeks 5 to 8: 8, 9, 10, 12.
Weeks 9 to 12: 14, 15, 17, 18.
Weeks 13 to 16: 20, 21, 24, 26.
Then the planned work as it comes up: 3, 5, 6, 11, 13, 16, 19, 22, 23, 25.
