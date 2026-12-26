---
scope: physics-sim
kind: cloud
session: session_01JbXvZqC8KkRbPiAa3BHePM (lineage 3 of 8)
handoff: HANDOFF-2026-12-09-physics-sim-orchestrator.md
slots: 0
running: none; its 12-12 wake disabled 2026-12-10
paused: the user, 2026-12-10: no Rover data to calibrate on until the replacement Rover, due late January 2027
updated: 2026-12-10 21:35
---

# physics-sim

## Queue

Paused until the replacement Rover (due late January 2027; the user,
2026-12-10). The simulator body is built (3.329 A to C); calibration needs
D's attended Rover runs, and D so far holds only fit-only hardwood runs (D1,
D2, D3, part of D7) and no edge or held-out runs. The R1 engine sweeps stay
stopped until the user says so.

1. 3.329.E (blocked by 3.329.D, the Rover's records): the next real step.
2. 3.329.F, after 3.329.E.
3. On the user's word only: the R1 sweeps 3.332.R1, 3.337.P/F/G, 3.338.E,
   3.340.C/D, 3.343.A, 3.344.A, 3.345.A, 3.347.C.

4. An intermittent timed test of 3.331.C, from 3.385 (December 20, 2026):
   `tests/test_contact_runs_3331.py::test_c1_a_run_of_every_type_runs_to_its_end_on_the_fork`.
   On the desktop its 90-degree pivot read 88.975 degrees of wheel angle
   against the bar of 89.0. From the gate's `timing-retries.log` (1, 5 and 15
   minute load at the start of the timing pass, then at the retry's end):

   | Date | Commit | Result | Load |
   |---|---|---|---|
   | 12-07 | `683af486d` | passed on retry | 3.9 5.5 4.8, then 1.0 1.7 3.1 |
   | 12-10 | `bcce54cc3` | passed on retry | 4.3 5.2 4.3, then 1.1 1.6 2.7 |
   | 12-18 | `b3ba5bfc2` | passed on retry | 1.4 2.5 3.6, then 0.6 1.3 2.4 |
   | 12-19 | `2c82c6566` | passed on retry | 9.4 10.2 7.6, then 3.2 4.6 5.8 |
   | 12-20 | `9be8f3a40` | passed on retry | 3.6 4.8 4.2, then 0.7 1.6 2.8 |
   | 12-20 | `a90fee4b0` | passed on retry | 3.0 4.2 3.9, then 2.1 1.8 2.6 |

   The 88.975 is from `9be8f3a40`; `a90fee4b0` read 88.575. The log keeps no
   value for the others. Diagnosed by 3.396.D on December 21, 2026: see 5.
5. **3.331.H, open, due before the Rover's D2 pivots run** (the orchestrator,
   December 21, 2026): find which part of the wheel-angle estimate is off, the
   speed, the frame's age or the fake board's timing. Then fix the estimate or
   set the bar from the spread, with a second opinion. On the simulated board
   the test fails about 1 run in 16 (5 of 80), so a single retry is expected.
   The real Rover is unmeasured. The test, its bar and the driver are
   unchanged. Evidence and the raw traces' path: 3.331, "H's evidence".
6. **3.25.A, open, waits on the user like 3.331.H** (the jetson-firmware-update
   orchestrator, December 22, 2026): the 90-degree turn band
   (`test_5_turns_are_unbiased_and_within_the_measured_band`) flakes on the fake
   board. It failed the first nightly. After 3.397's fake-board change
   (`eda85b5b3`), the spread of the means grew from sd 0.60 to 0.92, and one turn
   missed the 6.0 single-turn bar in 1 of 10 runs alone. Examine 3.397 first.
   That is 10 runs each, so it is not proven. The test and its bars are
   unchanged. Evidence: 3.25, "The nightly of December 22, 2026".

Blocked by another owner: 3.329.E waits on 3.329.D (rover); 3.329.F waits on
3.329.E.
