# MuJoCo in the bake-off (3.329.A1)

Adapter: [`../bakeoff/adapter_mujoco.py`](../bakeoff/adapter_mujoco.py), the
reference the other three adapters mirror.

* **Version:** `mujoco` 4.1.0 (PyPI, binaries in `mujoco-core`), Python
  3.13, a scratch venv in the cloud container (A0's probe environment).
* **Step and integrator:** 2 ms (MuJoCo's default `timestep`) with
  `integrator="implicitfast"`, which the documentation recommends for most
  models (XML reference, `option/integrator`). Friction cone: the default
  (pyramidal), `impratio` 1. Every other solver setting is MuJoCo's default
  (Newton solver, 100 iterations, tolerance 1e-8).
* **The motor law:** a native `velocity` actuator on each driven joint,
  `kv` 1.0, `forcerange` +/-0.5 N m: force = kv (ctrl - qvel), clamped,
  inside every physics step (500 Hz), no Python per step. The middle wheels'
  joints have no actuator and spin freely.
* **Friction:** every Rover, floor and lip geom carries the run's friction;
  MuJoCo takes the pair's maximum (`solmix` irrelevant to friction). The
  board's geoms carry 0, so Rover-board is the run's. Board-floor and
  Rover-patch are explicit `<pair>`s, their dynamic contacts `<exclude>`d:
  a pair sets friction, `solref` and `solimp` for exactly that pair.
  * **A bug found while building, fixed before any measurement:** the first
    version set friction by geom `priority`; MuJoCo then takes every
    contact parameter from the higher-priority geom, the softness included,
    so the patch was as stiff as the floor (rest sinkage 0.0 mm at every
    asked compliance).
* **The patch:** a static box body; its pairs with the Rover's geoms use
  `solref = (timeconst, 0.7)` and the default `solimp` (0.9 0.95 0.001); the
  timeconst found by bisection (log scale) so the Rover at rest, 1 m onto
  the patch, sinks the asked depth against a 4 ms (2 dt) reference. Cached
  in `patch_calibration.json`:

  | asked (mm) | measured (mm) |
  |---|---|
  | 2 | 1.96 |
  | 5 | 5.02 |
  | 10 | 10.04 |
  | 15 | 14.98 |

* **Rigid penetration:** the deepest `-contact.dist` over contacts not
  involving the patch.
* **Ray casting (K6):** `mj_multiRay` from the scan origin, the walls in
  geom group 2 and only that group enabled.
* **Rendering (K8):** `mujoco.Renderer` off-screen over EGL (Mesa,
  software; `MUJOCO_GL=egl`); `osmesa` raised a ctypes error at teardown
  here and was not used. A free camera set from the shared pose (look-at,
  distance, azimuth, elevation); `fovy` 45 degrees in `<visual>`. A yellow
  stripe on each wheel and a red block on the chassis' nose show rotation
  and heading.
* **Checks while building (harness validation, not measurements):**
  * Stalled nose-first against a fixed wall at 0.7: each loaded driven
    wheel's floor friction 12.6 N on 18.0 N (0.70): Coulomb's limit.
  * Braking at 0.5 m/s, friction 0.3: 94 mm against Coulomb's 42.5 mm for
    all six wheels braked. Only the four driven wheels brake (the middle
    pair are free) and their load share and spin-down lengthen it; not a
    bug. With `cone="elliptic" impratio=100` it was 73 mm, and K5's board
    moved further (0.906 against 0.831 m in 4 s); the default is kept
    (amendment 4: each engine as its documentation sets it up), and this
    sensitivity is recorded.
* **Live viewer on the desktop:** `python -m mujoco.viewer` (or
  `mujoco.viewer.launch(model, data)` from the adapter's `Sim`): a window
  over OpenGL; the GTX 1660 SUPER is enough. Not tried here (no display).
* **K7, the cost to build:** `pip install mujoco` (one command, wheels for
  x86-64 and aarch64). Scenes and adapter: about 1.5 worker-hours, most of
  it the friction pairing above.
