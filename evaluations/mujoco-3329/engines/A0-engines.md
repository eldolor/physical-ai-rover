# 3.329.A0: the alternatives to MuJoCo (2026-12-03, a cloud session)

Desk research (a research agent's sourced survey, read and checked here) and
install probes in this container: scratch venvs and a micromamba
environment under the session scratchpad, Python 3.13 (Chrono 3.12),
nothing added to `requirements*.txt`, no spend. Gates as written in
`docs/plans/ros-alignment/3.329-mujoco-contact-body.md` amendment 1. A cell
without a source reads "unverified" (unv.).

## The probes (G3, run here)

| Engine | Command | Result here | aarch64 (wheel or build found) |
|---|---|---|---|
| MuJoCo 4.1.0 (2026-12-01) | `pip install mujoco` (binaries now in `mujoco-core`) | installed, `import mujoco` | yes (`mujoco-core`) |
| Drake 1.58.0 (2026-10-15) | `pip install drake` | installed, `MultibodyPlant` imports | yes (`cp312-abi3-manylinux_2_34_aarch64`, downloaded here) |
| Project Chrono (PyChrono) | `micromamba create -c projectchrono -c conda-forge pychrono` | installed, `pychrono` and `pychrono.vehicle` import | none found |
| Genesis 1.5.0 (2026-11-23) | `pip install torch genesis-world` | installed, `gs.init(backend=gs.cpu)` runs | yes (via `quadrants`) |
| Newton 1.8.0 (2026-11-11) | `pip install newton` | installed, Warp sees device `cpu` | yes (`warp-lang`) |
| PyBullet 3.2.7 (2025-01-30) | `pip install pybullet` | **no binary wheel for this Python** (source only) | none |
| Webots, Gazebo, Isaac Sim | not probed: they fail a gate below without it | -- | -- |

**A security note found by the probe:** the PyPI package named `pychrono` is
an unrelated timing library (`striatp/Pychrono`), not Project Chrono.
Chrono is installed only from the `projectchrono` conda channel.

## Gates

| Engine | G1 CPU only | G2 in process | G3 installs here | G4 licence | G5 release <= 12 months | Verdict |
|---|---|---|---|---|---|---|
| MuJoCo | yes [1] | yes [1] | yes (probe) | Apache-2.0 [1] | 2026-12-01 [1] | pass (the incumbent) |
| Project Chrono | physics yes; its lidar sensor needs an OptiX GPU [16] | yes, PyChrono [10] | yes (probe, conda) | BSD-3-Clause [10] | 10.0.0, 2026-03-27 [8] | **pass** |
| Drake | yes [18] | yes, pydrake [18] | yes (probe) | BSD-3-Clause (`pydrake/doc/drake/LICENSE.TXT`); the wheel also bundles the proprietary MOSEK and SNOPT solvers, which physics does not use (recorded) | 2026-10-15 [18] | **pass** (note on G4) |
| Genesis | yes, `gs.cpu` [24][25] | yes [24] | yes (probe) | Apache-2.0 [24] | 2026-11-23 [22] | **pass** |
| Newton | yes, some features GPU-only [28][29] | yes [28] | yes (probe) | Apache-2.0 [27] | 2026-11-11 [27] | pass |
| PyBullet | yes [36] | yes [36] | **no** (probe) | zlib [36] | **2025-01-30** [36] | fail (G3, G5) |
| Webots | unv. | **no**: a Python controller attaches to the running Webots program [33] | no pip [32] | Apache-2.0 [31] | R2027a [32] | fail (G2) |
| Gazebo (gz) | unv. | partial (a test fixture steps the server; transport topics) [40] | no pip [41] | Apache-2.0 [39] | Jetty 2025-09-30 [41]; patch dates unv. | fail (G2, G3; G5 unverified) |
| Isaac Sim | **no**: an RTX GPU [44] | -- | -- | proprietary [43] | 6.2.0.0, 2026-10-13 [43] | fail (G1, G4) |

## Ranked, for those that pass (recorded, no bar)

| | Vehicle model | Soft or compliant ground | Curved-base free body | Ray casting for a scan | Published CPU speed |
|---|---|---|---|---|---|
| MuJoCo | none shipped found | soft constraints per contact (`solref`, `solimp`) [5] | yes (any geom) | `mj_multiRay`, multi-ray rangefinder [4] | 1000+ FPS humanoid one CPU [6]; ~16k steps/s Go1 a thread [7] |
| Chrono | Chrono::Vehicle wheeled and tracked templates [12]; small wheeled robots [13]; no skid-steer template found | SCM (Bekker-Wong) and CRM (SPH) deformable soil [14][15]; CRM checked against real rover experiments [15] | yes | sensor lidar GPU only [16]; collision-system ray queries unv. | relative figures only [14] |
| Drake | unv. | hydroelastic compliant contact (pressure over a patch; slower than point contact) [20][21] | yes | unv. | unv. |
| Genesis | an MPM "sand wheel" demo only [24] | FEM, MPM, PBD / SPH [24] | yes | a lidar sensor example [24] | disputed [26]; CPU unv.; deterministic mode much slower [25] |
| Newton | unv. | VBD, XPBD, MPM (implicit MPM GPU only) [29] | yes | unv. | unv.; its CPU path to MuJoCo is MuJoCo's own C solver [30] |

No source found, for any engine, validating wheel slip, braking distance,
step climbing or carpet against a real robot at this scale; one legged-robot
study on carpet says friction "cannot be accurately replicated" in PyBullet
[38].

## Named for A1

1. **Project Chrono:** the only one built for wheels on deformable ground
   (vehicle templates, SCM and CRM terrain, CRM checked against a real
   rover). Risks for A1 to measure: its terrain models are for soil, not
   carpet pile; K6 needs a ray query from its collision system, since the
   sensor module's lidar wants a GPU; no aarch64 build (the Jetson is never
   required to run the sim).
2. **Drake:** hydroelastic contact spreads pressure over a patch, the best
   published fit for a wheel on a lip and the board rocking on its base;
   CPU-native on both architectures. Risks: speed (K1), no vehicle model,
   its ray API unverified (K6).
3. **Genesis:** Apache-2.0, CPU backend, soft materials (FEM, MPM) and a
   lidar sensor. Risks: determinism costs speed by its own docs (K1 against
   K3), disputed speed claims.

**Not named:** Newton passes the gates but is GPU-first, and on CPU its
MuJoCo path is MuJoCo itself; it adds nothing A1 would not already test.

## Sources

The research agent's numbered list, kept as given (fetched 2026-12-03;
GitHub's API, api.anaconda.org and some documentation sites were blocked
from the session, so those facts come from search-result copies of the
pages named):

1. https://pypi.org/project/mujoco/ · 4. https://mujoco.readthedocs.io/en/3.7.0/changelog.html · 5. https://mujoco.readthedocs.io/en/latest/computation/ · 6. https://arxiv.org/pdf/2403.10506 · 7. https://gist.github.com/breakds/14fdbbfc911177dacfefaa7439eab5c1
8. https://www.projectchrono.org/news/ · 10. https://anaconda.org/projectchrono/pychrono · 12. https://sbel.wisc.edu/2018/07/23/chronovehicle-template-based-grund-vehicle-modeling-and-simulation/ · 13. https://api.projectchrono.org/10.0.0/group__robot__models.html · 14. https://arxiv.org/pdf/2407.18903 · 15. https://arxiv.org/html/2507.05643v1 · 16. https://api.chrono.projectchrono.org/module_sensor_installation.html
18. https://pypi.org/project/drake/ · 20. https://drake.mit.edu/doxygen_cxx/group__hydroelastic__user__guide.html · 21. https://drake.mit.edu/tutorials/hydroelastic_contact_basics.html
22. https://pypi.org/project/genesis-world/ · 24. https://github.com/Genesis-Embodied-AI/Genesis · 25. https://genesis-world.readthedocs.io/en/latest/user_guide/configuration/initialization.html · 26. https://stoneztao.substack.com/p/the-new-hyped-genesis-simulator-is
27. https://pypi.org/project/newton/ · 28. https://raw.githubusercontent.com/newton-physics/newton/HEAD/README.md · 29. https://newton-physics.github.io/newton/1.0.0/guide/installation.html · 30. https://newton-physics.github.io/newton/1.0.0/api/_generated/newton.solvers.SolverMuJoCo.html
31. https://github.com/cyberbotics/webots · 32. https://github.com/cyberbotics/webots/releases · 33. https://proceedings.scipy.org/articles/majora-212e5952-016
36. https://pypi.org/project/pybullet/ · 38. https://arxiv.org/pdf/2411.11192 · 39. https://github.com/gazebosim/gz-sim · 40. https://gazebosim.org/api/sim/8/python_interfaces.html · 41. https://discourse.openrobotics.org/t/gazebo-jetty-released/50349
43. https://pypi.org/project/isaacsim/ · 44. https://docs.isaacsim.omniverse.nvidia.com/6.2.0/installation/requirements.html
