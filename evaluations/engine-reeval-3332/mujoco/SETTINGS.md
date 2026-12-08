# MuJoCo: settings for 3.332's Round 1 (F1), written before any recorded run

Section 3.341 (step 3.341.A), 2026-12-05. The bars are 3.332's
(`docs/plans/ros-alignment/3.332-engine-reeval.md`) with the amendments in
3.338's file; the interface is `harness/ADAPTER.md`. This page says how
MuJoCo is set up to meet them. **F1:** these settings are fixed before
MuJoCo's first recorded run. One revision is allowed, written down here
(section "Revision") before the run it affects. MuJoCo is A1's incumbent;
the orchestrator's brief (2026-12-05) gives it no home advantage and no
tuning beyond its documented best settings.

**MuJoCo 4.1.0** (released 2026-12-01) from PyPI, installed by R1I's
`bash evaluations/engine-reeval-3332/setup.sh mujoco` with Mesa's EGL
(`MUJOCO_GL=egl`).

**Where the documentation comes from.** mujoco.readthedocs.io does not
answer from this container (no response, checked 2026-12-05) and github.com
is refused (403). The documentation's own source for this release, tag
`4.1.0` of `google-deepmind/mujoco`, is reachable on
raw.githubusercontent.com, and every quotation below is from it: `doc/modeling.rst`
(cited as *Modeling*, with its section), `doc/XMLreference.rst`
(*XML reference*), `doc/computation/index.rst` (*Computation*),
`doc/APIreference/functions.rst` (*API*) and `doc/changelog.rst`
(*Changelog*, the 4.1.0 and 4.0.0 entries). These files are the text the
documentation site renders. Probes in this container are cited as probes:
they are not recorded runs.

**F4.** Every physical number 3.332 puts in `params.json` (the Rover's
geometry, masses and inertias, P's ranges, frictions, hurdle geometry,
sensor poses and rates, the compliance targets, the cloth and cable
placeholders and bounds) is read from `params.json` by the adapter. The
numbers on this page are MuJoCo's own numerical settings, which no other
engine shares.

## 1. Global options

MuJoCo's documentation gives one table for this, *Modeling*, "Tuning
defaults": "Several of MuJoCo's internal defaults (e.g. `integrator="Euler"`,
`cone="pyramidal"`, `solref="0.02 1"`, `fricmix="max"`, `solmix="average"`)
date back to early versions of the engine and are not what we recommend for
new models today ... Overriding these defaults at the start of a project ...
avoids the most common modeling pitfalls". Every row of that table is
applied here, except the two this section says why not.

| Setting | Value | Documentation |
|---|---|---|
| `timestep` | **0.1 ms since F1's revision ("Revision" below); 1 ms as first written** | *Modeling*, "Global options": "`2 ms` is usually reasonable, or slightly high, for contact-rich manipulation (stiff grippers, high gains, or thin objects often prefer `0.5–2 ms`)". R1 has thin objects (a 0.5 mm sheet, a 3.5 mm cable), gains up to `kv` 50 and 3 mm steps; 1 ms is the middle of that band and the step A1 and R1I's smoke used |
| `integrator` | **`implicitfast`**; **`discrete`** in a scene holding a flex (H5, H6, H11) | "Tuning defaults": `"implicitfast"` (`"discrete"` for flex elasticity or stiff springs/servos)". "Global options": "Use `implicitfast` for most models ... integrating actuator velocity feedback (`kv`, `dampratio`) ... implicitly ... Models with flex elasticity or passive flex contact require `discrete` (they raise an error under `implicit` and `implicitfast`)". *Changelog* 4.0.0 item 9: for 1D rods "use `integrator="discrete"` for implicit integration (... `implicit` and `implicitfast` are not supported for 1D rod elasticity)". The brief named `implicitfast` or `implicit`; the documentation requires `discrete` where a flex has elasticity, so those three scenes use it (section 5) |
| `cone`, `impratio` | **`elliptic`, 10** | "Tuning defaults": `"elliptic"`, `"10"`: "Isotropic friction cones and stronger tangential resistance to slip". "Global options": "set `cone="elliptic"` and raise `impratio` (`10` for manipulation, `10–100` for legged locomotion)". The low end is taken: wheel slip is what H2 and H3 measure, and a larger `impratio` stiffens tangential resistance beyond the Coulomb law |
| `solver`, `iterations`, `tolerance` | **Newton, 100, 1e-8** (the defaults) | "Global options": "`Newton` is the best choice for most models, converging quadratically in ~2--3 iterations ... the `100`-iteration cap is rarely reached". Not capped (that is a speed setting, and no timed number is taken here); not tightened |
| `noslip_iterations` | 0 (default) | "Global options": it "suppresses drift strongly, at roughly 2x step time, ill-defined inverse dynamics, and occasional chatter". Not used: wheel slip is a measured outcome in H2 and H3, and a post-pass that removes slip would bias it |
| `solmix` | **`series`** | "Tuning defaults": `"series"`: "Soft surfaces dominate physically (steel + foam behaves like foam)". *Modeling*, "Contact parameters": "Models two compliant surfaces in series" |
| `fricmix` | **`min`** | "Tuning defaults": `"geometric"` (or `"min"`). `min` is chosen because ADAPTER.md asks the tyre-surface pair to get exactly the surface's coefficient: every Rover geom carries `BIG_MU` = 1e4, so `min` gives the surface's (section 3) |
| `jacobian` | `auto` (default) | "dense and sparse compute identical physics" |
| Flags | defaults (`warmstart` on, `refsafe` on, no `override`, no `sleep`) | `sleep` "freezes settled kinematic trees": not used, so a parked Rover is integrated (H12's drift bar) |
| Threads | none (no `mju_threadpool`) | H12's bit-identity over 10 fresh processes needs a fixed order of floating-point work |

## 2. Contact (P's compliance axis)

* **Solver parameters on every geom** (`<default><geom>`): `solref` **(0.004, 1)**,
  `solimp` **(0.9, 0.95, 0.001, 0.5, 2)**, `condim` **3**.
  * `solref`: "Tuning defaults": `"0.004"` --- `"0.01"`: "Crisper rigid
    contacts". *Modeling*, "Model parameters": "Rigid contacts usually
    prefer lowering it to `0.004–0.01` ... keeping `solref[0] >= 2 * timestep`".
    The crisp end, 0.004 s, is the rigid setting (H12 caps depth at 1 mm on
    the edge scenes).
  * `solimp`: "Tuning defaults": "Keep, or `"0.95"` if needed". Kept. A probe
    (not a recorded run): the Rover parked on flat floor at 3.9 kg sinks
    0.004 mm, the four outer tyres' and two middle tyres' normal forces sum
    to m g within 0.01 N.
  * `condim` 3: "Tuning defaults": "`"4"` or `"6"` on grasp pads and rolling
    props"; "keeping `"3"` elsewhere". ADAPTER.md: "torsional and rolling the
    engine's documented defaults, recorded": the geom defaults (torsional
    0.005, rolling 0.0001) are set but unused at `condim` 3, so the pen and
    the ball have no rolling resistance (recorded; no Rover data says
    otherwise).
* **P's compliance** (amendment 1; ADAPTER.md: "derive the engine's stiffness
  parameter (... solref's time constant, ...) so the Rover at rest on flat
  floor at this point sinks that much"; **amendment 8**, the orchestrator,
  2026-12-05, after a second-opinion review: the compliant contact is "a
  linear contact of stiffness k = load / deflection, statically AND
  dynamically"). **rigid**: the Rover's geoms carry the default (0.004, 1)
  and `solimp`. **compliant_1.5mm, compliant_3mm**: the Rover's tyres
  (R1: also the chassis boxes, "every Rover-to-scene and Rover-to-floor
  contact"; since 3.351 J2 the chassis boxes keep the rigid default on
  every point, the tyre being the Rover's only compliance) carry **`solimp` (0.1, 0.1, 0.001, 0.5, 2)** and `solref` (tau,
  **0.3**), tau **bisected in log space** (from 2 dt) until the Rover's chassis at
  rest on H0's flat floor sinks `common.static_deflection(P, point)` below
  the rigid run's, within 2 %, after **4 s** at rest. Cached in
  `R1/results/mujoco/calib-default.json` (R1's; since 3.351 J2 changed the
  fingerprint, new entries go to `calib-default-j2.json` beside it, or to
  `$R1_MUJOCO_CALIB_DIR`, so R1's file is never overwritten) per compliance, mass and centre of
  mass (not by the whole point, as ADAPTER.md's soft-layer row puts it: the
  sink at rest does not depend on the motor or the driven wheels, which hold
  at zero speed). Each entry carries its target and a digest of MuJoCo's
  version and this page's numerical settings, and is re-made when either
  differs.
  * **Why the impedance, not the time constant alone** (the mapping chosen
    before any run, not F1's revision). MuJoCo's constraint at rest obeys
    `d k r = (1 - d) a0` (*Modeling*, "Solver parameters": "`a1 + d (b v + k
    r) = (1 - d) a0`"), so a contact's dynamic stiffness `d k` is `(1 - d)`
    times the static stiffness `a0 / r` that sets the sink. With the default
    impedance (d 0.9-0.95) a 3 mm sink needs tau 0.234 s and the contact is
    about ten times softer dynamically than its sag implies. Probes (not
    recorded; 3 mm, 0.2 m/s, deepest contact): the default impedance gave
    H9's drop 88.7 mm, H10's pet 125 mm, H8's spoke 6.8 mm; d = 0.1 gave
    8.3 mm, 36.5 mm and 4.9 mm. *Modeling*, "Model parameters": "rest
    penetration and static-friction creep both scale with `1 - d_0`": the
    impedance is MuJoCo's documented knob for rest penetration.
  * **Damping (amendment 10**, the orchestrator, 2026-12-05, after a
    second-opinion review: the compliant contact is dynamically a linear
    spring-damper of the harness's k; a 5 cm level flat drop's deepest wheel's
    first peak must lie in [0.85 p_crit, 1.15 p_undamped], 4.20-15.92 mm at
    1.5 mm and 6.18-23.69 mm at 3 mm; and, as a settings choice for every
    engine, near the bracket's middle, about 10 and 15 mm at com_x 0, so
    damping is no hidden difference between engines). `solref`'s damping
    ratio is **0.3**, one value for both compliances, tau re-bisected for the
    sag; chosen before any recorded run (not F1's revision). The first
    mapping's dampratio 1 (MuJoCo's default) was inside the bracket but
    1.4-4.4 % above its lower edge (4.26-4.33 mm and 6.34-6.45 mm). Probes
    (not recorded), the search at 3.9 kg, com_x 0: dampratio 0.6 gave
    6.56 / 9.56 mm, 0.4 8.54 / 12.44, **0.3 9.94 / 14.47**, 0.25 10.74 /
    15.88, 0.2 11.84 / 17.26, 0.15 13.00 / 19.25 (1.5 / 3 mm). At 0.3, every
    mass and centre of mass (first peak; the implied zeta of a unit spring of
    the wheel's sag dropped 5 cm, by integration):

    | Mass, compliance | com_x | tau | Sink | First peak | Bracket | Implied zeta |
    |---|---|---|---|---|---|---|
    | 3.9 kg, 1.5 mm | 0 / +-0.02 | 0.1365 / 0.1383 s | 1.509 / 1.518 mm | 9.94 / 10.95 mm | 4.20-15.92 | 0.23 / 0.16 |
    | 3.9 kg, 3 mm | 0 / +-0.02 | 0.1912 / 0.1964 s | 2.953 / 3.050 mm | 14.47 / 16.28 mm | 6.18-23.69 | 0.25 / 0.16 |
    | 4.4 kg, 1.5 mm | 0 / +-0.02 | 0.1346 s | 1.509 / 1.478 mm | 9.90 / 10.77 mm | 4.20-15.92 | 0.24 / 0.17 |
    | 4.4 kg, 3 mm | 0 / +-0.02 | 0.1912 s | 3.032 / 2.969 mm | 14.65 / 16.00 mm | 6.18-23.69 | 0.24 / 0.17 |

    (At com_x +-0.02 the deepest wheel carries more than a sixth of the
    weight, so its implied zeta from the nominal sag reads low.) Drake lands
    10.0 / 14.8 mm at its chosen damping (the orchestrator). To be re-verified
    with the harness's `Sim.drop_peak` once 3.338's commit lands.
  * **Checks** (amendment 8's, probes here at dampratio 0.3; the harness's
    3.338.B check governs). Quasi-static slope dF/dx (the six wheels' normal
    forces against the chassis sink, gravity scaled to 1x and 4x the weight)
    against the harness's k = m g / deflection:

    | Mass, compliance | tau | Sink | k (m g / s) | dF/dx at 1x | dF/dx 1x to 4x | Small-kick bounce vs sqrt(k/m) |
    |---|---|---|---|---|---|---|
    | 3.9 kg, 1.5 mm | 0.1365 s | 1.509 mm | 25,506 N/m | -0.9 % | -0.9 % | 8.1 vs 12.9 Hz |
    | 3.9 kg, 3 mm | 0.1912 s | 2.953 mm | 12,753 N/m | +1.4 % | +1.4 % | 6.0 vs 9.1 Hz |
    | 4.4 kg, 1.5 mm | 0.1346 s | 1.509 mm | 28,776 N/m | -0.8 % | -0.8 % | 8.2 vs 12.9 Hz |
    | 4.4 kg, 3 mm | 0.1912 s | 3.032 mm | 14,388 N/m | -1.2 % | -1.2 % | 5.9 vs 9.1 Hz |

    The bounce column (zero crossings of the chassis' height after a
    0.05 m/s downward kick from rest, 0.4 s) reads about 0.65 of sqrt(k/m):
    at sub-millimetre amplitude MuJoCo's soft constraint is softer than the
    spring the slopes and the 5 cm drop measure. Recorded as a cross-check,
    not a bar; reported to the orchestrator. (With dampratio 1 there was no
    oscillation to count; the first mapping's impulse-response estimate was
    12-17 % under sqrt(k/m).)
  * **Static-friction creep** (the docs' warning above), recorded: on flat
    floor at 0.2 m/s commanded at the nominal point, the Rover moves at
    0.200 m/s rigid, 0.196 m/s at 1.5 mm and 0.192 m/s at 3 mm (2 % and 4 %
    creep). The friction rows' regularisation follows the normal's
    impedance (`impratio` scales it).

  `Sim.static_deflection` is the measured sink (0.0 on a rigid run). H12's
  compliant depth is the protocol's (amendment 9: per contact, depth beyond
  F_n / k).
* **Friction** (ADAPTER.md: "the Rover's tyres against a surface use that
  surface's `material.friction` as the PAIR's coefficient (set the engine's
  combination rule so the pair gets exactly it)"). `fricmix` `min` with
  every Rover geom at `BIG_MU` = 1e4: a tyre's or a chassis box's pair gets
  exactly the surface's coefficient. Object against object: `min` of the two
  materials, which is `scenes.pair_friction` wherever `params.json`'s
  `pairs` has no entry. Where it has one (the board on carpet or hardwood,
  the paper sheet on hardwood or tile), the object gets **explicit
  `<pair>`s** against every world geom with exactly `pair_friction`, and
  `<exclude body1="world" body2=...>` removes the dynamic pairs (*Modeling*,
  "Contact parameters": "If the geom pair is explicitly defined with the XML
  element `pair`, it has attributes specifying all contact parameters
  directly. In that case the parameters of the individual geoms are
  ignored"; *Computation*, "Collision detection": explicit pairs bypass the
  body-pair filters, `exclude` acts on the body pairs). No scene puts two
  overridden objects against each other.
* **Margin and gap** 0 (defaults: "leave `margin="0"` unless paired with
  matching `gap`"). No speculative contacts.

## 3. The Rover (ADAPTER.md's seven bodies) and the motor (F2)

* **Chassis:** one body with a free joint, its mass, centre of mass and
  diagonal inertia from `common.mass_model(P, point)` (`<inertial>`), the
  pan-tilt welded; collision geoms exactly `rover.collision` (boxes and the
  lidar cylinder), group 3, `contype` 1, `conaffinity` 0 (so the Rover never
  collides with itself), mass 0. **Wheels:** six bodies `wheel_L0`..`R2` at
  `common.wheel_positions`, hinge joints about body y, cylinder geoms of
  `rover.wheel` radius and width, masses and inertias from `mass_model`.
  Undriven wheels: joint `damping` = `rover.wheel.free_damping`; driven
  wheels: none.
* **The motor (F2):** each wheel in `common.driven_wheels(point)` gets a
  `<velocity>` actuator, **`kv` = `point["kv"]`, `forcerange` = +/-
  `point["tau_max"]`**. *XML reference*, actuator/velocity: "This element
  creates a velocity servo ... When using this actuator, it is recommended to
  use the implicitfast or implicit integrators", force `kv (ctrl - qvel)`
  (`gainprm` kv, `biasprm` 0 0 -kv). *Modeling*, "Global options":
  `implicitfast` integrates "actuator velocity feedback (`kv`, `dampratio`)
  ... implicitly"; `discrete` keeps damping-type velocity derivatives in its
  implicit metric (*Computation*, "Integrators": "damping-type velocity
  derivatives ... `discrete` is a sibling of `implicitfast`"). The servo is
  inside the step; `set_wheels` sets `ctrl` (the target speed, rad/s). A probe: flat floor at 0.2 m/s commanded reads
  0.200 m/s after 2 s at the nominal point.
* **Not applied from the table: wheel `armature` and light joint `damping`**
  ("Tuning defaults": "Nonzero rotor inertia & light damping"). Armature is
  the motor's reflected rotor inertia, a physical number `params.json` does
  not hold and no other engine models; adding it would change the wheels'
  dynamics against the other engines (F4). The CAD's wheel inertias stand.
  *Modeling*, "Actuator gains and force limits", warns that while
  `forcerange` is saturated "a single step can accelerate a light link by up
  to `h * forcerange / M`": a middle wheel (4e-5 kg m^2) lifted off the floor
  at 2 N m could gain 50 rad/s in one step. Recorded as a known risk; if it
  shows as chatter in a recorded run, armature is the one revision's first
  candidate, written here before the run it affects.
  **It showed** (2026-12-05, the rigid pivot narrowing, VOID under F2 by the
  orchestrator): at the force limit an outer wheel moves h tau / I =
  11.7 rad/s a step against a linear band of tau / kv = 0.04 rad/s (kv 50),
  so the wheels chatter (commanded 2.5 rad/s, read up to 14) and the pivot
  reads 0.18-0.20 of its command. Chatter-free (small steps, or armature) it
  reads 0.27-0.48 (the probe table and the Rover's estimated reflected motor
  inertia, about 9e-4 kg m^2, are in 3.341's section file). The fix waits on
  the orchestrator's ruling (a shared `params.json` key or F1's revision);
  nothing here changes until it is written in "Revision" below.

## 4. Scenes: soft layers, free and kinematic bodies, patches

| Part | Model |
|---|---|
| Soft layers (H2's shag at 5, 10, 15 mm rest sink; the 10 cm cushion) | the layer's box with its own `solref` (tau, `soft.damping_ratio`) and `solimp` width = the layer's thickness (*Modeling*, "Model parameters": "scale `width` to the compliant layer or object size"); tau bisected so the Rover at rest on the layer's centre sinks `soft.sink_mm` below its top, net of the tyres' own static deflection, within 2 % after 4 s; cached as above (ADAPTER.md asks 30 %). Probes: shag 5 / 10 / 15 mm at tau 0.34 / 0.62 / 0.74 s; cushion 30 mm at 0.94 s. These are long time constants: on the shag the Rover is still settling (about 2 mm off its rest sink) at the protocol's 1 s settle; recorded, not tuned |
| Free bodies (board, shoes, box, pen, ball, sheet, H11's clutter) | a body with a free joint; its geoms the scene's shapes (convex shapes as mesh assets, which MuJoCo collides as their convex hull); mass by uniform density over the shapes (`density` = mass / summed volumes; the board's deck, rocker hull and ramp overlap and are counted twice, recorded) |
| Kinematic bodies (H10's pet box and door) | **mocap bodies** whose `mocap_pos` and `mocap_quat` are set to `scenes.kinematic_pose(body, t)` before every step (*XML reference*, body/mocap: "Such bodies are fixed from the viewpoint of the dynamics, but nevertheless the forward kinematics set their position and orientation from the fields `mjData.mocap_{pos,quat}` at each time step ... they do not generate contacts with static geometry"), so infinitely massive for contact. MuJoCo gives a mocap body no velocity, so a contact sees its motion through its pose, not its velocity (the push acts through penetration recovery, and the door's sweep carries no friction velocity); recorded |
| Patches (H7's spill) | the floor becomes boxes (top at z = 0) around the patch, and the patch is a box of its own material, so no step is introduced. Rays report the patch as `floor` with the spill's material. The seams are 3.338's known harness artefact (R2's 3.338.D) |
| Floor elsewhere | an infinite plane |

## 5. Cloth and cables (F3): all native flexes

MuJoCo 4.x has no cable plugin and no `composite` (*Changelog* 4.0.0 item 9:
"Removed the `cable` plugin (`plugin/elasticity`) and the `composite`
element, which are superseded by 1D `flexcomp` with `elasticity`"), so the
brief's "the cable plugin or a composite" is answered by the flexcomp rod
that replaced them. Every piece is a native deformable (*Modeling*,
"Deformable objects"); no approximation is used. Each flex: `selfcollide`
none (*Modeling*, "Deformables": "Set `selfcollide="none"` unless the flex
folds onto itself"), `condim` 3, the cloth's or cable's material friction,
rigid `solref`; contacts not `passive` (the default).

| Piece | Model | Parameters from `params.json`'s placeholders |
|---|---|---|
| Flat sock, towel (H5, H11) | `flexcomp type="grid" dim="2"`, a shell, `radius` = half the cloth's thickness; `elasticity elastic2d="both"` | the elastic thickness `te` and modulus `E` are solved so that both placeholders hold: membrane stiffness `E te` = `stretch_stiffness` and bending stiffness `E te^3 / 12 (1 - nu^2)` = `bend_stiffness` (*XML reference*, flex/elasticity/thickness: "The stretching stiffness of 2D flexes is proportional to the thickness t and their bending stiffness to t^3 ... exposed separately since the radius might be constrained by considerations related to collision detection"); Poisson 0.3; `damping` = `deform.damping` as Rayleigh's coefficient in seconds (*XML reference*: "units of time"; the documented range 0.002-0.05 contains 0.01) |
| Balled sock (H5) | `flexcomp type="ellipsoid" dim="3" dof="trilinear"`, the 3 cm sphere (*Modeling*, "Deformables": "Use `trilinear` unless the body is a true thin rod or plate") | `E` = `stretch_stiffness` / diameter; Poisson 0.3; Rayleigh damping as above |
| Cables (H6, H11) | `flexcomp type="direct" dim="1"` along `deform.path` resampled at equal arc length, `radius` = half the diameter, `edge equality="true"` (inextensible: *Changelog* 4.0.0 item 9, "Add `<edge equality="true"/>` to keep edges inextensible"), `elasticity section="circle"` (the discrete elastic rod) | `E` = `bend_stiffness` / I and `shear` = `twist_stiffness` / J with the circle's I = pi r^4 / 4, J = pi r^4 / 2 (*XML reference*, flex/elasticity/section); Rayleigh damping = `deform.damping` s. The charger's loop is laid as its path, so it rests curved ("curves defined directly in `point` are at rest in `qpos0`") |

**Resolution** (amendment 5; the common rule accepted by the orchestrator on
2026-12-05: "the finest resolution whose untimed real-time factor for the
piece alone is >= 0.1, at or under `params.json`'s bounds"; a selection
rule, not a scored time). MuJoCo's flexes step fine enough that the rule
also needs a floor, written here before any recorded run: **the ladder
stops at the piece's own thickness (cloth) or diameter (cable)**, below
which a finer tile or segment adds no geometric detail. The ladders: cloth
50, 40, 30, 25, 20, 15, 10, 7.5, 5 mm; cable 30, 20, 15, 10, 7.5, 5 mm.
Each piece takes its own step (the rule reads "for the piece alone"); H11's
towel and cables take H5's towel's and H6's charger's. Probes, the Rover
driving into the piece at 0.2 m/s for 3 s at the nominal point, untimed RTF
(sim time over wall time, one process, nothing else running), no blow-up in
any:

| Piece (bound) | Ladder probed: step, RTF | **Used** |
|---|---|---|
| Towel 50 x 30 cm, 4 mm (tile <= 5 cm) | 50 mm 2.22; 40 mm 1.09; 30 mm 0.61; 25 mm 0.40; 20 mm 0.215; 15 mm 0.082; 10 mm 0.018 | **20 mm** (RTF-limited) |
| Flat sock 25 x 9 cm, 3 mm (tile <= 5 cm) | 50 mm 16.4; 30 mm 5.4; 20 mm 2.25; 15 mm 1.50; 10 mm 0.55; 7.5 mm 0.287; 5 mm 0.0996 | **7.5 mm** (RTF-limited, 5 mm missed 0.1 by 0.0004) |
| Balled sock, 3 cm sphere (tile <= 5 cm) | surface spacing 30, 15, 10, 7.5, 5 mm: RTF 16-23 (24 trilinear dofs whatever the spacing; the spacing sets the collision surface) | **5 mm** (the ladder's floor: its cloth is the flat sock's 3 mm) |
| Cord 1.5 m, 9 mm (segment <= 3 cm) | 30 mm 3.34; 20 mm 1.70; 15 mm 1.55; 10 mm 1.13; 7.5 mm 0.89; 5 mm 0.61 | **10 mm** (the floor: its 9 mm diameter) |
| Charger 1 m loop, 3.5 mm (segment <= 3 cm) | 30 mm 4.68; 20 mm 2.51; 15 mm 2.77; 10 mm 1.76; 7.5 mm 1.35; 5 mm 0.93 | **5 mm** (the floor: its 3.5 mm diameter) |

`Sim.deform_info(name)` returns the model and the step used; the cloth's
`resolution` is its larger grid spacing (tiles per side rounded up, so never
over the step), the cable's its longest segment after resampling.

**Integrator in these scenes:** `discrete` (section 1). The Rover's servo
and contacts are integrated as in the other scenes (`discrete` "folds ...
actuator `kp` jointly with the constraints"; velocity feedback `kv` stays
implicit as under `implicitfast`).

## 6. Sensors (E1, E1b, E2, E5, E7, E8)

All run on this container's CPU (no GPU); rendering is EGL with Mesa.

| Sensor | How MuJoCo produces it |
|---|---|
| **Rays (E1's scan, depth and camera; E7's "rays it can cast from any point")** | **`mj_multiRay`** (`RAYS = "cast"`): rays from one origin in one call (*API*: "Intersect multiple rays emanating from a single point ... Similar semantics to mj_ray"; `mj_ray`: "Intersect ray `pnt+x*vec, x >= 0` with geoms"), grouped by origin; `geomgroup` selects what is hit, `cutoff` = `max_range`. Flexes are not geoms, so cloth and cables are cast with **`mj_rayFlex`** (*API*: "Intersect ray with flex") for the rays that reach the flex's bounding box; a cloth shell is cast at its true surface, the nearer of `mj_rayFlex`'s hit and the first crossing of a face's plane offset by the radius (engine limit 6). The hit geom names the body (`floor`, a scene body, `rover/<part>`) and its material (E7's tag per surface). Probe: 2,000 random rays a scene case from 12 cm over the start pose, against `reference.cast_rays`. Before the cloth correction: 99.96 % within 1 cm over the 46 cases (the worst, the towel, 99.75 %: grazing rays). With it (3.341.B-E1F, 2026-12-05): 99.996 % within 1 cm and the hit body agreeing on 99.996 %; the towel 100 %; the worst now the balled sock (a 3D flex, uncorrected), 99.85 % |
| **`include_self` (E1b)** | the Rover's **visual CAD meshes** (the orchestrator, 2026-12-05), as geom group 1: the URDF's OBJ meshes placed from its joint origins at the zero pose, the body frame being `base_footprint` lowered 1.2 mm to the wheel bottoms; the middle wheels (no mesh in the URDF) as cylinders. `mj_ray` intersects a mesh geom's triangles. The collision boxes (group 3) are never cast. Each link is `rover/<link>`; the wheels `rover/L0`..`R2`; the two links that move with the lens (`pt_link2`, `pt_camera_link`) are `rover/pt_head`, which the sensor layer looks through. The pan yoke stays at pan 0 (the pan-tilt is welded). Probe: `sensors.e1b` against the CAD key, 27 views (pan -90/0/90, tilt -30/0/30, fields 66/120/160 degrees): **IoU 1.000 in every view** |
| **`depth_image`** (`CAN_DEPTH`) | native: `mujoco.Renderer` depth from a free camera at the pose, the Rover hidden (its groups off), `inf` outside near..far. The sensor layer does not use it (its depth always comes from `cast_rays`) |
| **Wheel encoders, body pose (E2)** | the hinge `qpos` (unwrapped) and `qvel`; the chassis body's `xpos`, `xquat` and `mj_objectVelocity` (world frame) |
| **IMU (E2)** | MuJoCo's own `accelerometer` and `gyro` sensors at a site at `rover.imu.pos` (*XML reference*, sensor/accelerometer: "outputs three numbers, which are the linear acceleration of the site (including gravity) in local coordinates. The presence of this sensor in a model triggers a call to `mj_rnePostConstraint`": the solver's accelerations); parked it reads (0, 0, 9.810) (probe) |
| **Wheel torque and speed (E2; E8 every step)** | `actuator_force` (the servo's force after `forcerange`) and the hinge's `qvel` |
| **Contacts (H12, E2, E3)** | `mjData.contact` and `mj_contactForce`: depth = -`dist`, the normal force, the frame's normal turned to point into the Rover. Contacts with a soft layer or a cloth are `rigid: False`; cables are rigid |
| **When the forward quantities are taken** | `mj_step` computes contacts, sensor data, actuator forces and the Cartesian poses before it integrates. `chassis()` reads the free joint's current `qpos`/`qvel` (the body-frame origin's pose and velocity now); `body()`, `points()`, `cast_rays`, `depth_image` and `render` first recompute the kinematics (`mj_kinematics`, `mj_flex`) from the current state, with mocap bodies where the next step puts them. `contacts()`, `imu()`, wheel normals and torques are those of the step just taken, from its starting state (1 ms older than `chassis()`). Recorded; no extra `mj_forward` is called, and the kinematics recomputed are pure, so a run's trajectory does not depend on which getters were read |
| **Material tags, lights (E7's primitives)** | every geom's material name returns from `cast_rays`; `params.json`'s gloss, emissive and colour become the render material (specular, shininess, reflectance and emission); `scene.lights` become MuJoCo lights |
| **Faults (E5), glare (E7), battery (E8)** | the harness's layers on top of the getters above; nothing engine-side |
| **Video and stills** | `mujoco.Renderer` (EGL) at 960 x 540 from `common.camera`'s look-at pose as a free camera, the scene and the Rover's meshes visible, the collision geoms hidden, piped to `common.video_pipe` (H.264 `yuv420p`, `+faststart`) |

## 7. Repeatability (H12)

* One process per run; single-threaded; no wall-clock or random input to the
  physics; seeds only set the start pose and H11's placement.
* The state hashed for bit-identity: `mj_getState(..., mjSTATE_FULLPHYSICS)`
  (time, `qpos`, `qvel`, actuator activations, mocap poses, the flex rods'
  plastic frames) as float64 bytes.

## 8. Not set here

* The scenes' geometry and P's values: `params.json` and `scenes.py`.
* The interface: `harness/ADAPTER.md`. Where it asks for something this page
  did not foresee, the adapter follows it; a change to a setting above after
  a recorded run is the one revision, written here first.

## Engine limits found (recorded, as Drake and Genesis did)

Each is a property of MuJoCo 4.1.0 under these settings, found before any
recorded run unless its entry says otherwise; each is carried into R1's results by name, for R2 to judge.

1. **Soft-constraint stiffness falls at sub-millimetre amplitude** (the
   orchestrator named it, 2026-12-05). The compliant contact's quasi-static
   slope and its 5 cm drop match the harness's k (section 2), but a small
   kick oscillates at about 0.65 of sqrt(k/m). It may matter for vibration on
   hard floor (R2).
2. **Kinematic bodies have no velocity** (section 4): a mocap body's
   contacts see zero relative velocity, so H10's pet and door push through
   penetration recovery, and the door's sweep carries no friction drag.
3. **Static-friction creep on compliant contact** (section 2): 2 % at
   1.5 mm and 4 % at 3 mm on flat floor at 0.2 m/s; the friction rows'
   regularisation follows the normal's impedance.
4. **Contacts, the IMU and the servo torque are one step old** (section 6):
   `mj_step` computes them before it integrates.
5. **Friction between two dynamic objects** is the lower of their two
   materials' (`fricmix` min), which is `scenes.pair_friction` wherever
   `params.json` has no `pairs` entry; an overridden pair between two free
   objects would need its own `<pair>`, and no scene has one.
6. **`mj_rayFlex` ignores a 2D flex's radius on its faces; the adapter
   corrects face hits** (found by E1, 2026-12-05; corrected under the
   orchestrator's ruling, under the user's approval of 2026-12-03, step
   3.341.B-E1F). MuJoCo casts a cloth shell's triangle faces at the
   mid-surface; only its vertex spheres and edge capsules carry the radius
   (thickness/2), although its contacts and its renderer use the radius
   surface. On the flat towel a vertical ray reads z = 0.002 at a face
   centroid and 0.004 on a vertex or edge; from the OAK-D's height the
   2 mm reads about 1 cm far at grazing angles, and E1 FAILED (depth
   0.9882 against 0.99, H5's towel at 0.0 m; the record at 02e18cb1f).
   An oblique ray also meets an edge capsule's or vertex sphere's side below
   the flat top (up to 7.7 mm far at E1's angles, found by the review), so
   `cast_rays` takes the nearer of `mj_rayFlex`'s hit and the first
   crossing, inside its face, of a face's plane offset by the radius on the
   ray's side: the shell's true surface (spheres, capsules and the two
   offset faces). Cables, the balled sock (1D and 3D flexes) and every geom
   are left alone (`_face_lift`; `tests/test_engine_reeval_mujoco_rays.py`:
   vertical rays at a face centroid and a vertex, 400 oblique rays at
   11-23 degrees within 0.1 mm of the top, the floor unchanged). **R1 reports MuJoCo as
   needing this correction, not as clean.**

7. **Rigid contact cannot stay under a quarter of a 0.5 mm feature**
   (found by a recorded run, H7 at e5a3e4db7, 2026-12-05; recorded under the
   orchestrator's ruling, under the user's approval of 2026-12-03). At
   solref 0.004 and solimp 0.9/0.95/0.001, a rigid wheel on H7's 0.5 mm sheet
   sinks up to 0.29 mm. H12's limit there is 0.125 mm at rest and 0.25 mm in
   impacts, so 40/40 resting runs and 102/122 moving runs fail. R1 changes no
   setting mid-round; a stiffer thin-body setting is an R2 candidate.

8. **A locked-wheel stop springs back** (found by a recorded run, H0 at
   e5a3e4db7, 2026-12-06; traced by `h0_probe.py` under the orchestrator's
   ruling, under the user's approval of 2026-12-03). The friction rows are
   soft constraints (limit 3), so a braking wheel's contact stores tangential
   energy and returns it once the rover stops. At 0.5 m/s on mu 1.0 the CoM
   goes 0.93-0.99 of v^2/2 mu g, then is thrown back 5.8-6.6 mm at up to
   0.34 v0 on compliant points (2.5 mm on rigid). Friction stays inside the
   cone on every step (|F_t|/(mu F_n) <= 1.0000) and the whole rover obeys
   Newton exactly (the contacts' impulse is m v0 horizontally and m g T
   vertically). The wheels lock within about 10 ms of the cut, and the
   summed normal force peaks at 2.0-2.3 mg on compliant points and 8.3 mg on
   rigid ones, so the deceleration is front-loaded. H0's judge, the
   chassis' net travel against v^2/2 mu g, reads both effects as a stop
   shorter than friction allows (`probes/h0-probe-default.json`; the
   section's file has the numbers).

## Revision

**F1's one revision, written 2026-12-05 before any recorded run it affects**
(the orchestrator approved it, session_01JbXvZr3C6AbKQnxiwzcVT9, under the
user's approval of 2026-12-03, after amendment 12 put
`rover.wheel.motor_armature` = 9e-4 kg m^2 on every driven wheel, dev
a56eef748). The only recorded run before it, the rigid pivot narrowing at
1 ms, is VOID under F2 (3.341's section file). One change set:

1. **`timestep` 1 ms -> 0.1 ms**, in every scene. *Modeling*, "Actuator gains
   and force limits": while `forcerange` is saturated the actuator "adds no
   implicit damping ... give such joints some armature and passive joint
   damping ..., or use a smaller timestep". MuJoCo clamps a servo's force
   after its implicit velocity term, so a saturated wheel is explicit under
   every integrator; with the shared armature on dev, the 1 ms re-probe still
   chattered at kv 10 and 50 (open-loop pivot, friction 0.7, outer4:
   kv 10 tau 0.5 690 sign flips, 89 % of steps at the limit; kv 50 tau 0.5
   765, 96 %; kv 10 and 50 at tau 2, 44-48 flips, wheels to 3.0 rad/s
   against 2.5 commanded; kv 1 clean). That residual is MuJoCo's own, not
   the harness's. A servo is clean only for h < (I_wheel + armature) / kv:
   at P's largest kv (50 N m s/rad), 2.1e-5 s for the lightest driven wheel
   under outer4 ((1.71e-4 + 9e-4) / 50) and 1.88e-5 s under all6 (the middle
   wheels, (4e-5 + 9e-4) / 50). 0.1 ms is above that margin; it is the step
   the probes found clean at every kv and torque limit in P but one:
   **known error at kv 50, tau 0.5** (a +-0.04 rad/s residual chatter; the
   open-loop pivot 0.390 against 0.406 at a clean 20 us, -0.016). A clean
   20 us step was not taken: F1 asks for the best documented settings, and
   the documented remedy at a cost E4 can judge is the smaller step
   (the orchestrator).
2. **No friction-cone change.** `impratio` 100 and `noslip_iterations` 2 left
   the pivot unchanged (all6 0.469-0.472, outer4 0.448-0.451 at 0.1 ms); the
   all-six shortfall is the six coplanar wheels' load split, not friction
   (3.341's section file).
3. **Cloth and cable resolutions re-selected by the same common rule at the
   new step** (section 5's rule and ladders unchanged: the finest step whose
   untimed RTF for the piece alone is >= 0.1, at or under the bounds, down to
   the piece's thickness or diameter). A tenfold step costs about tenfold in
   RTF, so the 1 ms selections no longer meet the rule; the values measured
   at 0.1 ms replace section 5's table below. **Re-selection approved by the
   orchestrator, 2026-12-05, as the unchanged section 5 rule applied at the
   revised step** (session_01JbXvZpVWKmZxHBU6iQYQYh, under the user's
   approval of 2026-12-03); the coarser towel and flat sock are a fidelity
   cost of 0.1 ms, which E4 and the results carry.
4. **Re-checks before any recorded run, at 0.1 ms:** the tyre and soft-layer
   calibrations re-bisected (the cache's settings digest makes it so), and
   amendments 8 and 10 re-checked (slopes, drop peaks), recorded below.

Unchanged: everything else on this page (integrators, cones, solver,
solref and solimp, the servo, compliance mapping and damping ratio 0.3,
materials, rays, sensors).

### The revision's measurements (filled before any recorded run)

All probes, none recorded runs; the adapter at `DT = 0.0001` with the shared
armature on the driven joints.

* **Resolutions at 0.1 ms** (section 5's rule and ladders; the Rover driving
  into the piece at 0.2 m/s for 3 s; untimed RTF):

  | Piece | Ladder probed: step, RTF | **Used at 0.1 ms** (was at 1 ms) |
  |---|---|---|
  | Towel | 50 mm 0.271; 40 mm 0.142; 30 mm 0.081 | **40 mm** (was 20 mm) |
  | Flat sock | 30 mm 0.87; 25 mm 0.59; 20 mm 0.33; 15 mm 0.207; 10 mm 0.082 | **15 mm** (was 7.5 mm) |
  | Balled sock | 10 / 7.5 / 5 mm: 2.75 / 2.40 / 2.08 | **5 mm** (the floor; unchanged) |
  | Cord | 20 mm 0.31; 15 mm 0.24; 10 mm 0.162 | **10 mm** (the floor; unchanged) |
  | Charger | 15 mm 0.33; 10 mm 0.20; 7.5 mm 0.14; 5 mm 0.106 | **5 mm** (the floor; unchanged) |

* **Compliance re-checked at 0.1 ms** (tau re-bisected; amendment 8's
  slopes and amendment 10's drop, the harness's `check_compliance` and
  `check_drop` [] at all 12):

  | Mass, compliance | com_x | tau | Sink | Slopes 1x / 4x vs k | Drop first peak (bracket) | Implied zeta |
  |---|---|---|---|---|---|---|
  | 3.9 kg, 1.5 mm | 0 / +-0.02 | 0.1365 / 0.1383 s | 1.503 / 1.512 mm | -0.5 / -0.5 %; -1.1 / -0.9 % | 10.11 (4.20-15.91) / 11.12 (4.96-18.87) mm | 0.22 / 0.28 |
  | 3.9 kg, 3 mm | 0 / +-0.02 | 0.1912 / 0.1964 s | 2.941 / 3.038 mm | +1.9 / +1.9 %; -1.4 / -1.1 % | 14.63 (6.18-23.67) / 16.44 (7.35-28.28) mm | 0.24 / 0.29 |
  | 4.4 kg, 1.5 mm | 0 / +-0.02 | 0.1346 s | 1.503 / 1.473 mm | -0.5 / -0.5 %; +1.6 / +1.7 % | 10.08 / 10.93 mm | 0.22 / 0.30 |
  | 4.4 kg, 3 mm | 0 / +-0.02 | 0.1912 s | 3.020 / 2.958 mm | -0.8 / -0.8 %; +1.3 / +1.6 % | 14.81 / 16.16 mm | 0.23 / 0.30 |

* **The servo at 0.1 ms** (the open-loop pivot, friction 0.7, outer4; the
  armature emulated at 9e-4 before the key landed, the same model):
  kv 1 tau 2 0.321, clean; kv 10 tau 0.5 0.382 and tau 2 0.426, clean;
  kv 50 tau 2 0.451, clean; **kv 50 tau 0.5 0.390, the known error**
  (+-0.04 rad/s residual; 0.406 at 20 us).
* `check_adapter` [] at the nominal point (its compliance checks included).
