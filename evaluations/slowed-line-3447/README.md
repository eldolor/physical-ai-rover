# 3.447.B's harness

The bars are in `docs/plans/ros-alignment/3.447-slowed-move-keeps-line.md`, Criteria. Every number here is the simulator's, in a cloud container.

Two arms from fixed commits: `dev` is `robot/safety.py` at `common.py`'s `DEV_SHA`, `fix` is the same file at `PICAR_3447_FIX`. The scripts refuse to
run when any other file a run loads differs between them, and refuse the counted seed (3447) unless the fix is a commit. Rows are written as each
run ends. Start the same command again after a cut: it runs only what is missing.

A rows file is headed by the seed, both commits and a hash of every file the run loads, its script included. Rows of another seed, commit, harness
or size are refused, and so is a report on two arms whose hashes differ. The counted seed also needs a clean tree and the counted size. At any other
size a script prints "trial, holds" or "trial, MISSES", never "met".

| Script | Bars | Counted run (each after `export PICAR_3447_FIX=<sha>`, from the root of the tree) |
|---|---|---|
| `mutations.py` | 1, 4 | `python evaluations/slowed-line-3447/mutations.py evaluations/slowed-line-3447/mutations.json` |
| `line.py` | 2, 3, 5, 6 | `python evaluations/slowed-line-3447/line.py 3447 <rows>` |
| `chain.py` | 7, 8 | `python evaluations/slowed-line-3447/chain.py 3447 <rows>` |
| `trips.py` | 9, 10 | `python evaluations/slowed-line-3447/trips.py run dev nook 3447 <rows>`, the same with `fix`, then with `find`; then `trips.py report nook 3447 <dev rows> <fix rows>` |
| `retrace.py` | 14 | `python evaluations/slowed-line-3447/retrace.py 3447 <rows>` |
| `live.py` | 12 | alone: `python evaluations/slowed-line-3447/live.py <out.json>` |
| `cost.py` | 13 | alone: `python evaluations/slowed-line-3447/cost.py 3447 <out.json>` |

A trial takes a smaller size and a spent seed (11 to 17, 99). `probes/` holds 3.447.A's probes, which are not this harness.

What the harness does not model: the lateness of a post's content in `trips.py` (its timing is modeled), and the tilt guard and a speed
cap in the sweeps (neither is set there; bar 4's tests cover them).
