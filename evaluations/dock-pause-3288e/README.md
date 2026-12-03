# 3.288.E: a D-pad take-over on the trip home and the charger

`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, E1-E5. Harness:
`tests/dock_pause_sweep_3288e.py` (in process; no map from a home).

    .venv/bin/python -m tests.dock_pause_sweep_3288e {baseline,paired,charge} <out.jsonl>
    .venv/bin/python -m tests.dock_pause_sweep_3288e verdict evaluations/dock-pause-3288e/<dev|branch>

* `dev/`: `origin/dev` `d01422c29`, before any code (red first).
  `paired-approach.jsonl` is the first wording of the even runs' press (at
  the approach's first verb), reached in 0 of 10 even runs (amendment 1).
* `branch/`: `paired-run1.jsonl` is the branch's first paired run, with the
  start's wedge check re-armed on a resume (one resume 3.47 s); `paired.jsonl`
  the run after that re-arm was removed (the written design: a goal first).
