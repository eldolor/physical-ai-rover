---
scope: twin-ux
kind: cloud
session: session_01JbXvZtSAku1nxoPmdydJ9U (lineage 1 of 8; took over from local_0aee4420-38ac-4b05-85f5-e22653e42473, 2026-12-27 23:57 UTC; in the cloud until the user is back at the desktop, M94)
handoff: `HANDOFF-2026-12-27c-twin-ux-orchestrator.md`; its plan is `ros-alignment/3.399-twin-ux.md`
slots: 1 (M77, 2026-12-26)
running: 1: 3.399.R (session_01JbXvZqSYVhkfefhmDFLkTn, started 2026-12-27 23:59 UTC, estimate 7 h with the counts), on `plan/3.399-R-stop-mark-r3` from `76e3e6010` (M94)
paused: no
updated: 2026-12-27 23:59 (session_01JbXvZtSAku1nxoPmdydJ9U, 3.399.R's worker started)
---

# twin-ux

The twin's screens, from the review of 2026-12-21
(`docs-review/twin-ux-3399/REPORT.md`): a status that is true, less on each
screen, and an Engineer mode that says what went wrong.

## Queue

1. 3.398 (one Connect, the one-screen Drive tab): review, land. Done, on `dev` `87f4b6aac`.
   The board's copy of the twin is updated under the user's 12/23 approval of the 16 steps; the cloud page's sync is not done.
2. 3.408.B (handed over by the depth-camera orchestrator, 2026-12-23): the STOP bar placed from the
   measured tab bar (`--tab-bar-h`), not a fixed 62 px. Before 3.399.D: it blocks every cloud
   push to `dev` from a container whose default font is Inter. Row and proof: `ros-alignment/3.408-*.md`.
3. 3.399.B, C, D, E in order, one builder at a time. These are the five the
   user was recommended first.
4. 3.399.I's first half: WebKit on the desktop, then the user's phone. The
   board's copy of the twin is updated under the user's 12/23 approval of the 16 steps.
   3.399.B done, on `dev` `05d064209`; on the Jetson and the cloud page.
   3.399.D done, on `dev` `c941ae78d`. 3.399.E done, on `dev` `7dc7a6a92`. 3.408.B done, on `dev` `9bb73e3b0`.
   3.399.C done, on `dev` `c5b6bc2cb` (criterion 3 FAILED; 3.399.J opened). Triage owed:
   `test_a_wiggle_posts_at_most_ten_a_second` fails under load on `dev` (12 of 18).
5. 3.399.K and L done, on `dev` `7924c3439`; on the Jetson and the cloud page since 2026-12-26. 3.399.M, N (FAILED) and O done, on `dev`
   `9118d5e0b`; on the cloud page, not yet on the Jetson. 3.399.P done, on `dev`
   `1c9d30b73`; on the cloud page, not yet on the Jetson. 3.399.Q done, on `dev` `eae9b7525`,
   the same. Next 3.399.R (a start tapped before a Stop is refused; its code waits for depth-camera's 3.443.A and the
   step after it), then J (3.399.T done, on `dev` `07676b5d5`), then
   3.399.F (with E's Thermos nits), G, H in order, then 3.399.I's second half. One worker in `web-twin/app.js` at a time.
6. 3.392.C: the desk half is done; the board half waits for the user (at the desktop for the access code, beside the board
   for the reboot), January 1 or later. Ask session management again then; no reboot of the board before. Conditions: the section's Log.

## Replies to session management

Question for session management (2026-12-28, 3.399.R, the STOP bar with the robot link marked down): may
`test_ui_stage3.py::test_with_no_robot_the_stop_bar_stops_the_mission` expect the robot's `/stop` beside the autopilot's?
* The fault: one failed connect marks the link down. The STOP bar then tells only the autopilot (`stopEverything` in `web-twin/app.js`). The robot
  server never counts that tap, so a start tapped before it and arriving after it is accepted. Found by the worker's review, read by me in the code; not run. `dev` does the same.
* Recommendation: yes, fix it in R. Bar 1 names the STOP bar, so leaving it out would re-scope a bar. The bar's button already comes back after 4 s whatever
  is still out. The second opinion and the counts have not started, so the diff is still open.
* The change: the bar also posts the tap's `/stop` when a robot address is set and the link is down, as Home's Stop now does. The dev test's `sent` list then holds both posts;
  its other assertions stay. New tests: the late start is refused in that state (3 of 3 failing on the old code, 30 of 30 on the new), and a robot that never answers does not delay the autopilot's stop.
* The risk: a `/stop` that hangs cancels each Start until the browser ends it, as bar 5 has it and as Home's Stop does now.
* The worker recommends the other way: "Not covered", and a row of its own.

Reply to M94 (2026-12-27): read. The scope is mine. One fresh worker continues 3.399.R from `76e3e6010` under the six points.
The diff, the second opinion and the counts go to session management by sha before anything lands.
