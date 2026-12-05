# Drake: settings for 3.332's Round 1 (F1), written before any recorded run

Section 3.337 (step 3.337.A), 2026-12-05. The bars are 3.332's
(`docs/plans/ros-alignment/3.332-engine-reeval.md`); this page says how
Drake is set up to meet them. **F1:** these settings are fixed before
Drake's first recorded run. One revision is allowed, written down here
(section "Revision") before the run it affects.

**Drake 1.58.0** from PyPI, installed by R1I's
`bash evaluations/engine-reeval-3332/setup.sh drake`. The Rover is the CAD
URDF `evaluations/rover-cad-sim/drake/ugv_rover_drake.urdf` (Waveshare's
meshes for the visuals and the cameras), with the collision primitives
`evaluations/rover-cad-sim/build_rover.py` measured from the CAD, as
`animate_drake.py` and R1I's `smoke.py` build them.

**Where the documentation comes from.** drake.mit.edu is refused by this
container's proxy (HTTP 403, checked 2026-12-05), as it was for 3.329.A1.
Every quotation below is the Doxygen text bundled in the 1.58.0 wheel
(the pydrake docstrings, which are the same text as the C++ pages they
name) or the tutorial notebooks it ships in
`pydrake/share/drake/tutorials/`. Each is cited by the class or member it
documents. 3.329.A1's `evaluations/mujoco-3329/engines/drake/SETUP.md`
is cited where it measured something these settings rely on.

**F4.** Every physical number 3.332 puts in `params.json` (the Rover's
geometry, mass, P's ranges, frictions, hurdle geometry, sensor rates and
poses) is read from `params.json` by the adapter. The numbers on this page
are Drake's own numerical settings, which no other engine shares.

## 1. Plant, time step, solver

| Setting | Value | Documentation |
|---|---|---|
| Plant | discrete `MultibodyPlant` from `AddMultibodyPlant(MultibodyPlantConfig(...), builder)` | `MultibodyPlantConfig`: "The field names and defaults here match MultibodyPlant's defaults exactly, with the exception of time_step." |
| `time_step` | **1 ms** | `MultibodyPlantConfig::time_step`: "a discrete system, with a 1ms periodic update ... a reasonably conservative estimate that works in many cases." The Rover's fastest motion (0.5 m/s) moves 0.5 mm a step, under every bar's smallest feature (H1's 3 mm step). |
| Solver | **SAP** (Drake's convex solver) | Drake 1.58 offers no other discrete solver: `discrete_contact_approximation` takes only `sap`, `similar`, `lagged` (enumerated from `DiscreteContactApproximation` in this wheel), and all three are solved by SAP. **TAMSI is no longer available** in 1.58, so the brief's "SAP or TAMSI" has one answer. `DiscreteContactApproximation`: "Both approximations are convex and therefore our contact solver has both theoretical and practical convergence guarantees --- the solver will always succeed." |
| `discrete_contact_approximation` | **`lagged`** (the default) | `DiscreteContactApproximation`: "kLagged is the preferred approximation when strong transients are not expected or don't need to be accurately resolved. If strong transients do need to be accurately resolved (unusual for robotics applications), kSimilar is the preferred approximation." And: "kSap and kSimilar introduce a spurious effect of 'gliding' in sliding contact ... significant at large time steps and/or large slip velocities. kLagged does not suffer from this." 3.332's J bars are steady slip (H2's 80 % slip, H3's board stall, H8's wedge), which is where gliding would bias the answer; impacts are recorded, not judged on their transient. |
| `stiction_tolerance`, `penetration_allowance`, `sap_near_rigid_threshold` | 1e-4 m/s, 1 mm, 1.0 (defaults) | unchanged. `sap_near_rigid_threshold`: "A value of 1.0 is a conservative choice to avoid numerical ill-conditioning." |
| `contact_surface_representation` | `polygon` (default) | "consistent with the default time_step" |
| Stepping | `Simulator.AdvanceTo(k * dt)`; no Python inside a step; the simulator single-threaded (Drake's default, no `Parallelism`) | H12's bit-identity over 10 fresh processes needs a fixed order of floating-point work |

**Dissipation.** Under `lagged`, contact dissipation is Hunt & Crossley
(`DefaultProximityProperties::hunt_crossley_dissipation`, 50 s/m by
default: "Controls energy dissipation from contact, for contact
approximations other than kSap"). Every geometry is given that value
explicitly, as the same docstring asks ("we recommend guaranteeing that
every geometry has a dissipation value").

## 2. The two contact models (F1: "Drake runs with point contact and with hydroelastic contact")

Both run every scene. "The faster one that meets H12 counts"; which is
faster is the timed-runs worker's number, not this container's.

### 2a. Point contact (`contact_model="point"`)

* Every pair is a point pair from `ComputePointPairPenetration`.
* Stiffness: `point_stiffness` 1e6 N/m and Hunt & Crossley 50 s/m on
  every geometry (`DefaultProximityProperties`' values, set explicitly).
  Drake combines two geometries' stiffnesses in series and their
  dissipations by stiffness weighting (`MultibodyPlant`'s
  "contact_defaults").
* A known weakness, recorded by 3.329.A1 and not hidden: the
  cylinder-box penetration query returns the box's face normal at a box's
  corner, so a wheel striking a step edge squarely can be pushed back
  with no lift (A1 measured a rear wheel 11 mm inside its lip). This is
  why both models run; H12's 1 mm edge cap judges it.

### 2b. Hydroelastic contact (`contact_model="hydroelastic_with_fallback"`, the default)

* The tutorial (`hydroelastic_contact_basics.ipynb`): "Compliant-
  hydroelastic objects interact well with either compliant-hydroelastic
  objects or with rigid-hydroelastic objects", and a rigid-rigid pair
  "reverts to point contact" (`hydroelastic_with_fallback`).
* **The six tyres are compliant-hydroelastic** cylinders, so every
  tyre-floor, tyre-edge, tyre-board and tyre-object pair is
  hydroelastic, and the point query's corner weakness (2a) never touches
  a wheel. `resolution_hint` **5 mm** (about 50 facets round the 80 mm
  rim): A1 measured a 0.49 mm chassis ripple at Drake's default 20 mm and
  0.005 mm at 5 mm, at the same speed.
* **Everything else is rigid-hydroelastic** (floor half-space, steps,
  board, chassis boxes, shoes, chair legs, spokes, walls), except the
  soft floors of section 4. Rigid-rigid pairs (chassis-edge, board-floor,
  object-floor) fall back to point contact with 2a's stiffness.
* `margin` (hydroelastic "speculative" contact) is left unset (Drake's
  default). Its docstring calls it "(Advanced)" and says "Currently
  margin only applies to *compliant* hydroelastic contact". It is the
  first candidate for the one revision if H12's stability bar fails on a
  compliant pair.

### 2c. P's compliance axis in each model

3.332's P: "Edge and tyre compliance: rigid; the engine's softest
documented compliant contact". Drake's documentation gives a rule, not a
softest value: the hydroelastic modulus "is not a physical property but
rather a numerical parameter ... As a rule of thumb, set hydroelastic
modulus to about 1/100 of Young's modulus" (the tutorial; its example,
1e7 Pa, is "comparable to high-density polyethylene"). So:

| P's setting | Hydroelastic model (tyre modulus) | Point model (tyre `point_stiffness`) |
|---|---|---|
| **rigid** | **1e7 Pa**, Drake's default (`DefaultProximityProperties().hydroelastic_modulus`): A1 measured a 0.12-0.16 mm rest sink, so near-rigid. A rigid-rigid tyre is not possible in hydroelastic contact (it would fall back to point, which is 2a) | **1e6 N/m**, the default: about 7 um at rest |
| **compliant** (see section 9: bisected, not a ladder) | the softest step of the ladder **1e7, 3e6, 1e6, 3e5, 1e5 Pa** (1e5 Pa is the tutorial's rule applied to a 10 MPa rubber) whose static deflection under the Rover's weight on flat floor is within `params.json`'s engine-neutral compliant-deflection target | the tyre stiffness giving that same static deflection (a wheel's share is m g / 6; Drake's series rule with the floor's 1e6 N/m included) |

**The target is `params.json`'s, not this page's** (the orchestrator,
2026-12-05, before any run, under the user's standing order of
2026-12-04): P's compliant end must mean the same thing in every engine
(F4), so the harness holds it as one engine-neutral number, "the softest
contact whose static deflection under the Rover's weight is <= 1.5 mm"
at the time of writing (half of H12's 3 mm tyre figure, leaving the other
half for phase 2's impacts). The adapter reads the key and maps this
page's ladder to it; if its value changes, `params.json` governs. The
ladder step is chosen by a 2 s rest measurement before any scene runs,
recorded in `R1/results/drake/` as a calibration (as A1 calibrated its
patch), not as a scored run. Edges stay rigid in both settings: the
hurdles' edges are wood, tile and steel; the carpets and shag are section
4's soft floors.

## 3. The motor inside the solver (F2)

* Each driven wheel joint gets a `JointActuator` with **`PdControllerGains(p=0, d=kv)`** and
  **`effort_limit = tau_max`**, both from `params.json` and swept over P
  (`kv` 1, 10, 50 N m s/rad; `tau_max` 0.5, 1, 2 N m). The wheel speed
  setpoint goes on `get_desired_state_input_port`; the feed-forward
  actuation is zero.
* `JointActuator::set_controller_gains`: "This enables the modeling of a
  simple PD controller of the form: u~ = -Kp(q - qd) - Kd(v - vd) + u_ff,
  u = max(-e, min(e, u~)) ... PD control is currently only supported for a
  discrete time plant." The SAP solver applies it implicitly at the step's
  new velocity, inside the step: no Python between steps (A1 checked the
  applied actuation equals `kv (w_cmd - w)` and saturates at the limit).
* An explicit controller is ruled out on arithmetic alone: a wheel's
  inertia in A1's model was about 6.4e-5 kg m^2, so explicit velocity feedback at 1 ms has
  dt kv / I = 15.6 at kv 1, far above the stability limit of 2 (A1).
* P's "driven wheels: the outer four; all six": the middle wheels get the
  same actuator when all six are driven, and none otherwise (they then
  turn on a revolute joint with the URDF's damping).
* (Superseded by ADAPTER.md, section 9: the pan-tilt is welded.) The pan-tilt joints get PD position servos (as `animate_drake.py`), so
  the camera's pan and tilt are commanded, not teleported.

## 4. Soft floors, free objects, cloth, cables, moving things (F3)

| Hurdle part | Model | Kind (F3) |
|---|---|---|
| Shag (H2: rest sinkage 5, 10, 15 mm), carpet | **hydroelastic:** a compliant box whose medial surface lies the pile's thickness below its top (A1's construction: pressure `p = E d / thickness`, Drake's slab law for `AddCompliantHydroelasticPropertiesForHalfSpace`); E bisected so the Rover at rest sinks the asked depth within 2 %. **Point:** the pile's `point_stiffness` bisected the same way. Both cached as calibrations | native compliant contact |
| Cushion (H2, 10 cm) | compliant box, E from the same rule (bisected to its `params.json` rest sink) | native |
| Board, shoes, box, pen, ball, paper sheet, chair, spokes | rigid bodies (`Convex` hulls from the hurdle's vertices, or primitives) with spatial inertia from uniform density; per-pair friction by duplicated geometries and collision filters (A1's method: Drake combines friction as `2 mu1 mu2 / (mu1 + mu2)`) | native |
| Cloth: flat sock, towel (H5, H11) | **a grid of rigid tiles** (thin boxes about 2 cm a side, the cloth's thickness and areal mass from `params.json`), joined in a tree (a spine with ribs) by `BallRpyJoint`s with viscous joint damping, no bending stiffness (cloth is limp) | **approximation** ("a grid of particles", F3) |
| Balled sock (H5, 3 cm) | one compliant-hydroelastic ellipsoid (point model: soft point stiffness), mass from `params.json` | approximation (a soft lump) |
| Cables (H6: 3.5 mm loop, 9 mm cord) | **a chain of capsules** (one per 1-2 cm, the cable's diameter) joined by `BallRpyJoint`s with joint damping, laid in the scene's shape | **approximation** ("a chain of capsules", F3). Drake has no rod or cable model |
| Kinematic movers (H10: pet box, door) | (Superseded, section 9.) Drake has no kinematic body. The box rides x, y prismatic and z revolute joints, the door a revolute hinge, each with a stiff PD position servo (`PdControllerGains`, effort limit far above any contact force) tracking the scene's trajectory | approximation (a servo that the Rover cannot push back measurably; its tracking error is recorded) |

**Native cloth was probed and not chosen** (a probe, not a recorded run,
2026-12-05). Drake's `DeformableModel` is volumetric FEM, documented as
"**experimental** and may change or be removed at any time". It needs a
tetrahedral `.vtk` mesh (a `Box` is refused: "We don't yet generate
deformable meshes for Box") and cannot touch a rigid half-space (R1I's
note). A 0.5 x 0.3 m, 4 mm towel of 300 tetrahedra (5 cm cells, too coarse
to drape over a wheel) took 7.7 s of wall time for 0.5 s under `lagged`
and 28.7 s under `sap` in this container: a real-time factor of 0.065 and
0.017, which would sink H11 (one towel) on E4. F3 allows the
approximation; the tile grid is it.

## 5. Sensors (E1, E1b, E2, E5, E7, E8)

All of them run on this container's CPU (no GPU here; checked: no
`nvidia-smi`). Rendering is **`RenderEngineVtk`** (`MakeRenderEngineVtk`,
backend EGL, Mesa's software rasteriser). Probe, 2026-12-05, not a
recorded run: a 512 x 1 depth image renders in 0.46 ms, an 8 x 1 in
0.47 ms, a 640 x 400 depth image in 2.75 ms, a 640 x 480 label image in
52 ms and a colour image in 215 ms.

**Needs Mesa's EGL.** R1I's `drake/SETUP.md` says Drake needs nothing from
apt. In this container `MakeRenderEngineVtk` failed ("Drake could not
initialize EGL by loading libEGL.so.1") until `libegl1 libgles2
libegl-mesa0 libgl1-mesa-dri libgbm1` were installed: the packages
`setup.sh`'s `apt_egl` already installs for MuJoCo and Genesis. Reported
to the orchestrator for R1I.

| Sensor | How Drake produces it |
|---|---|
| **Rays (E1's scan, E7's "rays it can cast from any point")** | **Drake's primitive for E1 is rendered depth; the harness's analytic cast is the answer key** (accepted by the orchestrator, 2026-12-05). Drake's `QueryObject` has no ray-cast query (its methods, listed from this wheel: penetration, contact surfaces, signed distance, AABB/OBB, poses, and the three renders). Its own ray casting is **`QueryObject::RenderDepthImage`**: a group of rays from one origin is rendered by the fewest pinhole depth cameras of at most 90 degrees that cover them, each ray reading the pixel it passes through, range = depth / cos(angle off the optical axis). The D500's 450 rays at 10 Hz are cast at their own instants: each 1 ms step renders the rays due in it (about 4.5) at the lidar's pose then, so a point's time is exact to the step (3.42's per-point timing; the 222 us spacing within a step is not resolved, under 0.5 mm of travel at 0.5 m/s). The Rover's own mast and pan-tilt column are in the scene, so they occlude astern as the real ones do (`astern_occluded`). Cross-check, not the sensor: `ComputeSignedDistanceToPoint` sphere-tracing along a ray |
| **OAK-D floor band (E1)** | `RenderDepthImage` from the OAK-D's pose and intrinsics (`params.json`), its near limit as the camera's `DepthRange` minimum (Drake reports nearer pixels as 0, "too close"); reduced by the harness's floor-band code, not by the adapter |
| **Pan-tilt stand-in detector (E1), the chassis mask (E1b)** | `RenderLabelImage` from the pan-tilt camera's link (`pt_camera_link`), every hurdle object and every Rover part given its own `RenderLabel` (`PerceptionProperties`): boxes and floor-touch points per object, and the mask of what the Rover's deck, mast and wheels hide. RGB from `RenderColorImage` where asked (recorded, not required by E1) |
| **Wheel encoders, body pose (E2)** | joint angles and the floating base's pose from the plant's state, sampled at 20 Hz |
| **IMU (E2)** | Drake's own `Accelerometer` ("the proper acceleration of a point on a given body B") and `Gyroscope` systems, fixed to `base_link` at the board's IMU pose from `params.json` (the base origin if `params.json` has none, recorded); ideal ("does not represent noise or bias"), the harness's fault layer adds faults |
| **Wheel torque and speed (E2 at 20 Hz; E8 every step)** | `get_net_actuation_output_port()` (the PD servo's applied, saturated torque) and the wheel joints' velocities, read after every step |
| **Material tags, lights (E7's primitives)** | a per-geometry tag (`("picar", "material")`: gloss, texture) in its `PerceptionProperties`, readable from the inspector; light positions and directions as `RenderEngineVtkParams.lights` (`LightParameter`: `type`, `position`, `direction`, `intensity`, `frame`), readable back from the scene's spec |
| **Faults (E5), glare (E7), battery (E8)** | the harness's layers (`harness/faults.py`, `glare.py`, `battery.py`) on top of the signals above; nothing engine-side |
| **Video and stills** | `RenderColorImage` at 960 x 540 from a look-at camera, 30 fps, piped to ffmpeg (H.264 `yuv420p`, `+faststart`) |

## 6. Mass and centre of mass (P)

(Superseded by ADAPTER.md, section 9: the chassis is built from `common.mass_model` at construction.)

P sweeps the Rover's mass (3.9 and 4.4 kg) and centre of mass x (-2, 0,
+2 cm). The CAD model weighs 4.017 kg. Drake's documented per-context
parameters do it without rebuilding the model: `RigidBody::SetMass`
("appropriately scales I_BBo_B") and `RigidBody::SetCenterOfMassInBodyFrame`
on `base_link`, chosen so the whole Rover's mass and centre of mass x
equal the grid point's, checked against `CalcTotalMass` and
`CalcCenterOfMassPositionInWorld` before each run.

## 7. Repeatability (H12)

* One process per run; single-threaded; no wall-clock or random input to
  the physics; seeds only set the start pose (+/-1 cm, +/-2 degrees) and
  the scene's seeded objects.
* The state hashed for bit-identity: time, then the plant's full
  `[q, v]` as float64 (A1's `state_bytes`), plus every recorded sensor
  value.

## 8. What is not set here

* The scenes' geometry and P's values: `params.json` and `scenes.py`
  (the harness's).
* The interface: `harness/ADAPTER.md` (the harness's). Where it asks for
  something this page did not foresee, the adapter follows it, and any
  change to a setting above is the one revision, written here first.

## 9. As built against ADAPTER.md (3.338.A), before any recorded run (2026-12-05)

The harness's frozen contract (`harness/ADAPTER.md`) landed after
sections 1-8 were written. Where it differs, it governs; these are
changes to sections 1-8 made before Drake's first recorded run, so they
are not F1's one revision. The orchestrator was told of each.

* **The Rover** is ADAPTER.md's seven bodies, not the URDF's tree: one
  chassis (mass, centre of mass and inertia from `common.mass_model`, the
  pan-tilt welded) and six wheels on revolute joints about body y. Its
  collision shapes are `params.json`'s `rover.collision`; the URDF's meshes
  are visuals only (the `video` renderer), placed from the URDF's joint
  origins at the zero pose and lowered 1.2 mm to ADAPTER.md's body frame.
  The middle wheels have no mesh in the URDF and show as cylinders.
* **P's compliance** (ADAPTER.md: "derive the engine's stiffness parameter
  ... so the Rover at rest on flat floor at this point of P sinks that
  much ... its chassis z against the rigid run's"): the tyres' stiffness
  (hydroelastic: their modulus; point: their `point_stiffness`) is
  **bisected in log space** to the deflection `params.json` names, within
  2 %, after 2 s at rest, and cached in `R1/results/drake/calib-<variant>.json`
  per mass and centre of mass. A continuous bisection replaces section
  2c's ladder because ADAPTER.md asks for the deflection itself. The
  chassis' collision shapes take the same stiffness in the compliant
  setting (ADAPTER.md: "every Rover-to-scene and Rover-to-floor contact"),
  and are rigid at the rigid end. Any compliance value other than "rigid"
  is read as its target from `common.static_deflection(P, point)`
  (amendment 1: "rigid" 0, "compliant_1.5mm" 1.5 mm, "compliant_3mm"
  3 mm). `settings()` carries the parameter, its value and the measured
  deflection; `Sim.static_deflection` is the measured sink (0.0 on a rigid
  run) that the protocol subtracts for H12. Measured at the CAD's end of
  the mass axis (3.9 kg), 1.5 mm: point, `point_stiffness` 4,217 N/m gives
  1.506 mm; hydroelastic, a tyre modulus of 1.43e5 Pa gives 1.486 mm.
* **Soft layers** (H2's shag, the cushion): ADAPTER.md's "calibrated so the
  Rover at rest on it sinks soft.sink_mm (within 30 %)". Hydroelastic: a
  compliant box twice the layer's thickness, its top the layer's top (A1's
  slab construction); point: the same box (since 2026-12-05, the bullet
  on H2 at the end of this section) with its own `point_stiffness`. Either is bisected to within 2 % of the asked sink,
  measured as the wheel bottoms below the layer's top net of the tyres'
  own deflection on hard floor; Hunt & Crossley dissipation from the
  damping ratio (hydroelastic: A1's 2 zeta / sqrt(1.5 g x0); point, a
  linear spring: 2 zeta / sqrt(g x0)). Cached as above.
* **Friction** (ADAPTER.md: "set the engine's combination rule so the pair
  gets exactly it"). Drake combines 2ab/(a+b), with no per-pair override.
  Every Rover geometry carries `BIG_MU` = 1e4 and every surface a
  Rover-facing copy at half its material's coefficient, so a tyre's pair
  is the material's to 1 part in 1e4 (`2ab/(a+b) -> 2b`). Each free object,
  cloth piece and cable segment has an object-facing copy at half
  `scenes.pair_friction(its material, the floor's)`, and the floor and
  static bodies have object-facing copies at `BIG_MU`. So an object
  against the floor or a static body gets its floor pair exactly. Two free
  objects touching each other get the harmonic mean of their halves,
  which is not `pair_friction`'s; recorded. Collision filters keep each
  copy to its partners. Torsional and rolling friction: Drake models
  neither (its defaults).
* **Kinematic bodies** (ADAPTER.md: "moved by the engine to
  `kinematic_pose` every step, at infinite mass for contact"): a free body
  of 1e5 kg whose pose and spatial velocity are set to
  `scenes.kinematic_pose(body, t)` before every step, not section 4's PD
  servos. It does not touch the floor or static bodies.
* **Patches** (H7's spill): the floor becomes boxes (top at z = 0) around
  the patch, and the patch is a box of its own material, so no step is
  introduced.
* **Free bodies' mass properties:** uniform density over the body's
  shapes (`CalcSpatialInertia` per shape). Overlapping shapes (the board's
  deck and rocker hull) are counted twice; recorded.
* **Rigid-hydroelastic tessellation:** Drake's 2 cm default, finer
  (half the radius, at least 1 mm) for round shapes under 4 cm across (the
  pen, the cables, the chair legs).
* **Renderers:** three `RenderEngineVtk` instances: `rays` (the scene, the
  Rover transparent), `rays_self` (the scene and the Rover's collision
  shapes, for `include_self`) and `video` (the URDF meshes and the scene,
  only with `render=True`). pydrake 1.58 cannot build the
  ("renderer", "accepting") property a geometry needs to go to one renderer
  only, so the adapter copies it from a one-visual SDF that Drake's own
  parser reads (`<drake:accepting_renderer>`).
* **How rays map to pixels** (ADAPTER.md asks this to be stated): the rays
  from one origin are split into cones of at most 50 degrees; each cone is
  one pinhole camera on its mean direction with 0.05-degree pixels (1 cm at
  11.5 m), at most 2048 px a side (coarser pixels beyond that). A ray reads
  the pixel it passes through: range = depth / cos(its angle off the
  axis). The inverse depth is interpolated bilinearly between the four
  pixels around the ray when they carry one label and agree within
  5 % + 2 cm, which is exact on a plane; otherwise the nearest pixel's depth
  is used. The label image names the hit body and its material. Scene rays
  hit the shapes as `scenes.py` defines them (soft layers at their
  unloaded box, cloth and cables at their current pieces). **With
  `include_self`, the Rover is its visual CAD meshes** (the orchestrator,
  2026-12-05: E1b's key is the meshes, and the collision boxes hide 27.5 %
  of the view against the meshes' 5.8 %). Each URDF link is its own label
  `rover/<link>`; the wheels are `rover/L0`..`R2` (the middle pair as
  cylinders, which the CAD fuses into the chassis); the two links that move
  with the lens are `rover/pt_head`, which the sensor layer looks through.
  The pan yoke (`pt_link1`) stays at pan 0, because ADAPTER.md welds the
  pan-tilt. A probe (not a recorded run) of `sensors.chassis_mask` against
  `reference.chassis_mask` (branch `plan/3.339-r1-genesis-sensors`
  1f0d2f1) at pan -90, 0 and 90, tilt -30, 0 and 60, and fields of 66, 120
  and 160 degrees, 160 x 120: IoU 0.999-1.000 in all 27 views.
* **Ray accuracy probe** (not a recorded run): 2,000 random rays from 12 cm
  over H1's 20 mm step at 30 degrees, against an analytic box cast: all
  2,000 within 1 cm, median error 0.5 um, the largest 7 mm (at an edge),
  and the hit body agrees on every ray. The code review's suggestion to
  move the principal point to W/2 - 0.5 was tried, and it put 8.6 % of the
  rays over 1 cm, so it was reverted: in Drake's `CameraInfo` a pixel i
  spans [i, i + 1).
* **`depth_image`** is native: `RenderDepthImage` with the asked pinhole,
  nearer than `near` (Drake: 0) or beyond `far` returned as inf; the Rover
  is not in it.
* **IMU:** the plant's body spatial accelerations port (the solver's own
  accelerations of the last step), carried to `rover.imu.pos` with
  `a + alpha x r + w x (w x r)`; specific force and rate in the body frame.
* **Contacts:** point pairs (depth from the pair) and hydroelastic surfaces.
  A tyre's hydroelastic depth is the deepest contact-surface vertex inside
  its cylinder (A1's method). Its normal is the surface's area-weighted
  face normal, and the normal force is the surface force along it.
  Contacts with a soft layer or a cloth or cable piece are `rigid: False`.
* **Cloth and cable resolution** (amendment 5: `params.json` holds the
  coarsest allowed, cloth tile <= 0.05 m and cable segment <= 0.03 m; each
  engine steps the finest it can and reports it, `deform_info`). Drake's
  rule, written before any recorded run: **the finest resolution whose
  untimed real-time factor in this container is at least 0.1** for the
  piece alone with the Rover driving at 0.2 m/s, so a 10 s run finishes in
  at most 100 s. The probes (not recorded runs):
  * towel (point contact, 0.5 s): 5 cm tiles 0.29; 2.5 cm 0.014; 1 cm never
    completed a step. **Cloth tile 5 cm** (`CLOTH_TILE_M`; tiles per side
    rounded up, so a tile is never over the bound);
  * 1.5 m cord (hydroelastic, 1.5 s): 3 cm segments 0.24; 2 cm 0.11; 1 cm
    0.023. **Cable segment 2 cm** (`CABLE_SEG_M`, the path resampled at
    equal arc length, every segment at most 2 cm).

  Bending stiffness is
  `LinearBushingRollPitchYaw` (an explicit force element) at `deform`'s
  `bend_stiffness` (cables also `twist_stiffness`); damping is joint
  damping at `deform`'s `damping` (implicit). A cloth or cable never
  collides with itself. The balled sock is one rigid sphere of its mass
  (`rigid: False`, as a cloth). Cable contacts are `rigid: True` (ADAPTER.md
  exempts only soft layers and cloth). The joints are `BallRpyJoint`s
  (pydrake 1.58 has no `BallQuaternionJoint`), singular at pitch +/-90
  degrees, so each joint's frames are turned so the rotation a piece can
  make largest is never the pitch: a cable's twist is the roll, its
  out-of-plane bend the pitch and its in-plane bend the yaw; a cloth tile's
  bend is the roll, its normal the pitch axis (in-plane swing) and its
  strip's twist the yaw (since
  2026-12-05, the bullet on H6 at the end of this section; until then a
  cable's twist was its pitch, and a cloth strip's twist too).
* **Why the cost grows so fast:** SAP factors each articulated tree's mass
  matrix densely, so a jointed cloth or cable costs about the cube of its
  joint count. At the old 1 cm placeholder the towel was 1,500 tiles and
  could not step at all.
* **Known artefacts, recorded before any run:**
  * H7's patch splits the floor into coplanar boxes. Under point contact,
    a tyre crossing a seam reads a speed transient of about +/-10 % (0.18
    to 0.22 m/s at 0.2), and does so equally with the patch's material set
    to the floor's, so the seam causes it, not the spill. Hydroelastic
    contact shows none (a probe, not a recorded run). The orchestrator names it
    a **harness artefact** (2026-12-05), for R2 to fix.
  * Two dynamic objects touching (H11) get the harmonic mean of their floor
    pairs' halves, not `pair_friction`, and an object against a static
    body other than the floor gets its floor pair. No single-object scene
    is affected. Recorded as a Drake limit (the orchestrator,
    2026-12-05).
  * Hydroelastic tyres at 5 mm tessellation ripple: on flat floor at speed
    the IMU's z read 9.49 m/s^2 once (the bug pass's sample). The point
    variant reads 9.81.
* **Soft layers carry the Rover only:** no scene puts a free body on a soft
  layer (H2's held block is static), so a layer has no object-facing copy.

* **Amendment 8 (the compliance key is a linear contact, k = load /
  deflection), measured** before any run (a probe; 3.9 kg; slope dF/dx of
  one tyre's share between 0.9x and 1.1x, and 3.6x and 4.4x, the weight
  share, the rigid run's own give subtracted; the bar is +/-15 % of k):

  | variant | key | k (N/m) | Drake's parameter | slope 1x | slope 4x |
  |---|---|---|---|---|---|
  | point | compliant_1.5mm | 4,251 | point_stiffness 4,217 N/m | 4,235 (-0 %) | 4,251 (+0 %) |
  | point | compliant_3mm | 2,126 | 2,129 N/m | 2,133 (+0 %) | 2,265 (+7 %) |
  | hydroelastic | compliant_1.5mm | 4,251 | tyre modulus 1.43e5 Pa | 6,173 (+45 %) | 8,312 (+96 %) |
  | hydroelastic | compliant_3mm | 2,126 | 5.62e4 Pa | 2,957 (+39 %) | 3,065 (+44 %) |

  Point contact passes. Hydroelastic cannot: a cylinder in Drake's
  hydroelastic contact carries F ~ d^1.5, so its slope is 1.5 F/d and rises
  1.59x from 1x to 4x the load, whatever the modulus. **Decided (the
  orchestrator, 2026-12-05, before any run): the hydroelastic variant runs
  the rigid end only**; its compliant points are "not representable as
  amendment 8's linear contact (F ~ d^1.5; slopes +45%/+96% and
  +39%/+44%)", which every record carries (`settings()["not_compliant"]`),
  as P's rule that "Engines without compliant contact run rigid only". The
  point variant carries Drake's compliance axis. The hydroelastic
  properties are not stripped. The adapter declares
  `COMPLIANT_VARIANTS = ("point",)` and refuses a compliant point in the
  hydroelastic variant (ValueError), so a grid that ignored it would fail
  loudly, not run something else. F1's rule stands: of point and
  hydroelastic, the faster that meets H12 counts.

* **A 5 cm flat drop (the orchestrator's proposed amendment 10)**, a probe
  before any run (point contact, 3.9 kg, released level 5 cm up; peak =
  the deepest chassis z below the floor; against an undamped linear spring
  of k per wheel). Peak depth by the Hunt & Crossley dissipation d (s/m):

  | key (linear peak) | d 0 | 0.5 | 1 | 2 | 5 | 50 (Drake's default, set) |
  |---|---|---|---|---|---|---|
  | 1.5 mm (13.8 mm) | 13.1 (-5 %) | 11.2 (-19 %) | 10.0 (-28 %) | 8.4 (-39 %) | 6.2 (-55 %) | 2.3 (-83 %) |
  | 3 mm (20.6 mm) | 19.7 (-4 %) | 16.6 (-19 %) | 14.8 (-28 %) | 12.4 (-40 %) | 9.1 (-56 %) | 3.3 (-84 %) |

  Hunt & Crossley multiplies the force by (1 + d v), about 50x at the drop's
  1 m/s.
* **Amendment 10 (decided 2026-12-05, before any recorded run):** a
  compliant contact must be dynamically a linear spring-damper of the
  harness's k, with zeta anywhere in 0..1. In a 5 cm level flat drop, the
  deepest wheel's FIRST peak must lie in [0.85 p_crit, 1.15 p_undamped].
  **This page's amendment: point contact's compliant Rover geometry
  (tyres and, at a compliant point, the chassis' shapes) takes Hunt &
  Crossley dissipation `COMPLIANT_HC` = 1 s/m**, the orchestrator's choice
  near the bracket's middle for both keys. The floor and scene keep
  Drake's 50 s/m; the pair's combined value is about 1.2 s/m, because
  Drake weights each side by the other's stiffness. The rigid end keeps
  50 s/m. The table below is the probe at the final setting (not a
  recorded run; per-wheel depth = the wheel centre's drop below its
  radius; the bracket uses an even share, while the harness's
  `drop_peak` uses each wheel's own share and supersedes this once 3.338's
  commit lands):

  | key | mass, com_x | deepest wheel's first peak | p_undamped (even share) | rebound |
  |---|---|---|---|---|
  | 1.5 mm | 3.9 kg, -2/0/+2 cm | 10.91 / 9.57 / 10.91 mm | 13.84 mm | 8.7 / 7.0 / 8.7 mm |
  | 3 mm | 3.9 kg, -2/0/+2 cm | 16.60 / 14.45 / 16.60 mm | 20.58 mm | 8.2 / 6.0 / 8.2 mm |
  | 1.5 mm | 4.4 kg, -2/0/+2 cm | 10.97 / 9.39 / 10.97 mm | 13.84 mm | 8.4 / 6.7 / 8.4 mm |
  | 3 mm | 4.4 kg, -2/0/+2 cm | 16.72 / 14.53 / 16.72 mm | 20.58 mm | 8.0 / 5.8 / 8.0 mm |

  All 12 lie inside [0.85 p_crit, 1.15 p_undamped] (about [4.2, 15.9] mm at
  1.5 mm and [6.2, 23.7] mm at 3 mm). Rebound (the chassis' highest point
  after first contact) is a diagnostic; the implied zeta is not fitted
  here. Amendment 8's slopes are unchanged by the dissipation (it acts on
  velocity) and are measured per point by `contact_slopes()`, cached.

* **The motors' reflected inertia** (amendment 12, `rover.wheel.motor_armature`,
  9e-4 kg m^2 [PLACEHOLDER], the 1:30 gearbox; the orchestrator,
  2026-12-05, after its second opinion: on the DRIVEN wheels only, four
  under `outer4` and six under `all6`; an undriven wheel keeps its bare
  inertia and `free_damping`). Drake's own term:
  `JointActuator::set_default_rotor_inertia` on each motor's actuator, with
  gear ratio 1 (the key is already reflected to the wheel), so the solver
  adds rho^2 I_r to the joint's diagonal of the mass matrix
  (`reflected_inertia`). Read from `common.mass_model(P, point)["wheels"][n]["armature"]`
  (`a56eef748`: 9e-4 on a driven wheel, 0 on an undriven one). An earlier
  draft also put it on the undriven wheels through a controller-less
  actuator; it was withdrawn before any run. **ADAPTER.md's step margin**
  h < (I_wheel + armature) / kv (2.1e-5 s under outer4, 1.88e-5 s under all6
  at kv 50) is the stability limit of an EXPLICIT servo. Drake's PD
  actuator is implicit, solved inside SAP's step, so the 1 ms step is not
  bound by it.

* **`drop_peak()`** (3.338's amendment 10 follow-up, `6595c7bed`): the
  Rover dropped level from `compliance_check.drop_gap` (5 cm wheel-to-floor
  gap) onto flat floor at the point's mass and com_x, 1 ms samples of each
  wheel's depth (its centre below its radius), the deepest wheel's first
  peak, its time and the chassis' settling time (within 0.1 mm of where it
  ends, 2 s). Cached. Against the harness's `check_drop` (each wheel's own
  share), a probe at masses 3.9 and 4.4 and com_x -2, 0 and +2 cm, both keys:
  12 of 12 inside the bracket. Peaks 9.4-11.0 mm at 1.5 mm and 14.5-16.7 mm
  at 3 mm; implied zeta 0.245-0.297. `check_compliance` passes at all 12.

* **The camera's own head is not drawn for `include_self` rays** (2026-12-05,
  before any scene run): the two links that move with the lens
  (`pt_link2`, `pt_camera_link`) render in the video only. The sensor layer
  looks through them anyway (`sensors.SELF_SKIP`, re-casting a ray from
  past the hit), and `reference.py` leaves them out, so the answer is the
  same without the re-casts. Those re-casts gave every ray its own origin,
  and each origin is a render here: the 5 fps camera cast took 35 s a frame,
  and 1 s of phase 1 took 366 s of wall time. Now 1 s takes 11.7 s (RTF
  about 0.17 with every sensor on: the scan's per-step casts and the 15 fps
  depth take most of it). E1b against the CAD key after the change: IoU
  0.999-1.000 in the four views checked.

* **A pinhole grid of rays is rendered on its own grid** (2026-12-05,
  after E1's first recorded run): when a cone's rays form a regular,
  square-pixel grid in pinhole coordinates (a depth image or a camera image
  cast as rays, `_lattice`), the ray camera takes exactly that grid's
  intrinsics, so every ray passes through a pixel centre, where the
  rasteriser samples. Before, the 0.05-degree camera put a pixel centre
  just past a silhouette edge: in H8's chair legs one column of the 640 x 400
  depth image read the leg behind (`leg3`, 231 of 256,000 pixels) where the
  reference ray grazed the near leg (`leg1`), and E1's presence failed on
  it. Now `leg3` matches the reference pixel for pixel at the three poses
  checked (0/0, 6,203/6,204, 6,025/6,025). Other rays (the scan, random
  directions) are unchanged: 2,000 random rays were still all within 1 cm.

* **The contact list is read once a step** (2026-12-05, before any scene
  run): `contacts()`, `wheels()` (its normal forces) and `max_penetration()`
  share one per-step list instead of each walking Drake's contact results.
  The hydroelastic surfaces' per-face normals and per-vertex depths made
  that walk the hydroelastic variant's main cost. Results are identical:
  the H1 12 mm forward drive (3 s) gives the same state hash and the same
  max depth with and without the cache, in both variants. Phase 2's wall
  time: hydroelastic 8.9 s to 6.0 s, point 2.3 s to 1.6 s.

* **A soft layer's point box is twice its thickness** (2026-12-05, after
  H2 point's first recorded run, `H2-point.error.json`; the orchestrator's
  ruling the same day). Point contact measures a box's depth to its nearest
  face, and the point branch gave H2's 20 mm shag its own 20 mm box: past a
  10 mm sink the bottom face was nearer, the normal flipped and the wheel
  fell to the floor. The calibration's bisection traces jump between about
  10.9 and 19.3-20.0 mm and never settle between, and the run stopped on
  ADAPTER.md's 30 % bar ("shag: sink 19.76 mm for 15.0 mm") at 4,865 s. Now
  both variants use the hydroelastic branch's box, 2 x thickness with its
  top at the layer's top, so a flip could come only at a sink of the full
  thickness, on the floor. Rest sinks on the 20 mm shag (asked sink 15 mm), nominal point,
  rigid tyres: old box 700 N/m 9.11 mm, 500 N/m 15.11 mm, 400 N/m 18.74 mm;
  new box 9.11, 12.75, 14.94 mm (linear in 1 / k up to the floor). The point
  calibration's cache key carries `|box=2th`, so no earlier point soft entry
  is reused; the hydroelastic keys are unchanged. H2 is the only scene with
  a soft body (`grep -rn 'kind="soft"' harness/`: the shag and the cushion,
  both in `scenes.py`'s `_h2`). Pinned by
  `test_drake_soft_layer_linear_past_half_its_thickness`, which fails on
  the old box. Still true of either box (code review, 2026-12-05): a wheel
  within one sink depth of the layer's side edge is nearer a side face, so
  driving off or onto a layer under point contact can take a sideways
  normal there. That was the same with the old box; the edge itself is not
  moved, because the layer's footprint is the scene's.

* **Chain joints keep twist off the pitch** (2026-12-05, after H6 point's
  first recorded run, `H6-point.error.json`; the orchestrator's ruling the
  same day). The cable's joint frames turned a segment's axis onto the
  joint's y, so its twist was the pitch of the `BallRpyJoint` and of the
  RPY bushing. A wheel rolling over the cable rolls the segments under it
  while their neighbours lag, and at 2,996 s two segments reached a pitch
  of -89.56 degrees: "LinearBushingRollPitchYaw ... within 0.008 degrees of
  gimbal-lock", and the run stopped (the error record does not name the
  case). Now the segment's axis is the joint's x: the twist is the roll,
  which has no singularity; the segment's x (horizontal for a cable on the
  floor) is the joint's y, so the pitch is the out-of-plane bend, which
  gravity and the floor resist; the in-plane bend is the yaw. The
  bushing's gains are `[kt, kb, kb]` (roll, pitch, yaw). The cloth comb had
  the same exposure (its strips' twist was the pitch); its joints now take
  the bend as the roll, the tile's normal as the y (the in-plane swing is
  the pitch) and the strip's twist as the yaw. The lock is not removed,
  only moved to the axis that turns least, chosen on data: a drive over
  each, 4 s at 0.25 m/s straight and turning, nominal point, the largest
  joint angle about each axis. Cable (cord, charger): twist 75-147 degrees,
  out-of-plane bend 22-25, in-plane bend 24-39. Towel and flat sock: bend
  up to 14, twist up to 11, in-plane swing up to 3.2 (code review,
  2026-12-05, proposed the cable's in-plane bend for the pitch at first,
  and asked whether a comb's ribs swing in plane; the data answered both).
  Pinned by `test_drake_chain_twist_past_90_degrees`: a 90-degree twist of
  a cord joint, the towel's spine and a rib, then one step (each raised the
  gimbal-lock error on the old frames); and the axes left exposed (a cord's
  out-of-plane bend, a tile's in-plane swing) still raise it, so a change
  that moves them shows. A drive over each, 3 s at 8 rad/s,
  old frames against new (not a record, nominal point): the towel the same
  to 1 mm (Rover x 0.9286 / 0.9292 m), the cord 7 mm apart (0.7549 / 0.7475),
  the charger loop 0.11 m apart (0.867 / 0.759); this drive was on the
  first remap (the cable's in-plane bend on the pitch). The joints are the
  same, but the bushing's torque is computed from roll-pitch-yaw angles, so
  the axis order changes its coupled torque at large combined rotations: a
  model change, not only a change of coordinates. A record made on the old
  frames (H5, if it passes in its lane) is compared with that in mind.

## Revision

None yet.
