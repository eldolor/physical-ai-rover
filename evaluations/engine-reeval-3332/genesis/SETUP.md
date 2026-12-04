# Genesis: install and smoke (3.332.R1I, 2026-12-04)

`bash evaluations/engine-reeval-3332/setup.sh genesis`, then
`.engines/venv-genesis/bin/python evaluations/engine-reeval-3332/smoke.py genesis`.

| | |
|---|---|
| Version | genesis-world 1.5.0, torch 2.15.0+cu132 (PyPI; `download.pytorch.org` is blocked, so the CPU-only wheel index is not available and PyPI's CUDA build comes down) |
| Install | 127 s (torch 2.15.0, run beside the MuJoCo and Drake installs); venv **7.3 GB** |
| Needs | the apt EGL packages (without them `Scene.build()` fails on `libEGL.so.1`), `PYOPENGL_PLATFORM=egl` (smoke.py sets it) |
| Smoke | `ugv_rover_local.urdf` with absolute mesh paths (smoke.py writes a copy under `.engines/`; Genesis does not read the `meshdir` compiler block), `gs.cpu`, Rasterizer, dt 1 ms, 0.2 m/s, 2 s: x 0.360 m (MuJoCo and Drake 0.397); mass as loaded 3.917 kg (the CAD URDF has no middle wheels; MuJoCo and Drake add them); stepping 1.5 s wall, **real-time factor 1.2-1.3**; whole script 38 s, nearly all of it the first run's kernel compile |
| Frame | `smoke.png`, 640x480: the Rover on a checkered plane; read, shows the Rover. Its collision shapes are the URDF's meshes (convex), not the measured boxes, so the model is not the same Rover as MuJoCo's and Drake's yet: R1's adapter has to supply that |
| Blocker | none for the install; warnings from the `quadrants` backend (`qd.loop_config` and a Python 3.15 deprecation) are noise |
