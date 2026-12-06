# Chrono: settings for 3.332's Round 1 (F1), written before any recorded run

Section 3.347, 2026-12-05. The bars are 3.332's
(`docs/plans/ros-alignment/3.332-engine-reeval.md`) with the amendments in
3.338's file; the interface is `harness/ADAPTER.md`. This page says how
Project Chrono is set up to meet them. **F1:** these settings are fixed
before Chrono's first recorded run. One revision is allowed, written here
(section "Revision") before the run it affects; none has been used.

**Chrono 10.0.0, `pychrono` 10.0.0 (build `py311hcc0e878_0`) from
conda-forge**, installed by R1I's `bash evaluations/engine-reeval-3332/setup.sh
chrono` (micromamba, Python 3.11; `chrono/SETUP.md`). That package ships
`pychrono.core`, `.fea` and `.robot` only: no URDF parser, vehicle module,
renderer (irrlicht, vsg) or sensor module. **Option 1 of SETUP.md is used:**
the Rover is built from the CAD's numbers in `pychrono.core` (`ChBody`,
`ChLinkLockRevolute`, `ChLinkRSDA`, collision shapes from `params.json`'s
`rover.collision`).

**Where the documentation comes from.** projectchrono.org was not read in
this session. Every setting below is one of Chrono's own API calls, read from
the installed package's signatures and docstrings (`help()` on the SWIG
classes) and checked by a probe in this container; a probe is cited as one,
never as a recorded run. The behaviours that are not obvious from a
signature were found by probe and are listed under "Engine limits found".

**F4.** Every physical number 3.332 puts in `params.json` (the Rover's
geometry, masses and inertias, P's ranges, frictions, hurdle geometry,
sensor poses, the compliance targets, the cloth and cable placeholders and
bounds, the soft layers' sinks and damping ratios) is read from
`params.json` by the adapter. The numbers on this page are Chrono's own
numerical settings, which no other engine shares.

## 1. Global options (one set per variant)

| Setting | NSC (`nsc`) | SMC (`smc`) |
|---|---|---|
| System | `ChSystemNSC` | `ChSystemSMC` |
| Contact | complementarity (unilateral constraints), rigid | penalty force, `ChSystemSMC.Hooke` (linear spring-damper) with `UseMaterialProperties(False)` so Kn, Gn are the values set (the default derives them from E and nu) |
| Solver | `Type_BARZILAIBORWEIN`, 200 iterations, warm start | Chrono's default for SMC (the revolute joints only) |
| Time stepper | `EULER_IMPLICIT_LINEARIZED` (Chrono's default) | the same |
| Collision | Bullet; envelope 1 mm, margin 0.5 mm (`SetDefaultSuggestedEnvelope`, `...Margin`) | the same |
| Penetration recovery | `SetMaxPenetrationRecoverySpeed(5 m/s)` (Chrono's default 0.6 caps the force a compliant NSC contact can hold: a soft layer crept to the floor under it, a probe) | n/a |
| Threads | `SetNumThreads(1, 1, 1)`: one thread, for H12's determinism | the same |
| Step `dt` | the largest of 1e-4, 5e-5, 2e-5, 1e-5, 5e-6 s at or under half the servo's chatter margin (section 3) | the same |

* **Chrono's defaults are not tuned to the Rover's scale** (envelope 3 cm,
  margin 1 cm in the library's examples, for objects of about a metre): the
  Rover's features are millimetres (H1's 3 mm step, H4's 10 mm pen), so the
  envelope and margin are set to millimetres. This is the one global setting
  chosen by reasoning about the scene, not read from a table; it is fixed
  here before any run.
* **SMC "rigid" is a stiff Hooke contact**: Kn = 1e7 N/m, Gn = 2000 N s/m
  per contact point (a wheel's share of the Rover, 6.4 N, sinks about 1
  micron per point; a damping ratio of about 0.4 on a wheel's mass). SMC has
  no rigid contact; this is the stiffest that the step it needs allows
  (omega = sqrt(Kn / m_wheel) = 7e3 rad/s, omega h = 0.07 at the 1e-5 s
  step).
* **Both materials' friction and stiffness are set per contact**, not per
  material (section 2): Chrono composes two materials by the minimum of the
  frictions and, for SMC, the arithmetic mean of Kn, so a soft Rover on a
  stiff floor would read stiff. The engine's own extension point,
  `ChContactContainer.RegisterAddContactCallback`, replaces the composite
  for every contact before the solver (a director, in Python).

## 2. Contact: friction, P's compliance axis, soft layers

* **Friction.** The Rover's materials carry mu = 1e4; the callback sets the
  pair: a tyre against a surface takes **that surface's own coefficient**
  (what the minimum rule would give), and any other pair takes
  `scenes.pair_friction(scene, a, b)`, i.e. `params.json`'s `pairs` where it
  has one (the board on a floor, paper on hardwood or tile), else the lower
  of the two materials'. NSC: `static_friction` = `sliding_friction` = mu
  (Coulomb, no rolling or spinning friction: Chrono's defaults, 0). SMC:
  `mu_eff` with `kt` = 0.4 Kn, `gt` = 0.5 Gn and the one-step tangential
  displacement model. Torsional and rolling friction: Chrono's documented
  default, zero.
* **P's compliance axis: SMC only.** "rigid" is the contact above.
  `compliant_1.5mm` and `compliant_3mm` set the Rover's per-pair contact
  compliance `c` (m/N) so the Rover at rest on H0's flat floor sinks
  `common.static_deflection(P, point)` against its rigid run (1.5 or 3 mm),
  by a secant on log c, within 4 % (2 % asked), averaged over 0.3 s after
  2.5 s at rest with a heavy damping ratio (3.0; a static sink needs no rock),
  cached in `R1/results/chrono/calib-smc.json` through `common.cal_load` /
  `cal_save`, keyed by compliance, mass and `com_x`. A contact's Kn is `1 /
  (c_a + c_b)` for the two bodies in series (a rigid body's c is
  0.5 / 1e7) **shared over the contact points that pair had the step
  before**: Bullet gives a cylinder on a plane two to four points that come
  and go, and one spring per point makes the pair's stiffness jump with the
  count (a probe: the slope at 1x the share read 5475 N/m at 1.5 mm and
  2936 at 4x, against k = 4251; shared over the points both read within 3 %).
  The damping ratio of the compliant contact is **0.3, one value for both
  compliances** (amendment 10): Gn = 2 zeta sqrt(Kn m / 6). `contact_slopes()`
  and `drop_peak()` are measured on fresh probe Sims as MuJoCo's are (the
  slope from the chassis' height, which every wheel shares).
* **NSC runs rigid only** (`COMPLIANT_VARIANTS = ("smc",)`, the reason in
  `NOT_COMPLIANT_WHY`, recorded in each NSC record's notes). NSC's
  `compliance` is a constraint softness (a cfm term with `dampingf`, a
  Rayleigh-like time constant, as damping), not a linear spring. Probes:
  with `dampingf` zero the Rover at rest sank without bound from c = 1e-5
  m/N; with it set to 2 zeta sqrt(m c) and Chrono's default recovery speed
  (0.6 m/s) it crept from c = 5e-4; with the recovery speed raised to 5 m/s
  it holds, **but the sink depends on the step**: the same c gave a 10 mm
  layer sink at h = 1e-4 s and 4.9 mm at 5e-5 s, and doubling c at the
  smaller step did not restore it in proportion (1.9 to 2.95 mm, the Rover's
  tyre at 2.3e-4). Amendment 8's slope and amendment 10's drop would have to
  be calibrated and measured for each of the ladder's steps (about 48
  calibrations at 1e-5 s and under, hours of core time); not done. An engine
  limit; P's compliance axis is judged on SMC.
* **Soft layers (H2's shag at 5, 10, 15 mm; the 10 cm cushion), both
  variants.** The layer's body carries its own c and damping ratio
  (`soft.damping_ratio`); c is found by the same secant so the Rover at rest
  on the layer's centre sinks `soft.sink_mm` below its top, net of the
  tyres' own deflection, within 2 % asked (ADAPTER: 30 %); cached keyed by
  scene, body, sink, compliance, mass, com_x, **and for NSC the run's step**
  (its compliance depends on it, above). Probes at the run's step: SMC shag
  10 mm holds 9.73 mm for 4 s; NSC shag 10 mm holds 9.98-10.0 mm for 3 s.
  The calibration runs at 1e-4 s (SMC) or the run's step (NSC), 2.5 s at
  rest with a heavy damping ratio and the mean over 0.3 s.
* **Calibration probes** (the tyre and slope and drop probes, and the soft
  layers' probes) run with every wheel on the same light damper (a quarter of
  the chatter margin at 1e-4 s: 0.1 N m s/rad on a middle wheel, 0.43 on an
  outer one), whatever the point's motor, so a free wheel's rock does not
  enter the static numbers (a probe with free wheels read the slope at 1x
  from 3500 to 6200 N/m run to run) and the cache is shared across kv and
  `driven`. The slopes are a least-squares fit of the pair's force against
  the chassis' height over five gravity scales (0.8-1.2 g for 1x, 3.2-4.8 g
  for 4x), each a 0.3 s mean after 2.5 s at rest (a two-point difference at
  0.9 and 1.1 g read 15-30 % off k from the contact points coming and
  going); they and the drop are cached by compliance, mass and `com_x`.
* **Patches** (H7's spill): the floor is boxes (top at z = 0, 1 m thick,
  30 m square) around the patch, which is a box of its own material, so no
  step is introduced. Rays report the patch as `floor` with the spill's
  material.

## 3. The Rover (ADAPTER.md's seven bodies) and the motor (F2)

* **Chassis:** one `ChBody` at its centre of mass, mass and diagonal inertia
  from `common.mass_model(P, point)`, collision shapes exactly
  `rover.collision` (boxes and the lidar and pan-tilt cylinders) placed in
  the body's frame by their offset from the centre of mass. **Wheels:** six
  `ChBody`s at `common.wheel_positions`, collision cylinders of `rover.wheel`
  radius and width (Chrono's cylinder axis is z, so the shape is turned
  about x to lie along the body's y), each on a `ChLinkLockRevolute` about
  body y. The chassis and the wheels are one collision family that does not
  collide with itself, so the chassis never meets its own wheels. A driven
  wheel's spin inertia is `inertia_spin + armature` (amendment 12; Chrono
  has no separate armature, the reflected rotor inertia is rotational
  inertia about the spin axis).
* **The motor (F2): a native velocity servo.** Each wheel's `ChLinkRSDA`
  carries a torque functor the **engine calls inside every step** (Chrono's
  `ChLinkRSDA.RegisterTorqueFunctor`): torque = clip(`kv` (target - speed),
  +/- `tau_max`) for a driven wheel, `kv` = `point["kv"]`, `tau_max` =
  `point["tau_max"]`; `-free_damping * speed` for an undriven one.
  `set_wheels` sets the targets (rad/s). No torque is computed in Python
  between steps; the functor is Python code the engine invokes, which is
  Chrono's way of a custom force element. **It is an explicit servo:**
  Chrono's RSDA assembles an implicit Jacobian for a linear spring and damper
  only, not for a functor, so the chatter margin h < (I + armature) / kv of
  ADAPTER.md applies. The lightest driven wheel under outer4 is an outer wheel
  ((1.71e-4 + 9e-4) / kv, 1.07e-4 s at kv 10, 2.1e-5 s at kv 50) and under
  all6 a middle wheel ((4e-5 + 9e-4) / kv, 1.88e-5 s at kv 50). **The step is
  chosen from the ladder at half the margin**: kv 1 and 10 outer4 5e-5 s
  (kv 1: 1e-4 s), kv 50 outer4 1e-5 s, kv 50 all6 5e-6 s. This is a
  consequence of how Chrono's servo is built, not a harness defect, and
  costs speed (the untimed real-time factor is 0.1-0.3 at 2e-5 s, probe, no
  timed number).
  * An implicit servo would be a `ChLoadCustom` with analytic Jacobians; not
    done, the explicit one meets F2 as the ADAPTER words it.
* **The wheel's encoder** is the RSDA's angle, unwrapped in the functor.
* **IMU:** finite difference of the chassis' velocity over the last step
  (`_prev`), carried to `rover.imu.pos` (a = a_com + alpha x r + w x w x r),
  specific force (+g up at rest) and angular rate in the body frame. Chrono
  has the solver's acceleration only for some timesteppers; the difference
  is the portable answer.
* **Contacts and forces:** `ReportAllContacts` (the engine's contact
  container). NSC's forces are the last step's reaction impulses over dt;
  SMC's are the penalty forces of the step. A contact's part is the
  nearest collision shape of that body to the contact point (the callback
  gives the bodies, not the shapes).

## 4. Scenes: free and kinematic bodies, cloth and cables

| Part | Model |
|---|---|
| Free bodies (board, shoes, box, pen, ball, sheet, H11's clutter) | a `ChBody` at its centre of mass, mass by uniform density over the shapes (analytic for box, cylinder, sphere, capsule; a convex shape's volume, centroid and inertia by a tetrahedral decomposition of its hull); the board's deck, rocker hull and ramp overlap and are counted twice, as MuJoCo's are |
| Kinematic bodies (H10's pet box and door) | a **1000 kg** `ChBody` whose pose **and velocity** are set to `scenes.kinematic_pose(body, t)` before every step, so a contact sees its motion (MuJoCo's mocap has none). Not a fixed body: Chrono's NSC ignores a fixed body's velocity. Gravity pulls it a step's worth before the reset, which is lost |
| Cloth (H5, H11's towel) | **a grid of thin boxes**, one per tile (`max_resolution`, 0.05 m: the coarsest the bound allows, the rule's finest-with-RTF>=0.1 not being reachable at Chrono's step), each a rigid box of the sheet's thickness, joined by `ChLinkTSDA` springs: stretch (`stretch_stiffness`), shear and a skip-one spring at half and a quarter of it, damping `100 x damping`; bend is free (a box tile hinges at its edge). The cells do not collide with each other (one family). Self-collision of the sheet is therefore absent. The balled sock is **one rigid sphere** of its diameter and mass: its deformation is not represented, recorded |
| Cables (H6, H11's cables) | **a chain of capsules** (the cable's radius, a segment up to `max_segment` 0.03 m) on `ChLinkLockSpherical` joints; bending is free: a limp cable (`bend_stiffness` and `twist_stiffness` are not represented; they are placeholders) |
| Flex contact | one stiffness for the flex pieces: Kn 2e5 N/m, Gn 50 N s/m (SMC), rigid (NSC) |
| Floor elsewhere | a 30 m square, 1 m thick box with its top at z = 0 |

F3's rule: "only 'cannot represent it stably at all' fails". The resolutions
actually stepped are in every record's `deform_info`.

## 5. Sensors (E1, E1b, E2, E5, E7, E8)

* **Rays: Chrono's own `ChCollisionSystem.RayHit`** (Bullet's ray test),
  `RAYS = "cast"`, one call per ray. It returns the nearest collision
  model along the segment; the body's name gives `body` and `material`. The
  Rover is transparent to the scene's cast: a hit on a Rover body is skipped
  and the ray resumed beyond it. A cloth tile is its box; a cable segment its
  capsule.
  * **The envelope.** RayHit meets a shape inflated by its collision
    envelope (1 mm here: a ray at the floor read 1.05 mm short, 3 mm at 20
    degrees, 12 mm at 5). The static shapes (the floor, walls, steps, soft
    layers) are built with **envelope 0** (`SetEnvelope(0)`; the Rover's and
    the free bodies' keep 1 mm, which NSC needs: with 0 everywhere the Rover
    bounced off a flat floor, a probe), and any remaining bias is measured at
    construction with one ray straight down at the floor and subtracted along
    the hit's normal (`bias / cos`); on a static shape it reads 0.0.
  * **Bullet's convex ray cast ends early on a grazing hit of a thin box**
    (found by E1): the 3 mm H1 platform at 5 degrees reads 8 mm high (0.087 m
    short), and the answer changes with the ray segment's length (1.0124,
    1.0286 or 1.0991 m for the same ray, true 1.0992), a fixed iteration
    count of Bullet's `btSubsimplexConvexCast`. A re-cast from the hit point
    was tried and dropped (it ends on another body or inside the box: the
    front-face test of the normal did not hold). It is an engine limit,
    recorded in each record (E1's depth agreement); the scan (horizontal
    rays) is unaffected.
* **`include_self`:** the Rover's collision shapes are not what E1b's IoU
  against the CAD is judged on, so the URDF's visual meshes (`.obj`) are
  loaded into a fixed **ghost** body in a family that collides with nothing,
  **1000 m above the world** (`GHOST_OFFSET`), baked into its frame (Chrono
  ignores a static mesh shape's frame), moved to the chassis' pose before the
  first include_self cast of a batch; the ray is cast from its origin
  shifted by the same offset, so only the ghost is there. The wheels' meshes
  are the Rover's at rest (the ghost is rigid), so a wheel mesh does not turn.
  The middle wheels (no mesh in the URDF) are cylinders of the wheel's size,
  as MuJoCo's visuals are. The hit is named `rover/<part>`: the nearest wheel
  or collision shape.
* **Depth and rendering:** none. `CAN_DEPTH = False` (the sensor layer casts
  rays) and `CAN_RENDER = False`: **conda-forge's `pychrono` has no render
  module**, so no stills or video can be made from the engine. R1/frames/chrono
  holds none; the CAD-Rover clips' route (a matplotlib pose projection in
  the draft `smoke.py`, "not a Chrono render") is not a frame of the engine's
  and is not used. An engine limit; a Chrono with `pychrono.irrlicht` or
  `.vsg` and a display would remove it.
* **The pose a cast sees** is Bullet's, synchronised at the start of the
  last step (one step old for a moving body, about 5 microns at 0.5 m/s); a
  moved ghost forces `PreProcess` and `Run` once.

## 6. Repeatability (H12)

`state_bytes()` is every dynamic body's position, orientation, velocity and
angular velocity (the Rover, free bodies, flex pieces, the kinematic
bodies) and the six unwrapped wheel angles, little-endian float64. One
thread everywhere. A test runs the same seeded run in two fresh processes
(`tests/test_engine_reeval_chrono.py`).

## 7. Not set here

Chrono's multicore (`Type_MULTICORE`) collision system, `ChLoadCustom` with
Jacobians (an implicit servo), Chrono::FEA cloth and cables (in `pychrono.fea`,
ANCF beams and shells), and Chrono::Sensor are available in some builds and
not used: the first is for many bodies, the second would change the step
rule and the bars, the third is a different model (the departure that F3
allows is a chain or a grid, as here), the fourth is not in this package.

## Engine limits found (recorded, as Drake, Genesis and MuJoCo did)

Each is a property of Chrono 10.0.0 under these settings, found before any
recorded run; each is carried into R1's results by name, for R2 to judge.

1. **No renderer, no depth and no stills** (section 5): conda-forge's
   pychrono ships `core`, `fea` and `robot` only.
2. **The servo is explicit and sets the step** (section 3): 1e-4 to 5e-6 s
   by kv and driven axis, which is why Chrono's untimed real-time factor is
   low (0.1-0.3 at 2e-5 s).
3. **NSC's compliance is not a spring** (section 2): NSC runs rigid only;
   P's compliance axis is judged on SMC.
4. **SMC composes stiffness by an arithmetic mean and the default derives
   Kn from E**: both are replaced per contact by `AddContactCallback`
   (a director into Python, called for every contact every step); the adapter
   is therefore slower than the engine's own composite.
5. **Bullet's contact manifold for a lying cylinder on a plane gives two to
   four points that change with the pose** (section 2): a compliant contact
   is a pair stiffness shared over the points, not a spring per point.
6. **A static triangle mesh shape ignores its frame in a body** and a ray
   test against a model needs the default collision group, so the CAD ghost
   is baked and placed above the world (section 5).
7. **Bullet's ray cast is inexact on a grazing hit of a thin box** (section
   5), and reads the envelope's inflation (corrected).
8. **Cloth and cable are approximations** (section 4): a tile grid, a
   capsule chain, a rigid balled sock; no self-collision or bending.
9. **A kinematic body must be a heavy dynamic one** (section 4).

## Revision

None used.
