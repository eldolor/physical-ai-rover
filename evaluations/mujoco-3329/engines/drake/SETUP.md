# Drake: setup for the 3.329.A1 bake-off

The adapter is `../bakeoff/adapter_drake.py` (ADAPTER.md's `Sim`). This page
records how Drake was set up and why. The quick-run results are not the
measurements: K1 and K6 are timed later, one engine at a time.

## Install

* **Drake 1.58.0** (`pip install drake`, wheel `cp312-abi3`, aarch64), on
  Python 3.13 in its own venv. Nothing else was installed. Xvfb, ffmpeg and
  Mesa were already on the image.
* Drake's documentation site (drake.mit.edu) cannot be reached from this
  session: the proxy refuses it. The doc text cited below comes from the
  docstrings bundled in the wheel (the same Doxygen text), and from the
  tutorial notebooks the wheel ships in
  `pydrake/share/drake/tutorials/` (`hydroelastic_contact_basics.ipynb`).
  The doc page each one comes from is named with it.

## Plant, step and solver

| Setting | Value | Why (doc) |
|---|---|---|
| plant | discrete `MultibodyPlant` built with `AddMultibodyPlant(MultibodyPlantConfig)` | `MultibodyPlantConfig` |
| `time_step` | **1 ms** | `MultibodyPlantConfig::time_step`: "a discrete system, with a 1ms periodic update ... a reasonably conservative estimate that works in many cases" |
| `discrete_contact_approximation` | **`lagged`** (Drake's default) | `DiscreteContactApproximation`: "kLagged is the preferred approximation when strong transients are not expected or don't need to be accurately resolved". Like the other approximations, lagged is solved by the SAP convex solver, so it always converges. |
| `contact_model` | **`hydroelastic_with_fallback`** (Drake's default) | Hydroelastic user guide / tutorial: a rigid-hydroelastic geometry "can only interact with compliant-hydroelastic objects. If it interacts with another rigid-hydroelastic object, the simulator reverts to point contact." |
| `penetration_allowance`, `stiction_tolerance`, `sap_near_rigid_threshold` | 1 mm, 1e-4 m/s, 1.0 (defaults) | unchanged |
| `use_sampled_output_ports` | true (default) | the contact results are the last step's |
| stepping | `Simulator.AdvanceTo(k * dt)` per `step(n)`; no Python runs inside a step | |

## Contact geometry

The tutorial says "In general, consider using compliant-hydroelastic
geometries". It also says that hydroelastic modulus "is not a physical
property but rather a numerical parameter": "set hydroelastic modulus to
about 1/100 of Young's modulus". Its example uses 1e7 Pa, "comparable to
high-density polyethylene".

| Geometry | Hydroelastic | Other properties |
|---|---|---|
| six wheels (cylinders) | **compliant**, E = 1e7 Pa (`DefaultProximityProperties().hydroelastic_modulus`, the tutorial's value: a hard wheel), `resolution_hint` 5 mm | H&C dissipation 50 s/m (Drake's default) |
| chassis box | rigid | point stiffness 1e6 N/m and H&C 50 s/m (Drake's defaults) where a pair falls back to point contact |
| floor (`HalfSpace`), lip box | rigid | same |
| board: deck box, rocker `Convex` (`common.write_obj`) | rigid | same |
| patch | **compliant**, calibrated E (below) | H&C dissipation from the damping ratio (below) |

So **wheel-floor, wheel-lip, wheel-board and wheel-patch are hydroelastic.**
Chassis-lip, chassis-board and board-floor are rigid-rigid, so they fall
back to point contact.

* **Why the wheels are compliant (a deviation from "hard contact"
  everywhere).** The first build used point contact for every rigid pair.
  K2 then found a defect in point contact at the lip. When a wheel cylinder
  meets the lip box's corner, the cylinder-box penetration query returns
  the box's face normal (+x) instead of the corner normal. The rear wheel
  is pushed back with no lift, Hunt-Crossley clamps the force to zero, and
  the wheel tunnels into the lip: a reported "depth" of 173 mm, the wheel
  11 mm inside the box, K2 failed. A0 chose Drake for its hydroelastic
  contact, and the tutorial says to prefer compliant geometry, so the
  wheels were made compliant at Drake's default modulus. Resting on the
  floor, a wheel sinks 0.12-0.16 mm, so the contact stays near-rigid.
* **`resolution_hint` 5 mm** (about 50 facets round the rim), not Drake's
  default of 20 mm (about 13 facets). At 20 mm the chassis ripples 0.49 mm
  in z while rolling; at 5 mm, 0.005 mm. The speed is the same at both
  (measured on a loaded machine).
* **Board mass properties:** one uniform density for the deck and the
  rocker together. The inertia comes from the polygon moments of the same
  arc vertices the collision hull uses. A Monte-Carlo check agrees: centre
  of mass z -0.605 mm against -0.634 mm, and Ixx/Iyy/Izz within 0.3 %.

## Friction

Drake combines two geometries' coefficients as **mu = 2 mu1 mu2 / (mu1 + mu2)**
(`CalcContactFrictionFromSurfaceProperties`), applied to the static and the
dynamic coefficient separately. Static is set equal to dynamic everywhere.
Equal coefficients give the pair that value, so every Rover, floor, lip and
patch geometry carries the run's `friction`.

In the board scene, board-floor must be `board.friction` and Rover-board
must be the run's friction. No per-geometry value gives both: with
mu_run = 0.3, the harmonic mean cannot reach 0.6. So the floor and the
board's geometries are each registered twice, and collision filters let
each copy meet only its own partner:
* `floor` (mu_run) meets the Rover;
* `floor_b` (0.6) meets `deck_f` and `rocker_f` (0.6);
* `deck_r` and `rocker_r` (mu_run) meet the Rover.

This is the same pairing MuJoCo gets from explicit `<pair>`s. The board's
mass is set once on the body; the copies are proximity geometry only.

**Sanity check: the Rover driven into a fixed wall.** This was a scratch
run (lip height 0.3 m), never a protocol scene. The free middle wheels
carry no tangential force (|Fx| < 0.02 N). On the driven wheels, the
applied friction is what the motor torque balances in steady slip:
u / r_contact / N = 0.145 / 0.0399 / 5.21 = 0.696 at mu 0.7, i.e. about
mu x N. The hydroelastic `ContactResults` under `lagged` report a
tangential force about 6 % lower (|Fx|/N = 0.280, 0.656, 0.937 at
mu = 0.3, 0.7, 1.0). Under `sap` or `similar` they report 0.698 and 0.700.
**So under `lagged`, the hydroelastic contact results under-report
friction by about 6 %; the dynamics themselves carry about mu x N.** With
point contact (the first build), the time-averaged |Fx|/N was 0.31, 0.72
and 1.03.

## Motor law

Drake's own **PD-controlled joint actuators**
(`JointActuator::set_controller_gains`, documented as "u = max(-e, min(e,
-Kp(q - qd) - Kd(v - vd) + u_ff))"). On each driven wheel: Kp = 0,
Kd = `motor.kv`, `effort_limit` = `motor.tau_max`, the desired velocity on
`get_desired_state_input_port`, and feed-forward 0. The middle wheels have
no actuator.

**Rate: every physics step (1 kHz).** The solver applies it implicitly at
the step's new velocity, like MuJoCo's `implicitfast` velocity actuator.
This needs no Python callback. Checked: the applied actuation
(`get_net_actuation_output_port`) equals kv(w_cmd - w), and saturates at
0.5 N m.

An explicit LeafSystem controller was rejected on the arithmetic alone. A
wheel's own inertia is 6.4e-5 kg m^2, so explicit velocity feedback at
1 ms has dt kv / I = 15.6, above the stability limit of 2. It would chatter
whenever a wheel slips.

## The patch

* **Geometry:** a compliant box, `length` x `width` x **2 x thickness**,
  its top at z = `thickness` (the unloaded surface) and its bottom 20 mm
  inside the floor, where it is never touched. Drake's box pressure field
  rises from zero at a face to E at the medial surface, here `thickness`
  below the top. Near the top, therefore, **p = E d / thickness**: the
  same law Drake uses for a compliant slab of that thickness
  (`AddCompliantHydroelasticPropertiesForHalfSpace`). A box exactly
  20 mm tall would put the medial surface at 10 mm, and pressure would
  fall again past it, which is wrong for the 15 mm case.
* **Calibration:** bisection on E until the Rover, 2 s at rest on the
  patch, sinks the asked depth within 2 %. Sinkage = `thickness` -
  (chassis z - rest height on a flat floor): how far the wheels' bottoms
  are below the unloaded top. Cached in `patch_calibration.json`.
* **Damping:** hydroelastic contact under `lagged` takes a Hunt-Crossley
  dissipation, not a damping ratio. A rigid cylinder pressed into a
  p = E d / h layer carries F proportional to d^1.5, so its stiffness at
  rest is k = 1.5 W / x0. Setting H&C's c = k x0 d_HC equal to
  2 zeta sqrt(k m) gives **d_HC = 2 zeta / sqrt(1.5 g x0)**, with zeta =
  `patch.damping_ratio` 0.7. This matches the ratio at the rest point
  only. The fitted E against sinkage gives an exponent of about 1.4, close
  to the 1.5 assumed.

| asked (mm) | hydroelastic modulus E (Pa) | measured (mm) | within 30 %? | H&C dissipation (s/m) |
|---|---|---|---|---|
| 2 | 8.738e4 | 2.024 | yes (+1.2 %) | 8.16 |
| 5 | 2.404e4 | 5.004 | yes (+0.1 %) | 5.16 |
| 10 | 9.058e3 | 10.123 | yes (+1.2 %) | 3.65 |
| 15 | 5.140e3 | 14.721 | yes (-1.9 %) | 2.98 |

## Penetration (K2's measure)

`max_penetration()` reads the plant's `ContactResults`:
* point pairs (rigid-rigid): their `depth`;
* hydroelastic pairs of a wheel with rigid geometry: the contact surface
  lies on the rigid surface and inside the compliant wheel. The depth is
  the deepest surface vertex's distance inside the wheel's cylinder, i.e.
  how far the rigid body is into the wheel;
* every pair involving the patch is skipped (its designed sinkage).

## Scan (K6)

Drake's `QueryObject` has no ray cast, so the scan uses its renderer: four
90-degree **depth cameras**, rendered with `QueryObject::RenderDepthImage`
at the scan's pose, each 512 x 1 px. A ray at angle phi off a camera's axis
maps to column u = cx - f tan(phi), with pixel i centred at u = i + 0.5.
Inverse depth is interpolated linearly between the two neighbouring
columns, which is exact on a plane; at a depth edge the nearer column is
used. Range = depth / cos(phi), and anything past `max_range` is inf.

* **Engine: `RenderEngineGl`.** It needs a GLX display, so without
  `DISPLAY` the adapter starts a private `Xvfb -terminate`, which exits
  when the process's GL connection closes. **Quick:** median 0.89 ms,
  p90 0.97 ms (the machine was loaded); rays within 1 cm of the
  reference: min 99.1 %, mean 99.8 %. The misses are at wall corners
  (depth edges).
* **`RenderEngineVtk` (EGL)** does the same scan in about 2.5-2.6 ms
  median, whatever the width (128-512 px). The cost is fixed at roughly
  0.6 ms per render call, and that one fails the 2 ms bar. GL is Drake's
  other built-in engine; both numbers are recorded here.
* This is a camera, not a ray caster: what it measures is depth-buffer
  precision and pixel quantisation.

## Rendering (K8) and Meshcat

* The colour camera is **`RenderEngineVtk` over EGL**, off-screen on the
  CPU (Mesa; no GPU). It renders through `QueryObject::RenderColorImage`
  at the look-at pose (Cz forward, Cx right, Cy down), 960 x 540, fovy 45.
  The lights are one world directional light plus a weak camera
  headlight; VTK's default headlight alone left the floor dark. A frame
  takes about 0.06-0.3 s. Each wheel carries a yellow stripe (a visual
  box) so its rotation shows; the chassis has a red nose.
* **Meshcat:** with `render=True`, a `Meshcat` and a `MeshcatVisualizer`
  (publish period 1/30 s) are added to the diagram. Recording starts
  before `Initialize()`, so the whole run is kept, with
  `set_transforms_while_recording=False`. `save_extra()` calls
  `StopRecording()` and `PublishRecording()`, then writes
  `meshcat.StaticHtml()` to `meshcat-<scene>.html`: a self-contained
  replay of about 2.4 MB, with Meshcat's JS inlined. Quick runs wrote
  `bakeoff/out/drake/meshcat-board.html` and `meshcat-lip.html`; both
  contain the `set_animation` stream. They were not opened in a browser
  here.
* **Live viewer on a desktop:** in the venv, `from pydrake.geometry import
  StartMeshcat; meshcat = StartMeshcat()` prints a URL
  (`http://localhost:7000`). Open it in a browser; a `MeshcatVisualizer`
  on that `meshcat` then draws the simulation live, and the recorded
  animation plays from the page's Animations panel. This was **not tried
  on the desktop** (the GTX 1660 SUPER machine). Here, only the static
  HTML export was produced.

## Things not done as ADAPTER.md says, and what was done instead

1. **The wheels are compliant hydroelastic (1e7 Pa), not rigid.** Rigid
   wheels use point contact, which tunnels at the lip edge (above). Their
   own compression counts as K2's "rigid interpenetration" (0.1-1.1 mm in
   the quick runs).
2. **The scan is four depth cameras**, not a ray cast: Drake has none. It
   uses RenderEngineGl under a private Xvfb (VTK EGL measured too).
3. **The patch box extends 20 mm below the floor** so that its pressure
   field is the slab law over the whole 0-15 mm range. Its visible part is
   the 20 mm layer.
4. **The patch damping ratio becomes an equivalent Hunt-Crossley
   dissipation** at the rest point (formula above).
5. **The floor and the board's geometries are duplicated** to get the two
   friction pairings (harmonic-mean combination).
6. `rocker.obj` is written into this folder at build time (as MuJoCo's
   adapter does in its own folder).

## Worker time (K7)

About **0.75 worker-hours** (01:12-01:58 UTC, 2026-12-04, one agent). That
covers reading the contract, building, the wall check, finding the
point-contact edge defect and moving to hydroelastic wheels, calibration,
the scan engines, rendering, Meshcat, and this page. It excludes the
install, which A0 did.
