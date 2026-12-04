# Genesis in the A1 bake-off (3.329.A1)

The adapter is `../bakeoff/adapter_genesis.py`; this file records how
Genesis was set up and why, as ADAPTER.md asks. Built 2026-12-04 by one
worker under the 3.329.A1 claim. Quick-run results are in the hand-off
report, not here: they are not the measurements.

## Version and install

* genesis-world **1.5.0**, its kernel compiler quadrants 1.4.0, torch
  2.15.0, numpy 2.5.5, trimesh 5.2.2, PyOpenGL 3.1.10, on Python 3.13 in its
  own venv (`pip install torch genesis-world`; nothing else was installed).
* `gs.init(backend=gs.cpu, precision="64", seed=0)`. Double precision
  because K2 and K4 judge sub-millimetre differences and the reference
  engine (MuJoCo) is double. On a GPU Genesis defaults to 32-bit for speed,
  but this is the CPU backend.
* **Kernel compile:** the first `scene.build()` ever compiles Genesis's
  kernels (about 56 s for a box on a plane, 25 s for the first Rover scene,
  2-3 min the very first `import genesis`). They are cached (by quadrants)
  in the user's cache directory, so later processes skip it.
* The docs site (genesis-world.readthedocs.io) is not reachable from this
  container; the docs were read from their source
  (`raw.githubusercontent.com/Genesis-Embodied-AI/genesis-doc`, `.../Genesis`)
  and from the installed package's docstrings.

## Step size: dt = 0.01 s, one substep

`gs.options.SimOptions(dt=...)` defaults to 0.01, and the documentation uses
0.01 throughout: `user_guide/getting_started/hello_genesis.md`
("`dt` is the simulation timestep in seconds", `SimOptions(dt=0.01)`) and
`control_your_robot.md` ("simulated at `dt=0.01` s"). The locomotion example
(`examples/locomotion/go2_env.py`) uses `dt=0.02, substeps=2`, i.e. the same
0.01 s physics step. No Genesis doc recommends a smaller step for a small
robot, so 0.01 s it is.

## Solver and contact settings

Everything is Genesis's default `RigidOptions()` (`options/solvers.py`):
* integrator `approximate_implicitfast` (default), constraint solver Newton,
  25 iterations, tolerance 1e-8 (double precision), 50 line-search
  iterations, pyramidal friction cone, contact resolution `convex` (the
  default for the pyramidal cone), MPR narrow phase, multi-contact on,
  contact pruning 0.02, no torsional or rolling friction, no hibernation,
  self-collision on, adjacent (parent-child) collision off, neutral-pose
  collision off.
* **Contact softness:** MuJoCo-style `sol_params` per geom (timeconst,
  dampratio, solimp 0.9 0.95 0.001 0.5 2). Every geom without its own takes
  `constraint_timeconst` 0.01, **floored at 2 dt = 0.02 s** at this step
  (`rigid_solver.py`, `TIME_CONSTANT_SAFETY_FACTOR`). A contact uses the
  **mean** of its two geoms' sol_params (`collider/contact.py`).
* **Rigid interpenetration (K2, amendment 5).** Genesis's "rigid" contact is
  itself compliant (the soft constraint above). The adapter reports, as
  `max_penetration`, the deepest `penetration` the collider reports for any
  contact not involving the patch: how far one geometry sits inside the
  other at that contact, the solver's own measure. At rest on the flat floor
  it is 0.03 mm; on impacts it reaches mm (below).

## The Rover and the board

* **The Rover** is a URDF the adapter writes (`rover.urdf`, regenerated from
  params.json): a chassis box, six wheel cylinders on continuous joints about
  y, solid-body inertias, a yellow stripe and a red nose as visual-only
  elements. Loaded with `gs.morphs.URDF(..., default_armature=None)`:
  Genesis otherwise adds a rotor inertia of 0.1 kg m^2 to every joint
  ("Default rotor inertia of the actuators", `options/morphs.py`), 1,560
  times the wheel's own 6.4e-5 kg m^2, which is not the shared world.
  Genesis documents MJCF and URDF as the ways to load an articulated robot.
  **Why URDF, not MJCF:** an MJCF's contype/conaffinity masks apply only
  between its own geoms (`rigid_entity.py`, `is_local_collision_mask`), so an
  MJCF Rover cannot be kept off the board's private floor (below). The first
  build used MJCF and that is how this was found: the Rover's wheels touched
  the board's floor and the board touched the Rover's.
* **The board** is one `gs.morphs.Mesh` from `board.obj`: two convex
  objects, the deck box and `common.board_arc_vertices`' rocker with
  `common._hull_faces`' faces. With Genesis's default `convexify=True` each
  part stays one exact convex geom (50 vertices for the rocker); with
  `convexify=False` Genesis merges the parts into one non-convex mesh and
  falls back to SDF collision, so the default is right. One density
  (`material rho` = mass over the analytic volume), so the centre of mass is
  the solid's; Genesis's mass from the 24-segment polygon is 1.7986 kg
  (params 1.8, 0.08 % short, the same convention as MuJoCo's mesh).

## The motor law and its rate

Genesis's native velocity control: `set_dofs_kp(0)`, `set_dofs_kv(kv)`,
`set_dofs_force_range(-tau_max, tau_max)`, `control_dofs_velocity(w_cmd)` on
the four driven wheels; the middle wheels in force mode at 0 with kv 0.
Checked in the source (`abd/forward_dynamics.py`): the force is
`kv * (w_cmd - w)` clamped to the force range, recomputed **every substep
(100 Hz)**, i.e. the law exactly. **Deviation:** the default integrator
treats kv implicitly by adding `h * kv` (0.01 kg m^2) to the wheel's diagonal
mass entry, and it does so **also while the force is clamped**. During
saturation each driven wheel then behaves as if its inertia were 0.01 kg m^2
(156 times the wheel's), as if 6.25 kg were on its rim. Seen directly: on a
0.5 m/s stop the chassis decelerates at 1.73 m/s^2 with all four motors at
-0.5 N m and no wheel slipping (3.68 kg with four phantom 6.25 kg rims gives
exactly that); without the phantom the motors would decelerate it at 13.6
m/s^2 and the wheels would skid. `implicitfast` and MuJoCo-compatibility
mode use the same unclamped term.

Applying the law explicitly instead (`control_dofs_force` each step from the
measured speed) was tried and is unstable at this step: kv dt / I = 156 for
a free wheel and about 7 for a loaded one (stable needs < 2); the wheels
chatter between +/-70 rad/s. A hybrid (velocity mode while unsaturated,
constant +/-tau_max in force mode while saturated) chatters the same way.
Stable explicit control needs dt below about 1.3e-4 s. So the adapter keeps
Genesis's native controller and this deviation is recorded: it is why
braking (K4a) is motor-limited and the same at every friction.

## Friction

Genesis gives a contact the **maximum** of its two geoms' coefficients
(`collider/contact.py`: `max(max(friction_a, friction_b), 1e-2)`), the same
rule as MuJoCo's default, and has **no per-pair override** (no `<pair>`).
* Rover, floor, lip and patch geoms all carry the run's friction, so every
  Rover pair is the run's.
* The board's geoms carry 0.01 (Genesis's floor on any pair), so Rover-board
  is max(run, 0.01) = the run's.
* Board-floor (0.6) cannot be expressed on the Rover's floor, so the board
  scene has **two coincident floor planes**, split by contype/conaffinity
  (`(ct_a & ca_b) | (ct_b & ca_a)`): the Rover's floor (ct 1, ca 0, the
  run's friction) meets the Rover (URDF: 1, 1) but not the board (1, 2); the
  board's floor (2, 2, friction 0.6, invisible) meets the board but not the
  Rover. Checked: no Rover-board-floor or board-Rover-floor contact occurs.
* Sanity check (the wall test): the Rover's nose driven into a fixed wall,
  floor forces averaged over 3 s: each loaded driven wheel's tangential over
  normal force is 0.300 at mu 0.3 and 0.68-0.70 at mu 0.7. Note that in this
  test the Rover jitters against the wall at mu 0.3 (contacts come and go
  step to step, up to 1 mm of vertical hop); no blow-up.

## The patch

A fixed box, 20 mm, on the rigid floor. Its compliance is the rigid solver's
soft contact on the patch geom (`geom.set_sol_params`), not MPM or FEM: those
solvers are particle/mesh based and need a coupler to the rigid Rover; on
CPU at 0.01 s that was judged unusable at K1's speed bar and was not tried.
Because a contact takes the mean of both geoms' sol_params, the patch geom
carries dampratio 2 x 0.7 - 1.0 = 0.4 (the pair's mean is params' 0.7, the
Rover's side keeping the default 1.0), the default solimp, and a timeconst
found by bisection (in one built scene, the state reset between tries) so
the Rover at rest sinks the asked depth below its rest height on a patch
carrying the Rover's own (rigid) parameters. Measured after the protocol's 2
s settle (`patch_calibration.json`); also after 10 s, since a timeconst
near 1 s settles slowly and overshoots:

| asked mm | patch timeconst s | pair timeconst s | measured at 2 s mm | at 10 s mm |
|---|---|---|---|---|
| 2  | 0.705 | 0.362 | 1.97  | 2.02 |
| 5  | 1.150 | 0.585 | 5.00  | (not run) |
| 10 | 1.625 | 0.823 | 9.97  | (not run) |
| 15 | 2.000 | 1.010 | 14.95 | 15.92 |

All within 30 %. The 15 mm row sits at the bisection bracket's upper end
(2.0 s); it still met the ask.

## Scan (K6)

Genesis's own ray casting: a `gs.sensors.Lidar` (BVH over the rigid
solver's collision geoms) with a `SphericalPattern` of 450 azimuths at
elevation 0, on a fixed, collision-free 1 cm box. `scan` moves the box to
the pose (`set_pos`, `set_quat`), calls `scene.step()` (the documented way a
sensor refreshes) and reads the distances; no-hits come back as -1 and are
returned as inf. Agreement with `common.scan_reference`: every ray within
1 cm at every pose (differences ~1e-14 m). Cost split (one quick, contended
run): the cast itself (sensor update) about 1.35 ms, the rest of the scene
step 0.65 ms, setting the pose 0.15 ms. The scan is built for params' ray
count and range; another count raises.

## Render (K8)

Genesis's rasterizer camera (`scene.add_camera(res=(960, 540),
fov=fovy_deg, GUI=False)`, `cam.set_pose(pos, lookat, up=z)`,
`cam.render()`), off-screen through PyOpenGL with `PYOPENGL_PLATFORM=egl`
(Mesa, no GPU). Works: the floor checker, the lip, the patch, the board and
the Rover (blue chassis, red nose, black wheels with a yellow stripe) are
distinct. The first frame of a process takes about 20 s (GL context and
shaders); later frames about 40 ms. The board's deck and rocker share one
colour (one Mesh morph).

## Live viewer on a desktop (not tried)

`gs.Scene(..., show_viewer=True)` opens Genesis's interactive OpenGL window
when the scene is built; with the viewer shown, stepping is paced to real
time unless `gs.options.ViewerOptions(realtime_factor=None)` is passed
(hello_genesis.md). For a bake-off scene, change the adapter's `gs.Scene(...,
show_viewer=False)` to `True` and step a `Sim`. Not tried: there
is no display here.

## Build time per Sim (K7 cost; outside K1's timer)

Each `Sim` builds a new `gs.Scene`. Once the kernels are cached: the first
Sim of a process 5.4 s build (14 s with the process's first imports), later
ones 0.3-1.5 s (board and walls the slowest). A patch Sim whose sinkage is
not yet in `patch_calibration.json` builds a second scene and runs the
bisection (about 10 s).

## Deviations from ADAPTER.md, in one list

1. The motor law's implicit integration adds h kv to the wheel inertia even
   when the torque is clamped (above); explicit application is unstable at
   Genesis's step. Rate: every substep, 100 Hz.
2. Board-floor friction is expressed by a second, coincident floor plane
   that only the board touches (Genesis has no pair override).
3. The patch's damping ratio is reached as the pair's mean (patch geom
   0.4), because Genesis averages the two geoms' parameters.
4. `scan` advances the walls scene by one step per scan (nothing in that
   scene moves); the K6 time includes it.

## Worker time (K7)

About 2.5 hours of one worker: reading the docs and source (Genesis's
friction, softness, control and sensor code), the URDF/Mesh rework after the
MJCF mask finding, the motor-law investigation, calibration, and the quick
runs. The install itself was done before this worker started.
