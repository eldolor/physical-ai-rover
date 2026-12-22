---
scope: missions
kind: desktop
session: local_0c4baabf-4421-4004-bc56-6b42ab29cf21 (desktop; took over from local_a043e99b, 2026-12-22 11:34 UTC)
handoff: HANDOFF-2026-12-22-missions-orchestrator.md
slots: 1 (the user, 2026-12-20: "proceed with anything that you recommend. Only reach out to me if you need to spend money on AWS.")
running: 3.376.C (why 3.376.B failed, and the next fix proposed; docs only), local_6907e102, started 2026-12-22 11:36 UTC
paused: no
updated: 2026-12-22 11:36
---

# missions

## Notes, 2026-12-22

* The nightly on `b682af1d5` failed 2 tests, both just over a bar:
  `test_ros_driver_board.py::test_5_...[90]` (mean 2.133, bar 2.0) and
  `test_stall_start_3353h.py::test_a_plan_may_keep_the_short_start_window`
  (0.833 s, bar 0.8 s). Both passed run alone on `e50308013` (desktop). If the
  next nightly fails the second again, open a triage step (3.353 is this scope's).
* After 3.376.C: a second opinion on the 3.376.D it proposes, before any build.
  Then 3.373.D and 3.373.F; 3.373.C waits on 3.403's claim of `tools/rover/`.

## State on 2026-12-13 (idle)

The user chose "finish two, then stop" (2026-12-13, 20% of the weekly
quota used, five other orchestrators share it). No worker runs. Landed:
3.373.A, 3.374.A, 3.376.A, 3.358.A, and 3.358.B (`e1116937d`, opt-in under
`explore_hazards`, step open: A2, E1, B2 met; A1, E2, E3, E4, E5 failed;
second opinion: land as is). 3.369.A parked on its branch
`plan/3.369-clutter-a` (`e76f81490`): G1-G5 not measured, the generator
ran about 4 h with no output and was stopped on the user's word; its file
says what to change before the next run, and two review findings are open
(the simulator spec, a dropped command reported as blocked).

Open question for the user: open a step so `--tilt-record` is re-applied
after every robot-server restart and the twin shows whether record mode is
on. The 12-10/12-11 log shows record mode active only 01:24Z-01:46Z on
12-10; all 18 trips were plain trips under 2 cm.

## Queue (when the user restarts this scope)

1. 3.374.B (carries 3.365's five Thermos findings); then 3.373.B (both
   touch `config/robot.yaml` and `brain_config.py`: one after the other).
2. Done 2026-12-19: 3.390 (dev `97b90006d`, twin deployed and parity checked). Was: tilt record, one small step (the user, 2026-12-14): one command that
   restarts the robot server and re-applies `--tilt-record` only when
   asked (the one-shot token stays), and the twin shows the tilt guard's
   state: record on, suspended with its reason, or off. Not automatic
   across restarts. Item 41 (the false trips themselves) stays with 3.315.
3. 3.376.B and 3.248.C (safety: second opinion before dev).
4. 3.358.C (the nav stand-in closes a 60 cm gap once sigma passes 3 cm);
   3.369.A's rerun with per-layout output and a capped budget.
5. Items 41, 42, 35-38, 9, 29; the 56 tests at 5 cm; the stale 20 cm
   defaults; `test_day.py putback` when the board is next on.
