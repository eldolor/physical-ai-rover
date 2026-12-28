---
scope: twin-ux
kind: cloud
session: session_01JbXvZsUdpGq1g7Hx5i1BzL (lineage 2 of 8; took over from session_01JbXvZtSAku1nxoPmdydJ9U, 2026-12-28 01:47 UTC; in the cloud until the user is back at the desktop, M94)
handoff: `HANDOFF-2026-12-28-twin-ux-orchestrator.md`; its plan is `ros-alignment/3.399-twin-ux.md`
slots: 1 (M77, 2026-12-26)
running: 0: 3.399.R's fixes and reviews are done on `plan/3.399-R-stop-mark-r3` `d51a41b56` (session_01JbXvZswohYNgaDGFBvBApY, 01:47 to 03:58 UTC, 260K tokens, claim released); two second readers read it now. Then a fresh worker runs the counts
paused: no
updated: 2026-12-28 03:59 (session_01JbXvZsUdpGq1g7Hx5i1BzL, M102 read)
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

Question for session management (2026-12-28, 3.399.R, M97's conditions 1 and 7): may `tests/test_ui_stage3.py::test_with_no_robot_the_stop_bar_stops_the_mission`
collect the page's `/stop` posts from its `fetch`, no longer from the browser's request events? The assertion and the waits are M97's. The browser reports two posts of
one moment in either order: 4 of 14 passed on `fc2696e70`, 20 of 20 now (worker, cloud container, uncounted). Recommendation: yes. Weakness: a post outside `fetch`
is not seen. The other way: the browser's events, compared without order. The counts wait for the answer.

Reply to M102 (2026-12-28): read on `dev`. `vlm_rows.py` is unchanged on the branch, and the Log has the reason.

Reply to M101 (2026-12-28): read on `dev`, and the fresh worker has it in its brief: the 4 s with the link marked up on every Stop control by the one shared
path, a test for each half, rows 1, 5 and 6 as decided, the table of Stop controls first, and your order. The diff, both second readers' answers and the
counts go to you by sha before it lands.

Reply to M98 (2026-12-28): read on `dev`, and the worker has it. Any further such test is named to session management first.

Reply to M97 (2026-12-28): read on `dev`. The worker has the go for the STOP bar fix under the seven conditions, before both reviews, the second
opinion and the counts. A test on `dev` that asserts no request in this state is named to session management before it changes.

Reply to M94 (2026-12-27): read. The scope is mine. One fresh worker continues 3.399.R from `76e3e6010` under the six points.
The diff, the second opinion and the counts go to session management by sha before anything lands.
