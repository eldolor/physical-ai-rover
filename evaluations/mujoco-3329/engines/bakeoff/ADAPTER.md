# The bake-off's adapter contract (3.329.A1)

Each engine is one file, `adapter_<engine>.py`, beside `protocol.py`,
defining `class Sim`. `protocol.py` runs every criterion through this API
and nothing else, so an engine is judged on exactly the procedure the others
are. Build everything from `params.json` through `common.py`; never put a
number in an adapter that `params.json` holds.

```python
class Sim:
    dt: float   # the physics step, s: the engine's own documented stable step

    def __init__(self, P, scene, *, friction, sink_mm=None, pose=(0.0, 0.0, 0.0),
                 render=False): ...
        # scene: "flat" | "lip" | "patch" | "board" | "walls"
        # friction: the Rover-floor friction for this run (sliding; the
        #   engine's own combination rule set so the PAIR's coefficient is this)
        # sink_mm: the patch's compliance, as the Rover's rest sinkage on it
        # pose: the chassis' (x, y, yaw) at the start, standing on its wheels
    def set_wheels(self, w_left, w_right): ...   # rad/s, all three wheels a side
    def step(self, n=1): ...                     # n physics steps
    def chassis(self) -> dict: ...               # x y z roll pitch yaw vx vy wz (world)
    def wheel_angle_sum(self) -> tuple: ...      # (left, right): each side's mean
                                                 #   DRIVEN wheel angle, rad, unwrapped
    def max_penetration(self) -> float: ...      # m, deepest RIGID contact now
                                                 #   (the patch's compliance excluded)
    def board(self) -> dict: ...                 # board scene: x y z roll pitch yaw,
                                                 #   deck_top_max_z (highest deck corner)
    def state_bytes(self) -> bytes: ...          # the full state, for K3's hash
    def scan(self, x, y, yaw, z, n, max_range): ...  # walls scene: n ranges, rays
                                                 #   from yaw counter-clockwise over a
                                                 #   full turn; inf past max_range
    def render(self, cam) -> "HxWx3 uint8": ...  # cam: pos, target, fovy_deg, width, height
    calibrated_sink_mm: float | None             # patch: the measured rest sinkage
    def save_extra(self, outdir, scene): ...     # optional: e.g. Drake's Meshcat HTML
```

**The world, the same in every engine** (`params.json`, `common.py`):
* z up, x the Rover's heading at yaw 0. Floor: a plane at z = 0, the run's
  `friction`.
* **The Rover:** a chassis box (`chassis`), its bottom `bottom_z` above the
  floor, mass `chassis.mass`; six wheel cylinders (`common.wheel_positions`,
  `wheel.radius`, `wheel.width`, `wheel.mass`), each on a revolute joint
  about the chassis' y axis; the chassis does not collide with its own
  wheels. Start: `pose`, wheels touching the floor (no drop).
* **Four driven wheels** (`wheel.driven_axles`: the front and rear axles);
  the middle pair spin freely on their joints. No suspension in A1.
* **The motor law, every physics step, every driven wheel:**
  `torque = clip(motor.kv * (w_cmd - w), -motor.tau_max, motor.tau_max)`.
  If an engine cannot apply it at every step, apply it as often as it can
  and record the rate.
* **lip:** a box from `lip.x0` to `x0 + length` in x, `width` wide centred
  on y = 0, `height` tall, hard (rigid) contact, the run's friction.
* **patch:** a compliant layer from `patch.x0`, `thickness` tall when
  unloaded, `length` by `width`, over the rigid floor; its compliance set by
  the engine's own documented compliant-contact model so the Rover at rest
  on it sinks `sink_mm` (calibrate; record the mapping and set
  `calibrated_sink_mm` to what was measured: within 30 % of the ask),
  damping ratio `patch.damping_ratio` where the model takes one.
* **board:** a free body: a deck box (`deck_length` x `deck_width` x
  `deck_thickness`) on the convex rocker from `common.board_arc_vertices`
  (`write_obj` writes it as a mesh), its near edge at `near_edge_x`, resting
  on the floor; mass `board.mass` (deck and rocker together, the centre of
  mass the solid's), friction `board.friction` with the floor; the Rover's
  friction against the board is the run's.
* **walls:** `common.walls()`'s boxes, `height` tall. The Rover need not
  exist in this scene; `scan` must use the ENGINE's own ray casting (not
  `common.scan_reference`, which is the answer key).
* **render:** the engine's own renderer, off-screen, at `cam`'s pose (a
  look-at camera, `fovy_deg` vertical). Floor, lip, patch, board and the
  Rover visibly distinct; the wheels must show their rotation (a spoke, a
  stripe or a checker).

**Record** (in `evaluations/mujoco-3329/engines/<engine>/SETUP.md`): the
version; dt and why (the doc that recommends it); the contact model and
every solver setting; the patch's calibration; anything the engine could not
do as written and what was done instead; the worker-hours to build (K7);
how its live viewer is started on a desktop and whether that was tried.
