# 3.447's probes

**These are probes, not results.** They shaped the design and the bars in
`docs/plans/ros-alignment/3.447-slowed-move-keeps-line.md`. No bar is judged on them and nobody has reviewed them.
Everything is the simulator's, in one cloud container, December 27 and 28, 2026.

* **Code they ran against:** `dev` at `944c90fd`. `live.py` alone ran against 3.446's branch at `ec65c5cc2`.
* **The candidate:** `candidate.patch`, not applied to `robot/`. `cand.py` makes the same change in memory at import, so both arms run from one tree:
  `PICAR_3447=0` is `dev`, `1` is the candidate. It stops with an assertion once `robot/safety.py`'s text changes.
* **Spent seeds: 11, 12, 13, 14, 15, 16, 17 and 99.** Never use one for a counted run. The counted seed is 3447.

From the root of the tree, first: `export PYTHONPATH=evaluations/slowed-line-3447/probes PYTHONHASHSEED=0 PICAR_3447=1`
and `P=evaluations/slowed-line-3447/probes`. Write rows outside the repo (`$OUT`). Run each again with `PICAR_3447=0` for the other arm.

| Script | What it measures | Command as run | Seeds |
|---|---|---|---|
| `creep_red.py` | Where a slowed move ends against its line, room given, no clock | `python $P/creep_red.py` | none |
| `line.py` | True room at the end of a held command, by resend rate | `python $P/line.py 11 2 1 5 $OUT/fix.j` (and stop 20) | 11 |
| `cmp.py` | `line.py`'s arms against `dev` sent every 50 ms | `python $P/cmp.py $OUT/dev.j $OUT/fix.j` | -- |
| `arc.py` | Held arcs driven on under the asked line | `python $P/arc.py` | 15 |
| `rows.py` | Acting runs and ticks a row; back-outs under `retrace` | `python $P/rows.py retrace 16 .3,-1,250` (or `arc`, `line`) | 16 |
| `rules.py` | The memory's rules, case by case | `python $P/rules.py` | none |
| `chain.py` | Verbs and nav2-like drives through 3.24's ROS chain model | `python $P/chain.py 11 2 5 $OUT/chain.json` | 11 |
| `chain_acts.py` | The same, counting acting ticks | `python $P/chain_acts.py 16 4 5 $OUT/acts.json` | 11, 16, 17 |
| `trips.py` | 3.418's nook trips, `dock_sweep`'s find missions, with gaps between posts | `python $P/trips.py nook 3 27 $OUT/n.json 0.5`; `SALT=a python $P/trips.py find 14 16 $OUT/f.json 0.5 0` (shards 0 to 2) | nooks 0 to 29; find 11 to 14 |
| `trips_acts.py` | The same, counting acting ticks (candidate only) | `python $P/trips_acts.py find 15 6 $OUT/a.json 0.5 0` | find 15; nooks 30 to 38 |
| `live.py` | 3.422's criterion 1 on the live server in process | `python <path to this folder>/live.py`, from the root of 3.446's tree | none |

3.418's nook places (0 to 79) are used again in bar 9, with new offsets. The traps are in the section, under "For B's worker: the probes".

**3.447.C's probe, December 31, 2026,** against `dev` at `3edd3d703`, no seed: `failed_write.py write`, `exact` (about 50 s on 4 cores) and
`server none|vet|write 8` (about 45 s each). It needs none of the variables above. Its output is `failed_write-dev.txt`.
