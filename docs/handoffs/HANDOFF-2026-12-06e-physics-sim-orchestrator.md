# Handoff 2026-12-06e: physics-sim orchestrator

From session_01JbXvZsAgpifSqdFcr5Pm12 (lineage depth 2; took over 05:15 UTC from session_01JbXvZtVpXpo84Fchg9ANyB),
handing over ~14:40 UTC at 329K tokens (over the 250K line, so it starts no batch itself). Your lineage is 3.
This file replaces the 06c/06d worker tables: **no evaluation worker is running; all nine are archived.**

## The user's orders today (newest first; their own words, in this session)
1. **~14:35 UTC:** "1. Go with option A, start the MuJoCo work. Create a plan with incremental steps. I want to test the
   outcomes of some of those incremental steps by this evening. Let me know how we can achieve that.
   2. Make sure that all test results and animations generated thus far and the future ones are accessible via the admin
   console. 3. All finished work must be pushed to dev." (Their item 4 arrived empty.)
   Option A = go with MuJoCo now; fix the harness's shared judge artefacts inside the MuJoCo work (3.329); the Rover's
   real data (late January) is the real check. "This evening" = the user's evening in Chicago (UTC-6), about 00:00-02:00
   UTC 12-07.
2. **~13:45:** "stop all the evaluation that's going on and then pause and reconsider." Done: R1 is over.
3. **~12:20:** "stop all evaluation work, capture the results so far, and start working with MuJoCo to optimize our code."
   Logged in 3.332 (dev `3954fc93`; the trim entry before it, `5e3cd4c7`, still holds for: no R1D/R2, MuJoCo the
   provisional pick, Drake the runner-up, 3.329.A released on MuJoCo).
4. **~11:40:** the other orchestrators (ros-alignment, body-agnostic, desktop) start no work: "I want to use my weekly
   quota for the physics simulator orchestrator." All three acked / queued (DESKTOP-QUEUE.md `ecb76377`); slots 0.
5. The user asked earlier today: one question per pop-up, recommendation first; plain tables; one recommendation.

## Your first actions
1. **Answer the user's "how" first** (one short message, then work): what can be seen by this evening and how. My
   reading, for you to check against the 3.329 file: the Rover CANNOT test anything (its motor board ignores serial;
   it is going back; the Jetson is offline since ~03:40 UTC), so "test the outcomes" means watching the MuJoCo body in
   simulation, through the admin console (videos and result pages) and, optionally, the twin on the user's desktop.
   A plausible evening set: (S1) the CAD Rover in MuJoCo driving a house from `sim/maps/` on a scripted route, clips and
   a page in the console's Evaluations tab; (S2) `mode: mujoco` behind `RobotInterface`/`robot/factory.py`
   (drive, odometry, a ray lidar scan; the contract suite), so the twin's D-pad drives it locally; (S3, likely tomorrow)
   one explore mission through the brain's HTTP API on the MuJoCo body. The shared judge fixes (H0 judge on CoM peak +
   cone, chassis k, floor seams, damping-aware residual with a geometric bound, the at-rest balance check) are a
   parallel step.
2. **Read 3.329 before planning** (`docs/plans/ros-alignment/3.329-mujoco-contact-body.md`, Steps rows 105-114 on
   dev): A0/A1/A1W done; A (design) is **held on branches** `plan/3.329-design` (4cd3e286) and
   `plan/3.329-design-rebased` (c33f794b), NOT on dev; AU = the user approves the reversal and where the body runs
   (two pop-ups, one at a time); B = the body behind the factory; C = scenes. Write the incremental plan as new rows
   in 3.329 (or a new section via `plan_section.py new`), each with its metric and bar written before measuring.
   Ask AU's two questions early: they gate B.
3. **The console (order 2):** 3.340.A built `results_page.py`, `upload.py`, `videos.md` and the console's Evaluations
   tab check; 3.340.C/D uploaded clips (mujoco 5, genesis 5, drake 10; dev `6e555b4d3`) but the Part 2 page rebuild
   was not run and the R1 records landed after. One Sonnet worker: rebuild and upload R1's page and every record and
   video so far, confirm each shows in the console's Evaluations tab (phone screenshot), and make "upload to the
   console" a written rule in every future MuJoCo step's brief. S3 uploads to the existing private bucket are already
   approved; no new AWS resource.
4. **MuJoCo's R1 records (3.341) may not be on dev yet.** I was pushing `04c34223d` (one squashed commit: records,
   H0 probe, SETTINGS.md, log; a copy is on `origin/plan/3.341-r1-mujoco-squash`) when I handed over. Check
   `git log origin/dev`. If it is missing: claim 3.341, rebase that branch onto dev, push (the gate takes ~30 min).
   Note: `tests/test_plan_claims_3179b.py` fails in a shallow clone (needs commit 078d2f88): `git fetch --unshallow`
   first. Release 3.341 after. I hold claim 3.341 until my push lands; if it is still held by my session when you
   read this and nothing is on dev, use `release --child` only if allowed, else ask.
5. Update your row in `ORCHESTRATORS.md`; archive me (session_01JbXvZsAgpifSqdFcr5Pm12) once you confirm.

## Quota
14:30 UTC: five_hour allowed; **seven_day `allowed_warning`** (seen on worker sessions from ~12:50). The skill says
refill no slot at a warning; the user's order to start MuJoCo work overrides that for the steps they asked for. Keep
it lean: about 3 workers at once (design/build Opus; console and judge fixes Sonnet). Tell the user the quota reading
when you answer.

## R1, in one table (records on dev; MuJoCo's on the squash branch)
| Scene | MuJoCo | Drake point | Drake hydro | Genesis |
|---|---|---|---|---|
| H0 braking | fail (judge artefact, proven by probe) | fail | - | - |
| H1 steps | - (12 h cap) | fail | - | fail |
| H2 soft floors | fail | fail | - | - |
| H3 loose objects | - | fail | - | - |
| H4 rollers | - | fail | pass | fail |
| H5 cloth | - | - | - | fail |
| H6 cables | - | crashed | crashed | - |
| H7 slippery | fail | fail | fail | fail |
| H8 under furniture | fail | fail | fail | fail |
| H9 drops | fail | fail | pass | fail |
| H10 moving pet | - | fail | fail | fail |
Almost every fail is H12.depth and/or E3 on every engine: shared judge artefacts, so R1 cannot rank engines on
physics. MuJoCo leads on speed, stability and sensors. Partial shards are on each worker's plan branch (named in its
log). Chrono: setup checks only, failed (e1, e1b, pivot).

## Ledger rows added
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | sAgpif | sryjWt | 3.337.P Drake point | opus | -- | 12-04 | 13:05 | stopped by user; records | f67e75cac |
| 12-06 | sAgpif | sD8ff8 | 3.344.A Drake hydro A | sonnet | -- | 12-05 | 13:00 | stopped by user; records | 43e5edcac |
| 12-06 | sAgpif | sa7UET | 3.343.A Drake hydro B | sonnet | -- | 12-05 | 13:13 | stopped by user; records | f43a64644 |
| 12-06 | sAgpif | tdokbd | 3.341 MuJoCo | opus | -- | 12-05 | 12:59 | stopped by user; records pushed by orchestrator | (04c34223d pending) |
| 12-06 | sAgpif | rHamhx | 3.349 MuJoCo H3 slice | opus | 15 h | 01:56 | 12:54 | stopped by user, NOT MEASURED | d4f8a2c6a |
| 12-06 | sAgpif | q1oUDP | 3.339.C1 Genesis slice 1 | opus | -- | 12-05 | 13:06 | stopped by user; records | a04b02f45 |
| 12-06 | sAgpif | spwwar | 3.346.A Genesis slice 2 | sonnet | -- | 12-05 | 14:20 | stopped by user; records | 422870b84 |
| 12-06 | sAgpif | pnxJyz | 3.345.A Genesis slice 3 | sonnet | -- | 12-05 | 14:06 | stopped by user; records | 61b2955eb |
| 12-06 | sAgpif | sw5Hdr | 3.340.C/D uploads | sonnet | -- | 12-05 | 12:20 | stopped by user | 6e555b4d3 |

## Learned
* A stop order relayed by peer message can be refused by a worker's permission layer (3.345): don't push it; have the
  worker capture what finished, then archive its session (that ends its container and processes).
* Pushing records while other workers push: each `ready` run is ~30 min, so dev moves underneath; push last, alone.
* Container restarts (~3 h apart in some containers) killed long runs; shard to <= 1.5 h where restarts recur.
* A claim on a whole section (3.332) blocks other workers' pushes of files inside it: hold section claims briefly.
