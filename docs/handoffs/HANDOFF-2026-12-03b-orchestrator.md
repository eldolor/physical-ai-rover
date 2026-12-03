# Handoff 2026-12-03b: cloud orchestrator (ros-alignment scope)

From session_01JbXvZtFYJGwZHveCfeUJDa at ~145K tokens, 2026-12-03 ~05:35 UTC.
Read the orchestrate skill (as of `8d0ed3eb`), CLAUDE.md and this file;
`HANDOFF-2026-12-03-orchestrator.md` is history (its standing orders still hold).

## Standing orders in force

* Two cloud workers building at a time (the user, 2026-12-02 23:55 UTC). A worker
  waiting only for its push turn, or parked, does not count.
* The user approves the orchestrator's recommendations except spending and
  Lambda/CloudFormation deploys. Never approve the trust card. Never a force push
  (refused 3.319's request for `--force-with-lease`; it pushed `-r1` instead).
* Tell every worker on "push to dev": foreground push, hooks on, no force.
  Observed 12-03: 3.304+3.306 pushed from a background chain and the claim
  check did NOT refuse it, so the rule is a precaution, not what the check enforces.

## Landed since the last handoff

| step | dev sha | note |
|---|---|---|
| 3.300 | 4c005de4 | coverage gaps (5 tries) |
| 3.318 | c1ef0381 | HardwareRobot/Ld19Lidar close() idempotent; B1-B4 met; concurrent-close lock has no test (recorded) |
| 3.304+3.306 | b608aa3f | squashed; no spec re-dated (policy/body/ros/simulator still part unverified); 3.306 = two docstrings |
| 3.319 | 06893106 | `ready` regenerates+commits the index after its rebase; gate refuses a stale index; B1-B4 met; rebase conflict with 3.320 resolved by hand, orchestrator read the result (ordering kept, 3.320's index_fresh_at reused) |

## Pushing now (each has "push to dev")

* **3.303** (session_01JbXvZsiXyyKEPeLpPWsqwz): web-twin change. **Deploy the
  twin after it lands** (versioned since 3.310: CLAUDE.md 6's parity check).
* **3.178.B close-out** (session_01JbXvZqwotUHsj7XQqcedA7, sonnet): docs only,
  5ee717ce; closed on recorded data (orchestrator, under delegation): B1, B3, B6
  met; B2, B4 frame half, B5 FAILED. Watch list defaults ON but the car's
  perception is never prompted with it (no list sighting reaches a report); a
  new step with bars is needed to turn `watch=` on (B5 candidate: batched encode).

## Push queue after them (one at a time)

3.307.B (session_01JbXvZsnpxMcXD7XzYXyA86), 3.230.D (session_01JbXvZtucGaNwHfX5vLqPPN,
plan/3.230-d-keepout-r1 @ 791b8bcd), 3.313 (session_01JbXvZqjw1YL4kpjNsY7Umw, cbd58ed9),
3.305 (session_01JbXvZrFSJE1k19EsAWizBm, plan/3.305-coverage-run-failures-r1 @ 6e739361;
waits for 3.314 to land, then rebases and drops its test_ui_stage3.py and
test_wheel_feedback.py versions), 3.70.S9 (session_01JbXvZpDsE85WXHSnofateW,
plan/3.70-s9-chord-limit @ d567199c; houses D1 FAILED 56 vs 57, ProcTHOR D1 met
728 vs 705; wide tier ships under room_label_doors, which stays OFF).

## Building

None after 3.178.B's push: both slots are free. The board's free list is all
Rover/Jetson/desktop work or fenced (3.302.B by claim/3.263). Open new cloud
steps under delegation (the worker runs `new`).

## Owed records (once the queue is quiet)

* MERGED-STATE lines: 3.296, 3.297, 3.298, 3.299, 3.301, 3.230.C, 3.302.A, 3.70.S8,
  3.300, 3.318, 3.304, 3.306, 3.319, 3.178.B, then each queue item; CLAUDE.md 3b's
  3.70 and 3.230 lines; the open-step count line in PLAN-ros-alignment.md.
* DESKTOP-QUEUE deletes (rule 11's checks): `plan/3.230-mat-edge-stuck{,-r1,-r2}`,
  `plan/3.302-timing-retries`, `plan/3.70-s8-room-coverage{,-r1}`,
  `plan/3.305-coverage-run-failures` (old), `plan/3.230-d-keepout` (old),
  `plan/3.313` (stale remote), `plan/3.318-hardware-close-idempotent{,-r2}` +
  `claim/3.318`, `plan/3.304-spec-verify-3`, `plan/3.306-small-fixes-1202c`,
  `plan/3.319-index-rebase-dupes{,-r1}`, `plan/3.178-b-closeout` after it lands,
  `claim/3.300` (origin refuses; the user frees it), each later landed branch.

## Findings to carry

* Background pytest inherits an ignored SIGINT (3.305; its three tests fixed).
* `ready` (6-11 min) is slower than dev moves: 3.300 took 5 tries, 3.318 4; the
  gate reuses a pass by change id after a clean rebase (3.320), which helps.
* HardwareRobot double close: fixed at the source by 3.318.

## Quota

No /usage reading since 84 % at ~03:00 UTC 12-02 (before the reset). Five-hour
window `allowed`, no overage, at 04:58 UTC 12-03.

## Ledger (cloud, 12-03)

| date | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|
| 12-03 | ...qCUfD6 | 3.318 (new) | sonnet | 1.5 h | 03:10 | 04:58 | B1-B4 met | c1ef0381 |
| 12-03 | ...rgFnSNM | 3.319 (new) | sonnet | 2 h | 03:10 | 05:29 | B1-B4 met | 06893106 |
| 12-03 | ...ro4KXC | 3.304+3.306 | sonnet | -- | 12-02 20:27 | 05:24 | landed | b608aa3f |
| 12-03 | ...qwotUHs | 3.178.B close | sonnet | 0.75 h | 04:59 | 05:26 | closed; pushing | |

## Addendum ~05:55 UTC

* 3.178.B close-out LANDED at 6b35a328 (claim released; remote branch delete unconfirmed, keep it on the desktop list).
* The board now lists 3.304.A-E and 3.306.A/B/E as `free`: they landed in b608aa3f but their Steps rows were not set to done. Fix the rows in the owed-records docs push.
* CLAUDE.md 3b says the twin is live from 1b527640 (3.314, another orchestrator's deploy). 3.303 still owes its own deploy after it lands.
* 3.303 LANDED at 26e74a8b (app.js: dead fetchDistance() removed; 3.303.D has no Thermos record, a 4-line deletion, accepted). Twin DEPLOYED from 26e74a8b: invalidation I6IOF6YPYIA6NN5EBC2TM00CIQ Completed; `<base>` = v/2026.12.0-26e74a8b1fa5/, app.js parity OK. Add `plan/3.303-small-fixes-1202b` to the desktop deletes.
* Next push turn: 3.307.B (session_01JbXvZsnpxMcXD7XzYXyA86), not yet told.
* 3.307.A+B LANDED at d168ecf3 (planner off, unwired; bars 6 and 9 FAILED as written). Open: B2 (wiring; fenced by 3.263 and 3.304's rows), N (house-36 nondeterminism), C (the user: spending + POST /plan), D (rover). Desktop delete: `plan/3.307-planner-c8`.
* 3.230.D told "push to dev" ~06:27 UTC; 3.313 next, then 3.305 (after 3.314), then 3.70.S9.
* 3.230.D LANDED at da9c9c04 (held_keep OFF; rebased past 3.312, conflict in explore._tell_nav resolved by the worker and reviewed). Board now shows 3.230.D and 3.307.B2/N as free: fix 3.230.D's Steps row to done in the owed-records push. D7 (desktop) needs the owed wiring first (fenced by 3.263). Desktop deletes: `plan/3.230-d-keepout`, `plan/3.230-d-keepout-r1`.
* 3.313 told "push to dev" ~07:02 UTC.
* 3.313 LANDED at cd4f2788 (113 checked / 6 corrected / 1 unverifiable; twin + control-api ENG re-dated though only the checked cells were re-checked). Desktop delete: its stale remote plan branch (`plan/3.313-spec-verify-twin-cells`).
* 3.305 told "push to dev" ~07:34 UTC (3.314 landed 1b527640): drop its test_ui_stage3/test_wheel_feedback versions; EBADF forgiveness likely moot after 3.318. Then 3.70.S9 is the last queue item.
* 3.305 LANDED at 2356b218 (felt-sweep SIM_FLOOR_BAND leak, board_lock SIGINT, ui_shutdown wait, CLAUDE.md 6 coverage command `-m "not timing"`); took 3.314's test files (EBADF forgiveness gone, moot after 3.318). Criterion 2 FAILED as written: the 3 survey/walk-dist pins wait on the desktop's check (platform vs drift), not re-pinned. Desktop deletes: `plan/3.305-coverage-run-failures{,-r1}`, `claim/3.305{,.A,.B,.C}`.
* 3.70.S9 told "push to dev" ~08:02 UTC: the last queue item.
* 3.70.S9 LANDED at 5cf310c0 (wide tier 1.8 m / 0.9 m under room_label_doors, OFF; ProcTHOR held-out all bars met incl. D1 728/705; houses D1 FAILED 56/57). Owed: S8+S9 text in mission ENG when 3.263 releases. Desktop delete: `plan/3.70-s9-chord-limit`.
* **The push queue is EMPTY (~08:36 UTC).** Nothing building. First jobs for the next orchestrator: (1) the owed-records docs push (MERGED-STATE lines, CLAUDE.md 3b's 3.70 / 3.230 / 3.178 / 3.307 lines, the Steps rows 3.304.A-E, 3.306.A/B/D/E, 3.230.D to done, the open-step count), (2) one DESKTOP-QUEUE entry with every delete listed above, (3) fill both slots with new cloud steps (candidates: 3.307.N house-36 nondeterminism; a batched list encode for 3.178's B5; SIGINT guards for other tests that signal children).
