# Handoff 2026-12-01c: the desktop orchestrator, to a fresh context

Written ~18:50 CST 2026-12-01 at a heavy context. Read with
`HANDOFF-2026-12-01b-desktop-orchestrator.md` (authority, tonight's plan),
`HANDOFF-2026-12-01-desktop-orchestrator.md` (desktop facts), CLAUDE.md,
`docs/guides/PARALLEL-SESSIONS.md` and `DESKTOP-QUEUE.md`.

Authority unchanged: act on your recommendations except spending money;
still ask for force pushes, gate/claim bypasses, power pulls, Rover motion
without the user beside it. Do NOT accept the trust card.

## Done since 12-01b

* 3.272.A was already on `dev` (`ecfe2544`).
* D-12 (3.236.A criterion 6) ran and is on `dev` (`14418782..1185673d`):
  scan age 115-131 ms (0 of 600 outside 0-250), median gap 99.95 ms,
  `scans_repeated` +0, nav suite 5/5 x3. **FAILED as written** on one item:
  one `local_costmap` message-filter drop at bring-up, ~22 s before the
  probe (orchestrator's ruling: no re-scoping). An amendment (grep window
  starts N s after ready) is proposed for a re-run, not applied. Not yet
  reported to the cloud orchestrator (do it).
* Deleted 19 stale refs for the cloud body-agnostic orchestrator
  (3.266-3.271, 3.273 plan/claim branches; checked in `dev`). Its reply
  channel refused (`elevated_session_untrusted_device`).
* Claim tombstones: `claim/<step>` whose last commit is "released <step>"
  (session `s-released`) means FREE. Only an old checkout's
  `plan_claims.py` reads it as held; a worker cut from an old base did.
* Rover steps waiting on `rover` can't be claimed by step; claim the whole
  section (`claim 3.248`) to record results. Held now by this session:
  **3.248, 3.253, 3.256, 3.263** (whole). Take them over after the clear.
* This branch carries `ac32187e` (3.256.B and 3.263.B Touches cells fixed,
  they read `unknown`), pushed with this file.

## Tonight's Rover session (hard floor, lidar-only + camera hazards)

Board in **hardware mode at `ecfe2544`** (`test_day board --key
BATTERY_RESERVE_MAX_S=5400 --key ROBOT_CAMERA_TILT_DEG=-15 --key
EXPLORE_HAZARDS=camera`). Rover **on charge**, no mission running. Logs
(not committed; poses, no map): `.git/orchestrator/rover-2026-12-01/run1-4-tunnel.log`
in the main checkout's `.git`. Nothing is recorded in the section files
yet: record each below as met / failed / not run.

1. **Corner escape (3.248.B / 3.253.B / 3.256.B): NOT MET, not fairly run.**
   * Run 1: the user's D-pad press **ends the mission** (`mission ended
     (cancelled): twin-dpad is driving`). The run-book order "during a
     survey, D-pad into a corner" cannot work: put the Rover in the
     corner, then start Survey. Fix the run-books.
   * Person's REVERSE in the corner lined up 4x (5L, 5R, 9L, 8L, as D1
     says) then blocked; rear retrace clearance 19.5 -> 8.5 -> 4.0 cm as
     the 120 s track aged (3,868 -> 1,563 cells while parked).
   * Run 2 (Survey started in the corner): the brain's escape REVERSE was
     blocked (retrace lane 0.7 cm); nav2 got it out (2.2 m goal). Then
     wedged on open floor (user: "open path forward and backward") with
     11 escapes: 322 `reverse clamped (retrace)`, 76 `astern_occluded`,
     73 `retrace track dropped: unwatched motion (no sample > 0.5 s)`,
     5 `WheelFeedbackLost: the web route to the motor board is not
     delivering: TimeoutError` (Wi-Fi to the ESP32,
     `ROBOT_COMMAND_URL=http://192.168.86.42`), camera hazards refusing
     turns ("known low thing (hazard-4) within 20 cm"), same frontier goal
     re-sent 3x. One escape worked: lined up 54 deg L, backed 12 cm.
     Ended `exhausted`.
2. **Felt obstacle (3.263.B): NOT RUN.** The Rover never reached the
   balance board: tilt holds (rear) blocked it. The user then D-padded into
   the board: two 30 cm FORWARDs completed by wheel count, no refusal;
   **nothing detects a low obstacle under the lidar during manual driving**
   (felt is explore-only, "during goal"; the robot server judges motion by
   wheel odometry). The board rocks: its raised edge sat at chassis height,
   an overhang the lidar cannot see (user photos). Also: explore's
   `veto_stall` lines say `source: "the"` (reason text truncated: a bug).
3. **Tilt guard: the blocker.** Trips at 0.6 cm. Distinct dips tonight:
   front 0.63/0.70/0.76/0.82 (braking, stops), rear 0.60/0.66/0.72/0.75
   (reversing), front 1.12 (likely the board); 3 Clears in run 1, ~500
   refusals in run 3. Partly real: a **shag rug edge** under the rear
   (user photo) is a genuine 1+ cm pitch that reads as a drop.
4. Battery 11.92 -> 11.37 V over the evening; no sags.

## In flight (sessions started from this one; reports arrive here)

* **3.276 tilt-brake** (`local_e0fa0b9f-5eb9-4fca-9531-91c19070975c`,
  branch `plan/3.276-tilt-brake`): braking/reversing dips must not trip;
  every 3.247 edge still trips, 0 falls, on ground truth. The user wants it
  **on the Rover tonight** for a couple of runs: when it is on `dev` and
  reviewed (Thermos too), `test_day board` with the same keys bundles it;
  then the user runs the corner (Survey started in the corner) and the felt
  board on hardwood away from the rug.
* **3.275 perception-readout** (`local_cd241b72-5069-43af-b11d-9014c46b6539`,
  branch `plan/3.275-perception-readout`, Sonnet): the Drive tab shows what
  the brain reads from each analysed frame. The user asked for it. It must
  not deploy; the twin deploy is ours once it lands (`service/static/sync.sh`).

## Next, in order

1. Report D-12 to the cloud orchestrator; record tonight's runs in 3.248 /
   3.253 / 3.256 / 3.263 (claims held) and BOARD-BENCH if relevant; push.
2. Open sections (sim/desktop) for: the retrace track dropped on late wheel
   samples; the motor board's Wi-Fi route timeouts (serial route?); the
   D-pad ending a mission (pause/resume, or the run-book only); a low
   obstacle under manual driving (the user's 3.263 finding); the
   `veto_stall` source text.
3. When 3.276 lands: deploy to the board, the user's runs tonight.
4. When 3.275 lands: review its screenshot, deploy the twin.
5. Then the 12-01b list: 3.178.B B5/B6 on the Jetson, 3.137.D charger
   cycles, late wheel-loop ticks, 3.135.D soak, P7's second day.
6. At the end of the evening: `test_day putback` (board to sim). The
   Rover exchange starts 12-05/06; return window closes 12-08.

Queue watcher: restart it (the command is in HANDOFF-2026-11-30).
