---
scope: ros-alignment
kind: cloud
session: session_01JbXvZrDxEiSWEPnCmP8ywk (lineage 1 of 8; took over from session_01JbXvZr1Pgyu2fGVnN9Lq6z, 2026-12-22 ~05:58 UTC)
handoff: HANDOFF-2026-12-22-ros-alignment-orchestrator.md
slots: 1 (the user, 2026-12-21: "You have my approval to proceed with anything that you recommend. Reach out to me when it's about spending money."; no seven_day reading, so half the count at most; no other cloud step is claimable)
running: session_01JbXvZt7zNUrkwoAj5CH1go (new step: the scrub-test flake, started 2026-12-22 08:11 UTC). 3.397 on dev dc44f9c22, open on criterion 3.
paused: no (lifted by the user, 2026-12-12 ~14:40 UTC, one worker)
updated: 2026-12-22 08:15 (session_01JbXvZrDxEiSWEPnCmP8ywk)
---

# ros-alignment

## Queue

The user, 2026-12-21: proceed with anything the orchestrator recommends; reach out only about spending money. Manage every session the 3.335.C session started (the physics-sim test fix included) as well as ros-alignment's steps. In order:

1. Running: the scrub-test flake (`tests/test_stall_and_scrub.py::test_the_fake_board_ignores_a_scrub_setting`, 35 of 40 on 3.397's branch, 37 of 40 on dev), a new step by session_01JbXvZt7zNUrkwoAj5CH1go.
2. 3.397: on dev `dc44f9c22` (2026-12-22), criteria 1, 2 and 4 met, 3 FAILED (4 of 150 above 91.5), not amended; open. The fake applies a wheel command up to one loop before the firmware, so criterion 3 reads low there.
3. 3.401 (pivot-coast-lead): a coast allowance in the pivot stop rule, criteria written by 3.397's worker, not built; its real-board data waits on 3.236. Reserved on dev with `dc44f9c22`; it should allow for the fake's one-loop-early stop.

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
