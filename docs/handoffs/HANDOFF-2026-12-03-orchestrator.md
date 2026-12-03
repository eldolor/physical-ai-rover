# Handoff 2026-12-03: cloud orchestrator (ros-alignment scope)

From session_01JbXvZtFYJGwZHveCfeUJDa at 178K tokens of context (over the
skill's 150K line), 2026-12-03 ~00:55 UTC. Read the orchestrate skill (as of
`8d0ed3eb`), CLAUDE.md and this file; `HANDOFF-2026-12-02g-orchestrator.md` is
history.

## Standing orders in force

* **Two cloud workers building at a time** (the user, 2026-12-02 23:55 UTC,
  in conversation; replaces the week's four in
  `HANDOFF-2026-12-02c-orchestrator-standing.md`). A worker waiting only for its
  push turn is not counted; a parked worker is not counted.
* The user approves the orchestrator's recommendations except spending and
  Lambda/CloudFormation deploys. Never approve the trust card.
* Merging per the skill at 8d0ed3eb: review the worker's origin branch, then
  tell it "push to dev"; it rebases, gates, pushes, releases and reports the
  dev sha. Then the orchestrator writes MERGED-STATE / 3b lines in its own
  docs-only push, never during a worker's gate if avoidable.

## Push queue (one at a time)

1. **3.300** coverage gaps (session_01JbXvZqaJap8tvaXDh8b9Cu): has "push to
   dev"; at 00:41 UTC still re-gating as dev moves (other orchestrators push).
2. **3.304 + 3.306** (session_01JbXvZro4KXC6QopQLr5r9P): docs + two docstrings.
3. **3.303** (session_01JbXvZsiXyyKEPeLpPWsqwz): web-twin/app.js change, so
   **deploy the twin after it lands**. Since 3.310 (e9356a59) the deploy is
   versioned: read 3.310's MERGED-STATE line and CLAUDE.md 6's parity check first.
4. **3.307.B** planner (session_01JbXvZsnpxMcXD7XzYXyA86): 8/10 bars met,
   bars 6 and 9 FAILED as written; had a re-review of 617f1e4a pending.
5. **3.305** (session_01JbXvZrFSJE1k19EsAWizBm): still finishing (coverage run +
   ready). Three stale sweep pins (walk_dist_sweep old_distances; survey_sweep
   label_calls 7 vs 6, rooms median 12 vs 11, spacing 46 vs 45) fail on dev in
   the cloud without coverage: told NOT to re-pin, record FAILED; desktop asked
   to run them (DESKTOP-QUEUE). Owed finding: HardwareRobot.close() raises EBADF
   on a second close (robot/, not touched).
6. **3.230.D** keepout (session_01JbXvZtucGaNwHfX5vLqPPN):
   `plan/3.230-d-keepout-r1` @ 791b8bcd, ready passed. D0, D0b, D0c, D3 FAILED;
   D1, D1b, D2, D5, D6 met; D4 in part; D7 owed (desktop run-book). Key
   `held_keep` OFF until D7 and E1 (orchestrator, under the user's delegation).
   Thermos re-run on the 3.278 adaptation done (2 fixes). Owed, fenced by 3.263:
   config key, MissionRunner kwarg, brain_server wiring, mission ENG rows.
   After it lands: queue the delete of the stale `plan/3.230-d-keepout`.
7. **3.313** twin ENG big cells (session_01JbXvZqjw1YL4kpjNsY7Umw):
   `plan/3.313-spec-verify-twin-cells`; 113 claims checked, 6 corrected, 1
   unverifiable (browser). Resumed 00:50 UTC for its `ready`. Touches
   control-api ENG near 3.230.D's PUT /world/hazards row.

## Building (count against the two)

* 3.305 (above), and 3.313's ready run (short).

## Parked

* **3.70.S9** chord limit (session_01JbXvZpDsE85WXHSnofateW, opus):
  `plan/3.70-s9-chord-limit`, claim held. Bars + held-out split committed
  before tuning (cd9b48f); tuned to 1.8 m chord / 0.9 m jamb (houses 57/90 vs
  S8 55; ProcTHOR 200-299 400/505 vs 380), not a measurement. Left: held-out
  sweeps, judge D1/W1/D2-D5, reviews (+Thermos), ready. ~1.5-2 h. Resume it in
  the same session when a slot opens.
* 3.307.B2 (wiring) waits on 3.263 and 3.304; 3.307.C is the user's call.
* 3.302.B fenced by claim/3.263 (desktop; the user allowed its release, 3.295's da168383).

## Owed records

* MERGED-STATE lines: 3.296, 3.297, 3.298, 3.299, 3.301, 3.230.C, 3.302.A,
  3.70.S8, then each queue item; CLAUDE.md 3b's 3.70 and 3.230 lines; the
  open-step count line in PLAN-ros-alignment.md.
* DESKTOP-QUEUE deletes: `plan/3.230-mat-edge-stuck{,-r1,-r2}`,
  `plan/3.302-timing-retries`, `plan/3.70-s8-room-coverage{,-r1}`, later each
  queue item's branch.

## Quota

No /usage reading since 84 % at ~03:00 UTC 12-02 (before the reset). Five-hour
window `allowed`, no overage, at 00:50 UTC 12-03 (this session and 3.300's).

## Ledger (cloud, 2026-12-02 late / 12-03)

| date | worker | step | model | started | ended | outcome |
|---|---|---|---|---|---|---|
| 12-02 | ...qaJap8 | 3.300 | sonnet | 17:23 | | push in gate |
| 12-02 | ...ro4KXC | 3.304+3.306 | sonnet | 20:27 | | queued |
| 12-02 | ...siXyyK | 3.303 | sonnet | 20:22 | | queued |
| 12-02 | ...snpxMc | 3.307.A+B | opus | 21:36 | 23:00 | 8/10 met; queued |
| 12-02 | ...rFSJE1 | 3.305 | sonnet | 20:28 | | building |
| 12-02 | ...tucGaN | 3.230.D | opus | 21:20 | 00:47 | 4 bars FAILED, key OFF; queued |
| 12-02 | ...pDsE85 | 3.70.S9 | opus | 23:35 | 23:49 | parked |
| 12-02 | ...qjw1YL | 3.313 | sonnet | 23:35 | | resumed 00:50 for ready |
| 12-02 23:55 | -- | count 4 -> 2 | | | | the user's order |
