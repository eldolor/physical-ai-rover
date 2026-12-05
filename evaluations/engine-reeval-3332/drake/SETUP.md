# Drake: install and smoke (3.332.R1I, 2026-12-04)

`bash evaluations/engine-reeval-3332/setup.sh drake`, then
`.engines/venv-drake/bin/python evaluations/engine-reeval-3332/smoke.py drake`.

| | |
|---|---|
| Version | drake 1.58.0 (PyPI) |
| Install | 10 s; venv 348 MB |
| Needs | the apt Mesa EGL packages (`libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libgbm1`): without them `MakeRenderEngineVtk` fails with "could not initialize EGL by loading libEGL.so.1" in a fresh container (found by the R1 Drake builder; R1I's first test ran after the packages were in, and wrongly recorded none needed). `setup.sh drake` installs them. The DejaVu fonts only for the clips |
| Smoke | `rover-cad-sim/drake/ugv_rover_drake.urdf` plus the same measured collision shapes as `build_rover.py` (copied into smoke.py, since `animate_drake.py` runs at import), SAP, point contact, flat half-space, 0.2 m/s, 2 s: x 0.397 m; mass as loaded 4.017 kg; dt 1 ms; stepping 0.43 s wall, **real-time factor 3.5-4.7** (rendering not in the loop); whole script 1.1-1.7 s |
| Frame | `smoke.png`, 640x480, VTK: the Rover on a brown floor under a pale sky; read, shows the Rover |
| Note | Drake prints "Rigid half spaces are not currently supported for deformable contact" at build: a warning about a feature the smoke does not use |
| Blocker | none |
