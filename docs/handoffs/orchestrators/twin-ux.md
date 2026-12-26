---
scope: twin-ux
kind: desktop
session: local_6132fa8b-b561-4bc2-b09b-da8b6679f646 (desktop; took over from local_7a530a6a, 2026-12-26)
handoff: `HANDOFF-2026-12-24c-twin-ux-orchestrator.md`; its plan is `ros-alignment/3.399-twin-ux.md`
slots: 2 (M63, 2026-12-26); no two workers in `web-twin/app.js` at once
running: 3.399.O (the layout fault WebKit showed; no `app.js`) and 3.399.P (Drive via brain's address check; holds `web-twin/app.js`); background workers of this session. Waiting for its turn at `ready` (after Desktop and missions): branch land-twin-1226 with 3.399.M, 3.399.N (FAILED, recorded) and 3.392.C's desk half
paused: no
updated: 2026-12-26 16:05 (3.399.M, 3.399.N and 3.392.C's desk half built and reviewed, not on `dev`)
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
5. 3.399.K and L done, on `dev` `7924c3439`; on the Jetson and the cloud page since 2026-12-26. Next 3.399.M, then O and P, J, then
   3.399.F (with E's Thermos nits), G, H in order, then 3.399.I's second half. One worker in `web-twin/app.js` at a time.
6. 3.392.C: the desk half is done; the board half waits for the user (at the desktop for the access code, beside the board
   for the reboot), January 1 or later. Ask session management again then; no reboot of the board before. Conditions: the section's Log.
