# 3.360.A: the localization scorer

`docs/plans/ros-alignment/3.360-rover-localization-soak.md` is the plan and
its readings. Numbers only here: no map, no frame, no 1 Hz series.

* `scorer.py`: tape readings, the jump detector and B's report. Pure
  functions; the same code scores the simulator and the Rover.
* `run_sim.py`: the simulator check (`soak` and `jumps`), one JSON per run.
* `summarize.py`: criteria 1 and 2 judged from those runs, into `record.json`.
* `record.json`: the verdicts and the runs' numbers.
