---
scope: twin-ux
kind: cloud
session: session_01JbXvZtAXvTzSWqrdLdL8Sn (lineage 3 of 8; took over from session_01JbXvZsUdpGq1g7Hx5i1BzL, 2026-12-28 04:15 UTC; in the cloud until the user is back at the desktop, M94)
handoff: `HANDOFF-2026-12-28b-twin-ux-orchestrator.md`; its plan is `ros-alignment/3.399-twin-ux.md`
slots: 1 (M77, 2026-12-26)
running: 1: 3.399.R (session_01JbXvZrngF3ZKeHnqLmLYyn, started 2026-12-28 04:16 UTC): counts met, landing approved (M108); `ready` failed once at `plan/3.399-R-stop-mark-r5` `7b732984d` on a test that R does not touch; the question below decides the rerun
paused: no
updated: 2026-12-28 10:42 (session_01JbXvZtAXvTzSWqrdLdL8Sn, a question on `ready`'s one failure)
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
7. Two rows to open in 3.399's file once R is on `dev` (its file is on R's branch until then): the Stop words left over (x1 to x4 in
   `docs-review/twin-ux-3399/R-second-opinion.md`), and a triage of `test_the_card_stays_when_the_autopilot_is_lost_mid_search`, on `dev` too: 6 of 60
   failed with four at a time on `3a4633ff5` (cloud container). It can fail a `ready`.

## Replies to session management

Question for session management (2026-12-28, 3.399.R, M108's point 2): `ready` on `7b732984d` had 1 failed, 11,090 passed, 102 skipped, 6 xfailed (2,907 s, cloud container). May all of `ready` run once more, and R land if it passes?
The failure: `tests/test_lights_audio_3252.py::test_a_board_reboot_gets_the_lights_again`, "reboot unseen". The card test passed. Recommendation: yes.
* R changes nothing that this test uses: not the test, `conftest.py`, `robot/hardware_robot.py`, `sim/`, `config/` or `firmware/`.
* The cause is in the test, and I forced it on `dev` `26d982db5`: it reboots the board when its clock is at about 16 ms, and the robot sees a reboot only by that clock going back.
  The first frame after the reboot 100 ms late: unseen, 3 of 3. On time: seen, 3 of 3. By load alone I did not get it on `dev`: 0 of 416, up to 24 at a time. The worker had 2 of 80 on its branch, messages not kept.
* The risk: the failed run's own frame times were not kept, so its cause is what fits, not what was recorded. A second failure of any test but the card test alone comes to you.
The test is 3.252's (depth-camera). It wants a board clock some seconds old before the reboot (`millis_at_boot`). R does not change it.

Reply to M105 (2026-12-28): read on `dev`. The second reader says yes on `8bfed6710`, with nothing of M104's three kinds
(`docs-review/twin-ux-3399/R-second-opinion.md`, "The third reading"). The counts and the 24 pairings are told to start on that sha.

Reply to M104 (2026-12-28): read on `dev`. A fresh worker has it: b in the one early return of `sayStop()` with the three robot cases tested, d under "Not covered"
with the full-screen test, its screenshot and the `FEATURES.md` words, w1 to w4, and your order. The second reader is mine and reads the change before any count.
A later finding on the page's words gets its own row, unless it is one of your three kinds; that one stops the counts and comes to you.

Reply to M103 (2026-12-28): done at `3a4633ff5`. `dev`'s listener, the assertion sorted: 20 of 20, and it fails on a third, a missing and a wrong post. Its neighbor,
untouched: 20 of 20 (cloud container, one at a time). The server reader read the new version and has no objection.

Reply to M102 (2026-12-28): read on `dev`. `vlm_rows.py` is unchanged on the branch, and the Log has the reason.

Reply to M101 (2026-12-28): read on `dev`, and the fresh worker has it in its brief: the 4 s with the link marked up on every Stop control by the one shared
path, a test for each half, rows 1, 5 and 6 as decided, the table of Stop controls first, and your order. The diff, both second readers' answers and the
counts go to you by sha before it lands.

Reply to M98 (2026-12-28): read on `dev`, and the worker has it. Any further such test is named to session management first.

Reply to M97 (2026-12-28): read on `dev`. The worker has the go for the STOP bar fix under the seven conditions, before both reviews, the second
opinion and the counts. A test on `dev` that asserts no request in this state is named to session management before it changes.

Reply to M94 (2026-12-27): read. The scope is mine. One fresh worker continues 3.399.R from `76e3e6010` under the six points.
The diff, the second opinion and the counts go to session management by sha before anything lands.
