# MuJoCo: install and smoke (3.332.R1I, 2026-12-04)

`bash evaluations/engine-reeval-3332/setup.sh mujoco`, then
`.engines/venv-mujoco/bin/python evaluations/engine-reeval-3332/smoke.py mujoco`.

| | |
|---|---|
| Version | mujoco 4.1.0 (PyPI) |
| Install | 8 s (apt EGL packages already in; they add about 8 s on a fresh container); venv 161 MB |
| Needs | apt `libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libgbm1` (`apt-get update` first), `MUJOCO_GL=egl` (smoke.py sets it) |
| Smoke | CAD Rover from `build_rover.rover_spec()` on a flat plane, 0.2 m/s, 2 s: x 0.397 m; mass as loaded 4.017 kg (the model's 4.02 kg: 3.92 CAD plus 0.05 kg per free middle wheel); dt 1 ms; stepping 0.027 s wall, **real-time factor 73-75**; whole script 1.6 s |
| Frame | `smoke.png`, 640x480: the Rover on a wood-coloured floor, tracking camera; read, shows the Rover |
| Blocker | none |
