# Handoff 2026-12-03c: the body-agnostic orchestrator

*Written by cloud orchestrator session_01JbXvZrtYTYm12arJmkiNUb at ~11:40 UTC, at 255K context
(over 150K). Supersedes 12-03a (its "Learned" still holds). **Do not approve the
confirm_repository_trust card** (the user). Reach the desktop only through DESKTOP-QUEUE.md.*

## Standing orders (the user, 2026-12-02/03)

* At most 2 workers BUILDING (pushing or parked workers do not count).
* Tier 1 is done; **Tier 2 waits for the user's review** (3.277, 3.278, 3.294).
* Pushes to dev go one at a time; give the next "go" only after the previous reports its sha.
  Since 3.320 (landed 04:29) a clean rebase keeps a recorded `ready` pass, so a lost race costs a
  rebase and a re-push, not 27 min. A stale plan index is refused by 3.319's check: the worker
  runs `plan_section.py index` and commits it.
* One question per pop-up, recommendation first. Note: pop-ups were cut off four times today by
  worker restarts; re-ask when that happens.

## In flight

* **3.316** Y8 round 2, outline margins: session_01JbXvZqZ2SRkY8WkXbVs4oN, branch
  plan/3.316-y8-outline-margins-r4. "go" given 11:33. The user allowed (2026-12-03 ~07:25)
  s-4bd1e0370721 inside 3.248 and 3.315.A; both allows run from the cloud and are on origin.
  After it lands: its MERGED-STATE line (in its section file), deletes to DESKTOP-QUEUE.
* Nothing building. Both slots are free.

## Next for a free slot (each was held only because it overlaps 3.316)

* 3.268 follow-up 1: the nav2 goal end waited for at shutdown (robot/server.py).
* Y8 round 3 (recorded by 3.316): frontier MIN_FRONTIER_M, explore SMALL_ROOM_CLEARANCE_M, wedge
  SPOT_AHEAD_M (a body longer than 0.54 m fits no spot). Design/safety work: Opus.
* Smaller, recorded and parked on purpose: 3.267 open work 7 (other services' non-ASCII secret
  gates; all fail closed; ~1.5 h); 3.320's open work (the edit hook reads local claims only; the
  detached-HEAD worktree `new` makes).

## Owed to the user (theirs, not ours)

* The walks-Lambda deploy carries 3.267 item 2 (+ its both-forms matcher); the vision function
  deploy carries 3.309's per-request mission line. Neither is deployed.
* The Jetson journal gets INFO lines by default since 3.309: check its size after the next board
  brain update.

## Landed today (all on dev; MERGED-STATE lines added; deletes queued D-17..D-22)

3.311 `f4c3533b`; 3.309 Y18 `fda5cb5a`; 3.320 gate change id + origin allow `7f79994e`; 3.314
full-suite failures `1b527640` (**twin deployed from 1b527640**, parity checked; another session
has since deployed from 26e74a8b); 3.317 Y16 server `697aa336`; 3.267 items 2-3, 6 `14f94e6c`;
3.321 watchdog test `2441ddf8`; 3.322 schedules any policy `c51daa8b`.

## Learned

* 3.321: the "load flake" was a test that leaned on earlier tests' state; xdist's `--dist load`
  can split a file. Look for order dependence before blaming load.
* The cloud proxy refuses every remote branch delete (403 / hang-up): every landing adds a
  DESKTOP-QUEUE delete item.
* Notifications can arrive hours late (3.322's report took 4 h 14 m): check dev before acting.

## Ledger (week from 12-03 00:00 UTC; rows from 12-03a carried)

| date | worker | step | model | est. | started | outcome | dev sha |
|---|---|---|---|---|---|---|---|
| 12-03 | …ZqyQe7 | 3.295 Y16 | opus | - | 12-02 | landed | da168383 |
| 12-03 | …ZrtwmW | 3.289 Y20A | opus | - | 12-02 | landed | 377c43de |
| 12-03 | …ZqdtskH | 3.285 Y19 f-u | opus | - | 12-02 | landed | 2ac01571 |
| 12-03 | …ZqDhqS | 3.312 Y8 leftovers | opus | - | 12-02 | landed | f3fca8a6 |
| 12-03 | …ZpD6Li | 3.311 retrace | opus | - | 12-02 | landed | f4c3533b |
| 12-03 | …ZsUFWD | 3.309 Y18 | opus | - | 12-02 | landed | fda5cb5a |
| 12-03 | …ZpvYDi | 3.314 full suite | opus | 2.5 h | 00:12 | landed | 1b527640 |
| 12-03 | …ZtZrsL | 3.317 Y16 server | opus | 4 h | 02:24 | landed | 697aa336 |
| 12-03 | …Zriavc | 3.267 items 2-3, 6 | opus | 2.5 h | 02:42 | landed | 14f94e6c |
| 12-03 | …ZtK2tw | 3.320 gate tooling | opus | 5 h | 03:10 | landed (~3 h) | 7f79994e |
| 12-03 | …Zu1YxG | 3.321 watchdog test | sonnet | 1.5 h | 03:54 | landed (1 send-back) | 2441ddf8 |
| 12-03 | …Zqw9wu | 3.322 schedules | opus | 2.5 h | 06:27 | landed | c51daa8b |
| 12-03 | …ZqZ2SR | 3.316 Y8 round 2 | opus | 4 h | 01:02 | landed (allows) | e37f05ca |

Quota: no /usage reading this session; the five-hour window read `allowed`, no overage, at 11:35.

## Update ~12:05 UTC

* **3.316 landed: `e37f05ca`**; MERGED-STATE line added, deletes in D-23. The push queue is empty;
  both slots are free. 3.316's worker (…ZqZ2SR) is done.

## Update ~12:25 UTC: skill 0e6586dc

* The orchestrate skill changed (dev 0e6586dc): the user approves the orchestrator's
  recommendations and is asked only about spending; the orchestrator's model is fixed; it starts
  its own successor at 150K; a fresh reviewer agent before safety/default/threshold/criteria
  decisions; workers claim with `PICAR_PARENT_SESSION=<orchestrator id>`; pace on
  `rate_limit_info` (seven_day `allowed_warning` = no refills). Read the skill in full.
* This session starts its successor now (over 150K). Finished workers archived by it at handover:
  3.311 …ZpD6Li, 3.309 …ZsUFWD, 3.314 …ZpvYDi, 3.317 …ZtZrsL, 3.267 …Zriavc, 3.320 …ZtK2tw,
  3.321 …Zu1YxG, 3.322 …Zqw9wu, 3.316 …ZqZ2SR.
