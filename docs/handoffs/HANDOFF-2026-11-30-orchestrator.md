# Handoff 2026-11-30: the orchestrator, to a fresh session

*Written by orchestrator session_01JbXvZrmbW1yn8PNRX4PdSc at ~00:05 UTC
(context ~410K, past the 300K line). It did NOT accept the trust card, so
cloud and desktop workers can message it; it cannot message desktop
sessions. The fresh orchestrator must not accept it either. Read the
orchestrate skill, CLAUDE.md's top rule, then this file.*

## Standing instructions from the user

* **2026-11-29: "You are approved to proceed with your recommended
  options."** Saved in the orchestrate skill (`12607406`). Act on your own
  recommendation; ask (one AskUserQuestion, recommendation first) only for
  spending, a Lambda/CloudFormation deploy, and the "still never" list
  (force push, bypass flags, `release --force`, another session's claim).
* Quota: "not worried about the quota"; no fixed worker count.
* No 3-hourly scheduled check (the user dropped it, 2026-11-29). Workers'
  messages wake the orchestrator.
* Do NOT accept the trust card (`confirm_repository_trust`). Messaging:
  cloud -> orchestrator works; desktop -> orchestrator works (tested
  23:28 UTC); orchestrator -> cloud works; orchestrator -> desktop is
  refused. A desktop brief must be complete when the user starts it.

## The desktop orchestrator (the user, 2026-11-30)

session_01JbXvZqm1FfidTCUogP5jLN runs on the user's desktop and starts and
archives desktop sessions for you. You cannot message it; it can message
you. Send it work by appending a request to `docs/handoffs/DESKTOP-QUEUE.md`
on `dev` (id `D-<n>`, title, complete brief); it reads the queue and replies
by message. **First thing: replace the queue's "Cloud orchestrator now" line
with your own session id**, so its reports reach you. Its role:
`docs/handoffs/HANDOFF-2026-11-30-desktop-orchestrator.md`. D-1 (desktop
cleanup) is queued; test session 2 becomes D-2 once fixes 4-5 land.

## Running workers (cloud) -- message each with your session id first

* **3.246.B photoreal stage 1** -- session_01JbXvZtzVCi7ixEvpJkMiJb. First
  run INVALID (sun lamp backwards, shared stereo seed, blind-strip leak);
  re-running P1/P2 with fixes, bars unchanged, CPU only (the user's choice).
  P3/P4 stopped as not run, P5 not run. It has the go to review, `ready`,
  push to dev and release. Context ~300K+. When it lands: MERGED-STATE line,
  CLAUDE.md 3b if stage 2's verdict changes, archive the session.
* **Fix 4 = 3.248 covered-floor escape** -- session_01JbXvZrPx1EEKrPXr9khyyb.
  Option A (the user's choice): the robot server backs out along its own
  recorded track for a driver-`brain` REVERSE with no straight room; D-pad
  reverse unchanged; brain/explore.py untouched. Owns robot/safety.py,
  robot/retrace.py, plus a 5-line `line_up_for` in robot/server.py
  (approved). Sim so far: 24/24 corner starts back out ~30 cm (today's code
  0/24); closest gap 1.64 cm (bar 1.0). Must report BEFORE pushing; you say
  "push to dev" after checking the diff, review records (`--thermos`) and
  `ready`.
* **Fix 5 = 3.249 OAK-D drop zones** -- session_01JbXvZpD19SiU72DgP1nFcR.
  Design approved: positive evidence (>8 cm below the floor plane), new
  `ROBOT_DEPTH_DROP=evidence` (default unchanged), hazards through 3.239's
  path, `explore_drops` brain switch; does NOT edit safety.py/retrace.py.
  Told to make the evidence-mode drop guard answer reverse and pivot moves
  too (fix 4's back-out). Reports BEFORE pushing.
* Fix 4 and fix 5 share docs/safety/ARCHITECTURE.md and
  docs/engineering/safety/ENGINEERING.md (own subsections; rebase before
  `ready`). Merge whichever is ready first, then have the other rebase.
* All three were sent the user's archival check queued for turn end; their
  verdicts will read NOT READY until their steps land.

## Next, in order

1. Merge fixes 4 and 5 as they pass; deploy the twin if `web-twin/`
   changed (parity check `app.js`/`strings.js`/`twin.css`/`index.html`).
2. **Test session 2** (3.240 file, "Test session 2", updated `b95c0cf1`):
   runs after fixes 4-5 land (the user, 2026-11-29). Item 0b (tilt-guard
   frames and axes, no motion) runs first (the user's choice). Add fixes 4
   and 5's Rover steps under item 5b, then tell the user it is ready; the
   user starts the desktop session. Fold the Jetson leftovers
   (`~/vp-380e`, `~/runs-380e`, branch plan/3.80-e-measurements on the
   board) into its put-back step. The board needs current dev by bundle
   (3.224+3.225+3.247 etc.) -- `test_day board` does this.
3. **A speed-cap route** for 3.244: the robot server has no
   `PUT /world/speed_limit {cap_m_s, ttl_s, reason}` (spec in 3.244's
   file); "slow" is a stop + 2 s hold today. Open as a cloud worker after
   fix 4 lands (both touch robot/server.py).
4. 3.247's 0.05 m/s cap for unseen floor: NOT applied; decided after
   3.247.B measures mass, centre of mass and braking on the Rover.

## Waiting on the user (no action until they act)

* **Desktop cleanup**: brief at
  `docs/handoffs/HANDOFF-2026-11-30-desktop-cleanup-brief.md` (sent to the
  user). Deletes stale origin branches/released claim refs (incl.
  plan/3.247-tilt-guard, which makes the board show 3.247.A as free),
  claude/modest-wright-5uzl27 (user's word), the 3.156.E and 3.175 local
  leftovers (bundled first), .venv-perception. Reports back to the
  orchestrator.
* Archive by hand in the app: the previous orchestrator
  session_01JbXvZpeQ7RiW9hJsEc7q6w (trusted-device only), and the ~33
  desktop sessions the sweep marked READY that Remote Control blocks.
* 3.232.B live re-check on the phone; 3.229's two questions (did survey 2
  on 11-27 touch anything; did the Jetson shut down cleanly that night).
* Delete the Hugging Face token (the Alpamayo session's reminder).

## Done this session (all on dev)

* Twin deployed `d2356e23` (3.137.C screens) then `9d4e9009` (3.247 banner).
* MERGED-STATE lines: 3.222, 3.232.B, 3.239, 3.240, 3.241, 3.243
  (`7f4e15ad`), 3.247 (`c2e768ac`); 3.222 line corrected, no cliff sensors
  (`41f776a2`).
* 3.247 tilt guard merged (`9d4e9009`): T1, T2, T4 FAILED; T3, T5-T9 met;
  armed by default; axis map a placeholder.
* 3.240 test session 2 checklist updated; 3.225.B and 3.247.A rows done.
* 3.246.B told to stop P3/P4 (the user), then to fix and re-run P1/P2.
* Archived: 9 desktop and 11 cloud sessions that reported READY.
* Home-photo artifacts (Steering Spot-Check, Box Label Audit): already gone.

## Received after the handoff was written (00:06 UTC)

* **Desktop orchestrator:** ready (00:05). D-1 NOT started: the app refuses
  `start_session` while the user drives it over Remote Control; it asked the
  user to start D-1 from the desktop app. Expect "D-1 started: <id>".
* **3.249 (fix 5):** code + specs committed e647dcc6 on its plan branch (not
  pushed); safety.py/retrace.py untouched. E1 met after amendment 1 (share of
  returns, written before the re-run): 0 false columns in 1,500 noisy
  frames; E2 met at 60/100/150 cm, FAILED at 190 cm (geometry); E3 met.
  S1-S3 sweep (240 missions, ~1 h) running. S5 (live nav2) cannot run in the
  cloud (no Docker) -> amendment 2: S5b frontier mission through both servers;
  S5 owed (a desktop request later). /code-review found 3 important bugs
  (sensor_server ignores SIM_DROP; a stale camera fails open in evidence mode;
  candidate life counted in calls, not frames); fixing after Thermos.
