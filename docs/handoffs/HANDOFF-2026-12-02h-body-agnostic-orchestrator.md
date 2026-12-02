# Handoff 2026-12-02h: the body-agnostic orchestrator, Tier 3 under way

*Written by cloud orchestrator session_01JbXvZrtYTYm12arJmkiNUb ("Refactoring Orchestrator") at
~23:50 UTC, over its 150K context line. Supersedes `HANDOFF-2026-12-02f-...` (its "Standing orders"
and "Learned today" still hold: read them). The same session id continues after `/clear`, so workers
keep reporting to it. **Do not accept the trusted-device card** (the user).*

## Standing orders (the user, 2026-12-02, repeated)

* Tier 1 done; **Tier 2 waits for the user's review**; do not start it (that includes Y8's
  `describe().lidar.x_m` and `_HaltGate.describe()` items: Y10).
* **2 workers at a time from now on** (the user, 2026-12-02 ~23:55; replaces "keep 4 always
  working"). Steps already pushing finish; then keep two building. The full-suite-failures worker
  (session_01JbXvZpvYDi5cfNdaExbyQ7) was stopped for this; it is the next to restart. Park work that
  waits on the user and fill the slot.
* Proceed on recommendations except spending; Lambda/CloudFormation deploys are asked; the twin
  deploy is the orchestrator's.

## Decided this session (the orchestrator, approved by the user 2026-12-02)

* **Y20 part A (3.289):** pin playwright 1.63.0 (the cloud image's version, what session-start.sh
  installs). Re-run: 8145 passed, 11 failed, 2 errors (was 550 errors). Told to record criterion a
  as **FAILED as written, no lock regression** (CLAUDE.md 7: no re-scoping) and fix the stale
  part-B paragraph; then push to dev. It also sets PLAN-body-agnostic Y20's status line.

## Workers

| Session | Step | State |
|---|---|---|
| session_01JbXvZrtwmW6tbSxKmxRnaf | 3.289 Y20 part A | told "push to dev" after two wording fixes; check its section file wording at landing |
| session_01JbXvZqyQe7edE5PB2cerMJ | 3.295 Y16 policy registry | PARKED: the user's `python3 tools/plan_claims.py allow 3.263 --session s-d2025fa2e08a`; retries the push every 15 min |
| session_01JbXvZqdtskHcTk2pow1pFp | 3.285 Y19 follow-ups 1, 2, 5 | approved, pushing (was running `ready`) |
| session_01JbXvZsUFWD2GyqHvziSb1S | 3.309 Y18 mission trace | running `ready`; its Thermos pass: MEDIUM a refused start leaves the robot server stamping the refused mission ID; MEDIUM always-on INFO logs ~10 lines/s in sim stacks (`sim/grid_world.py:641`); LOW-MED `evaluations/mat-stall-3230/a2_*.py` readers break. Check each is fixed or recorded before "push to dev" |
| session_01JbXvZpD6LiPBQdMgSe2JSe | 3.311? retrace outline from the description | in review |
| session_01JbXvZqDhqSjQE1VeDxTxmc | Y8 leftovers (tilt half-base, hazard keepout, sim tilt limits/step, DOCK_CLEAR_M) | started 23:24 |
| session_01JbXvZpvYDi5cfNdaExbyQ7 | full-suite failures `ready` never runs (UI 376d x6, stage3, wheel_feedback, arrival) | started 23:45 |

Done this session: 3.279 `a261e60b`; 3.310 (Y20 part B) `bb767fa3`, merge records `e9356a59`
(MERGED-STATE, CLAUDE.md 6 parity line). **Twin deployed from `e9356a59`**, the first versioned
one: root `<base href="/v/2026.12.0-e9356a59b457/">`, that prefix's `app.js` equals HEAD, 390 px
load with 0 page errors and no 4xx; CLAUDE.md 3b updated. PLAN-body-agnostic Y20 status is left to
3.289's branch (to avoid a conflict).

## Next for the slots

* After Y18 lands (both edit `robot/server.py`): 3.267 item 3 (the robot's own `allowed_origins`
  reader) with 3.268 follow-up 1 (nav2 goal end waited for at shutdown) -- one worker, risky.
* After 3.285 lands: `control/admin_server.py` `compare_digest` (code only, if 3.285 left it; its
  deploy is the user's).
* After Y16 lands: Y16's follow-up, `brain_server`'s own CLOUD_POLICIES.
* Y9's criterion c (the conformance file at 176 s serial against 150 s): speed it, if wanted.

## Waiting on the user

* Tier 1's review (3.277, 3.278, 3.294), before Tier 2.
* `allow 3.263 --session s-d2025fa2e08a` (Y16).
* Remote deletes (cloud cannot): `plan/3.279-test-hygiene-1202{,-r2,-r3,-r4}`, `claim/3.279`,
  `plan/3.310-y20b-version`, `claim/3.310`, and 3.289's `plan/3.289-y20a-lockfiles{,-r2,-r3,-r4}`
  once it lands, plus HANDOFF-2026-12-02f's list.
* Y17's Lambda zips / serverless.yaml deploy; the Jetson checks in 12-02f.
* Reported: 3.310's worker used `--force-with-lease` on its own `plan/3.310-y20b-version`
  (nothing forced on dev); briefs since forbid it even on a worker's own branch.
