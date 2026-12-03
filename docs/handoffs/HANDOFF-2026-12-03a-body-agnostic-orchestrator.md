# Handoff 2026-12-03a: the body-agnostic orchestrator

*Written by cloud orchestrator session_01JbXvZrtYTYm12arJmkiNUb at ~02:45 UTC, at 237K context (over
150K). Supersedes 12-02h (its "Learned today" and 12-02f's still hold). Skill: orchestrate at
`8d0ed3eb`. **Do not approve the confirm_repository_trust card** (the user): it would make every
send_message into this session fail. Messages from this cloud session INTO the desktop
orchestrator are refused for the same reason: reach the desktop only through DESKTOP-QUEUE.md.*

## Standing orders (the user, this conversation, 2026-12-02/03)

* **At most 2 workers BUILDING at a time** (the user's word, which outranks the 4-worker standing
  order). Workers that are pushing or parked do not count.
* **Tier 1 is done; Tier 2 waits for the user's review** (3.277, 3.278, 3.294). That includes
  Y10's `describe().lidar.x_m` and `_HaltGate.describe()`.
* Park work that waits on the user and fill the slot. Ask the user one question per pop-up,
  with the recommendation first.

## Push queue to dev: ONE AT A TIME, in this order

Every push re-runs the gate's fast tier (~25 min). The change id moves whenever dev moves, because
each section's row in `docs/plans/ros-alignment/README.md` shifts, so concurrent pushes kill each
other. Give the next "go" only after the previous one reports its dev sha. Hold your own docs
pushes while one is in flight. The other orchestrators also push (3.300 knocked out two attempts).

1. **3.311** retrace outline from the body: session_01JbXvZpD6LiPBQdMgSe2JSe, attempt 6 running
   since ~02:30. Approved.
2. **3.309** Y18 mission trace: session_01JbXvZsUFWD2GyqHvziSb1S. Approved; it waits for "go".
   Its vision_analyze header logging ships only with the user's Lambda deploy.
3. **3.314** full-suite failures: session_01JbXvZpvYDi5cfNdaExbyQ7. Approved; waits for "go".
   It changes `web-twin/app.js`, so **deploy the twin after it lands** and check parity.
4. **3.316** Y8 round 2, outline margins (branch plan/3.316-y8-outline-margins-r3 @ d2ca79c6):
   session_01JbXvZqZ2SRkY8WkXbVs4oN. Approved; waits for "go".

After each landing: add its MERGED-STATE line (each worker left it in its section file), and put
any branch deletes the cloud proxy refused into DESKTOP-QUEUE.md.

## Building (the 2 slots)

* **Y16 follow-up** (the brain server asks the policy registry, not CLOUD_POLICIES):
  session_01JbXvZtZrsLjorrgUY7NQUT, Opus, estimate 4 h, started 02:24.
* **3.267 open-work items 2 and 3** (admin_server compare_digest, which ships with the user's
  Lambda deploy; one validated allowed_origins reader for both servers):
  session_01JbXvZriavcnB1rvPk6gBnw, Opus, estimate 2.5 h, started 02:42.

## Next for a free slot

* test_watchdog_reason::test_health_describes_the_new_fields_and_never_judges_them is a load
  flake (fixed sleep), found by 3.314: wait on the trip, or mark it timing.
* 3.268 follow-up 1: the nav2 goal end waited for at shutdown (robot/server.py; after 3.309).
* Y8 round 3 (recorded by 3.316): frontier MIN_FRONTIER_M, explore SMALL_ROOM_CLEARANCE_M,
  wedge SPOT_AHEAD_M (a body longer than 0.54 m fits no spot).

## Done since 12-02h (all on dev)

3.295 Y16 `da168383`; 3.289 Y20A `377c43de` (criterion a FAILED as written); 3.285 Y19 follow-ups
`2ac01571`; 3.312 Y8 leftovers `f3fca8a6` (MERGED-STATE `24fad80a`). Those workers are done.

## Learned this session (put in every brief)

* An `allow` run on the desktop is written only to the desktop's local claim file. The cloud
  gate reads origin's `claim/<step>` and never sees it. A desktop claim blocking a cloud push is
  cleared only by the desktop releasing that claim (3.263 and 3.308.A were, for 3.312), or by the
  user pushing by hand. The desktop agent's own `PICAR_CLAIM_BYPASS` push was refused by its auto
  mode. A tooling fix (record the allow on origin) belongs to whoever owns tools/plan_claims.py.
* The user's `~/vision-picar` checkout had an old `plan_claims.py` (its `allow` took no
  `--session`). The workaround: run dev's copy from /tmp.
* The gate's change-id churn (above) is a tooling issue too. It was offered to the user as a step;
  no answer yet.

## Ledger (this week, from 12-03 00:00 UTC)

| date | worker | step | model | est. | started | outcome | dev sha |
|---|---|---|---|---|---|---|---|
| 12-03 | …ZqyQe7 | 3.295 Y16 | opus | - | 12-02 | landed | da168383 |
| 12-03 | …ZrtwmW | 3.289 Y20A | opus | - | 12-02 | landed | 377c43de |
| 12-03 | …ZqdtskH | 3.285 Y19 f-u | opus | - | 12-02 | landed | 2ac01571 |
| 12-03 | …ZqDhqS | 3.312 Y8 leftovers | opus | - | 12-02 23:24 | landed | f3fca8a6 |
| 12-03 | …ZpD6Li | 3.311 retrace | opus | - | 12-02 | approved, pushing | - |
| 12-03 | …ZsUFWD | 3.309 Y18 | opus | - | 12-02 | approved, queued | - |
| 12-03 | …ZpvYDi | 3.314 full suite | opus | 2.5 h left | 00:12 | approved, queued | - |
| 12-03 | …ZqZ2SR | 3.316 Y8 round 2 | opus | 4 h | 01:02 | approved, queued | - |
| 12-03 | …ZtZrsL | Y16 server follow-up | opus | 4 h | 02:24 | building | - |
| 12-03 | …Zriavc | 3.267 items 2-3 | opus | 2.5 h | 02:42 | building | - |

Quota: no /usage reading this session; the five-hour window read `allowed`, no overage, at 02:42.

## Update ~03:01 UTC

* **3.311 landed: `f4c3533b`**, its claim released. Owed by the orchestrator in one docs push,
  once no worker push is in flight:
  * 3.311's MERGED-STATE line (it is in its section file);
  * DESKTOP-QUEUE deletes: `plan/3.311-retrace-outline-from-body`, `-r1`, `claim/3.311`;
  * landing this handoff on dev.
* **3.309 was given "go" at 03:00.** Next: 3.314, then 3.316.
* **3.317 (Y16 follow-up, brain server asks the registry) is DONE**: session_01JbXvZtZrsLjorrgUY7NQUT,
  branch plan/3.317-y16-server-policies @ 3fad53ce, criteria a-d met. Approved on its report;
  **the diff is not yet reviewed by the orchestrator: review it before its "go"**. Push order is
  now 3.309 -> 3.314 -> 3.316 -> 3.317. Follow-up: brain_config's schedule_*_policy check still
  names the 4 built-ins, so a registered policy cannot be scheduled.
* One building slot is free (only 3.267 items 2-3 is building). It was not filled, because this
  orchestrator is over its size limit. The fresh orchestrator fills it from "Next for a free slot".

## The user's answers, 2026-12-03 ~03:10 UTC

* **Open a tooling step: both fixes in one worker** (about 5 h, fresh session, Opus; the worker
  opens it with `plan_section.py new`). Fill the free slot with it first.
  1. **The change id survives other sections landing.** A clean rebase over another section's
     plan-index row must keep the recorded `ready` pass: leave generated index hunks
     (docs/plans/ros-alignment/README.md) out of the change id, or stop "reserved" commits
     editing the shared index. Test: a pass recorded, then another section lands, then a clean
     rebase, and the pass is still found.
  2. **An allow reaches the cloud.** `plan_claims.py allow` also records the allowed session on
     origin's `claim/<step>` (pushed the same way claims are), and the push gate honours it on
     any host. Test: an allow made on one host is seen by another.
  Touches: tools/plan_claims.py, tools/plan_section.py (the gate), tools/hooks, their tests and
  PARALLEL-SESSIONS.md. Check `overlap` with the other orchestrators first, since tools/ is shared.

## Update ~03:30 UTC (same session after /clear; context small again)

* The tooling step from the user's answers runs: session_01JbXvZtK2twagDx9EjtKoqy, Opus, 5 h, started
  03:10 (it opens its section with `new`). Building: 3.267 items 2-3 and this one (2 of 2).
* 3.317's diff reviewed by the orchestrator: fine; it waits for its "go" in turn.
* 3.309's 03:00 attempt was lost to two desktop docs pushes (43714ab5, 71883820). D-17 asks the
  desktop to push docs only at :00-:05 UTC; "go" is given at :05-:10 after this docs push lands.
* Landed here: 3.311's MERGED-STATE line, D-17 (3.311's deletes).
