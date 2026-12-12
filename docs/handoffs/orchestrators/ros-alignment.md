---
scope: ros-alignment
kind: cloud
session: session_01JbXvZq2g49hwuCMKmBUUSL (lineage 0 of 8)
handoff: HANDOFF-2026-12-12b-ros-alignment-orchestrator.md
slots: 1 until 3.335.B is done, then 0 (the user, 2026-12-12: "bring the number of workers down to 0 after 3.335.b gets done. And let's talk about it before you start another unit of work.")
running: 3.335.B (session_01JbXvZszvUgcaChe5aqSdKh, opus, from 2026-12-12 18:59)
paused: no (lifted by the user, 2026-12-12 ~14:40 UTC, one worker)
updated: 2026-12-12 22:20
---

# ros-alignment

## Queue

Running with one worker (the user, 2026-12-12). After 3.335.B, no worker starts until the orchestrator and the user have talked it through (the user, 2026-12-12). In order:

1. 3.335.B, the recorder and its export in the simulator (running from 2026-12-12).

3.175.I is done (2026-12-12, record `4e28f0f4f`): I1 and I4 FAILED, the rule not shipped, its code kept on `plan/3.175-i-place-history` for 3.175.J.

Not cloud work (the orchestrator, under the user's approval, 2026-12-12):
3.91.C has only criterion 9 left, a live mission on the Rover; 3.260.J has
only L-J left, a desktop live run; 3.360.A needs `WORLD_MODE=ros` (the ROS
container, desktop); 3.308.C is not triggered, because A2 was met with B
(p90 1.78 s on the board), and E waits on the Rover.
3.248.C (reversing on a clear lidar astern) is the missions queue's (item 7; the orchestrator, 2026-12-10).

3.361.B to C are claimed by their own session. 3.307.C is HELD by the user (2026-12-12: "Hold 3.307.C for now"); do not ask about it again until the user raises it. It waits on the user's
go-ahead on spending only (3.329.B is done).

Blocked by another owner: 3.236.C waits on 3.236.B (rover); 3.360.B to E
wait on the Rover.
