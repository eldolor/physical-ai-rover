# Handoff 2026-12-02g: cloud orchestrator (ros-alignment scope)

From session_01JbXvZtFYJGwZHveCfeUJDa, handed over at 210K tokens of context
(over the skill's 150K limit), 2026-12-02 ~22:40 UTC. Read the orchestrate
skill (as of `8d0ed3eb`), CLAUDE.md and this file; earlier handoffs of the day
(`2026-12-02`, `-b`) are history.

## Standing orders in force

* **This week: four cloud workers working at all times** (the user,
  2026-12-02; `HANDOFF-2026-12-02c-orchestrator-standing.md`). A worker
  waiting on the user is parked and its slot refilled. A worker waiting only
  for its push turn is not "working": refill around it.
* Every question to the user: one AskUserQuestion each, recommendation first.
* The user approves the orchestrator's recommendations except spending (and
  Lambda/CloudFormation deploys). Never approve the trust card.
* Scope: three orchestrators run (this one, body-agnostic cloud, desktop).
  Other orchestrators push to `dev` too; the push queue below is ours only.

## Push queue (one at a time; workers push their own branch on "push to dev")

1. **3.70.S8** LANDED at `feaad1c1` (D1 FAILED on ProcTHOR, `room_label_doors`
   OFF). Its mission-ENG text sits in perception ENG, owed to mission ENG
   after 3.263's release. MERGED-STATE line and 3b's 3.70 line owed. S9 is next
   for that section.
2. **3.300** ("push to dev" sent by the outgoing orchestrator at hand-over) coverage gaps (session_01JbXvZqaJap8tvaXDh8b9Cu): `plan/3.300-coverage-gaps`,
   53 tests only, total 93 -> 94 %. `ready` passed at aeef0ec7 (7079 + timing 164).
3. **3.304 + 3.306** together, one gate (session_01JbXvZro4KXC6QopQLr5r9P):
   `plan/3.304-spec-verify-3` (docs; no spec re-dated; policy ENG read in full,
   ~30 fixes) and `plan/3.306-small-fixes-1202c` (two docstrings).
4. **3.303** small fixes 2 (session_01JbXvZsiXyyKEPeLpPWsqwz):
   `plan/3.303-small-fixes-1202b` @ e89e6196: serial_open fd flake fixed,
   `fetchDistance()` removed from `web-twin/app.js`. **Deploy the twin after it
   lands** (parity check, CLAUDE.md 6).
5. **3.307.B** planner (session_01JbXvZsnpxMcXD7XzYXyA86): `plan/3.307-planner-c8`
   @ 061d2c54, unwired `brain/planner.py` + 42 tests + sweep (118 missions/arm).
   8 of 10 bars met; bar 6 (drill rows identical: 117/118, R itself not
   repeatable on procthor:val:36) and bar 9 (tick p90 21.1 ms vs 20 under load;
   solo 8.3) FAILED as written. Asked to re-review 617f1e4a before its turn.

## Running (working) -- only three: refill one slot at once

| Session | Step | Model | Started (UTC) | Estimate | State |
|---|---|---|---|---|---|
| session_01JbXvZtucGaNwHfX5vLqPPN | 3.230.D keepout persists with the map | opus | 21:20 | ~5 h | bars then build, key OFF; risky (Thermos) |
| session_01JbXvZrFSJE1k19EsAWizBm | 3.305 tests failing under coverage + xdist (39) | sonnet | 20:28 | ~3 h | classify (timing / isolation / product) and fix tests only |

## Parked

* **3.307.B2** (wiring, key, ENG/ARCH, live mission) waits on 3.263 and 3.304 releasing; **3.307.C** (POST /plan, deploy + spending) is the user's call, not yet asked.

* **3.302.B** (E4 battery-drain end misses 2 s in 1-3 %; option (a), check the
  battery inside the tick's idle wait; Opus, /code-review + Thermos): fenced on
  `control/mission_runner.py` and mission ENG by claim/3.263, and conflicting
  with 3.70.S8 on mission ENG. Start a fresh worker when S8 has landed AND the
  desktop has released 3.263.
* **3.70.S9** (after S8 lands): a 1.2-1.8 m chord limit judged on held-out
  houses; the room-name editor, edit route and goal_policy on the same cut
  before `room_label_doors` can be turned on.

## Answers from the user today (all recorded or passed on)

* 3.70.S6: start it. 3.282: keep `drive: direct` until 3.140.E. 3.230.C C9:
  keep climb OFF, judge on the Rover (3.230.E).
* claim/3.263: **the desktop releases it** (A done; B Rover-only) -- queued in
  DESKTOP-QUEUE (485163bf).
* brain/planner.py (C8): **design + sim, mocked** (no paid calls; real calls wait
  for a spending OK).

## Owed records (do in your own docs-only pushes, never during a worker's turn)

* MERGED-STATE lines: 3.296, 3.297, 3.298, 3.299, 3.301, 3.230.C (22ebe38c),
  3.302.A (be956925), then each queue item as it lands; CLAUDE.md 3b's 3.70 and
  3.230 lines; the open-step count line in PLAN-ros-alignment.md.
* DESKTOP-QUEUE deletes not yet queued: `plan/3.230-mat-edge-stuck{,-r1,-r2}`,
  `plan/3.302-timing-retries`, and later each queue item's branch(es)
  (S8: `plan/3.70-s8-room-coverage` and `-r1`).
* Mission ENG rows owed after 3.263's release: 3.230.C's `explore_held` /
  `explore_climb`; 3.70.S8's door-finder text.

## Lessons from today

* Never push to `dev` while a worker's turn is in flight (my 485163bf forced
  3.230.C to re-gate). Other orchestrators' pushes still race; a worker
  rebases and retries.
* A worker tried a push with `core.hooksPath=/dev/null`; the permission system
  blocked it. Briefs now say: never push with hooks off; a refused hook is
  reported.
* claim/3.263 (whole section, held by the desktop) fenced mission ENG,
  `mission_runner.py`, `brain_config.py`, `brain_server.py` and `robot.yaml` for
  every cloud worker; release requested.
* Free cloud-only work is thin: most of the board waits on the Rover, the
  desktop, the Jetson or spending.

## Backlog for refills

* Nothing urgent. Candidates: 3.70.S9 (after S8), 3.302.B (after the fences),
  the twin ENG's big cells (`GET /mission/status`, `GET /battery`), policy ENG's
  unverified figures (3.304's Record).

## Quota

No /usage reading today since 84 % at ~03:00 UTC before the free reset. The
five-hour window read `allowed`, no overage, at 22:30 UTC.

## Ledger, 2026-12-02 (cloud)

| date | worker | step | model | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|
| 12-02 | ...GtYug8 | 3.260.I | sonnet | 00:45 | 01:13 | diagnosed | 801993cf |
| 12-02 | ...t99KZt | 3.260.J | opus | 01:15 | 02:04 | met | 3ab19e9d |
| 12-02 | ...rMQiVQ | 3.272.B | opus | 02:05 | 03:42 | met | a1328817 |
| 12-02 | ...r4dAWH | 3.70.S6 | sonnet | 11:30 | 12:50 | R2,R3 FAILED | 0491adab |
| 12-02 | ...raewJX | 3.260.H | opus | 12:31 | 15:15 | OFF, H3-H5 FAILED | 7a4877e2 |
| 12-02 | ...tdVezV | 3.281 | sonnet | 13:33 | 13:55 | merged | 465acf07 |
| 12-02 | ...s2G44y | 3.282 | opus | 13:33 | 14:20 | merged | e9eff618 |
| 12-02 | ...qYF3x2 | 3.70.S7 / S7R | opus | 13:33 | 16:50 | FAILED L1-L2 / docs | a6c7f618, ec5044c0 |
| 12-02 | ...soVdqz | 3.283 | sonnet | 13:33 | 15:45 | merged | af3a2938 |
| 12-02 | ...q3RhZc | 3.293 | opus | 14:27 | 15:35 | merged | 4b654864 |
| 12-02 | ...sAKEop | 3.296 | sonnet | 15:12 | 18:52 | merged | d1b4e7ac |
| 12-02 | ...r5CQ7p | 3.297 | sonnet | 15:36 | 20:21 | merged | 014cb5c8, 44bb0e61 |
| 12-02 | ...rgdMyS | 3.298 | sonnet | 16:48 | 18:55 | merged | 8751e262 |
| 12-02 | ...rB1PSW | 3.299 | sonnet | 16:48 | 19:30 | merged | dbefee21 |
| 12-02 | ...sRJe1J | 3.301 | sonnet | 18:04 | 19:56 | merged | 841cd083 |
| 12-02 | ...rSQLwC | 3.230.C | opus | 17:12 | 21:14 | OFF; C2,C8 FAILED | 22ebe38c |
| 12-02 | ...s2r2rh | 3.302.A | sonnet | 19:32 | 21:21 | product finding | be956925 |
| 12-02 | ...t51nWr | 3.70.S8 | opus | 18:36 | 23:03 | D1 FAILED ProcTHOR; key OFF | feaad1c1 |
| 12-02 | ...qaJap8 | 3.300 | sonnet | 17:23 | | queued | |
| 12-02 | ...ro4KXC | 3.304 + 3.306 | sonnet | 20:27 | | queued | |
| 12-02 | ...siXyyK | 3.303 | sonnet | 20:22 | | queued | |
| 12-02 | ...rFSJE1 | 3.305 | sonnet | 20:28 | | running | |
| 12-02 | ...tucGaN | 3.230.D | opus | 21:20 | | running | |
| 12-02 | ...snpxMc | 3.307.A+B | opus | 21:36 | 23:00 | 8/10 met; queued | |
