# R1's adapter contract (3.332.R1; harness 3.338.A, frozen)

Each engine is one file, `evaluations/engine-reeval-3332/<engine>/adapter_<engine>.py`,
defining `class Sim`. `protocol.py` (3.338.B) and the sensor layer drive every
engine through this API and nothing else, so each is judged on exactly the
procedure the others are. Build everything from `params.json` through
`common.py` and `scenes.py`; **never put a number in an adapter that
`params.json` holds** (F4). The bars are 3.332's
(`docs/plans/ros-alignment/3.332-engine-reeval.md`); this file only says how
an engine is plugged in.

**Frozen** means: these signatures, `params.json`'s keys and units, the scene
geometry `scenes.py` builds and `schema.json` change only through the harness
section (3.338), by amendment, and every builder is told. `params.json`'s
values listed under `_placeholder` are `[PLACEHOLDER]`s and may be replaced
when the Rover measures them.

Check an adapter at any time, in the engine's own venv:

```bash
cd evaluations/engine-reeval-3332
.engines/venv-drake/bin/python -c "import sys; sys.path[:0] = ['harness', 'drake']
import common, scenes, adapter_drake
P = common.params(); pt = common.nominal_point(P)
for n in scenes.SCENES:
    for c in scenes.cases(n, P):
        print(n, c, common.check_adapter(adapter_drake.Sim, P, scenes.build(n, P, pt, c)))"
```

`[]` on every line means the calls exist and answer in the right shapes
(`harness/fake_adapter.py` is the worked example; it passes on every scene).
It says nothing about whether the physics is right: the protocol judges that.

## The class

```python
class Sim:
    ENGINE: str               # "mujoco" | "drake" | "genesis" | "chrono"
    VARIANTS: tuple[str, ...] # F1's contact models, each a separate recorded run:
                              #   drake ("point", "hydroelastic"); chrono ("nsc", "smc");
                              #   mujoco, genesis ("default",)
    COMPLIANT: bool           # has a documented compliant contact (P's compliance axis);
                              #   False: the grid runs "rigid" only (3.332, P)
    CAN_RENDER: bool          # render() works on the container's CPU
    CAN_DEPTH: bool           # depth_image() is native (else the sensor layer casts rays)
    COMPLIANT_VARIANTS: tuple # optional: the variants that carry P's compliance axis (default
                              #   every variant); the others run "rigid" only and raise
                              #   ValueError for a compliant point (Drake: ("point",))
    NOT_COMPLIANT_WHY: dict   # optional: {variant: why it runs rigid only}, into each record's notes
    RAYS: str                 # how cast_rays is served: "cast" (a ray-cast query) or
                              #   "rendered_depth" (the engine's depth and label render,
                              #   e.g. Drake, which has no ray-cast query); same returns either way
    dt: float                 # s: the engine's own documented stable step (SETTINGS.md cites it)
    time: float               # s: sim time since construction

    def __init__(self, P: dict, scene: scenes.Scene, point: dict, *,
                 variant: str, pose=(x, y, yaw), seed: int = 0, render: bool = False): ...
    def set_wheels(self, w_left: float, w_right: float) -> None: ...
    def step(self, n: int = 1) -> None: ...
    def chassis(self) -> dict: ...
    def wheels(self) -> dict: ...
    def imu(self) -> dict: ...
    def contacts(self) -> list[dict]: ...
    def max_penetration(self) -> float: ...
    def body(self, name: str) -> dict: ...
    def points(self, name: str) -> "ndarray (N, 3)": ...
    def deform_info(self, name: str) -> dict: ...      # cloth/cable: {"model", "resolution"}
    def contact_slopes(self) -> dict: ...              # compliant points: {"1x", "4x"} N/m
    def drop_peak(self) -> dict: ...                   # compliant points: {"p", "wheel", "peak_t", "settle_t"}
    def cast_rays(self, origins, dirs, max_range: float, include_self: bool = False
                  ) -> tuple["dist (N,)", "body (N,)", "material (N,)"]: ...
    def depth_image(self, pos, rot, hfov_deg, width, height, near, far) -> "HxW float32": ...  # CAN_DEPTH only
    def render(self, cam: dict) -> "HxWx3 uint8": ...                                       # CAN_RENDER only
    def state_bytes(self) -> bytes: ...
    def settings(self) -> dict: ...
    def close(self) -> None: ...
    def save_extra(self, outdir, tag) -> dict: ...   # optional (e.g. Drake's Meshcat HTML)
```

### Construction

* `scene` is `scenes.build(name, P, point, case, seed)`: build exactly its
  bodies (below). `point` is one point of P, a dict with every key of
  `common.P_AXES` (`mass` kg, `com_x` m, `driven` "outer4"|"all6", `kv`
  N m s/rad, `tau_max` N m, `floor_friction`, `carpet_friction`,
  `board_mass` kg, `board_friction`, `compliance` "rigid"|"compliant_1.5mm"|"compliant_3mm"). The
  friction and board axes are already resolved into the scene's materials and
  masses; the adapter reads `mass`, `com_x`, `driven`, `kv`, `tau_max` and
  `compliance` itself.
* `pose` is the chassis' (x, y, yaw) at the start, standing on its wheels on
  the surface at `scene.start_z` (no drop): the protocol passes
  `common.seed_pose(seed, *scene.start)`.
* `seed` seeds anything random in the engine (none should be). `render`
  prepares the renderer; a Sim built without it may refuse `render()`.
* An unknown `variant` raises `ValueError`.

### The Rover (the CAD Rover, F4's departure)

Seven bodies in every engine:
* **The chassis:** one rigid body holding everything but the wheels; the
  pan-tilt is welded to it (E1b moves only the sensor layer's camera, which
  needs no joint). Its mass, centre of mass and inertia are
  `common.mass_model(P, point)["chassis"]` (the whole Rover then weighs
  `point["mass"]` with its centre of mass `point["com_x"]` ahead of the middle
  axle). Collision: exactly `P["rover"]["collision"]`'s shapes, in the body
  frame, named by their `name` (`belly`, `deck`, `nose`, `tail`, `shell_l`,
  `shell_r`, `lidar`, `pt_column`, `pt_head`); `rover.top_plate` names the
  deck. The URDF's mesh colliders are dropped, as `build_rover.py` does.
  Visuals: the URDF's meshes (`rover.urdf`, `rover.meshes`), unchanged.
* **Six wheels** `L0 L1 L2 R0 R1 R2` (L = +y, 0 = the front axle) at
  `common.wheel_positions(P)`, cylinders `rover.wheel.radius` by `width`, on
  revolute joints about the body's y axis, masses and inertias from
  `mass_model(...)["wheels"]`. A driven wheel's joint also carries
  `armature` (amendment 12: `rover.wheel.motor_armature`, 9e-4 kg m^2, the
  motor's reflected inertia; 0 on an undriven wheel): MuJoCo, the joint's
  `armature`; Drake, the rotor inertia x gear ratio^2 (or the joint's
  reflected inertia); Genesis, the dof's armature; Chrono, its equivalent.
  Record in SETTINGS.md the margin h < (I_wheel + armature) / kv at P's
  largest kv, 50 N m s/rad, taken at the lightest driven wheel: 2.1e-5 s
  under outer4 ((1.71e-4 + 9e-4) / 50), 1.88e-5 s under all6 (the middle
  wheels, (4e-5 + 9e-4) / 50); for an explicit servo (an implicit one says
  so). The chassis does not collide with its own wheels.
* **The body frame:** x ahead, y left, z up; origin on the plane of the six
  wheel bottoms under the middle axle (so `chassis()["z"]` is about
  `scene.start_z` at rest). This is not the URDF's `base_footprint`, which
  sits 1.2 mm higher: offset the meshes accordingly.
* **The motor (F2):** each wheel in `common.driven_wheels(point)` is a
  **native velocity servo** the engine integrates inside its own step (an
  actuator or a motor joint), built with gain `point["kv"]` (N m per rad/s)
  and torque limit `point["tau_max"]` (N m) at construction. No torque is
  computed in Python between steps. `set_wheels(w_left, w_right)` sets the
  servo targets (rad/s) of every driven wheel on that side. The other wheels
  spin free on their joints with damping `rover.wheel.free_damping`. A step
  that must shrink because of how the servo is applied is a harness defect:
  record it in SETTINGS.md and report it; it is fixed, not scored.
* **Compliance** (3.332's "Edge and tyre compliance" row, with amendment 1
  in 3.338's file): three values, the same in every engine (F4). "rigid" is
  the engine's rigid contact. "compliant_1.5mm" and "compliant_3mm" make
  every WHEEL-to-scene and wheel-to-floor contact deflect (3.351 J2: the
  chassis' collision shapes keep the engine's rigid contact on every point;
  the tyre is the Rover's only compliance, and the judge takes a chassis
  contact's raw depth). Every engine's adapter does so and declares the
  class attribute `RIGID_CHASSIS = True`; `check_adapter` refuses a
  compliant adapter without it, so Drake's, Chrono's and Genesis's adapters
  follow and re-pass it when next run. The judge keeps amendment 9's
  residual for the chassis of a record made without it (R1's), so such a
  record is not judged rigid while its chassis was compliant)
  `common.static_deflection(P, point)` (1.5 or 3 mm) statically under the
  Rover's own weight at the point's mass. **Mapping it is the adapter's
  duty:** derive the engine's stiffness parameter (a penalty stiffness, a
  hydroelastic modulus, solref's time constant, ...) so the Rover at rest on
  flat floor at this point sinks that much (its chassis z against the rigid
  run's), measure it, cache the mapping with `common.cal_load`/`cal_save` as
  for the soft layers, set `self.static_deflection` to the measured sink (m;
  0.0 on a rigid run), and record the parameter, its value and the measured
  deflection in SETTINGS.md with the engine's document cited. An engine with
  no compliant contact sets `COMPLIANT = False` and runs rigid only.
* **What "compliant" means** (amendment 8): a LINEAR contact of stiffness
  `common.contact_k(P, point)` = a wheel's weight share (m g / 6) over the
  point's static deflection, the harness's number, never the engine's own,
  statically and dynamically. `contact_slopes()` returns the adapter's
  measured quasi-static slope dF/dx of one wheel's floor contact at 1x and
  4x that share, `{"1x": N/m, "4x": N/m}`; each must lie within +/-15 % of k
  (`common.check_compliance`; stiffer approaches rigid and defeats P's
  purpose). `check_adapter` checks it when `COMPLIANT`; the pivot narrowing
  drops a compliant point that misses it, and records both slopes. A
  vertical natural frequency against sqrt(g / deflection) is a cross-check
  only (unreadable if overdamped). Default soft contacts can match the sag
  at a fraction of the spring's dynamic stiffness (MuJoCo's default solimp:
  about 10 %, an 88.7 mm H9 drop): set the model so both slopes hold.
* **The compliant contact's dynamics** (amendment 10): dynamically too, a
  linear spring-damper of the harness's k, damping ratio zeta anywhere in
  [0, 1]. `drop_peak()` drops the Rover level from a
  `compliance_check.drop_gap` (5 cm) wheel-to-floor gap onto a flat floor at
  this point's mass and com_x, in its own model, and returns
  `{"p": m, "wheel": name, "peak_t": s, "settle_t": s}`: the deepest single
  wheel contact's FIRST peak depth, the wheel, and the times of the peak and
  of settling (unscored). Sample finely enough to catch the peak.
  `common.check_drop` requires p in [0.85 p_crit, 1.15 p_undamped] for that
  wheel (d_s its own share over k: `common.wheel_shares`; p_undamped = d_s +
  sqrt(d_s^2 + 2 d_s h); p_crit the harness's integral at zeta = 1); it runs
  in `check_adapter` and the pivot narrowing beside the slopes, and records
  p, both ends and the implied zeta. Set ONE damping value for both
  compliances, so the drop peaks near the bracket's middle (about 10 mm at
  1.5 mm, 15 mm at 3 mm, com_x 0): damping is then not a hidden
  cross-engine difference; the gate is still the bracket. An engine that
  cannot reach the bracket runs rigid only.
* **H12's depth on a compliant run** (amendment 9, replacing amendment 1's
  "beyond the static deflection", which a tyre pushed into an edge at motor
  torque, carrying about 4x its share, fails by construction): per contact
  the residual max(0, depth - F_n / k), k the harness's, computed by the
  protocol from `contacts()`' total depth and normal force; H12's limits
  apply to the residual; and in quasi-static samples the contacts' vertical
  forces must carry m (g + a_z) within 10 %, or the run fails H12, so an
  inflated F_n cannot explain depth away. Rigid runs: the total depth.
  Records carry each body's worst contact's depth, F_n, k and residual, and
  `max_depth_beyond_mm` (the largest judged depth).
* **The push bound** (amendment 11): stalled and level against a static
  obstacle, the vector sum of the horizontal F_n * normal on that obstacle
  must stay within 1.1 n_driven tau_max / r + m |a_h| (the point's tau_max,
  the harness's r). One failing sample fails H12; a run with no evaluable
  sample for this bound (having touched a static obstacle) or for the
  vertical balance is H12 "unverified", never a pass. An adapter that reports
  a pair wrench reports its normal component and centroid normal.

### The scene (`scenes.Scene`)

z up; the base floor is the plane z = 0 with `scene.floor`'s material,
infinite or at least 20 m square. Every scene body is a `scenes.Body`; its
`shapes` (box `size` = full extents; cylinder and capsule `(radius,
length)` along their local z; sphere `(radius,)`; convex `vertices`, a hull)
are placed by `shape.pos`/`shape.quat` in the body frame, the body by
`body.pos`/`body.quat` (w, x, y, z) in the world.

| `body.kind` | Build it as |
|---|---|
| `static` | fixed geometry |
| `free` | a free rigid body of `body.mass`, its centre of mass the solid's (uniform density over its shapes), starting at rest |
| `kinematic` | a body moved by the engine to `scenes.kinematic_pose(body, sim.time)` (pose and velocity) every step, at infinite mass for contact; it pushes the Rover (H10) |
| `soft` | a compliant layer (H2's shag, the cushion): the engine's own documented compliant-contact model, calibrated so the Rover at rest on it sinks `body.soft["sink_mm"]` (within 30 %), damping ratio `soft["damping_ratio"]` where the model takes one. Cache the calibration with `common.cal_load`/`cal_save` (keyed by the point and variant) under `R1/results/<engine>/calib-<variant>.json`; set `self.calibrated_sink_mm` to the measured value |
| `cloth` | F3: the engine's native cloth, or a documented approximation (a grid of particles or capsules), of `body.mass`; `deform["form"]` is "sheet" (the box shape's extents, its thickness the box's z) or "ball" (a balled sock: the sphere); `deform`'s stiffnesses are `[PLACEHOLDER]`s. Its tile is the finest the engine can step, at or under `deform["max_resolution"]` (0.05 m; amendment 5) |
| `cable` | F3: native cable or a chain of capsules along `deform["path"]` (world points, sampled every `path_step`), diameter `deform["diameter"]`, total mass `body.mass`. Its segment is the finest the engine can step, at or under `deform["max_segment"]` (0.03 m; amendment 5) |

Record in SETTINGS.md which cloth and cable model was used (F3) and the
resolution actually stepped; `deform_info(name)` returns the same,
`{"model": str, "resolution": m}`, and every record carries it.

* **Patches** (`scene.patches`): flush regions of the floor (top at z = 0)
  with their own material, H7's spill. No step may be introduced: a box
  whose top is at z = 0 with the floor absent under it, or a per-contact
  friction where the engine has one; record which. **No seam either**
  (3.351 J3, carrying 3.338.D): a patch must not change the floor's
  geometry, only its friction. `common.check_seams` (in `check_adapter`'s
  default call, the one with no scene)
  drives the Rover across H7's spill with the patch's material set to the
  floor's and across the same floor with no patch, and requires the two
  to agree: the chassis' along-heading speed within 2 % of the run's speed
  at every 20 Hz sample, the deepest wheel-floor depth within 0.1 mm, and no
  wheel contact normal over 10 degrees off vertical. The two scenes are
  ordinary `scenes.build("H7", ...)` cases, `{"kind": "spill",
  "patch_as_floor": true}` and `{"kind": "spill", "no_patch": true}`; the
  adapter builds them as it builds any patch.
* **Friction:** the Rover's tyres against a surface use that surface's
  `material.friction` as the PAIR's coefficient (set the engine's combination
  rule so the pair gets exactly it); object against object
  `scenes.pair_friction(scene, a, b)`. Sliding friction; torsional and
  rolling the engine's documented defaults, recorded.
* **Materials** carry `gloss`, `dark`, `texture`, `rgba` and `emissive`
  (E7's tag per surface, E5's dark and glossy dropouts). Render with the
  colour; the tag must come back from `cast_rays`.
* **Lights** (`scene.lights`, G): positions and intensity, for the render and
  for the glare model (the sensor layer reads them from the scene, not the
  engine).
* `body.feature_m` is the feature height H12 judges a contact with that body
  against; `scene.edge_scene` marks H12's 1 mm cap (H1, H3, H8).

### The getters (all world frame unless stated; SI)

* `chassis()`: `x y z` (the body-frame origin), `roll pitch yaw` (rad,
  Z-Y-X), `quat` (w, x, y, z), `vx vy vz` (m/s), `wx wy wz` (rad/s, world).
* `wheels()`: `{name: {"angle", "speed", "torque", "normal", "driven"}}` for
  all six: joint angle (rad, unwrapped: the encoder), joint speed (rad/s),
  the servo's applied torque this step (N m; 0 on an undriven wheel), the
  total normal force on the wheel from every contact (N; H8's high-centring),
  and whether it is driven.
* `imu()`: `{"acc": (ax, ay, az), "gyro": (wx, wy, wz)}` in the BODY frame at
  `rover.imu.pos`: specific force (m/s^2; +g up at rest, so about (0, 0,
  9.81) parked) and angular rate (rad/s). From the solver's accelerations
  where the engine gives them, else a finite difference over one step;
  record which.
* `contacts()`: every contact touching the Rover now, each `{"a", "b",
  "a_part", "b_part", "pos", "normal", "depth", "force", "rigid"}`: `a` is
  `rover/<part>` (a collision name or a wheel name), `b` the other body
  (`floor`, a scene body's name, or `rover/<part>`), the parts their shape or
  piece names, `pos` (m), `normal` (unit, from b into a), `depth` (m,
  positive into the surfaces), `force` (N, the normal force), `rigid` (False
  for a contact with a `soft` body or a cloth, whose sinkage is not a
  penetration). H12's depths, E2's contacts (the board's edge on the top
  plate, the sofa on the camera) and E3's "contact forces that say why" are
  read from this.
* `max_penetration()`: the deepest `rigid` contact now (m), the Rover's or
  not.
* `body(name)`: a free or kinematic body's `x y z roll pitch yaw quat`.
* `points(name)`: a cloth's or cable's current points, (N, 3).
* `cast_rays(origins, dirs, max_range, include_self=False)`: (N, 3) origins
  and directions (any length) in the world; the ENGINE's own ray casting
  (E1: never `reference.py`, which is the answer key). An engine with no
  ray-cast query may serve it from its own rendered depth and label images
  (`RAYS = "rendered_depth"`; say how rays map to pixels in SETTINGS.md); it
  is judged by E1 exactly as a cast. Returns `dist` (N,)
  float (m, `inf` beyond `max_range` or no hit), `body` (N,) the hit body's
  name (`floor`, a scene body, or with `include_self` `rover/<part>`; `""`
  on a miss), and `material` (N,) its material name (`"rover"` for the Rover,
  `""` on a miss). Without `include_self` the Rover is transparent. A cloth
  or cable is hit at its current shape. Must work on the container's CPU.
* `depth_image(pos, rot, hfov_deg, width, height, near, far)`: optional
  native depth (m along the optical axis, `inf` outside near..far) from a
  camera at `pos` with `rot`'s columns its ahead, left, up axes
  (`common.sensor_pose`).
* `render(cam)`: off-screen RGB from `common.camera(P, scene.target)`
  (`pos`, `target`, `fovy_deg`, `width`, `height`); the Rover's meshes, every
  scene body distinct, the wheels showing their rotation.
* `state_bytes()`: the engine's full state, for H12's hash
  (`common.StateHasher`): identical across fresh processes for the same run.
* `settings()`: `{"engine", "variant", "dt", ...}`: every solver setting, so
  each record carries F1's settings.

## The sensor layer (another worker's: `harness/{sensors,reference,faults,glare,battery}.py`)

The engine supplies only the getters above. The sensor layer builds every
sensor on top of them; the protocol calls it by these names:

```python
rig = sensors.Rig(P, point, scene, faults=None, seed=0)   # one per run
rig.set_pan_tilt(pan, tilt)        # rad: the pan-tilt camera (E1b)
rig.on_step(sim)                   # after every sim.step(1): casts what is due at sim.time --
                                   #   the scan's points each at its own instant (450 rays at
                                   #   10 Hz, astern_occluded), depth at 15 fps and its floor
                                   #   band (robot/oakd_depth.py's _band), the camera stand-in,
                                   #   the IMU and wheels at 20 Hz
rig.read() -> dict                 # at decision time, with E5's faults and ages applied:
                                   #   snapshot()'s keys plus "imu" and "wheels", each reading
                                   #   with its "t" (the sim time it was cast or sampled)
rig.snapshot(sim) -> dict          # every sensor cast at sim's current instant: no timing,
                                   #   no faults (E1's static comparison):
                                   #   {"scan":   {"ranges": (450,) m, inf = none; "bodies": (450,)
                                   #               str; "astern_occluded": bool},
                                   #    "depth":  {"image": HxW m, inf = none; "bodies": HxW str},
                                   #    "band":   robot/oakd_depth.py's band reduction (a dict),
                                   #    "camera": {"objects": [{"name": body, "box": (u0, v0, u1,
                                   #               v1) px, "floor_point": (x, y) m | None,
                                   #               in the BODY frame from its origin}]}}
sensors.chassis_mask(sim, P, pan, tilt, hfov_deg) -> bool HxW   # E1b, from cast_rays(include_self)
reference.cast_rays(P, scene, chassis, origins, dirs, max_range, include_self=False)
                                   # the analytic answer key, same returns as Sim.cast_rays,
                                   #   against the scene as built (free bodies where they
                                   #   start) and the Rover at `chassis`. E1 compares
                                   #   rig.snapshot(sim) with rig.snapshot(<sim whose cast_rays is
                                   #   this>) at seeded static poses, before any step
reference.chassis_mask(P, pan, tilt, hfov_deg, width, height) -> bool HxW
faults.Faults(P, spec, seed)       # E5: spec {sensor: {fault: on}}; passed to Rig(faults=)
glare.bands(sim, P, scene, chassis, tilt) -> {"bands": [10 floats], "ring": int,
                                              "phantom_m": float | None}   # E7, in G
battery.Pack(P, seed, dip=None)    # E8: pack.on_step(sim) from wheels()' torque and speed;
                                   #   pack.v (V)
```

## What the protocol does with it (3.338.B)

`run_r1.py <engine> [--tests ...]` runs one engine and one test per
subprocess in that engine's venv (`common.engine_python`), records the load
before and after, and writes `R1/results/<engine>/<test>[-<variant>].json`
(`schema.json`); a failed process writes `.error.json` beside it, never over
a good result. Untimed: every timed number is the timed-runs worker's
(`timed.py`), one engine at a time (3.332).

**Amendment 13's run set** (3.338.F): `protocol.py <engine> subset` writes
`subset-<variant>.json` from the pivot record (commit it, with its sha256 in
3.338's log, before the first scene run); `run_r1.py <engine> --plan a13`
then runs the scenes and `hold` on that fixed set (tiers A-D; never `pivot`,
`--quick` or `--points`).

**Sharding one scene** (3.338.G), for a scene too long for one core: a
scene's run list under `--plan a13` is its units in one order (each
de-duplicated start, then H0's braking and park per point of Pi); shard i/n
runs the units k % n == i. Run the n shards as separate processes (same
commit, same subset), then merge:

    python3 run_r1.py <engine> --plan a13 --tests H3 --shard 0/8   # ... through 7/8
    # each writes R1/results/<engine>/H3-<variant>.s<i>of8.shard (not .json:
    # the page never reads a shard; a failed shard writes .s<i>of8.error.json)
    python3 protocol.py merge-shards --out R1/results/<engine>/H3-<variant>.json \
        R1/results/<engine>/H3-<variant>.s*of8.shard

`run_r1.py --shard` needs `--tests` naming scenes only. `merge-shards` needs
no engine, but needs the harness code and parameters the shards ran under
(it judges with this checkout's: `harness_source`, a hash of harness/*.py
and params.json; HEAD may have moved), writes only to
`<results>/<engine>/<test>-<variant>.json`, and removes the scene's stale
`.error.json` files (sharded or not) once it is whole. It refuses a missing,
duplicated, damaged or foreign shard (another commit, adapter source,
settings, parameters, plan, scene, variant, subset or pivot sha256, or n)
and a unit missing or run twice; then
judges the merged runs exactly as an unsharded run does: the record equals
the unsharded one but for `started_utc` (the earliest shard's), `wall_s`
(their sum) and one note naming the shards and their worst load. Parallel
shards share an engine's calibration cache safely: `common.cal_save`
re-reads the cache under a lock and applies only what that caller added,
changed or pruned since its `cal_load` (another writer's newer value wins),
through a per-process temporary file. Shard files are scratch: commit
the merged record, not the shards; a shard on disk fixes the subset as a
record does.

## Record per engine (`evaluations/engine-reeval-3332/<engine>/SETTINGS.md`, F1)

Written before the engine's first recorded run, the documentation cited:
* the version (from R1I's `SETUP.md`), `dt` and why;
* each variant's contact model and every solver setting; the compliant
  setting and its document;
* how the velocity servo is built (F2) and its rate;
* the soft-layer calibration (asked and measured sinkage);
* the cloth and cable models (F3); the patch method; the IMU method;
* what the ray cast hits (collision shapes, meshes) and whether depth and
  rendering work on the container's CPU;
* anything that could not be done as written, and what was done instead;
* the one allowed revision, if used, written before the run it affects.
