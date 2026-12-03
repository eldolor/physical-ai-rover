# Handoff 2026-12-03b: the desktop orchestrator, to a fresh session

Written ~19:30 UTC 2026-12-03 by local_8bbf482c-6a95-4877-b236-b3fe23f19d8a
(size unknown to `get_session`; past the skill's ~10-report fallback).
Skill: `.claude/skills/orchestrate/` at dev `2caf41ea` (read SKILL.md; REFERENCE.md by section).

## Standing orders in force

* **Two workers** (the user, 2026-12-02). One full test suite at a time on the
  desktop (14 GB RAM; it OOMed with three on 12-02): workers ask "READY-SLOT?"
  before `ready` and you sequence them; the exclusive lock queues the rest.
* Ask the user only spending, their hands/presence, or a call reserved to
  their word; one pop-up each, recommendation first, a push notification first.
  Workers never ask the user.
* Never approve the `confirm_repository_trust` card.
* `start_session` is refused on turns another session or an event started;
  fall back to a background Agent (`isolation: worktree`).
* `archive_session`: a hook rewrites the call; the first try is refused with
  the rewritten input; re-issue it with exactly that input (the `session`
  label) and it goes through.

## Running

| Worker | Step | Model | State | Estimate |
|---|---|---|---|---|
| background agent of local_8bbf482c | 3.315.A, steps-up fix (option 2) on `plan/3.315-tilt-floor-edges-r2`, claim held by local_8bbf482c's session | opus | building under amendment 1 (the user, 2026-12-03: "Split: fix steps up now"; reviewer AGREE WITH CONDITIONS, conditions written into the brief: C1 recorded NOT MET for steps down, finding narrowed to 0.05-0.1 m/s, `travel_m` placeholder flagged, stress bars (b)-(f), 4 seeds, drop option 2 if any climb-then-drop or threshold_edge cell gains a fall) | ~4 h from 17:05Z, then 3.315.B (log replay, ~3 h) |
| session local_cd241b72 (3.275) | 3.275 perception readout, merged over 3.288.B, fix efcbdf0e (hazard `distance_m`) | sonnet | `ready` running after D-27 freed the lock; then pushes (the user's `allow` inside 3.288.B is on origin, `80b932c4`), releases, reports | ~1 h |

3.315.A's reports arrive at local_8bbf482c, which forwards them to you; it
asks "READY-SLOT? 3.315" before its `ready`, and pushes the branch only: you
approve dev after reading it (a second reviewer before dev, safety path).

## Update ~20:30 UTC

* 3.315.A **landed `95f58fa6`**: option 2 (steps-up climb latch) was built, measured and dropped by amendment 1's drop rule (every climb-then-drop row gained falls: (b) 2,372->2,669, (c) 3->38, (d) 16->172, (e) 21->252); guard unchanged; C1/C1a/C1b NOT MET; State "waits on 3.222". No further IMU-only attempt. 3.315.B (replay dev's guard against the 12-01/12-02 Rover logs, ~3 h, a check on the sim's `travel_m` placeholder) is free for a fresh worker. The 3.315.A background agent is finished.
* 3.275: blocked again, by cloud claim 3.302.B (s-b069da). The user said "Allow it" (2026-12-03 ~20:30); the request is in DESKTOP-QUEUE for the 3.302.B worker to run the allow. 3.275 must also re-record its Thermos pass (a rebase conflict fix in `assets.json` changed the main commit's id). Then push, twin deploy.
* Both slots are now free.

## Update ~21:35 UTC

* **3.275 landed `d01422c2`; the twin is deployed from it** (with 3.288.B), parity checked. Archive the 3.275 session (local_cd241b72) after reading its MERGED-STATE line. Its open items: criterion 2 as written (N=200, a faster pushed-frame stream) NOT RUN; late ticks not measured live; no real slow link tried; the tilt trip not in the reading. The board's brain needs `GET /mission/reading` to show it: an update only when the user asks.
* Both slots free. 3.315.B is free for a fresh worker.

## Next, in order

1. When 3.275 lands: deploy the twin (`service/static/sync.sh`, parity per
   CLAUDE.md 6, a phone screenshot from the 3.275 session), then append to
   DESKTOP-QUEUE that the desktop deployed 3.275 (the cloud deploys again
   after its own twin changes). Archive the 3.275 session after.
2. Refill the second slot. Candidates (desktop scope): DESKTOP-QUEUE's 3.305
   request (run `tests/test_walk_dist_sweep.py tests/test_survey_sweep.py` at
   dev's head, report pass/fail); 3.248.C (trust the lidar astern, sim build,
   safety path: second opinion); 3.272.BJ B4 on the board (~3 h, board lock,
   no motion); 3.308.A (`origin/plan/3.308-a-render-size`, rebase over 3.312,
   review, then A1-A3 on the board).
3. Branch deletes D-16, D-17, D-18, D-24, D-25, D-26, D-28: the user chose to
   add `Bash(git push origin --delete:*)` to `.claude/settings.local.json`;
   when it is there, run rule 11's checks per branch and delete, then append
   the lists. Local `backup/3.286-retrace-drop`, `plan/3.286-retrace-drop`,
   `plan/rover-1202-sections` are in dev and may go too.
4. The user archives the old orchestrator (local_7cb276b1) and with it D-1.
5. Rover exchange: return started by 12-05/06, window closes 12-08
   (`waveshare-ticket-263625` memory).

## Done today (dev)

3.236.A6 `b7e7cb58` (criterion 6 MET under the amendment); 3.286 + the
12-01/12-02 Rover records `33bc2f05` (3.248.B/3.253.B/3.256.B NOT MET, 3.263.B
not run fairly, 3.276.B 9 trips/9 clears; 3.248.C opened), 3.286's review
re-recorded; bookkeeping `dbaf5d23`; D-27 / 3.288.F `0a22c073` (pause met,
resume 4.44 s FAILED, Stop met; 3.288.G opened, cloud's to schedule);
ORCHESTRATORS row; DESKTOP-QUEUE answers `9a4f29e3`, `cad5a6c5`. Eight old
worker sessions archived (the user's ask). Quota: no reading given today.

## Ledger rows (week of 2026-11-30)

In `.git/orchestrator/ledger.md` in the main checkout (local, never committed).
