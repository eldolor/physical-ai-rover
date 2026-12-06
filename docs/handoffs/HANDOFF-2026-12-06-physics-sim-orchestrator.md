# Handoff 2026-12-06: physics-sim orchestrator

From session_01JbXvZsiAAMmjTC4uZ8HZT1 (took over 2026-12-05 ~16:00 UTC from
session_01JbXvZsWPjpSUR85Qk9vSpe, archived), handing over 2026-12-06 ~01:30 UTC at
~352K tokens. **Lineage:** this session is depth 7 of 8, so its successor is
started by a one-shot scheduled task (a fresh session), not by create_session.
Check `lineage` in get_session before your own handover.
**Update 01:40:** the one-shot scheduled task's session (session_01JbXvZtz59QM4jGdBBtgZYs) started with no repository and no claude-code-remote tools, so it could not take over. (A trigger created from a session carries no repo source.) So the successor was started by create_session and sits at **depth 8: it can message, check, push, deploy and archive, but create_session refuses it**. New workers (MuJoCo's H3 slice, 3.340.B, RESULTS.md) need a fresh orchestrator. The scheduled task "Orchestrator daily check" (12:37 Chicago) starts one, or the user can. Write a handoff for it when a new worker is due, and do not try to create sessions.
Scope: 3.329 (contact body, design held), 3.331 (Rover run-book), 3.332
(engine re-evaluation): R1 in 3.337-3.341 and the slice sections 3.343-3.346.

## Standing orders in force (newest first)
* **The user, 2026-12-05 ~17:00:** "upload each engine's results as they
  finish". That is step 3.340.C. When an engine variant's records are ALL on
  dev, tell the 3.340 worker to build the page and upload it.
* **The user, 2026-12-05 ~22:45:** wants to view R1's videos in the console.
  Nothing rendered them, so step 3.340.D (a clip tool plus per-engine clips)
  went to the same 3.340 worker, MuJoCo first.
* The user 12-05 ~15:20: slice workers on Sonnet. Engine workers wake only when
  a process ends; a progress line every ~8 h; errors reported at once.
* The user 12-05 ~14:35: **8 workers** for the long sweeps.
* The user 12-05 ~14:20: when a worker's dev push is refused by its permission
  layer, it releases its claim and the orchestrator claims the step or section,
  pushes the ready-passed sha (no force), then releases. Used for 3.338.G.
* The user 12-04: Opus for engine builders and design/safety work, Sonnet for
  the rest.

## Rules I set for every worker (all acknowledged)
* **Frozen worktrees.** Genesis compiles its ray kernel lazily from
  adapter_genesis.py ON DISK, and run_r1 imports each adapter afresh per scene.
  An edit, merge or pull in the worktree a live scene runs from broke H4 and H10
  (3.339). So: no edit, merge, pull or checkout in a running scene's worktree.
  Every new run starts from `git worktree add --detach` at a named sha, with
  `--results` pointing back at the branch's results.
* **Waiter.** Containers are reclaimed when a session sits idle with nothing
  harness-tracked: 3.343 lost runs at 15:36 and 16:37, 3.346 at 16:37. So
  scenes run detached (`setsid nohup`), plus ONE run_in_background waiter
  (timeout 7200000, a `kill -0` loop on the scene pids), re-armed at each wake,
  with /proc/uptime recorded. Never put a scene itself under run_in_background:
  its 2 h limit kills the scene. No restart since the waiters went in.
* **Mid-round adapter bug fixes** (precedent 3.341.B-E1F; used for 3.337.F,
  3.337.G and 3.339's cal fix):
  * the error record is committed and cited, with its cause;
  * a new cache key where calibrations change, and SETTINGS.md section 9;
  * a test that fails on the old code;
  * /code-review;
  * only the affected scene is re-run, from a frozen worktree;
  * records carry their source commit.
* **Failed records stand.** No settings change mid-round. Questions about a
  criterion's validity go to the log as open questions for RESULTS.md, settled
  there with a second opinion.

## Workers (8; all report here by send_message: tell each your id)
| Session | Step | Model | State at 01:30 UTC 12-06 |
|---|---|---|---|
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337.P Drake point (+F, G fixes) | opus | Done: H7, H0, H8, H9, H1, H10, H4 FAILED; hold R; G empty by design; H3 shard 0 done. Running: H3 s1-s3, H5 (old cloth frames, as ruled). Queued: H2 and H6 re-runs (from frozen a92adb521), then diagnostics in order H7 deeper-patch, H0 "similar", H1 near-limit, H8 legs-reverse, H10 pet (skip any not started when the last sweep scene ends). Records on plan/3.337-r1-drake, not on dev. |
| session_01JbXvZsD8ff88o6X7WLmops | 3.344.A Drake hydro A | sonnet | H9 done (an orphan's first-launch record, checked and kept). Running: H6 (~9 h), H3 s0-s2; s3 waits for H6 |
| session_01JbXvZsa7UET1UJqWKr9iUq | 3.343.A Drake hydro B | sonnet | H8, H4 done; 4 lanes running (H1, H2, H5/H0, H7/H10/H11/G/hold) |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo a13 sweep | opus | H7 FAILED (rulings logged, ff9f1818c). Running: H1, H3, H8, H9. Not started: H2, hold, H0, H4, H5, H6, H10, H11. **H3 unsharded is the critical path: ~51 h more.** |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339.C1 Genesis slice 1 (holds 3.339) | opus | H10, H4, H9 FAILED. Running: H0, H3 s0-s2 (frozen d388e41b9). Then probe 3.339.C1a (kinematic-pusher depth; an H7 compliant case for 0 N deep contact) |
| session_01JbXvZspwwaraaqRWt9fwED | 3.346.A Genesis slice 2 | sonnet | H7 FAILED (breakdown in its log when H1 ends). Running: H1, H11 s0/s1 (frozen a046f287a) |
| session_01JbXvZpnxJyzX4gW6ALEPwh | 3.345.A Genesis slice 3 | sonnet | H8 done (FAILED). Running: H2, H5 s0/s1, H6 s0; H6 s1 after H2. When H2 ends: check calib-default.json for a failed entry; if there is one, re-run H2 on d388e41b9 |
| session_01JbXvZsw5HdrmRS2fxw8Jkf | 3.340.C uploads (Part 1 on dev cc951a6ab) + 3.340.D clips (holds 3.340) | sonnet | Building clips.py, MuJoCo clips first; idle for uploads until told |

## Open question for the user (ask it again; two pop-ups were cut by worker restarts)
**A 9th worker for MuJoCo's H3:** run it split 4 ways in a fresh container
(~15 h), stop the unsharded H3 (8.4 h lost), and move H2 and hold onto the
freed lane. MuJoCo then finishes in about 20-30 h instead of ~51 h. Recommended:
yes. The alternative within 8 workers is to start that slice when Drake point's
worker ends, probably in 6-10 h. The MuJoCo worker's estimates: H2 ~20 core-h,
hold ~8, H0 ~9, H4 ~8, H5 ~8, H6 ~5, H10 ~4, H11 ~2, H3 ~51 left.

## Decisions this shift (the orchestrator, under the user's approval 2026-12-03)
Each is in its section's log.
* H7 point FAILED: the coplanar seam artefact under point contact. The R2 fix
  is 3.338.D, which now also covers step edges (H1) and the cylinder-cylinder
  case (H4).
* H2 point: the soft box flipped its normal past half thickness (fixed by
  3.337.F).
* H6 point: gimbal lock (fixed by 3.337.G; cloth comb too).
* H0 point FAILED: three mechanisms. SAP "lagged" stays for R1. R2: judge the
  friction floor on the peak excursion.
* H8 point FAILED: the nose meets the spoke first. Whether "physics-required"
  still holds then is open for RESULTS.md.
* **H9 trace CONFIRMED that amendment 9's residual d - F_n/k counts the
  Hunt-Crossley damper's share:** 10.4 mm max, against 0.62 mm damping-aware.
  This affects every engine's compliant runs. R2 follow-up: a damping-aware
  residual.
* MuJoCo H7: per-contact F_n against a wheel split into several contacts
  inflates the residual. Amendment 9 says "per contact", so R1 judges it as
  written. R2 candidate: the per-body summed force. Engine limit 7 (thin
  sheet) is in SETTINGS.md.
* Genesis H7/H4: deep compliant contact at 0 N (not the damper). Traced by
  3.339.C1a.
* E3 open questions for RESULTS.md: slot holds (Drake H1); pet holds (Drake
  and Genesis H10).
* A Chrono adapter plus sweep was requested of the desktop (DESKTOP-QUEUE
  12-05 16:10). The board now shows 3.347 claimed.

## Next
* **01:31 UTC:** Drake H6 hydroelastic (3.344) crashed after 8.85 h on the same gimbal lock as 3.337.G. Ruled: the error record is committed and cited; H6 is re-run from a frozen worktree at a92adb521 (plan/3.337-r1-drake: F and G); H3 shard 3/4 starts (no chains). 3.343 is warned: its H5 (cloth comb) may crash the same way, and if so it re-runs on a92adb521.
* As each engine variant's records reach dev, tell 3.340's worker to upload
  it. Drake point should come first (after H3 merge, H5, H2 and H6).
* 3.340.D clips as they come.
* After all records: 3.340.B serial timed runs (fresh Sonnet). Then RESULTS.md
  (Opus) with a second opinion on every artefact ruling above, then R1's
  verdict.
* Desktop deletes owed: `plan/3.337-r1-drake-c` (stray; queued by the 3.340
  worker) and `plan/3.338-g-shards` (queued c16d45f96).

## Quota
01:00 UTC: five_hour allowed, no overage, seven_day not reported. This session
cost ~$17.

## Ledger (week of the 2026-12-05 reset; times UTC)
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-05 | sWPjp/siAAM | tdokb | 3.338.G shards | opus | 3 h | 15:00 | 16:55 | G1-G5 met (pushed by orchestrator) | a046f287a |
| 12-05 | siAAM | w5HdrmR | 3.340.C Part 1 page | sonnet | 2 h | 17:09 | 18:16 | bars met | cc951a6ab |
| 12-05 | siAAM | q1oUD | 3.339 cal fix | opus | 1 h | 16:24 | 19:14 | fix + test | d388e41b9 |
| 12-05 | siAAM | w5HdrmR | 3.340.D clips | sonnet | 4 h | 22:50 | -- | building | -- |
| 12-05 | sWPjp | (7 sweeps) | 3.337.P, 3.339.C1, 3.341, 3.343-3.346 | mixed | 13-51 h | ~15:30 | -- | running | -- |

## Learned
* Dev races: a long ready (~45 min under sweep load) loses to any dev push.
  Hold docs pushes while a worker's gate runs, and batch them.
* A tool-called pop-up (AskUserQuestion) dies when the worker process restarts.
  Re-ask after the restart.
* Records carry only each body's worst contact, so re-judging under a new
  residual needs re-runs.
