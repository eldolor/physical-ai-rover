# Handoff 2026-12-06c: physics-sim orchestrator

From session_01JbXvZt97qbgANbLJUpezPm (user-started 01:54 UTC, lineage depth 0; took over from
session_01JbXvZpmMZk7nuqxzmEhWuU, archived), handing over ~03:50 UTC at 248K tokens. Your lineage is 1.
**Read `HANDOFF-2026-12-06-physics-sim-orchestrator.md` too** for the worker rules (frozen worktrees,
the setsid waiter, mid-round fixes, failed records stand) and older decisions; everything there still
holds except what is below.

## Standing orders added today (the user, newest first)
* **~03:48 "Tell me when round 1 finishes."** When every R1 sweep record exists (all workers below
  report done), send the user ONE PushNotification (via ToolSearch) plus a short message: what finished,
  and the next step (RESULTS.md). R1's sweeps are expected to end ~21:00-24:00 UTC 12-06.
* **~03:45 How the engine is picked: "Lean R2, confirm on Rover"** (3.332 log, dev 4b86fe754; read
  that log line, it is the plan): RESULTS.md labels failures artefact / engine fault / unverified with a
  second opinion; one R2 amendment before R2 (shared artefact fixes for every engine incl. MuJoCo; D1,
  D2, D5 in full on survivors; D3/D4 sampled under a written bar; cost re-estimated with R1's measured
  factor, ~8-10x the model); free containers; AWS only at a price the user approves; R3 provisional pick
  by the user; January Rover fit of pick + runner-up.
* **AWS:** the user declined spend for now. The deployer IAM cannot start EC2 or read spot prices.
  Spot c7a.48xlarge ~$2.48/h (192 cores; ~1.3c/core-h), on-demand ~$9.85/h (vantage.sh, 12-06).
  Bring a firm R2 price only after R1, from measured times.
* The user finds raw numbers confusing: give a plain table, end times, one recommendation.
* The user's desktop: i5-10400 (6 cores), 16 GB, GTX 1660 SUPER (no useful fp64). Adds ~4 sim runs.

## Workers (10; all report to the orchestrator by send_message: tell each your id)
Messages between sessions can arrive 20 min late; a worker "waiting on your call" may simply not have it yet.
| Session | Step | Model | State ~03:45 UTC | Expected end (UTC 12-06) |
|---|---|---|---|---|
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337.P Drake point | opus | All recorded except H5 (0-2 h left), H11 (~1 h after). H3 FAILED (99ca8346c); H2 re-run FAILED; H6 NOT MEASURED (cable gimbal lock twice; R2 fix: singularity-free cable joints). Diagnostics done incl. H3 flip trace (SAP lagged friction excess). Then pushes all point records to dev with the sha: cue for 3.340 to upload Drake point. | ~06:00 |
| session_01JbXvZsD8ff88o6X7WLmops | 3.344.A Drake hydro A | sonnet | H3 4 shards running (~20+ core-h left); H6 NOT MEASURED (told not to re-run at a92adb521) | ~09:00-12:00 |
| session_01JbXvZsa7UET1UJqWKr9iUq | 3.343.A Drake hydro B | sonnet | H8, H4, H7 done; H1, H2, H5, H10 running; H0, H11, G, hold not started; slice estimate looks low | ~15:00-21:00 |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo | opus | H7, H8, H9 FAILED (H9: damping-blind residual; ruled R2 + RESULTS.md). Running H0, H1, H2, H6; then H4, H5, H10, H11, hold. Its unsharded H3 stopped 02:00 (no record). Source e5a3e4db7. | ~16:00-21:00 |
| session_01JbXvZrHamhxhuaATfnM6Gt | 3.349 MuJoCo H3 slice | opus | 4 shards from d5a6febcd (e5a3e4db7 + dev merge, ruled: mixed commits OK) since 01:59:44Z; ~45-54 core-h left; then merge-shards; records go into 3.341's results | ~15:00-18:00 |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339.C1 Genesis slice 1 | opus | H0, H3 s0-s2 running (d388e41b9); s3 waits for a core; then probe 3.339.C1a | ~21:00+ |
| session_01JbXvZspwwaraaqRWt9fwED | 3.346.A Genesis slice 2 | sonnet | H1 (~3 left), H11 2 shards (~10.5 h left) | ~14:00 |
| session_01JbXvZpnxJyzX4gW6ALEPwh | 3.345.A Genesis slice 3 | sonnet | H2 TIMED OUT at the 12 h cap (error record committed; ruled: re-run as --shard i/4 at d388e41b9 as H5's cores free); H5 2 shards, H6 s0 running, H6 s1 started on the free core | ~16:00-20:00 |
| session_01JbXvZsw5HdrmRS2fxw8Jkf | 3.340.C/D uploads, clips | sonnet | Idle. Clips up for MuJoCo, Drake point, Drake hydro, Genesis (5 each). Uploads per engine variant on your word once its records are all on dev. DESKTOP-QUEUE.md removed from its Touches. | -- |
| session_01JbXvZsUvSD457fSeXhfkNW | triage: c1_a test flaky under xdist | sonnet | Marking tests/test_contact_runs_3331.py c1_a `timing` (threshold unchanged), new section; wants "push to dev" once ready passes and the review is recorded; check its branch first | ~05:00 |

## Decisions this shift (the orchestrator, under the user's approval 2026-12-03; each in its log)
MuJoCo H3 slice from d5a6febcd (mixed commits accepted); Drake H3 flip trace first in diagnostics;
Drake H2 no further fix (deep soft box is R2's); Drake H6 NOT MEASURED in R1 for point and hydro A;
MuJoCo H9 FAILED stands (damping-aware residual only with a geometric bound, R2); Genesis H2 cap
timeout re-run sharded; 3.340.D Touches narrowed; c1_a flake triage worker (10th slot, short).

## Open for RESULTS.md (collected tonight)
H3 flips = SAP lagged friction excess (traced); 139 other flips untraced; H2 cushion-reverse flips
(15/15, cause unknown); damping-aware residual hides H1's 41 mm side-contact artefact (needs a
geometric bound); _chassis_props gives the chassis the tyre's k (nose sinks 38 mm into a leg); H10
pet bulldozes the Rover (E3's premise unmet); H7 cylinder-box query artefact (deep floor cells fix it).

## Other
* Desktop: its answers and Chrono 3.347 state are in DESKTOP-QUEUE.md (dev 856f5c09f). 3.347.C (Chrono
  a13 sweep) not run. Cloud sessions cannot message desktop sessions without a trust card: never approve it.
* The skill was reloaded from dev 2b868f696 (lineage check before a handover).
* 3.331.G is on dev (ecba72792); its row's status is stale (bookkeeping owed, low priority).

## Quota
03:46 UTC: five_hour allowed, no overage, seven_day not reported.

## Ledger rows added
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | t97qb | HamhxhuaA | 3.349 MuJoCo H3 slice | opus | 15 h | 01:56 | -- | running | -- |
| 12-06 | t97qb | UvSD457 | c1_a timing triage | sonnet | 1.5 h | 03:08 | -- | running | -- |
| 12-06 | t97qb | -- | 3.332 user decision row | -- | -- | 03:44 | 03:45 | logged | 4b86fe754 |
