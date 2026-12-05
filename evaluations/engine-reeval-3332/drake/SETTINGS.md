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
| **compliant** | the softest step of the ladder **1e7, 3e6, 1e6, 3e5, 1e5 Pa** (1e5 Pa is the tutorial's rule applied to a 10 MPa rubber) whose static deflection under the Rover's weight on flat floor is within `params.json`'s engine-neutral compliant-deflection target | the tyre stiffness giving that same static deflection (a wheel's share is m g / 6; Drake's series rule with the floor's 1e6 N/m included) |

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
* The pan-tilt joints get PD position servos (as `animate_drake.py`), so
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
| Kinematic movers (H10: pet box, door) | Drake has no kinematic body. The box rides x, y prismatic and z revolute joints, the door a revolute hinge, each with a stiff PD position servo (`PdControllerGains`, effort limit far above any contact force) tracking the scene's trajectory | approximation (a servo that the Rover cannot push back measurably; its tracking error is recorded) |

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

## Revision

None yet.
