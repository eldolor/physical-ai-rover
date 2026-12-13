---
scope: missions
kind: desktop
session: relaxed-solomon-7d2456 (the missions orchestrator, from 2026-12-12)
handoff: none; its plan is `ros-alignment/3.370-mission-backlog.md`
slots: 2 (the user, 2026-12-12)
running: 3.374.A (background agent), 3.373.A (local_17aa8b37)
paused: no
updated: 2026-12-12 07:50
---

# missions

## Queue

Two workers (the user, 2026-12-12). Order from
`ros-alignment/3.370-mission-backlog.md`. No Rover until the replacement
(late January 2027): simulator and desk work only. Step 0 landed on `dev`
2026-12-12 (`f07395b9e`: 3.365 off by default, the 3.368, 3.369 and 3.370
plans; 3.335 and 3.361 freed by the user).

1. 3.374.A, the simulator repro of arrival on a lidar-height target (C1);
   then 3.374.B, which carries 3.365's five open Thermos findings.
2. 3.373.A, the record design (needs the user's agreement), with item 43.
3. Item 7, reversing refused (order 1c), then items 41 and 42.
4. Items 35-38 (1b) after 3.374.A; then items 9, 29, 3.358.A, 3.369.A.
5. Beside, when a slot allows: the 56 tests at 5 cm
   (`tests/remeasure_5cm.py`); the stale 20 cm defaults (3.370's Thermos
   tidy-ups); `test_day.py putback` when the board is next on.
