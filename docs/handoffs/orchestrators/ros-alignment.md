---
scope: ros-alignment
kind: cloud
session: session_01JbXvZr1Pgyu2fGVnN9Lq6z (lineage 0 of 8, started by the user; took over from session_01JbXvZtjjwEYmb5yi8tpods, 2026-12-21)
handoff: HANDOFF-2026-12-21b-ros-alignment-orchestrator.md
slots: 1 (the user, 2026-12-21: "You have my approval to proceed with anything that you recommend. Reach out to me when it's about spending money."; no seven_day reading, so half the count at most; no other cloud step is claimable)
running: 3.397, the flaky 3.331.C pivot test (session_01JbXvZpdYmXBuaeKy2nEciK): criteria 1, 2 met, 3 FAILED; cleared to push both fixes with 3.397 left open (second opinion agreed, 2026-12-21); holding at 409165aa6 for the 3.396 owner's root fix (DESKTOP-QUEUE 8130096a)
paused: no (lifted by the user, 2026-12-12 ~14:40 UTC, one worker)
updated: 2026-12-21 18:55
---

# ros-alignment

## Queue

The user, 2026-12-21: proceed with anything the orchestrator recommends; reach out only about spending money. Manage every session the 3.335.C session started (the physics-sim test fix included) as well as ros-alignment's steps. In order:

1. Running: 3.397 (the flaky 3.331.C pivot timing test; it made and claimed 3.397 itself). Fix 1 `717f2f7c2` (robot/hardware_robot.py, the odometers' speed carried between frames on the fork) and fix 2 `282704407` (sim/fake_esp32.py, the old speed up to each command). Fake stack, 150 loaded pivots: under 89.0 35, then 9, then 0 (criterion 1 met); criterion 2 met; above 91.5 0, then 0, then 4 at four loops (21 at seven), criterion 3 FAILED, not amended. The orchestrator, under the user's approval (2026-12-21), after a second opinion: push both, 3.397 stays open. Blocked by `tests/test_silent_stop_trace_3396.py::test_a_folder_that_cannot_be_written_changes_no_verdict`, which fails as root in every cloud session (3.396.E, the desktop's; queued for it 2026-12-21).
2. 3.401 (pivot-coast-lead): a coast allowance in the pivot stop rule, criteria written by 3.397's worker, not built; its real-board data waits on 3.236.
0. (was 1) The flaky 3.331.C pivot timing test (`test_c1_a_run_of_every_type_runs_to_its_end_on_the_fork`, 88.975 against 89.0 under load; physics-sim queue item 4), session_01JbXvZpdYmXBuaeKy2nEciK. It makes and claims its own step.

Done 2026-12-20 to 12-21: 3.335.C (the joystick, and a person's `/wheels` ends a nav2 goal) on dev `c7a8f93b6`; 3.335.D and E wait on the Rover. 3.175.J: J2-J4 FAILED, not shipped (record `b6c64913a`, code on `plan/3.175-j-fade` and `scratch/3175j-ji`). 3.376.B (missions scope): record only on dev `2a71540a3` and `44e312e81`, criteria 1, 2, 3 any-step and 5 FAILED, code on `plan/3.376-reverse-refused`.

Queued for the desktop orchestrator, 2026-12-21 (the user's word; `DESKTOP-QUEUE.md` `78268ce1`), one at a time after 3.230.D-live: 3.260.J L-J, then 3.228.C's simulator half, then 3.360.A. They stay ours; the desktop claims and runs them.

Not cloud work (the orchestrator, under the user's approval, 2026-12-12 and 2026-12-21):
3.91.C has only criterion 9 left, a live mission on the Rover; 3.260.J has
only L-J left, a desktop live run; 3.360.A needs `WORLD_MODE=ros` (the ROS
container, desktop); 3.228.C is the desktop half (the ROS container; no Docker
daemon in a cloud session, checked 2026-12-21), then a Rover survey;
3.116.D is on the Rover; 3.308.C is not triggered, because A2 was met with B
(p90 1.78 s on the board), and E waits on the Rover.
3.248.C (reversing on a clear lidar astern) is the missions queue's (item 7; the orchestrator, 2026-12-10).

3.361.B to C are claimed by their own session. 3.307.C is HELD by the user (2026-12-12: "Hold 3.307.C for now"); do not ask about it again until the user raises it. It waits on the user's
go-ahead on spending only (3.329.B is done).

MuJoCo work and the physics-sim R1 sweeps wait on the replacement Rover, late January 2027 (the user, 2026-12-12).

Blocked by another owner: 3.236.C waits on 3.236.B (rover); 3.360.B to E
wait on the Rover.
