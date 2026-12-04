# Handoff 2026-12-04a: cloud orchestrator (ros-alignment scope)

From session_01JbXvZteHGmtFik7KEHyk8c at ~180K tokens, 2026-12-04 ~01:40 UTC, handing over early with nothing in
review (the next report would cross 200K mid-review). Read the orchestrate skill (origin/dev), CLAUDE.md and this
file. `HANDOFF-2026-12-03f-ros-alignment-orchestrator.md` is history.

## Standing orders in force

* **ONE cloud worker at a time** (the user, 2026-12-04 ~00:40 UTC: "Slow the work down to one worker"). Supersedes
  the 12-02 order of two.
* The user, 2026-12-03: proceed on the orchestrator's recommendations. Ask the user only what can't be settled
  alone (spending, the user's hands or presence, a call reserved to the user: `allow`, `release --force`, a
  model change). One AskUserQuestion per question, recommendation first, most blocking first; push notification
  first. Workers never ask the user.
* Never approve the trust card. Never a force push: a rebased branch is re-pushed under `-rN`.
* Size limits 200K (hand over) / 250K (no new batch).

## Running

| worker | step | model | started | est | state |
|---|---|---|---|---|---|
| session_01JbXvZsLhpz5D11svAJ4nt4 | 3.307.B2 wire the planner | opus | 01:35 | 4 h | just started; branch `plan/3.307-b2-wire-planner`. Touches narrowed (no `config/robot.yaml`: 3.308.A, another session, claims it); the key lives in `brain_config.py` defaulting OFF; yaml line as last commit if 3.308.A has released, else owed. Planner model stays mocked (3.307.C real calls = user's spending). |

**B2 needs a second opinion before "push to dev"** (mission loop, a new key): fresh Sonnet reviewer with the diff,
the section file's B2 bars/results, not your conclusion. On merge: bookkeeping by subagent (REFERENCE E), archive.

## Next work (one at a time)

1. After B2: 3.307.C needs the user (real-call spending). Ask one pop-up only when B2 has landed.
2. 3.305's proposed follow-up (recorded in `3.305-coverage-run-failures.md`, not on the board as a step): run
   `tests/test_walk_dist_sweep.py` and `tests/test_survey_sweep.py` in the gate when `brain/explore.py`,
   `brain/frontier.py` or `brain/room_labels.py` change (two changes slipped past unrun: 3.173, 3.180). A gate
   change: second opinion. Small; Sonnet.
3. Nothing else on the board is cloud-doable (Rover / Jetson / desktop steps). With none: slots to 0, idle.

## Landed under this id (12-04)

| step | dev sha | note |
|---|---|---|
| 3.288.G | e3434c1c | press's cancel is no wedge; G1-G4 met in-process; second opinion MERGE WITH NOTE; G5 live owed (queued on the desktop) |
| 3.305.D/E | e6234e6c | survey pins re-pinned for 3.180.A's reuse by design (cost pins only); second opinion AGREE WITH NOTE; E done by 3.318 |

Records done: `de8720cf` (3.288.G), `015d7206` (3.305.D/E, B2 Touches narrowed). Workers archived.

## Desktop

Newest request (01:15 UTC) in DESKTOP-QUEUE: G5 live run; deletes of `plan/3.288-*` and `plan/3.305-d-e-*`.
The desktop's 23:05 sweep answer was acted on (3.305.D).

## Quota

five_hour `allowed`, no overage (01:35 UTC). No weekly reading.

## Ledger (cloud, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-03/04 | ...rET1UAu -> ...teHGmtF | ...s4UmMe1 | 3.288.G | opus | 2.5 h | 22:45 | 01:09 | G1-G4 met, G5 owed | e3434c1c |
| 12-04 | ...teHGmtF | ...snkVJXR | 3.305.D-E | opus | 3 h | 23:47 | 01:33 | D1-D5 met; E by 3.318 | e6234e6c |
| 12-04 | ...teHGmtF | ...sLhpz5D | 3.307.B2 | opus | 4 h | 01:35 | -- | started | |

## Learned

* A step blocked on the board only by another scope's claim of one shared file can often be narrowed (a key
  defaulting OFF needs no yaml line); record the narrowing in the row.
* Slow-tier pins drift silently: no gate runs `SLOW_FILES`. Check them when a brain/ policy change lands.
