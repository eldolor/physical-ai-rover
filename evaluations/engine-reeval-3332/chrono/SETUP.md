# Chrono: installed on the desktop; smoke FAILED (no URDF parser in the package) (3.332.R1I, 2026-12-05)

**Install: passed.** `bash evaluations/engine-reeval-3332/setup.sh chrono` on the
desktop (Ubuntu, under `desktop_lock.py shared`) took 59 s and ended with
`pychrono ok`. micromamba came from the official GitHub releases binary
(`mamba-org/micromamba-releases`, `latest`, no checksum pinned); the env is
Python 3.11 with **pychrono 10.0.0** (build `py311hcc0e878_0`, from
**conda-forge**, `chrono 10.0.0`), plus numpy, pillow, matplotlib. Everything
is under `evaluations/engine-reeval-3332/.engines/mamba/` (3.5 GB); no sudo,
no system-wide install. The `-c projectchrono` channel was named but the
solver took every package from conda-forge.

**Smoke: failed**, exactly:

    .engines/mamba/micromamba run -r .engines/mamba/root -n chrono python -I evaluations/engine-reeval-3332/smoke.py chrono
    File ".../smoke.py", line 217, in chrono_run
        import pychrono.parsers as parsers
    ModuleNotFoundError: No module named 'pychrono.parsers'

Cause: conda-forge's `pychrono` 10.0.0 ships only `core`, `fea` and `robot`
(`_core.so`, `_fea.so`, `_robot.so`); the env's `lib/` holds only
`libChrono_core.so` and `libChronoModels_robot.so`. There is no `parsers`
(`ChParserURDF`), `vehicle`, `sensor`, `irrlicht` or `vsg` module, so the draft
`chrono_run`'s URDF route cannot run with this package. Not a one-line fix, so
nothing was edited; `smoke.py` and `setup.sh` are unchanged. No timed number was
taken (desktop timing is not comparable, 3.332's rule).

Options for the Chrono adapter (a later request, after 3.338 and 3.339):
1. Build the rover from the CAD's own numbers in the core API
   (`ChBody`, `ChLinkMotorRotationSpeed`, contact shapes from `build_rover.py`),
   which needs only `pychrono.core`. Most likely, and it keeps the package.
2. Try `-c projectchrono` alone (its channel lists pychrono 9.0.1, 8.0.0, 7.0.0;
   not installed or checked here) for a build that includes the URDF parser,
   at an older Chrono API than the draft assumes.
3. Build Chrono from source with `PyChrono` parsers on: heavy, not tried.

Rendering: neither build has a render module; the draft's matplotlib pose
projection (labelled "not a Chrono render") remains the only frame route.
