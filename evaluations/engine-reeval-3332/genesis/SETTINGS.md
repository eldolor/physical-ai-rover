# Genesis: settings for R1 (3.332.R1, section 3.339.B)

Written 2026-12-05, **before Genesis's first recorded run** (F1: "best
documented settings ... written down per engine before its first recorded
run, with the documentation cited"; "One revision is allowed per engine,
written down before the run it affects"). Probes run while writing this
(check_adapter on H0 and H3's box, a settle, rays down and ahead) are not
recorded runs.

**The documentation cited** is Genesis 1.5.0's own, as installed by R1I's
`setup.sh genesis` (`.engines/venv-genesis/lib/python3.13/site-packages/genesis/`):
the docstrings of the options and API it ships (cited below by file and
name), and the MuJoCo page those docstrings point to for the constraint
parameters (https://mujoco.readthedocs.io/en/latest/modeling.html#solver-parameters).
Where a setting is a reading of Genesis's source rather than a docstring,
it says so.

## Version and process

| | |
|---|---|
| Engine | genesis-world 1.5.0 (`gs.__version__`), quadrants 1.4.0 (its kernel language), torch 2.15.0 from PyPI (`download.pytorch.org` is blocked), mujoco 4.1.0 (Genesis compiles MJCF with it) |
| Backend | `gs.init(backend=gs.cpu, precision="64", seed=0)`: the container's CPU, double precision (H12's sub-millimetre depths) |
| Determinism | `use_deterministic_algorithms` left to its default, which is on outside performance mode (`genesis/__init__.py`: "Deterministic algorithms make a rollout repeat bit for bit from one run to the next") |
| Rendering | the Rasterizer camera (`scene.add_camera`) on Mesa's EGL (R1I installed it): works on the CPU (`CAN_RENDER`) |
| Depth | not native (`CAN_DEPTH` False): the sensor layer casts rays |

## The step

* **`dt` = 1 ms, one substep** (`SimOptions`: dt "Time duration for each
  simulation step"; default 1e-2).
* **Why:** Genesis's contacts are MuJoCo-style soft constraints. The
  `RigidOptions.constraint_timeconst` docstring: "The smaller it is, the
  stiffer the constraint, down to a floor of twice the integration
  interval". `genesis.utils.geom.default_solver_params`: stiffness
  `k = 1 / (dmax^2 timeconst^2 dampratio^2)`.
  * At rest the penetration is about `g / k`. At the default 10 ms step
    (timeconst floor 20 ms, dmax 0.95) that is about 3.5 mm, over H12's
    1 mm cap on the edge scenes.
  * At 1 ms (floor 2 ms) it is about 0.04 mm; the probe read 0.0015 mm on
    flat floor.
  * R1I's smoke ran at 1 ms too.

## The rigid solver (`gs.options.RigidOptions`)

| Setting | Value | Why (the docstring) |
|---|---|---|
| `integrator` | `implicitfast` | "'Euler' and 'implicitfast' are consistent with their Mujoco counterpart"; the default `approximate_implicitfast` "is wrong in theory". Under `implicitfast` a velocity-controlled dof's gain is integrated implicitly (F2, below) |
| `constraint_solver` | `Newton` (the default) | -- |
| `iterations` | 100 (default 25) | "raising the bound buys accuracy on the steps whose hardest contacts never converge": wheels on edges and wedges are those contacts. One environment, so no batch waits on it |
| `tolerance`, `ls_iterations`, `ls_tolerance` | defaults (1e-8 in double precision; 50; 1e-2) | -- |
| `friction_cone` | `elliptic` | "the exact isotropic cone ... paired with a high 'impratio' it holds resting stacks without slow tangential creep": a stall (H3), a wedge (H8) and parking (H12's drift) are resting contacts under shear |
| `impratio` | default (100 with the elliptic cone) | -- |
| `contact_resolution` | default (`signorini` with the elliptic cone and Newton) | "bounds friction against the normal force the contact has developed, so sliding never inflates it and a body launched horizontally decelerates at mu * g": H12's braking floor v^2/2 mu g |
| `constraint_timeconst` | `None` | "Set it to None to leave those geoms at that floor: as stiff as the timestep allows": P's rigid end |
| torsional, rolling friction | off (the defaults) | recorded: ADAPTER.md asks for the engine's documented defaults |
| `enable_self_collision` / `enable_adjacent_collision` | True / False (defaults) | the chassis never collides with its own wheels (parent and child); contype bits keep the Rover's parts apart too (below) |
| `max_collision_pairs` | 4000 | H11's clutter has thousands of candidate pairs (the default 150 halts the run) |
| `noslip_iterations`, hibernation | off (defaults) | "experimental"; "hasn't been robustly tested" |

## The Rover (ADAPTER.md: seven bodies, the CAD geometry)

**R1I loaded the URDF's convex meshes with no middle wheels**
(`genesis/SETUP.md`). This adapter does not load the URDF. It writes one
MJCF from params.json and loads it with `gs.morphs.MJCF` (one rigid entity
holding the Rover and the scene):
* the chassis: `rover.collision`'s nine shapes; mass, centre of mass and
  inertia from `common.mass_model`;
* **all six wheels**, the middle pair free with `rover.wheel.free_damping`
  and the outer four driven (or all six, P's `driven`);
* Waveshare's meshes (`rover.urdf`'s links, posed by its joints, lowered
  1.2 mm to the body frame) as visual-only geoms (contype 0). The outer
  wheels carry their own meshes; the middle wheels are cylinders, which the
  CAD lacks.

The probe weighed 3.9 kg as loaded, the point's mass, and its six wheels
carried 38 N between them at rest. **Recorded:** the free middle wheels are
present, so 3.332's high-centring finding can show. Nothing about the
loading is a defect.

## The motor (F2)

* **Each driven wheel is Genesis's own velocity controller.**
  * `RigidEntity.set_dofs_kv` ("velocity gains for the PD controller") at
    P's `kv`, with `set_dofs_kp` at 0.
  * `set_dofs_force_range` at +/-`tau_max`.
  * `control_dofs_velocity` sets the target ("Set the PD controller's
    target velocity").
* **The force is computed inside the step, implicitly in its gain.** From
  the source: `genesis/engine/solvers/rigid/abd/forward_dynamics.py`,
  `func_mass_mat_add_diag`, adds `-act_bias[2] * dt` to the mass matrix for
  a velocity-controlled dof under `implicitfast`, as MuJoCo does for a
  velocity actuator. No torque is computed in Python, and `kv` 50 needs no
  smaller step.
* **Armature: amendment 12's, on the driven wheels only.** Each driven
  wheel's joint carries `mass_model(...)["wheels"][n]["armature"]`
  (`rover.wheel.motor_armature`, 9e-4 kg m^2, the motor's reflected inertia)
  as the dof's armature (the MJCF joint's `armature`, which Genesis keeps:
  `get_dofs_armature` reads 9e-4 on L0 L2 R0 R2 under outer4, on all six
  under all6, 0 on the free middle pair). Re-checked with it in: the drop's
  first peak 9.83 / 14.09 mm (implied zeta 0.243 / 0.270, in the bracket),
  the slopes 1.003 / 1.025 k; the pivot probe at kv 50 still holds +/-2.5
  rad/s within 0.003 rad/s, no chatter.
* **The stability margin** (amendment 12): h < (I_wheel + armature) / kv at
  kv 50, the lightest driven wheel: 2.1e-5 s under outer4 ((1.71e-4 +
  9e-4) / 50), 1.88e-5 s under all6 ((4e-5 + 9e-4) / 50). That is the bound
  for an explicit servo; Genesis's is implicit in kv under `implicitfast`
  (above), so the 1 ms step does not have to meet it, and the probes show no
  chatter at kv 50 with or without the armature.
* **No other armature.** The MJCF morph's `default_armature` defaults to 0.1
  ("Default ... 0.1"): 0.1 kg m^2 on every wheel, ~600 times the outer
  wheel's own 0.000171. That was A1's "phantom wheel inertia" (3.329,
  A1's "Causes"). Here every other joint's armature is 0.
* `wheels()["torque"]` is `get_dofs_control_force`.

## Contact: friction, compliance, soft layers

**Pair friction.** Genesis combines two geoms' friction as the larger of
the two, at least 0.01. That is from the source,
`collider/contact.py`: `qd.max(qd.max(friction_a, friction_b), 1e-2)`.
ADAPTER.md asks the Rover's tyres to meet each surface at exactly that
surface's friction, and objects to meet each other at
`scenes.pair_friction`. So, with contype/conaffinity bits (the
`Primitive` docstring: "two geoms can collide" when one's contype shares a
bit with the other's conaffinity):
* The Rover's geoms carry 0.01. Every surface the Rover can touch carries
  its material's friction, so the pair is the surface's exactly.
* **Each moving object (free, cloth or cable) is three coincident geoms:**
  * one the Rover meets, at its material's friction;
  * one at 0.01, which meets a copy of every surface (the floor, static and
    soft bodies) at `scenes.pair_friction(surface, its material)`, the copy
    seen only by its material group's bit;
  * one other objects meet, at its material's friction, which alone carries
    its mass.
* **Not as the harness asks:** object on object is the larger of the two
  materials' friction, where `scenes.pair_friction` takes the lower or a
  `pairs` entry. Genesis 1.5.0 has no per-pair friction, so it cannot be
  fixed. It only matters where two moving objects of different materials
  touch. H3's two shoes share a material, so they get their own friction
  exactly. Every such pair in the scenes is in H11's clutter (listed from
  `scenes.build` at the nominal point):

  | Pair (H11) | Harness | Genesis |
  |---|---|---|
  | cable / cardboard | 0.6 | 0.6 |
  | cable / cloth | 0.6 | 0.8 |
  | cable / plastic | 0.4 | 0.6 |
  | cable / shoe | 0.6 | 0.9 |
  | cardboard / cloth | 0.6 | 0.8 |
  | cardboard / plastic | 0.4 | 0.6 |
  | cardboard / shoe | 0.6 | 0.9 |
  | cloth / plastic | 0.4 | 0.8 |
  | cloth / shoe | 0.8 | 0.9 |
  | plastic / shoe | 0.4 | 0.9 |

**P's compliance** (ADAPTER.md amendment 1; amendment 8: "a linear
contact of stiffness k = load / deflection, statically AND dynamically";
amendment 10: a 5 cm level drop's deepest first peak within [0.85 p_crit,
1.15 p_undamped], every engine near the bracket's middle with one setting
for both compliances, about 10 mm at 1.5 mm and 15 mm at 3 mm).
* "rigid": every geom at the timeconst floor (`constraint_timeconst=None`).
* "compliant_1.5mm" and "compliant_3mm": every Rover-facing pair (the
  Rover's geoms and every geom they can meet, which carry the same values,
  so Genesis's mean mixing of a pair's parameters changes nothing:
  `collider/contact.py`) carries a solref timeconst and a fixed impedance,
  solimp dmin = dmax = **d = 0.6312, one value for both compliances**, and
  dampratio 1/sqrt(d) (the `set_sol_params` docstring points to MuJoCo's
  solver parameters for both).
  * **the timeconst** is bisected per point so the Rover at rest on flat
    floor sits 1.5 or 3 mm lower than its rigid run (within 3 %);
  * **d** was chosen once, by a probe (below), for the drop's first peak
    near the bracket's middle; each calibration records the drop's peak and
    the damping ratio a linear spring-damper of k would need to match it
    (unscored).
* **Why** (probes, 2026-12-05, before any recorded run):
  * the timeconst alone (Genesis's default solimp, d ~0.95) gives the right
    sag and a linear quasi-static slope (dF/dx 0.99-1.01 k at 1x and 4x the
    weight), but a 5 cm drop sank 41.5 mm at 1.5 mm and 58.5 mm at 3 mm,
    past the undamped linear spring's 13.8 and 20.6 mm: dynamically too
    soft, MuJoCo's defect in amendment 8;
  * the impact depth is set by d (at 1.5 mm, the sag held each time): 1.3 mm
    at d 0.05, 3.2 at 0.3, 9.0 at 0.6, 9.8 at 0.631, 10.7 at 0.663, 13.1 at
    0.725, 27 at 0.9. Genesis's damping does not follow MuJoCo's formulas
    (its own docstring: dampratio "does not control damping"), so d is
    measured, not derived. A first tuning to critical damping (d 0.42,
    5.1 / 7.4 mm) was replaced by amendment 10's middle before any run.
* **At the nominal mass and centre of mass** (`calib-default.json`):

  | | 1.5 mm | 3 mm |
  |---|---|---|
  | timeconst (s) | 0.0343 | 0.0480 |
  | static sag (mm) | 1.501 | 2.941 |
  | drop first peak (mm) | **9.84** | **14.10** |
  | bracket (0.85 p_crit .. 1.15 p_undamped, mm) | 4.19 .. 15.92 | 6.18 .. 23.67 |
  | implied damping ratio | 0.24 | 0.27 |
  | quasi-static slope at 1x / 4x (amendment 8) | 0.999 k / 0.999 k | 1.020 k / 1.020 k |

  `drop_peak()` (ADAPTER.md, amendment 10) measures it as the harness asks:
  the Rover dropped level from `compliance_check.drop_gap` (5 cm, read from
  params.json) of wheel-to-floor gap, each wheel's deepest floor contact
  from `contacts()` every 1 ms step, the deepest wheel's first peak: 9.84 mm
  (L0) and 14.10 mm (R0), the same as the centre-of-mass probe's;
  `common.check_drop` passes both (implied zeta 0.242 / 0.270); peak 32 /
  46 ms after touchdown; settled 0.46 s after it at 1.5 mm, not within the
  0.8 s probe at 3 mm (unscored; None in the record).
* It is cached in `R1/results/genesis/calib-default.json`
  (`common.cal_save`, under the params' fingerprint), keyed by the point's
  compliance, mass and centre of mass (the motor and friction axes do not
  enter a rest sag or a level drop). `static_deflection` is the measured
  sink; each entry also carries d, the drop's peak, the two linear
  references, the implied damping ratio, `drop_peak()` with
  `common.check_drop`'s record, and `contact_slopes()` (ADAPTER.md,
  amendment 8: one wheel's dF/dx at 1x and 4x its share, from the compliant
  Rover's own rest height under gravity scaled 0.9/1.1 and 3.6/4.4, each the
  mean of a settle's last 0.2 s, over six wheels; eight more 1 s settles per
  calibration entry).

**Soft layers** (H2's shag and cushion): the same mechanism on the layer's
geoms.
* `dampratio` is the layer's `damping_ratio`, in MuJoCo's sense (`b / 2
  sqrt(k)`, from the two formulas above). Genesis's docstring says
  dampratio "does not control damping"; its formulas are MuJoCo's, so
  MuJoCo's reading is used.
* The pair's parameters are the mean of the two geoms' (above), so on a
  rigid run the layer's geoms carry dampratio `2 dr - 1` against the
  Rover's 1, and the pair gets `dr`. On a compliant run the Rover's geoms
  carry amendment 8's parameters and the layer `dr`: the pair's damping is
  their mean, not `dr` (recorded); its sink is still calibrated to the
  layer's, with the Rover's compliance in place.
* It is calibrated so that the Rover at rest on the layer sinks `sink_mm`
  (within 3 %; ADAPTER.md allows 30 %), keyed as above plus the layer.
  `calibrated_sink_mm` is the measured value. The sink rises steeply with
  the timeconst (the probe: 5 mm at 0.5 s, 20 mm, the whole layer, at
  1 s), so the bisection runs on a log scale from 2 dt to 5 s.
* Contacts with a layer are `rigid: False`.

**Patches** (H7's spill): with a patch in the scene the floor is not a
plane but boxes 0.1 m deep whose tops are z = 0, tiling 50 m square around
each patch, the patch one of them at its own material (ADAPTER.md: "a box
whose top is at z = 0 with the floor absent under it"). Objects meet the
tiles' per-group copies at `scenes.pair_friction` too. No step.

## Bodies

* **Static:** fixed geoms.
* **Free:** an MJCF free body. Its mass comes from a density (mass over
  the solid's volume) on its mass-carrying geom only. MuJoCo's compiler
  then gives the solid's centre of mass and inertia; a convex shape is its
  hull.
* **Kinematic** (H10): a free body of 1e6 kg. Before every step it is set
  to `scenes.kinematic_pose(body, t)` (`set_qpos` and `set_dofs_velocity`):
  infinite mass for contact, as ADAPTER.md asks. It meets the Rover only
  (H10 has no other moving object).

## Cloth and cables (F3)

* **Sheets** (the flat sock, the towel): a documented approximation, not
  Genesis's native cloth. A tree of rigid box tiles, the sheet's thickness,
  joined by ball joints: a spine row along x, each column hanging off it
  along y. Ball-joint stiffness is `deform["bend_stiffness"]`, damping is
  `deform["damping"]`. The tile is at the bound, `max_resolution` 0.05 m
  (amendment 5); `deform_info` reports the tile actually used.
* **The balled sock:** three rigid spheres of half its radius, in a short
  chain with ball joints.
* **Cables:** a chain of capsules of the cable's diameter along its path,
  resampled into equal segments at most `max_segment` (0.03 m) long, joined
  by ball joints with `bend_stiffness` and `damping`.
* **Why not native:** Genesis has PBD cloth (`gs.materials.PBD.Cloth`).
  But its ray-cast targets are built from the rigid and kinematic solvers'
  render contexts only (`genesis/utils/raycast_qd.py`, `RaycastContext`
  in `engine/sensors/raycaster.py`). A PBD cloth is invisible to every
  ray, and E1 needs "a cloth or cable hit at its current shape".
* **Resolution** (amendment 5's bounds; the orchestrator's rule of
  2026-12-05, from Drake's arm: "the finest resolution whose untimed RTF for
  the piece alone is >= 0.1, at or under params.json's bounds"). Probe of
  2026-12-05, before any recorded run: each piece in its scene with the
  Rover parked (so the RTF is a little under the piece's alone), 0.5 s
  stepped, the container busy with calibration runs beside it (untimed, a
  selection, not a score). The Rover alone stepped at 1.8 x real time.

  | Piece | Tried (m) and untimed RTF | Chosen |
  |---|---|---|
  | flat sock | 0.05: 0.83; 0.036: 0.36; 0.03: 0.27; 0.019: 0.042 | **0.03** |
  | towel | 0.05: 0.033 | **0.05** (the bound: no tile meets 0.1) |
  | charger loop (and H11's cables) | 0.029: 0.24; 0.02: 0.104; 0.015: 0.046 | **0.02** |
  | cord | 0.03: 0.046 | **0.03** (the bound: no segment meets 0.1) |

  The table is keyed by the body's name prefix (`PIECE_RESOLUTION`), the
  scenes' names being frozen by 3.338; a cloth or cable of another name
  steps at its bound. The balled sock is three spheres (no resolution to
  choose). The towel and
  the cord step under 0.1 x real time even at the coarsest allowed: recorded
  for E4 (H11 has a towel and two charger cables), not changed.

## Rays, depth and the camera (E1, E1b, E7)

* **`cast_rays` is Genesis's own ray casting** (`RAYS = "cast"`):
  * a small quadrants kernel calls `RaycastTarget.cast`, the bounding-volume
    walk Genesis's `Raycaster` sensor uses (`genesis/utils/raycast_qd.py`);
  * each ray gets its own query slot of a `RaycastResult`, so its hit mesh
    is recorded;
  * the mesh's segmentation key names its link, and so the body.
* **It casts on the VISUAL meshes:** `use_visual_raycasting=True` on the
  entity spec (`gs.entities.Rigid`). So the Rover is Waveshare's meshes, as
  a camera sees it. Every scene body's visual is its collision shape
  (tessellated by Genesis).
  * Why: the sensor layer found that `rover.collision`'s boxes cannot meet
    E1b's 0.95 IoU against the CAD meshes (3.339's log).
  * The Rover's meshes are named by the part they stand for. The camera's
    tilt bracket and housing (`pt_link2`, `pt_camera_link`) are
    `rover/pt_head`, which the sensor layer looks through.
* **Without `include_self`:** the same construction as Genesis's
  `get_raycast_targets`, with the Rover's meshes left out of the targets:
  the Rover is not there for the ray at all.
* **Faces:** a triangle is hit from either side. A ray starting inside a
  mesh meets its inner face (the analytic key does not hit a solid from
  inside).
* **Materials:** the body's material from the scene, and a patch's on the
  floor inside it.
* All of it runs on the CPU, on the same targets the `Raycaster` sensor
  and `DepthCamera` use.

## The getters

* `chassis()`: the chassis link's pose and velocity (`get_pos`,
  `get_quat`, `get_vel`, `get_ang`).
* `imu()`: finite differences of the chassis' velocity and angular
  velocity over one step, carried to the IMU's mount (`alpha x r` and
  `w x (w x r)`), as specific force in the body frame.
* `contacts()`: `collider.get_contacts()`:
  * `depth` is its penetration;
  * `force` is the contact force along the normal;
  * Genesis's normal runs from b to a, and the Rover is put first.
* `state_bytes()`: the time, every qpos and every dof velocity, in float64.

## Not as written, and what was done instead

* Object-on-object friction is the larger of the two, not the lower
  (above).
* Cloth and cables are rigid approximations (above, F3).
* No revision used.
