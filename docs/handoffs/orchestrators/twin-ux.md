---
scope: twin-ux
kind: desktop
session: local_7a530a6a-7cf5-4b92-8633-52f8f734bb8b (desktop; took over from local_7d8477d2, 2026-12-24)
handoff: `HANDOFF-2026-12-24b-twin-ux-orchestrator.md`; its plan is `ros-alignment/3.399-twin-ux.md`
slots: 1, 2 once 3.399.K is on dev (session management, 2026-12-24); quota limit 100% (the user, 2026-12-24)
running: 3.399.L (the two flaky UI tests, `plan/3.399-stuck-flake`), a background agent of this session, started 2026-12-24, estimate 2 h. 3.399.K is built and waits for its `ready` until session management gives the word; then the Jetson install of dev. L lands after K
paused: no
updated: 2026-12-24 19:15 Central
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
5. 3.399.F, G, H in order, then 3.399.I's second half.
