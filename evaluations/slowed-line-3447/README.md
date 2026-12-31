# 3.447.B's harness

The bars are in `docs/plans/ros-alignment/3.447-slowed-move-keeps-line.md`, Criteria. Every number here is the simulator's, in a cloud container.

Two arms from fixed commits: `dev` is `robot/safety.py` at `common.py`'s `DEV_SHA`, `fix` is the same file at `PICAR_3447_FIX`. The scripts refuse to
run when any other file a run loads differs between them, and refuse the counted seed (3447) unless the fix is a commit. Rows are written as each
run ends. Start the same command again after a cut: it runs only what is missing.

A rows file is headed by the seed, both commits and a hash of every file the run loads, its script included. Rows of another seed, commit, harness
or size are refused, and so is a report on two arms whose hashes differ. The counted seed also needs a clean tree and the counted size. At any other
size a script prints "trial, holds" or "trial, MISSES", never "met".

Each command runs from the root of the tree, after `export PICAR_3447_FIX=<sha>`. **Every one exits non-zero when a bar is not met.** A row under its
least count takes "met" from every line judged on it.

| Bars | Script | Counted run |
|---|---|---|
| 1, 4 | `mutations.py` | `python evaluations/slowed-line-3447/mutations.py evaluations/slowed-line-3447/mutations.json` |
| 2, 3, 5, 6 | `line.py` | `python evaluations/slowed-line-3447/line.py 3447 <rows>` |
| 7, 8 | `chain.py` | `python evaluations/slowed-line-3447/chain.py 3447 <rows>` |
| 9 | `trips.py` | `python evaluations/slowed-line-3447/trips.py run dev nook 3447 <dev rows>`, `... run fix nook 3447 <fix rows>`, then `... report nook 3447 <dev rows> <fix rows>` |
| 10 | `trips.py` | the three commands of bar 9, with `find` for `nook` |
| 11 | -- | `python tools/plan_section.py ready` on the branch rebased on `origin/dev`, and no pinned number or frozen file in `git diff origin/dev --stat -- tests` |
| 12, 3.422's criteria | -- | alone, on the fix's commit: `for i in 1 2 3; do pytest tests/test_wheels_command.py -k "criterion_1_a_standing or criterion_3" -q \|\| exit 1; done` |
| 12, the rest | `live.py` | alone, on the fix's commit: `python evaluations/slowed-line-3447/live.py <out.json>` |
| 13 | `cost.py` | alone: `python evaluations/slowed-line-3447/cost.py 3447 <out.json>` |
| 14 | `retrace.py` | `python evaluations/slowed-line-3447/retrace.py 3447 <rows>` |

**3.447.C** (a new command whose vet or write fails) has its own bars, C1 to C10, and its own base, `dev` at `3edd3d703`:

| Bars | Script | Command |
|---|---|---|
| C1, C2, C3, C8, C10 | `mutations_c.py` | `python evaluations/slowed-line-3447/mutations_c.py <out.json> clock` (about 30 s on 4 cores), then `... wall` (about 150 s, alone on the machine) |
| C4, C5, C6 | `failed.py` | `python evaluations/slowed-line-3447/failed.py <seed> <rows>` (about 30 s on 4 cores) |

`rows-3449/` holds C's counted rows and outputs (seed 3449, December 30, 2026, Central, fix `fba2bd2c1`).

`mutations.py` is B's record. Run now, it would name C's tests as guarded by nothing, because C's faults are in `mutations_c.py`.

`rows-3447/` holds the counted rows and outputs (December 28, 2026, fix `dd40da741`). `trips_home.py` counts bar 10's trips home by start (M106, term 3).
`house_check.py` is M107's check of `complex_house` at seed 3448; its rows go in `rows-3448/`.
`live_landing.py` runs `live.py` unchanged on the tree that lands; that record is in `rows-landing/`.

The sweeps load both counted arms by commit. `a08eca813` is on `dev`, so a shallow clone may not hold it. `dd40da741` is only on origin's `plan/3.447-slowed-move-keeps-line` and `plan/3.447-counted-rows`. No test needs either.

A trial takes a smaller size and a spent seed (11 to 17, 99). `probes/` holds 3.447.A's probes, which are not this harness.

What the harness does not model: the lateness of a post's content in `trips.py` (its timing is modeled), and the tilt guard and a speed
cap in the sweeps (neither is set there; bar 4's tests cover them).
