# The Waveshare UGV Rover from its CAD, in MuJoCo and Drake (2026-12-04)

*Exploratory work, not a plan step: no criterion is judged here and nothing
ships. 3.329 (the engine bake-off) is held by another session; this folder
does not edit it. It exists so the model, the scripts and the hurdle-criteria
draft are kept, at the user's request (2026-12-04).*

## What is here

| File | What |
|---|---|
| `build_rover.py` | The Rover as a MuJoCo model (MuJoCo 4.1), from Waveshare's URDF and meshes, plus a room (6 mm rug, balance board, walls) |
| `animate_mujoco.py` | The scripted run rendered to MP4 (`STALL=1`: the rug where the reverse climbs onto it) |
| `check.py` | Settle, drive and pivot checks of the model |
| `drake/animate_drake.py` | The same Rover, collision shapes (less the pan-tilt head's) and script in Drake (SAP, hydroelastic tyres) |
| `ugv_rover_local.urdf`, `drake/ugv_rover_drake.urdf` | Waveshare's `ugv_rover.urdf` with local mesh paths (and a MuJoCo compiler block / no mesh colliders) |
| `meshes/`, `drake/meshes/` | Waveshare's STL meshes, unchanged, and the same as OBJ for Drake |
| `stills/` | Frames from the three clips |
| `DRAFT-hurdle-criteria.md` | v4 of the hurdle criteria (sensor fusion, bumps, recovery, glare, battery); a draft for the user to accept or change, unfiled |

The meshes and URDF are from `waveshareteam/ugv_ws` at `2680d2d`, licensed
Apache-2.0 (`NOTICE`, `meshes/LICENSE-ugv_ws`; 3.27 records the repo as BSD, but its
LICENSE file is Apache-2.0). The videos are not committed (11 MB); the
scripts regenerate them.

## Run

```bash
python -m venv .venv-sim && .venv-sim/bin/pip install mujoco pillow numpy drake trimesh
MUJOCO_GL=egl .venv-sim/bin/python evaluations/rover-cad-sim/animate_mujoco.py      # out/mujoco_rover.mp4
STALL=1 MUJOCO_GL=egl .venv-sim/bin/python evaluations/rover-cad-sim/animate_mujoco.py
.venv-sim/bin/python evaluations/rover-cad-sim/drake/animate_drake.py               # out/drake_rover.mp4
```

Needs `ffmpeg` and the DejaVu fonts. EGL rendering works in a cloud
container; OSMesa did not.

## The dimensions, measured from the CAD

* Shell 245 x 230 x 121 mm. Total mass 3.92 kg in the CAD (chassis 2.78 kg,
  each outer wheel 0.207 kg); the models weigh 4.02 kg, because each free
  middle wheel adds 0.05 kg the CAD chassis already holds (kept so the clips
  reproduce).
* Six wheels, 80 mm diameter, 42.5 mm wide, at x 0 and +/-85.5 mm, y
  +/-87.26 mm (track 174.5 mm). The outer four are driven; the middle pair,
  fused into the chassis mesh in the CAD, spins free in the model.
* Belly 23.4 mm off the floor under the centre, 37.6 mm at the sloped nose
  and tail. Deck top 120 mm. Shell underside above the wheels 80 mm.
* Lidar at (39.8 mm, 0, 120 mm). OAK-D at x 65.3 mm, 102 mm up. Pan-tilt
  camera about 210 mm up; tilt -30 to +90 degrees.
* Looks: the meshes. Collisions: boxes and cylinders measured from them.
  Motor gain and torque, friction, tyre and rug softness are
  `[PLACEHOLDER]`s.

## What it showed

* **MuJoCo, rug before the stop:** the whole script runs: across the rug,
  stop 18 cm short of the board, look to each side with the pan-tilt camera (pan
  +/-90 degrees: sideways, not astern), reverse
  0.30 m, turn 90 degrees closed loop, drive on. Forward at 0.2 m/s it
  covers 0.393 m in 2 s. An open-loop pivot turns 33 of 131 degrees asked
  (skid-steer scrub, placeholder values).
* **The seesaw at a 6 mm edge, in both engines.** MuJoCo stalls reversing
  onto the rug; Drake stalls going forward onto it (point contact, then
  hydroelastic tyres at 0.5-5 MPa, then a compliant rug: all stall). Each
  time the model rests on its free middle wheels and the driven wheels
  spin unloaded. The CAD puts all six wheel bottoms within 0.1 mm of one
  plane and the centre of mass 0.5 mm behind the middle axle, so a rigid
  model balances there.
* **The real Rover crossed a mat lip 7 of 7** (3.230, at 0.3 m/s), so the
  model lacks something: tyre or rug compliance, the mass of the Jetson
  and cameras moving the centre of mass, or speed. Until that is measured,
  edge and rug crossings in either engine are not evidence. Measure on the
  Rover: the weight on each axle with the Jetson fitted, and a reverse onto
  a rug.

## Not done

Genesis (needs PyTorch) and Chrono (needs conda) were not built. Product
photos were not used: `waveshare.com` is blocked from the cloud container;
the dimensions come from the CAD alone.
