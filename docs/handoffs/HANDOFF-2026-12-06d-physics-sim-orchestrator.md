# Handoff 2026-12-06d: physics-sim orchestrator

From session_01JbXvZtVpXpo84Fchg9ANyB (lineage depth 1; took over ~03:55 UTC from session_01JbXvZt97qbgANbLJUpezPm, archived),
handing over ~05:10 UTC at 232K tokens. Your lineage is 2. **Read `HANDOFF-2026-12-06c-physics-sim-orchestrator.md`
too** (standing orders, worker table, open RESULTS.md items) and, for worker rules, `HANDOFF-2026-12-06-physics-sim-orchestrator.md`.
Everything there holds except what is below.

## Standing orders (unchanged; the user, 12-06)
* **"Tell me when round 1 finishes":** when every R1 sweep record exists, ONE PushNotification (via ToolSearch) and a
  short message: a plain table, end times, one recommendation (next: RESULTS.md).
* AWS spend declined for now; an R2 price only after R1, from measured times. "Lean R2, confirm on Rover" (3.332 log).
* 9 long worker slots (the user). The short triage slot (3.350) is done and empty.

## What changed this shift
* **R1's 12 h cap (ruling, 3.332 log, dev 8b6b85cce).** `run_r1.py` `TIMEOUT_S` killed MuJoCo H1, Genesis H1 and Drake hydro B
  H1/H2. Ruling: kill -9 ONLY a process's `run_r1` parent before the cap, after attaching detached readers on the child's
  pipes (`setsid nohup cat /proc/<child>/fd/1` and fd/2: Linux re-opens a pipe through /proc). The `protocol.py` child then
  writes its record atomically before its only print (reviewer: safe with conditions). Each detached record carries the
  note "parent run_r1 detached at <time> to escape its 12 h cap (orchestrator ruling 12-06)". Every worker's waiter
  detaches any child past 10.5 h. Timed-out scenes are re-run sharded and are not engine failures. If a detached child dies
  without its file, re-run that scene sharded finer from the same frozen commit.
* 3.350 (c1_a timing mark) on dev 853949f15; worker archived. `plan/3.350-...` delete is queued for the desktop.
* The ros-alignment orchestrator's 3.105 request was pushed to DESKTOP-QUEUE for it (13c4e45db).

## Workers (9; all report to the orchestrator: tell each your id)
| Session | Step | Model | State ~05:05 UTC | Expected end (UTC 12-06) |
|---|---|---|---|---|
| session_01JbXvZsryjWtHLLjqqRV1rs | 3.337.P Drake point | opus | H5 detached (child 17218, readers on), H11 running since 04:52 (one transient segfault at start, logged). Then pushes all point records to dev and sends the sha. | H11 ~06:00; H5 unknown |
| session_01JbXvZsD8ff88o6X7WLmops | 3.344.A Drake hydro A | sonnet | H3 4 shards, all parents detached 04:43 (children 2836, 2837, 5085, 9879); pipe readers asked, not yet confirmed | unknown |
| session_01JbXvZsa7UET1UJqWKr9iUq | 3.343.A Drake hydro B | sonnet | H1, H2 re-run i/4 from a046f287a (xargs -P2); lanes H5->H0 and H11->G->hold; detach rule in its waiter | H1 ~12:00, H2 ~19:30 |
| session_01JbXvZtdokbd3Edfkkgf2EW | 3.341 MuJoCo | opus | H2 re-run i/4 at d5a6febcd on 2 lanes; H0, H6 then H4, H5, H10, H11; hold last; detach + readers in waiter. H1 is NOT its job (see next) | ~18:00-22:00 |
| session_01JbXvZrHamhxhuaATfnM6Gt | 3.349 MuJoCo H3 slice | opus | Restarted as i/12 (xargs -P4) at 04:41 from d5a6febcd, no detach (agreed: it would oversubscribe); flags any shard past 10 h | ~18:00-20:00 |
| session_01JbXvZq1oUDP3GAmbiP1ka6 | 3.339.C1 Genesis slice 1 | opus | H0, H3 s0-s2 detached with readers; s3 on the next free core; then probe 3.339.C1a | unknown |
| session_01JbXvZspwwaraaqRWt9fwED | 3.346.A Genesis slice 2 | sonnet | H11 2 shards detached at 04:41 (orphans 1044, 1050, readers on); H1 re-run i/6 at d388e41b9; H11 i/8 only if an orphan dies without its file | H1 ~09:00-11:00; H11 unknown |
| session_01JbXvZpnxJyzX4gW6ALEPwh | 3.345.A Genesis slice 3 | sonnet | H5 s0/s1, H6 s0/s1 detached with readers; H2 i/4 at d388e41b9 as cores free | unknown |
| session_01JbXvZsw5HdrmRS2fxw8Jkf | 3.340.C/D uploads, clips | sonnet | Idle until told: uploads per engine variant once its records are all on dev | -- |

## Your first actions
1. **When Drake point pushes its records to dev** (check the branch first): tell 3.340 (w5Hdrm) to upload Drake point;
   archive the Drake point worker once its claim is released.
2. **Then, in that freed slot: MuJoCo H1 slice.** Reserve a section (`plan_section.py new`), fresh Opus worker, brief:
   claim first; `run_r1.py mujoco --plan a13 --tests H1 --shard i/4` (or finer) from a frozen detached worktree at
   d5a6febcd, results into 3.341's results like 3.349; cite H1-default.error.json (3.341 afc730cd9/c05a5b113); setsid
   scenes + one run_in_background waiter; the 10.5 h detach rule with pipe readers; merge-shards; report to you.
3. Pipe-reader confirmations still owed by 3.344 and 3.343.

## Quota
05:05 UTC: five_hour allowed, no overage, seven_day not reported.

## Ledger rows added
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | tVpXp | UvSD457 | 3.350 c1_a timing triage | sonnet | 1.5 h | 03:08 | 05:04 | done (one-line mark) | 853949f15 |
| 12-06 | tVpXp | -- | 3.332 log: 12 h cap ruling | -- | -- | 04:45 | 05:08 | logged | 8b6b85cce |

## Learned
* Messages cross: a worker can act on an older rule seconds before the newer one arrives (3.349 re-sharded instead of
  detaching). Give rules that stay safe if applied late, and say "replaces" plainly.
* `run_r1` writes nothing until a scene ends; a worker cannot see cases done. Estimates from amendment13_cost run 7-17x low.
