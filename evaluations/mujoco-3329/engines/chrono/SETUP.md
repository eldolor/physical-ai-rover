# Project Chrono in the 3.329.A1 bake-off

Adapter: `../bakeoff/adapter_chrono.py`. Patch calibration cache:
`patch_calibration.json` (this folder). `rocker.obj` is written here at run
time and is gitignored.

## Version and install (K7)

* **Chrono 10.0.0** (`ChVersion.h`: `CHRONO_VERSION "10.0.0"`), conda
  package `pychrono-10.0.0-py312h98ab86c_1198` from the `projectchrono`
  channel, Python 3.12, installed with micromamba into
  `scratchpad/a0/env-chrono` (by the coordinator, before this build).
  numpy 2.5.5 was already in that environment. **Nothing else was
  installed** for this adapter. The PyPI package called `pychrono` is a
  different library: never `pip install pychrono`.
* Worker time to build the adapter, calibrate and run the quick checks:
  **about 2 hours** (K7, honest estimate; roughly a third of it went on
  finding the motor-law step problem and the renderer read-back problem
  below).

## Contact method, solver, step

* **NSC** (non-smooth, complementarity contact), `ChSystemNSC`, **Bullet**
  collision, collision envelope **2.5 mm** and margin **2.5 mm**. This is
  how Chrono's own rigid wheeled-robot demos are set up:
  `pychrono/demos/robot/demo_ROBOT_Curiosity_Rigid.py`,
  `demo_ROBOT_Viper_Rigid.py` and `demo_ROBOT_Turtlebot_Rigid.py`. Each of
  them uses `ChSystemNSC`, `Type_BULLET`, `SetDefaultSuggestedEnvelope(0.0025)`,
  `SetDefaultSuggestedMargin(0.0025)`, and a step of 1 ms (2 ms for
  Turtlebot). SMC (penalty contact) was not used. Chrono's documentation
  gives SMC for granular and penalty problems, and SMC needs much smaller
  steps.
* **Solver:** Barzilai-Borwein (`Type_BARZILAIBORWEIN`), **100 iterations**,
  with Chrono's default tolerance. **Integrator:** `EULER_IMPLICIT_LINEARIZED`.
  Both are what `pychrono/demos/SetChronoSolver.py` recommends for an NSC
  system, and 100 iterations is that helper's setting. The max
  penetration-recovery speed is left at Chrono's default. Everything runs
  on one thread (`SetNumThreads(1, 1, 1)`), which keeps K3 deterministic.
* **dt = 0.1 ms (1e-4 s), not the demos' 1 ms. This is a deviation, and
  the motor law forces it.** Chrono has no velocity actuator with a torque
  clamp that it integrates implicitly:
  * `ChLinkMotorRotationSpeed` is an ideal constraint with unlimited
    torque.
  * `ChLinkRSDA` has no Jacobians.
  * `ChShaftsClutch` gives a torque clamp but an infinite gain.

  So the motor law `clip(kv (w_cmd - w), +/-tau_max)` is applied from
  Python as a torque held constant over each step (explicit). A driven
  wheel has an axial inertia of m r^2 / 2 = 6.4e-5 kg m^2, so the law's
  damping time constant I/kv is 64 us. Explicit stability needs
  dt < 2 I/kv = 128 us.
  * At 1 ms, the driven wheels chatter period-2 between 5.8 and 9.8
    rad/s around a command of 7.5, even when gripping the floor. The mean
    is 7.78 and the Rover runs 3 % fast.
  * At 0.1 ms the wheel holds 7.4999 +/- 0.003 rad/s, and flat-floor slip
    is -4e-6.

  This dt makes K1 fail (below). MuJoCo avoids the problem by integrating
  its `velocity` actuator implicitly.
* **The motor law's rate:** every physics step (10 kHz), from Python, for
  the four driven wheels (`ChLinkMotorRotationTorque` with a
  `ChFunctionConst` updated before each `DoStepDynamics`). The middle
  wheels sit on plain `ChLinkLockRevolute` joints.

## Bodies

The chassis is a `ChBodyEasyBox` with mass `chassis.mass`. Each wheel is a
`ChBodyEasyCylinder` along y with mass `wheel.mass` and uniform-density
inertia. The chassis and the wheels share collision family 2, which does
not collide with itself, so the chassis does not collide with its own
wheels.

The board is a `ChBodyAuxRef` with two collision shapes: the deck box and
the `ChCollisionShapeConvexHull` of `common.board_arc_vertices`. Its mass,
centre of mass and inertia are computed for one density across the deck
and the hull (the polygon's exact moments). It starts resting on the floor
at `near_edge_x`.

The floor is a fixed 40 x 40 x 1 m box with its top at z = 0. The lip,
the patch and the walls are fixed boxes.

A wheel carries a yellow stripe and the chassis a red nose block; both are
visual only.

## Friction combination

* **Chrono combines a pair's friction as the minimum** of the two
  materials' values (`ChContactMaterialCompositionStrategy::CombineFriction`
  returns `std::min`, in `chrono/physics/ChContactMaterial.h`). Static and
  sliding friction are set alike (`SetFriction`).
* Every Rover, floor, lip and patch material carries the run's friction,
  so every one of those pairs is exactly the run's. Restitution is 0, and
  rolling and spinning friction are 0.
* **Board-floor** has to be `board.friction` while Rover-board is the
  run's. No single board value satisfies min() for both pairs. So the
  board scene registers an `AddContactCallback`, Chrono's documented
  per-contact hook (`demos/mbs/demo_MBS_callbackNSC.py`), and it sets
  static and sliding friction to `board.friction` on floor-board contacts
  only. That callback runs in Python for every new contact, in the board
  scene only.
* Material values are float32 in Chrono, so 0.7 is stored as 0.69999999.
* **Check:** with the nose driven into a fixed wall, each loaded, slipping
  driven wheel's floor tangential force over its normal force came to
  0.300 at mu = 0.3 and 0.700 at mu = 0.7, on every loaded wheel.

## The patch

* **The model:** NSC's own contact compliance,
  `ChContactMaterialNSC::SetCompliance` (m/N; the pair's compliance is the
  **sum**, and the Rover's is 0). Its damping is `SetDampingF`, Rayleigh
  [R] = f [K]. The pair takes the **minimum** f, and every material in the
  patch scene carries the same f; f has no effect on a pair whose
  compliance is 0.
* **Damping:** f = 2 zeta sqrt(sink / g), with zeta = `patch.damping_ratio`
  = 0.7. This is critical-ratio damping for a mass on the spring that
  deflects `sink` under its own weight, and it is fixed for each asked
  sink.
* **Calibration:** bisection, in log space, on the compliance. For each
  candidate the Rover sits 2 s at rest on the patch at x0 + 1 m, and its
  sinkage is the rigid (compliance 0) rest height minus the compliant rest
  height. The results are cached in `patch_calibration.json`.

| asked mm | measured mm | compliance m/N | dampingF s |
|---|---|---|---|
| 2  | 2.016  | 8.82e-4 | 0.0200 |
| 5  | 5.023  | 1.98e-3 | 0.0316 |
| 10 | 9.732  | 3.72e-3 | 0.0447 |
| 15 | 15.116 | 6.61e-3 | 0.0547 |

All four are within 30 % of the ask. Bisection did not reach 0.05 mm at
10 mm, so the closest value was kept.

* **The patch is compliant in the normal direction only.** Its tangential
  contact stays rigid Coulomb (complianceT = 0), so sinkage does not turn
  into wheel slip (see K4d).

## "Rigid interpenetration" (K2)

NSC's rigid contact is not compliant: it is a complementarity constraint,
corrected at Chrono's penetration-recovery speed. `max_penetration` is the
largest **negative signed distance Chrono reports** (`ReportAllContacts`,
`distance < 0`) over every contact that does not involve the patch body.
That is how far one rigid surface sits inside the other: the
contact-detection envelope is not counted, and the margin is compensated
by Chrono.

## Ray casting (K6)

The scan uses `ChCollisionSystem::RayHit` (Bullet), with one call per ray
from Python. The walls have their collision envelope set to 0: they touch
nothing, and Bullet's ray test otherwise meets the envelope-inflated
shape, which put rays about 9 mm short and closed thin gaps.

The collision system is initialized without a time step
(`GetCollisionSystem().Initialize()` and `ComputeCollisions()`). Without
that, every ray misses.

Agreement with `common.scan_reference` over 100 poses is 98.3 % of rays
within 1 cm (worst pose 88 %). The median error is 2 um, the 99th
percentile 1.3 cm and the worst 8 cm. The collision margin does not change
this, so it is Bullet's convex ray-cast accuracy, not the adapter's
geometry.

## Render (K8): works

* **The renderer is Chrono's Irrlicht visual system** (`pychrono.irrlicht`).
  Its window opens in an Xvfb display (Mesa llvmpipe, OpenGL 4.5) that the
  adapter starts and that ends with the process (`PR_SET_PDEATHSIG`).
* The camera is the protocol's look-at, with `setFOV(fovy)`, and the
  window is 960 x 540. The lights are one directional light, and the floor
  has a 10 cm grid.
* **Read-back is a deviation.** Irrlicht's own screenshot
  (`WriteImageToFile`, which is `createScreenShot`) returns an all-black
  image under Xvfb/Mesa, before or after `EndScene`. So each frame is
  copied from the X server's framebuffer with `ffmpeg -f x11grab` after
  Irrlicht has drawn it. The pixels are Irrlicht's, and no other engine's
  renderer is involved.
* VSG (`pychrono.vsg3d`) was not tried, because Irrlicht worked.
* **Live viewer on a desktop** (GTX 1660 SUPER), not tried there:
  * Build the scene and keep the window:
    `vis = chronoirr.ChVisualSystemIrrlicht(); vis.AttachSystem(sys);
    vis.Initialize(); vis.AddCamera(...); vis.AddTypicalLights()`
  * Then loop:
    `while vis.Run(): vis.BeginScene(); vis.Render(); vis.EndScene(); sim.step(n)`
  * The same can be done with `pychrono.vsg3d.ChVisualSystemVSG`.

## Quick results (2026-12-04, shared machine; timings meaningless)

| test | result | key numbers |
|---|---|---|
| calib | ok | table above |
| k1 | **FAIL** | RTF 0.18-0.35 at dt 0.1 ms (about 150-200 us of Chrono per step; at 1 ms, RTF about 4.4-5) |
| k2 | **FAIL** | park drift 0.03 mm; flat, lip and board pass (pen <= 0.96 mm); **patch: rigid pen 2.4 and 4.4 mm**: the rear wheel goes into the floor while the front wheels hit the patch's 20 mm edge at 0.3 m/s. 500 solver iterations do not help (4.5 and 4.8 mm) |
| k3 | pass | 3/3 identical |
| k4a | pass | brake 43.4 mm (mu 0.3) against 14.6 mm (mu 1.0) at 0.5 m/s |
| k4b | pass | mu 0.3: held at 0.05, crosses at 0.5. mu 1.0: held at both speeds; at 0.5 m/s it yaws about 5 degrees at the edge and wedges |
| k4c | pass | turned 37.7 degrees (mu 0.3), 26.4 degrees (mu 1.0) of 90 |
| k4d | **FAIL** | starting on the patch (amendment 5): slip 0.0003 (2 mm) and -0.0010 (15 mm); normal-only compliance gives no slip |
| k5 | pass | 2/2; the board is pushed about 1.24 m, tilts 1.9-2.6 degrees and rises 10-13 mm |
| k6 | pass | median 1.43 ms; 98.3 % agreement |
| k8 | ok | `out/chrono/board.mp4`, `out/chrono/lip.mp4` (quick, 1 s) |
