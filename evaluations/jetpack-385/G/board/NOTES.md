# 3.385.G board stage: E's criteria on Jazzy (the Jetson, 15 W, JetPack 7.2.1)

Written 08:20 Central, December 19, 2026, before any build or measurement. Weekly usage 1% at the start.

* The commit: `0cda50523` (on `dev`, gate passed, both reviews recorded), cloned from a bundle to `~/bench-385G/repo` on the board, detached; the board's `.venv`, the YOLOE and MobileCLIP weights and the bench walks linked in as `~/bench-385E/repo3` had them. `~/vision-picar` and `~/vision-picar-service` are not touched.
* The image: `vision-picar-ros:plan-3.385-jazzy`, built on the board from `service/slam/Dockerfile.jazzy` at that commit (arm64). `:latest` and `:dev-5dc263141dda` are not touched.
* The board as found (08:11): 15 W; `graphical.target`; `picar-stack`, `picar-ngrok`, `picar-metrics`, `picar-backup` active and enabled; `picar-local-vlm` inactive and disabled; no container running; images `:dev-5dc263141dda` and `:latest` both `1b6eefda80e3`. Board lock taken 08:11:28.
* The conditions, as E's series ran: 15 W; `multi-user.target` during each timed run and `graphical.target` after; `picar-stack` and `picar-ngrok` stopped and put back; `picar-metrics` and `picar-backup` left running; the VLM stays off (it is already inactive; `vlm_hold.sh` is used only if it is found active); `PICAR_ROS_NETWORK=host`; the board lock held throughout.
* The scripts are E's, unchanged, with `IMAGE` set to the Jazzy tag: `live_runs.sh` (G1, G4, R5, R6, G3 through `MODE=python`), `g3_live.py`, `headroom.sh`. G2 runs its four suites and the sweep without a container, as E's first series did.
* The order: G1, G2, G4, R5, R6, G3 (two runs), headroom, then one saved-map reload. The first FAILED stops the step. One rerun only for a run invalid for a cause outside the code, stated as such.
* Criterion 9 (the board suite) stays deferred by the user until after Jazzy.

## The bars (E's, carried unchanged in the 3.385.G record)

| Criterion | Measured by | Bar |
|---|---|---|
| 1, G1 | `tests/test_urdf.py` + `tests/test_ros_chain_live.py`, `scaled_house`, fork firmware, a fresh stack and container per run | 20 consecutive runs, each 33 passed, 0 failed, 0 skipped (counted 33 at `0cda50523` on the desktop) |
| 2, G2 | the four safety suites; `python -m tests.demo_footprint_sweep` (40 starts) | every test passed (the one skip on 3.370's re-measure list as before); travel to contact at least 18.0 cm, 0 contacts, 0 pivots inside 1.2 cm |
| 3, G3 | `g3_live.py`, two runs | G3.1 `failed` naming ROS within 3.0 s, no motion over 2 s; G3.2 the person's FORWARD moves the wheels through the fallback within 2.0 s of the kill, `ros_up` false; G3.3 a brain `/action` refused `ros_unavailable`; G3.4 ROS up within 5 s of the restart |
| 4, G4 | chain + nav suites | 5 consecutive runs of `18 passed`, 0 skipped, 0 failed, fork firmware |
| 5, R5 | `tests/test_slam_live.py`, `starter_house` | 3 laps, each map precision at least 0.90, free cells inside a wall at most 1%, at-rest error at most 10 cm |
| 5, R6 | `python -m tests.demo_nav_goals`, `scaled_house` | 2 consecutive runs, each 6/6 within 0.20 m, closest approach at least 0.10 m, at most 1 reversal per meter, the unreachable goal aborted within 60 s with the wheels stopped, the tap canceling within 1 s. Recorded beside it: collision-monitor slows (Humble on the Jetson: 4 a run); on Jazzy the unreachable goal is rejected by the planner at once (desktop) |
| 7, headroom | `headroom.sh`, VLM off | 0 late wheel-loop ticks over 600 s; MemAvailable at least 1 GB at its lowest; 0 OOM kills; max temperature recorded against 70 C |

Not a criterion, recorded: one saved-map reload on the board (`G/reload_live.py`, maps in `~/bench-385G/maps`, never `picar-maps`), with slam_toolbox's configure-to-active time from the container log.

## Results

Every bar MET (the Jetson, 15 W). The numbers, times and the board's state after are in the 3.385.G record, "3.385.G board stage".
