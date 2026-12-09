# Handoff 2026-12-09: physics-sim orchestrator

From session_01JbXvZtN5wYAPcvEQsbBfWA (lineage 2 of 8), ~03:05 UTC 12-09, context ~180K. No records owed: 3.355 and 3.356 bookkeeping on dev (`e085b542`, `b2fe9f29`); 3.341.B-E1F's branch deletes queued in this push. The 12-08 day's report was sent (text + push).

## Standing orders
* 2026-12-06: ros-alignment and body-agnostic paused (ORCHESTRATORS.md Pause line); the week's quota is physics-sim's.
* 2026-12-06: never mention replacing the Rover, a replacement/defective board or waiting for January to the user; the framing is the sim-to-real transition. Pop-ups only for what only the user can settle.
* 2026-12-06: the user stopped the R1 multi-engine evaluations (3.332 children: 3.337-3.347); their records are NOT MEASURED. Do not start R1 work (e.g. 3.340.C pages) without the user.
* 2026-12-07/08: 3.329.D runs on the desktop over WiFi, stock firmware, the user present, Tue 12-08 to Fri 12-11 (Rover returned Sat 12-12); unrun conditions are NOT RUN. 3.329 is held by the desktop, so E-type work goes in its own sections.
* 2026-12-07: grid = navigation gym; MuJoCo = contact. A learned residual only if E flags what a parameter fit cannot fix.

## Workers
None running. Nothing in scope is cloud-doable now (a scout on 12-09 checked every free step). The next work: when the desktop's D records land in `evaluations/mujoco-3329/rover/results/` (only `20261206-07` today), brief the next E slice in its own section: rug/carpet fits, D8 held-out judging of `hardwood_fit_v2` (3.355) and `hardwood_fit` (3.354).

## Questions open
None.

## Quota
00:50 UTC 12-09: five_hour `allowed`, no overage; seven_day not shown, so at most 1 worker. Set your own next-day wake (outside 06:00-09:00 Pacific); mine is deleted.

## Ledger
Week from 2026-12-07; 1 worker (no seven_day reading).
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-08 | ...tr2D5 | ...q5icU | 3.354 E fit-only | opus | 5 h | 17:48 | 19:43 | pushed; D2 pivots FAILED | b8f4a3c9d |
| 12-08 | ...tr2D5/...tN5wY | ...shUjZ | 3.355 pivot structure | opus | 6 h | 19:44 | 22:36 | pushed; S1+S2+S3 MET (-7.1 %, +3.2 %) | 9098bbf71 |
| 12-08 | ...tN5wY | ...EDg7t | 3.356 shallow provenance skip | sonnet | 1.5 h | 22:38 | 00:50 | pushed; B1-B4 met | 99d6e7ac7 |
| 12-09 | ...tN5wY | ...uquNW | 3.341.B-E1F close on evidence | sonnet | 1 h | 00:52 | 03:00 | pushed; 5 clauses held | 48b58eaaa |

## Learned
* Cloud clones are shallow (depth ~50): `git fetch --deepen=400 origin dev` before `ready` or any ancestry check; 3.356 made the provenance tests skip there.
* `ready` in a cloud worker needs the 2-hour background limit; 30 min kills it in the timing pass.
* Flaky under full-suite load, passed on retry: `test_contact_runs_3331.py::test_c1_a_run_of_every_type_runs_to_its_end_on_the_fork`, `test_wedge_watch.py::test_a_mark_the_bridge_did_not_take_is_tried_again`.
* A /code-review in 3.356 raised findings on 3.353's route-health gate and stall timer (not physics-sim's; passed on in the day's report).
