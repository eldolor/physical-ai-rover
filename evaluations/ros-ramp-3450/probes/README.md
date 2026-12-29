# 3.450's probes

**These are probes, not results.** They shaped `docs/plans/ros-alignment/3.450-ros-ramp-keeps-line.md`. No bar is judged on them.
Simulator, one cloud container, December 28, 2026, on `dev` `192a2f2e`. `robot/`, `sim/`, `config/` and `bodies/` are the same at `844b7aa2d`.

`ramp.py <seed> <starts a house> <near|any> <brake m/s2, 0 ideal> <out.json>` runs each verb three ways from one start: `dev`, `fix` (the asked
line on every twist of the verb) and `direct`. `HS` picks houses, `SP` speeds in %, `DUR` the duration, `LINGER=1` keeps the fix's line after the verb returns.
`show.py <rows.json...>` prints the counts. Set `PYTHONHASHSEED=0`, one house a process.

**Spent seeds: 1 to 8 and 11.** The counted seed is 3450.

| Rows (`rows/*.json.gz`) | Seed | What |
|---|---|---|
| `n1`, `n2` | 1, 2 | near a wall, 0.1, 0.3, 0.6 m/s |
| `slow` | 3 | the same, a body that brakes at 0.5 m/s2 |
| `any1` to `any4` | 4 | random starts, not placed |
| `q1` to `q4` | 5 | near, 0.1 and 0.3, brakes at 0.25 m/s2 |
| `d1` to `d4` | 6 | near, 0.12 m/s |
| `K`, `L` | 7 | near, 0.3; the same starts, `L` with the linger |
| `M` | 8 | near, 0.3 and 0.6, duration 1.0 |
| `P`, `Q` | 11 | near, 0.1 and 0.3; the same starts, `Q` with the linger |

`n1`, `n2` and `slow` ran before the script took one house a process. The script as it is draws other starts for those seeds, so only their rows are kept.
The harness models the server's wheel loop. It does not run the server.
