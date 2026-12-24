# Learning plan: the robotics and AI inside Rover

Written December 21, 2026, from `docs/ARCHITECTURE.md`, `docs/plans/ROADMAP.md`
and the section files under `docs/plans/ros-alignment/`. Updated December 23:
the modules now carry the same names, numbers and order as the stories and the
[Learn page](https://eldolor.github.io/rover-site/learn/) on the site.

Each module names the concept, where it lives in our code, what to read, one
exercise you run or work through in this repo, and our stories about it. The
exercises need no Rover, no Jetson and no paid call.

Pace: one module a week, about four hours. The order at the end puts the ones
everything else sits on first.

---

## Foundations

### 1. Robot architecture: The whole robot on one page

Built.

- Concept: the programs the robot is split into, what each one owns and how
  they talk over HTTP.
- Ours: `robot/server.py`, `control/brain_server.py`, `service/slam/`,
  `service/local_vlm/`, `service/vision_analyze/`, `web-twin/`.
- Read: `docs/ARCHITECTURE.md`.
- Exercise: start both servers, run one search from the phone page, and match
  each step you saw to a program.
- Check yourself: why are the brain and the robot server two processes on one
  board?
- Stories:
  - [Robot architecture: Can a small robot find the thing you ask for?](https://eldolor.github.io/rover-site/articles/robot-architecture-teaching-a-car-to-look/)
  - [ROS 2: Three cables and a fence, how the robot's parts were meant to talk](https://eldolor.github.io/rover-site/articles/ros2-one-brain-three-links/)
  - [Watchdogs and failsafes: What stops the robot when its own software fails?](https://eldolor.github.io/rover-site/articles/watchdogs-two-processes-three-failsafes/)

### 2. ROS 2: Kept in a box

Built in the simulator. Off by default.

- Concept: nodes, topics and a URDF. ROS 2 does SLAM, route planning and wheel
  kinematics, and nothing outside its container imports it.
- Ours: `service/slam/`,
  `service/slam/src/picar_description/urdf/picar.urdf.xacro`,
  `tests/test_ros_containment.py`.
- Read: the ROS 2 Humble tutorials on nodes and topics.
- Exercise: run `pytest tests/test_ros_containment.py -q`. Then open the URDF
  and find the lidar and the camera.
- Check yourself: which jobs stay outside ROS, and why?
- Stories:
  - [ROS 2: Three cables and a fence, how the robot's parts were meant to talk](https://eldolor.github.io/rover-site/articles/ros2-one-brain-three-links/)
  - [Path planning: Letting ROS 2 drive the simulator before buying any hardware](https://eldolor.github.io/rover-site/articles/path-planning-the-twin-drives-the-nav-stack/)
  - [ROS 2: What is it, and why does this robot keep it in a box?](https://eldolor.github.io/rover-site/articles/ros2-for-rover/)

---

## The body and how it moves

### 3. Odometry: Wheels and their counts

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
- Stories:
  - [Odometry: Which body should carry the robot's brain?](https://eldolor.github.io/rover-site/articles/odometry-jetson-rover-kits-compared/)
  - [Odometry: Would TurtleBot3, the classroom favorite, have been the better body?](https://eldolor.github.io/rover-site/articles/odometry-ugv-rover-vs-turtlebot3/)
  - [ROS 2: What is it, and why does this robot keep it in a box?](https://eldolor.github.io/rover-site/articles/ros2-for-rover/)
  - [Motor control: Two loops turn every wheel](https://eldolor.github.io/rover-site/articles/motor-control-two-loops-turn-the-wheels/)
  - [Sensor fusion: How the Rover does it, one question at a time](https://eldolor.github.io/rover-site/articles/sensor-fusion-on-the-rover/)
  - [Motor control: Could we build an equal body ourselves?](https://eldolor.github.io/rover-site/articles/motor-control-ugv-rover-vs-roboclaw/)

### 4. Coordinate frames: What the body knows and what the world knows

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
- Stories:
  - [ROS 2: Three cables and a fence, how the robot's parts were meant to talk](https://eldolor.github.io/rover-site/articles/ros2-one-brain-three-links/)

### 5. Motor control: The board, serial links and timing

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
- Stories:
  - [Motor control: Two loops turn every wheel](https://eldolor.github.io/rover-site/articles/motor-control-two-loops-turn-the-wheels/)
  - [Motor control: Could we build an equal body ourselves?](https://eldolor.github.io/rover-site/articles/motor-control-ugv-rover-vs-roboclaw/)
  - [Safety veto: Borrowing six ideas from another open-source robot](https://eldolor.github.io/rover-site/articles/safety-veto-microduck-borrowings/)

---

## Sensing

### 6. Lidar: Distances all around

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
- Stories:
  - [Lidar: The Rover saw the shoes. Why did it never say "found"?](https://eldolor.github.io/rover-site/articles/lidar-the-rover-never-said-found/)
  - [Robot architecture: Can a small robot find the thing you ask for?](https://eldolor.github.io/rover-site/articles/robot-architecture-teaching-a-car-to-look/)
  - [Model cascade: How the robot's models share the work](https://eldolor.github.io/rover-site/articles/model-cascade-perception-on-the-car/)
  - [Safety veto: Why the robot never asks an AI model whether the way is clear](https://eldolor.github.io/rover-site/articles/safety-veto-never-trust-obstacle-ahead/)
  - [Sensor fusion: How the Rover does it, one question at a time](https://eldolor.github.io/rover-site/articles/sensor-fusion-on-the-rover/)
  - [Odometry: Would TurtleBot3, the classroom favorite, have been the better body?](https://eldolor.github.io/rover-site/articles/odometry-ugv-rover-vs-turtlebot3/)
  - [Physics simulation: What can stop a small robot on a house floor?](https://eldolor.github.io/rover-site/articles/physics-simulation-fifty-household-hurdles/)

### 7. Depth cameras: How far each part of the picture is

Built, partly switched off (3.159, 3.249.B failed on real frames).

- Concept: stereo depth, a depth grid by bearing, a floor band for things
  under the lidar plane. Where stereo fails: glossy floors, sunlight.
- Ours: `get_depth_grid`, the cone in `robot/safety.py`, the `unusable` zones
  (M3).
- Read: `docs/safety/ARCHITECTURE.md`, then 3.249's file for why drop zones
  failed.
- Exercise: in a test, mark one depth zone `unusable` and trace how the veto
  treats it. Then explain both wrong answers M3 prevents.
- Stories:
  - [Safety veto: Borrowing six ideas from another open-source robot](https://eldolor.github.io/rover-site/articles/safety-veto-microduck-borrowings/)
  - [Safety veto: Why the robot never asks an AI model whether the way is clear](https://eldolor.github.io/rover-site/articles/safety-veto-never-trust-obstacle-ahead/)
  - [Sensor fusion: How the Rover does it, one question at a time](https://eldolor.github.io/rover-site/articles/sensor-fusion-on-the-rover/)

### 8. Sensor fusion: Tilt and the IMU

Planned on the Rover (3.247, 3.315.C failed its bar).

- Concept: accelerometer and gyro, pitch and roll, complementary or Madgwick
  filters, why a threshold on raw tilt fires on rugs.
- Ours: the tilt guard in 3.247's file.
- Read: "How a Kalman filter works, in pictures" (bzarg.com).
- Exercise: read 3.315.C's result and write down what a better bar would have
  had to measure.
- Stories:
  - [Sensor fusion: How the Rover does it, one question at a time](https://eldolor.github.io/rover-site/articles/sensor-fusion-on-the-rover/)
  - [Physics simulation: What can stop a small robot on a house floor?](https://eldolor.github.io/rover-site/articles/physics-simulation-fifty-household-hurdles/)

---

## Maps and knowing where you are

### 9. Occupancy grids: Free, occupied and unknown

Built (N1).

- Concept: cells that are unknown, free or occupied. Ray casting a scan into
  the grid. Why unknown must never look like free floor.
- Ours: the tri-state map from `get_map`, the 5 cm ROS grid.
- Read: "Probabilistic Robotics", chapter 9.
- Exercise: write a 30-line ray caster (Bresenham) that turns one simulator
  scan into a grid. Compare with what `world/` returns.
- Stories:
  - [Learned ranking: How does the robot score the places it could look next?](https://eldolor.github.io/rover-site/articles/learned-ranking-ten-facts-in-one-score-out/)

### 10. SLAM: Building the map while finding yourself on it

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
- Stories:
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)
  - [ROS 2: What is it, and why does this robot keep it in a box?](https://eldolor.github.io/rover-site/articles/ros2-for-rover/)
  - [Sensor fusion: How the Rover does it, one question at a time](https://eldolor.github.io/rover-site/articles/sensor-fusion-on-the-rover/)

---

## Planning and navigation

### 11. Path planning: Search on a grid, then follow the path

Built (R6, gates G1 to G4).

- Concept: costmaps and inflation, a grid planner (NavFn, `GridBased` in our
  config), a path follower (Regulated Pure Pursuit, `FollowPath`), goal and
  progress checkers.
- Ours: the nav2 yaml in `service/slam/`, judged on `SIM_MAP=scaled_house`.
- Read: the nav2 documentation's concepts and tuning guides.
- Exercise: change the inflation radius, send the same goal through a 90 cm
  door, and compare path length and clearance.

### 12. Frontier exploration: Where to look next

Built (the `explore` policy).

- Concept: frontiers between known and unknown space, reachability, choosing
  where to look next.
- Ours: `brain/explore.py`, `brain/frontier.py`, `brain/goal_policy.py`, the
  frozen `tests/frontier_reference.py`.
- Read: Yamauchi, "A Frontier-Based Approach for Autonomous Exploration"
  (1997).
- Exercise: run a survey on `starter_house` and on one
  `procthor:val:<n>` plan. Count goals and meters to full coverage.
- Stories:
  - [Path planning: Can a vision model tell the robot which way to turn?](https://eldolor.github.io/rover-site/articles/path-planning-rover-steering-comparison/)
  - [Learned ranking: How does the robot score the places it could look next?](https://eldolor.github.io/rover-site/articles/learned-ranking-ten-facts-in-one-score-out/)
  - [Reinforcement learning: A thousand practice houses, and how the robot learned where to look](https://eldolor.github.io/rover-site/articles/reinforcement-learning-a-thousand-houses/)

### 13. Motion prediction: Where people and pets will be

Planned (3.234).

- Concept: tracking people and pets in the scan, short-horizon prediction,
  constant-velocity and Kalman filters, false tracks.
- Ours: `sim/movers.py`, 3.234's plan.
- Read: "Probabilistic Robotics", chapter 3 (the Kalman filter).
- Exercise: with `SIM_MOVERS` on, log a mover's scan clusters and fit a
  constant-velocity track by hand.
- Stories:
  - [Physics simulation: What can stop a small robot on a house floor?](https://eldolor.github.io/rover-site/articles/physics-simulation-fifty-household-hurdles/)

---

## Safety

### 14. Safety veto: One check, in series, with the last word

Built (M4, 3.18, 3.19, 3.22). Speed by clearance planned (3.236).

- Concept: defense in depth. Each layer may only slow or stop. Driver rank,
  authority that lapses on silence, a latched Stop.
- Ours: `robot/safety.py`, `robot/server.py`, `docs/safety/`.
- Read: `docs/ARCHITECTURE.md` ("Safety", "One move, end to end").
- Exercise: start a search, press Stop, then try to make the brain drive
  again. Find the code that refuses it.
- Check yourself: why does `collision_monitor` run in approach mode and not as
  a stop zone?
- Stories:
  - [Safety veto: Borrowing six ideas from another open-source robot](https://eldolor.github.io/rover-site/articles/safety-veto-microduck-borrowings/)
  - [Safety veto: Why the robot never asks an AI model whether the way is clear](https://eldolor.github.io/rover-site/articles/safety-veto-never-trust-obstacle-ahead/)
  - [Robot architecture: Can a small robot find the thing you ask for?](https://eldolor.github.io/rover-site/articles/robot-architecture-teaching-a-car-to-look/)
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)
  - [ROS 2: What is it, and why does this robot keep it in a box?](https://eldolor.github.io/rover-site/articles/ros2-for-rover/)
  - [Physics simulation: What can stop a small robot on a house floor?](https://eldolor.github.io/rover-site/articles/physics-simulation-fifty-household-hurdles/)
  - [Ground-truth testing: How do you test a robot's safety check without trusting its own eyes?](https://eldolor.github.io/rover-site/articles/ground-truth-testing-judge-safety/)

### 15. Watchdogs and failsafes: When software hangs or goes quiet

Built (B3).

- Concept: three failsafes that each see a different failure: the robot's
  watchdog, the mission's vision timeout and failure budget, and the brain
  server's hung-tick guard.
- Ours: `control/mission_runner.py`, `control/brain_server.py`,
  `control/drills.py`.
- Read: `docs/guides/AGENT-HARNESS.md`.
- Exercise: run each drill in `control/drills.py` and match every log line to
  the failsafe that caught it.
- Check yourself: which failure can the watchdog never see?
- Stories:
  - [Watchdogs and failsafes: What stops the robot when its own software fails?](https://eldolor.github.io/rover-site/articles/watchdogs-two-processes-three-failsafes/)
  - [Safety veto: Borrowing six ideas from another open-source robot](https://eldolor.github.io/rover-site/articles/safety-veto-microduck-borrowings/)
  - [Motor control: Two loops turn every wheel](https://eldolor.github.io/rover-site/articles/motor-control-two-loops-turn-the-wheels/)

### 16. Ground-truth testing: Judging safety against the true geometry

Built (`tests/footprint_sweep.py`).

- Concept: stopping distance as a function of speed, judging a veto against
  truth instead of its own readings.
- Ours: `tests/footprint_sweep.py`, `tests/test_footprint_safety.py`.
- Read: CLAUDE.md section 6, "Safety".
- Exercise: run the footprint sweep, then reread 3.17's "flaky 18.0 cm"
  story and explain why it was a reading and the truth was 25 cm.
- Stories:
  - [Ground-truth testing: How do you test a robot's safety check without trusting its own eyes?](https://eldolor.github.io/rover-site/articles/ground-truth-testing-judge-safety/)
  - [Physics simulation: Did our tests reward what the real Rover does?](https://eldolor.github.io/rover-site/articles/physics-simulation-bake-off-bars-realism-check/)

---

## Perception and AI models

### 17. Embeddings: What a neural network hands you

Background. Every model on the robot rests on it.

- Concept: a network is a function with tuned numbers. An embedding places
  similar inputs close together, often measured with cosine similarity.
- Ours: CLIP's image and text embeddings in `brain/perceive.py`.
- Read: 3Blue1Brown, "Neural networks" (videos).
- Exercise: compute cosine similarity by hand for three short vectors. Then
  find where `brain/perceive.py` turns similarities into P.
- Check yourself: what does training adjust?

### 18. Object detection: Finding things named in words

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
- Stories:
  - [Object detection: The best model for finding things would not fit on the cheap chip](https://eldolor.github.io/rover-site/articles/object-detection-edge-perception-bench/)
  - [Robot architecture: Can a small robot find the thing you ask for?](https://eldolor.github.io/rover-site/articles/robot-architecture-teaching-a-car-to-look/)
  - [Edge AI: The road not taken, a Raspberry Pi with a Hailo chip](https://eldolor.github.io/rover-site/articles/edge-ai-hailo-10h-pricing-notes/)
  - [Edge AI: Why the robot carries a Jetson, not a Raspberry Pi](https://eldolor.github.io/rover-site/articles/edge-ai-pi5-vs-jetson/)
  - [Model cascade: How the robot's models share the work](https://eldolor.github.io/rover-site/articles/model-cascade-perception-on-the-car/)
  - [Model cascade: Why does our robot ask the cloud only some of the time?](https://eldolor.github.io/rover-site/articles/model-cascade-ask-the-cloud-sometimes/)
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)

### 19. Vision-language models: What they get wrong

Built (3.80).

- Concept: a model takes an image and a question and answers in words. It can
  be wrong with confidence, and the wording changes the answer.
- Ours: `brain/local_vlm.py` (Qwen2.5-VL-3B on the robot),
  `service/vision_analyze/` (Claude on Bedrock).
- Read: the Qwen2.5-VL Technical Report (2025).
- Exercise: a model says yes on 30 frames and 27 of those are right. Work out
  its precision. Say what else you need for its recall.
- Check yourself: why is `obstacle_ahead` from a vision model never used by a
  policy?
- Stories:
  - [Vision-language models: Can a small one on the robot name everything it sees?](https://eldolor.github.io/rover-site/articles/vision-language-models-qwen-vs-gemma-on-the-jetson/)
  - [Vision-language models: Did a small one on the robot say 'yes, that's it' more carefully than the cloud?](https://eldolor.github.io/rover-site/articles/vision-language-models-small-model-yes-no/)
  - [Vision-language models: Could a newer small one replace the one on the robot?](https://eldolor.github.io/rover-site/articles/vision-language-models-newer-small-models/)
  - [Vision-language models: Which cloud one should the robot ask when it is unsure?](https://eldolor.github.io/rover-site/articles/vision-language-models-which-vision-model/)
  - [Vision-language models: Was ours blind, or just strict about the word 'grey'?](https://eldolor.github.io/rover-site/articles/vision-language-models-the-word-grey/)
  - [Path planning: Can a vision model tell the robot which way to turn?](https://eldolor.github.io/rover-site/articles/path-planning-rover-steering-comparison/)
  - [Learning from demonstration: The first version ran on a phone, with a person as the wheels](https://eldolor.github.io/rover-site/articles/learning-from-demonstration-early-features/)
  - [Model cascade: How the robot's models share the work](https://eldolor.github.io/rover-site/articles/model-cascade-perception-on-the-car/)
  - [Model cascade: Why does our robot ask the cloud only some of the time?](https://eldolor.github.io/rover-site/articles/model-cascade-ask-the-cloud-sometimes/)
  - [Cloud model cost: Same price per token, so why was one bill 22% higher?](https://eldolor.github.io/rover-site/articles/cloud-model-cost-same-price-two-bills/)
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)
  - [Safety veto: Why the robot never asks an AI model whether the way is clear](https://eldolor.github.io/rover-site/articles/safety-veto-never-trust-obstacle-ahead/)
  - [Room priors: Which AI model should guess the room an object is in?](https://eldolor.github.io/rover-site/articles/room-prior-models/)
  - [Evidence over time: Our on-board model said 'wrong bag' every time. Why did the steering ignore it?](https://eldolor.github.io/rover-site/articles/evidence-over-time-wrong-bag/)

### 20. Model cascade: The cheapest answer first, and arrival by lidar

Built (3.80). A slower planning model above it is planned and mocked (3.307).

- Concept: cheapest answer first: YOLOE and CLIP, then the local model, then
  the cloud. A lower tier never undoes a higher one. Arrival needs the target
  centered and the lidar under 0.40 m.
- Ours: `brain/tiered.py`, `brain/arrival.py`.
- Read: `docs/perception/ARCHITECTURE.md`. 3.307's file for the planning tier.
- Exercise: read `brain/arrival.py` and list what must hold before identity is
  asked. Then read 3.307's bars and say which ones a mock can prove.
- Stories:
  - [Model cascade: How the robot's models share the work](https://eldolor.github.io/rover-site/articles/model-cascade-perception-on-the-car/)
  - [Model cascade: Why does our robot ask the cloud only some of the time?](https://eldolor.github.io/rover-site/articles/model-cascade-ask-the-cloud-sometimes/)
  - [Vision-language models: Did a small one on the robot say 'yes, that's it' more carefully than the cloud?](https://eldolor.github.io/rover-site/articles/vision-language-models-small-model-yes-no/)
  - [Cloud model cost: When should the robot pay to ask a cloud model?](https://eldolor.github.io/rover-site/articles/cloud-model-cost-learning-when-to-ask/)
  - [Evidence over time: Our on-board model said 'wrong bag' every time. Why did the steering ignore it?](https://eldolor.github.io/rover-site/articles/evidence-over-time-wrong-bag/)
  - [Lidar: The Rover saw the shoes. Why did it never say "found"?](https://eldolor.github.io/rover-site/articles/lidar-the-rover-never-said-found/)

### 21. Evidence over time: Combining answers from many frames

Built in part.

- Concept: one frame is one opinion. A rejected candidate has to be
  remembered, or the robot steers back to it on the next frame.
- Ours: `brain/tiered.py`.
- Read: 3.91's file on answers that disagree over time.
- Exercise: find the rule in `brain/tiered.py` that masks a rejected candidate
  and say what lifts the mask.
- Stories:
  - [Evidence over time: Our on-board model said 'wrong bag' every time. Why did the steering ignore it?](https://eldolor.github.io/rover-site/articles/evidence-over-time-wrong-bag/)

### 22. Cloud model cost: When a paid call is worth it

Planned (learning when to ask). The triggers that call the cloud today are
built.

- Concept: a cloud call costs money and time. Asking only when the small model
  is unsure needs its confidence to be honest (calibration). A contextual
  bandit is the first learned approach to try.
- Ours: the triggers in `brain/tiered.py`.
- Read: Guo and others, "On Calibration of Modern Neural Networks" (2017).
- Exercise: a model says 90% on ten frames and is right on six. Say whether it
  is calibrated, and what a gate at 0.8 would do with those answers.
- Stories:
  - [Cloud model cost: Same price per token, so why was one bill 22% higher?](https://eldolor.github.io/rover-site/articles/cloud-model-cost-same-price-two-bills/)
  - [Cloud model cost: When should the robot pay to ask a cloud model?](https://eldolor.github.io/rover-site/articles/cloud-model-cost-learning-when-to-ask/)
  - [Model cascade: Why does our robot ask the cloud only some of the time?](https://eldolor.github.io/rover-site/articles/model-cascade-ask-the-cloud-sometimes/)
  - [Vision-language models: Which cloud one should the robot ask when it is unsure?](https://eldolor.github.io/rover-site/articles/vision-language-models-which-vision-model/)

### 23. Edge AI: Fitting models on a small board

Built (TensorRT Edge-LLM, 4-bit Qwen).

- Concept: quantization (INT4, AWQ), ONNX and TensorRT engines, unified 8 GB
  memory, latency budgets, a kill order under memory pressure.
- Ours: `tools/trt/`, `tools/jetson/`, the "Budgets" table in
  `docs/ARCHITECTURE.md`.
- Read: the AWQ paper (Lin and others, 2023). NVIDIA's TensorRT developer
  guide, overview chapter.
- Exercise: explain each slice of the 8 GB pie and which process dies first.
- Stories:
  - [Edge AI: The road not taken, a Raspberry Pi with a Hailo chip](https://eldolor.github.io/rover-site/articles/edge-ai-hailo-10h-pricing-notes/)
  - [Edge AI: Why the robot carries a Jetson, not a Raspberry Pi](https://eldolor.github.io/rover-site/articles/edge-ai-pi5-vs-jetson/)
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)
  - [Object detection: The best model for finding things would not fit on the cheap chip](https://eldolor.github.io/rover-site/articles/object-detection-edge-perception-bench/)
  - [Vision-language models: Can a small one on the robot name everything it sees?](https://eldolor.github.io/rover-site/articles/vision-language-models-qwen-vs-gemma-on-the-jetson/)
  - [Vision-language models: Did a small one on the robot say 'yes, that's it' more carefully than the cloud?](https://eldolor.github.io/rover-site/articles/vision-language-models-small-model-yes-no/)
  - [Vision-language models: Could a newer small one replace the one on the robot?](https://eldolor.github.io/rover-site/articles/vision-language-models-newer-small-models/)

---

## Decisions and memory

### 24. Behavior trees: Decisions in small steps

Built (py_trees in the tiered policy).

- Concept: sequences, fallbacks, ticks, success and failure. Rules that must
  never bend stay outside the tree.
- Ours: `brain/tree.py`, the "Decisions" section of `docs/ARCHITECTURE.md`.
- Read: Colledanchise and Ogren, "Behavior Trees in Robotics and AI" (2018),
  chapters 1 and 2.
- Exercise: print the "whom to ask" tree from the code and walk one frame
  through it by hand.
- Stories:
  - [Model cascade: How the robot's models share the work](https://eldolor.github.io/rover-site/articles/model-cascade-perception-on-the-car/)
  - [Cloud model cost: When should the robot pay to ask a cloud model?](https://eldolor.github.io/rover-site/articles/cloud-model-cost-learning-when-to-ask/)

### 25. Mission state machines: How a search ends

Built (B0 to B3).

- Concept: a mission's states and outcomes (`found`, `arrived_unconfirmed`,
  `exhausted`, `out_of_budget`, `cancelled`), timeouts, failure budgets.
- Ours: `control/mission_runner.py`, `control/brain_server.py`.
- Read: `docs/mission/ARCHITECTURE.md`.
- Exercise: unplug the cloud in a simulated mission and confirm the arrival
  ends `arrived_unconfirmed`, never `found`.
- Stories:
  - [Lidar: The Rover saw the shoes. Why did it never say "found"?](https://eldolor.github.io/rover-site/articles/lidar-the-rover-never-said-found/)

### 26. Room priors: Where things usually are

Built. A built-in list is on; asking the cloud for one is off by default.

- Concept: a belief held before looking about which room usually holds a
  thing. A good prior on paper can still fail inside a whole search.
- Ours: `brain/room_prior.py`, `brain/rooms.py`,
  `brain/explore_goal_rooms.json`, `find_prior_source` in `config/robot.yaml`.
- Read: Chaplot and others, "Object Goal Navigation using Goal-Oriented
  Semantic Exploration" (2020).
- Exercise: read `brain/room_prior.py` and say what is cached, what is not,
  and why a bad reply is never paid for twice.
- Stories:
  - [Room priors: Which AI model should guess the room an object is in?](https://eldolor.github.io/rover-site/articles/room-prior-models/)

### 27. Object memory: Where the robot saw things

Built in part.

- Concept: remember where things were seen and know when to stop trusting it.
  Labels and map positions are kept, no images in the inventory.
- Ours: `brain/inventory.py`, `brain/last_seen.py`, `brain/memory.py`.
- Read: the docstring of `brain/last_seen.py`.
- Exercise: say what turns a remembered place from `seen` to `doubtful`, then
  find the test in `tests/test_last_seen.py` that pins it.
- Stories:
  - [Object memory: What should the robot do when things move?](https://eldolor.github.io/rover-site/articles/object-memory-remembering-where-things-were/)
  - [Vision-language models: Can a small one on the robot name everything it sees?](https://eldolor.github.io/rover-site/articles/vision-language-models-qwen-vs-gemma-on-the-jetson/)
  - [Edge AI: I am building a robot that searches the house for whatever you name. Its brain is one 8 GB board.](https://eldolor.github.io/rover-site/articles/edge-ai-one-8-gb-board/)

---

## Learning

### 28. Learned ranking: Scoring places with facts about them

Built (the learned goal ranker's features).

- Concept: describe each candidate place with facts, turn them into one score
  and go to the best. A weighted sum or a small network. It ranks only what
  the rules allow.
- Ours: `brain/goal_policy.py`, `brain/explore_goal_weights.json`,
  `tests/goal_features_reference.py`.
- Read: `docs/ARCHITECTURE.md`, the goal ranker.
- Exercise: list the ranker's input features and say which ones a real map
  could get wrong.
- Stories:
  - [Learned ranking: How does the robot score the places it could look next?](https://eldolor.github.io/rover-site/articles/learned-ranking-ten-facts-in-one-score-out/)

### 29. Imitation learning: Copying an expert

Built (the ranker, stage 1).

- Concept: supervised learning of an expert's choices, distribution shift,
  DAgger.
- Ours: `evaluations/goal-learn-396/`.
- Read: Ross, Gordon and Bagnell, "A Reduction of Imitation Learning to
  No-Regret Online Learning" (DAgger, 2011).
- Exercise: read `evaluations/goal-learn-396/train.py` and say what the oracle
  knows that the ranker does not.
- Stories:
  - [Reinforcement learning: A thousand practice houses, and how the robot learned where to look](https://eldolor.github.io/rover-site/articles/reinforcement-learning-a-thousand-houses/)

### 30. Reinforcement learning: PPO over practice houses

Built in the simulator (the ranker, stage 2, over about 1,000 ProcTHOR plans).

- Concept: policy gradients, advantage estimation (GAE), clipping, reward
  shaping (+1 found, -0.02 a goal, -0.01 a meter).
- Ours: `evaluations/goal-learn-396/`, `sim/maps/`.
- Read: Schulman and others, "Proximal Policy Optimization Algorithms"
  (2017). OpenAI's "Spinning Up" PPO page.
- Exercise: change one reward weight in a short training run and compare
  goals and meters per find.
- Stories:
  - [Reinforcement learning: A thousand practice houses, and how the robot learned where to look](https://eldolor.github.io/rover-site/articles/reinforcement-learning-a-thousand-houses/)

### 31. Learning from demonstration: A person driving

Recorder built in the simulator (3.335). Learning planned. Person taps parked
(3.112).

- Concept: teleop demonstrations, behavior cloning then DAgger, a person's
  corrections as data.
- Ours: `robot/demo_recorder.py`.
- Read: module 29's DAgger paper.
- Exercise: record a short D-pad drive in the simulator and read what the
  recorder kept.
- Stories:
  - [Learning from demonstration: The first version ran on a phone, with a person as the wheels](https://eldolor.github.io/rover-site/articles/learning-from-demonstration-early-features/)

### 32. Model distillation: A small model taught by a large one

Planned (3.206).

- Concept: a frontier model labels frames, a small model is fine-tuned on
  them (LoRA).
- Ours: 3.206's plan.
- Read: Hu and others, "LoRA" (2021).
- Exercise: read 3.206's plan and write down where its labels could be wrong.
- Stories:
  - [Vision-language models: Could a newer small one replace the one on the robot?](https://eldolor.github.io/rover-site/articles/vision-language-models-newer-small-models/)
  - [Path planning: Can a vision model tell the robot which way to turn?](https://eldolor.github.io/rover-site/articles/path-planning-rover-steering-comparison/)

---

## Simulation

### 33. Sim-to-real: A simulator honest enough to trust

Built (four houses, ProcTHOR, noise S5, time in the loop S4).

- Concept: what a simulator must be honest about (timing, noise, contact),
  ground truth, the sim-to-real gap.
- Ours: `sim/`, the sim-honesty section (3.76 M1.5 to M1.11).
- Read: Tobin and others, "Domain Randomization" (2017).
- Exercise: compare 3.342's finds on the Jetson (10 of 19) with the
  simulator's 39 of 40. List three causes you could test in the simulator.
- Stories:
  - [Sim-to-real: Why does the Rover need two simulators?](https://eldolor.github.io/rover-site/articles/sim-to-real-two-simulators-two-jobs/)
  - [Robot architecture: Can a small robot find the thing you ask for?](https://eldolor.github.io/rover-site/articles/robot-architecture-teaching-a-car-to-look/)
  - [Learning from demonstration: The first version ran on a phone, with a person as the wheels](https://eldolor.github.io/rover-site/articles/learning-from-demonstration-early-features/)
  - [Path planning: Letting ROS 2 drive the simulator before buying any hardware](https://eldolor.github.io/rover-site/articles/path-planning-the-twin-drives-the-nav-stack/)
  - [Reinforcement learning: A thousand practice houses, and how the robot learned where to look](https://eldolor.github.io/rover-site/articles/reinforcement-learning-a-thousand-houses/)
  - [Physics simulation: Did our tests reward what the real Rover does?](https://eldolor.github.io/rover-site/articles/physics-simulation-bake-off-bars-realism-check/)
  - [Physics simulation: Which engine should the Rover practice in?](https://eldolor.github.io/rover-site/articles/physics-simulation-mujoco-for-the-rover/)
  - [Ground-truth testing: How do you test a robot's safety check without trusting its own eyes?](https://eldolor.github.io/rover-site/articles/ground-truth-testing-judge-safety/)

### 34. Physics simulation: Contact, friction and mass

Paused (3.329, 3.332: MuJoCo chosen in round 1, the comparison paused
December 6).

- Concept: rigid-body contact, friction, calibration against a real chassis,
  domain randomization. World models are deferred.
- Ours: 3.332's plan, `sim/mujoco_body/`.
- Read: the MuJoCo documentation's "Overview" and "Computation" chapters.
- Exercise: read 3.332's criteria and say which need the Rover.
- Stories:
  - [Physics simulation: What can stop a small robot on a house floor?](https://eldolor.github.io/rover-site/articles/physics-simulation-fifty-household-hurdles/)
  - [Physics simulation: Did our tests reward what the real Rover does?](https://eldolor.github.io/rover-site/articles/physics-simulation-bake-off-bars-realism-check/)
  - [Physics simulation: Which engine should the Rover practice in?](https://eldolor.github.io/rover-site/articles/physics-simulation-mujoco-for-the-rover/)
  - [Sim-to-real: Why does the Rover need two simulators?](https://eldolor.github.io/rover-site/articles/sim-to-real-two-simulators-two-jobs/)

---

## The method

### 35. Acceptance criteria: Write the bar before the test

How every module above got built.

- Concept: write the metric and bar before measuring. Pair a stability metric
  with a progress metric. Record a failure as a failure.
- Read: CLAUDE.md section 7, then the "Tried, failed" table in ROADMAP.md.
- Exercise: pick one failed row and write the bar you would set for its next
  attempt.
- Stories:
  - [Acceptance criteria: Why we write the pass mark down before the test](https://eldolor.github.io/rover-site/articles/acceptance-criteria-the-bar-before-the-test/)
  - [AI coding agents: The rules that keep parallel Claude Code sessions apart](https://eldolor.github.io/rover-site/articles/ai-coding-agents-built-by-parallel-claude-code-sessions/)

### 36. AI coding agents: Several at once

How we work.

- Concept: several coding agents on one repository, one desktop and one robot
  computer: claims, worktrees, locks and a second reviewer.
- Ours: `docs/guides/PARALLEL-SESSIONS.md`, `tools/plan_section.py`,
  `tools/desktop_lock.py`.
- Read: `docs/guides/PARALLEL-SESSIONS.md`.
- Exercise: two sessions pick up one step at the same moment. Trace in
  `tools/plan_section.py` why only one claim can win.
- Stories:
  - [AI coding agents: The rules that keep parallel Claude Code sessions apart](https://eldolor.github.io/rover-site/articles/ai-coding-agents-built-by-parallel-claude-code-sessions/)
  - [AI coding agents: What happens when several sessions share one robot?](https://eldolor.github.io/rover-site/articles/ai-coding-agents-collisions-made-the-rules/)
  - [AI coding agents: Why does a risky change get two bug reviews?](https://eldolor.github.io/rover-site/articles/ai-coding-agents-two-reviewers-more-bugs/)

---

## Order if you want one

Weeks 1 to 6: modules 1, 3, 4, 6, 9, 10.
Weeks 7 to 12: 2, 11, 12, 14, 15, 16.
Weeks 13 to 19: 17, 18, 19, 20, 21, 23, 24.
Weeks 20 to 23: 25, 26, 27, 33.
Weeks 24 to 28: 28, 29, 30, 35, 36.
Then: 5, 7, 8, 13, 22, 31, 32, 34.
