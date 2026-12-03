# Handoff 2026-12-03d: cloud orchestrator (ros-alignment scope)

From session_01JbXvZr2MVb3zxLBMKx3GFz at ~251K tokens (over the skill's 150K), 2026-12-03 ~16:30 UTC.
Read the orchestrate skill (origin/dev), CLAUDE.md and this file; `HANDOFF-2026-12-03b-orchestrator.md`
is history (its standing orders still hold).

## Standing orders in force

* Two cloud workers building at a time (the user, 2026-12-02 23:55 UTC). A worker waiting only for its
  push turn does not count.
* The user, 2026-12-03: proceed on the orchestrator's recommendations; ask only before spending money
  (any kind). Never approve the trust card. Never a force push, not even with a lease on a worker's own
  branch (refused 3.319 and 3.288.B today): a rebased branch is pushed under a new `-rN` name, or not
  at all, and the worker pushes HEAD:dev directly at its turn.
* Every brief: foreground push to dev, hooks on, no force; `ready` reuses a recorded pass after a clean
  rebase (3.320).

## Running

| worker | step | model | started | est | state |
|---|---|---|---|---|---|
| session_01JbXvZqCfpPiDTTkEW4BvqK | 3.288.B D-pad pauses the mission (option 2) | opus (configured) | 13:28 | 4 h | building on `plan/3.288-b-pause` (stale pre-rebase) / `plan/3.288-b-pause-r` |

Decided for 3.288.B (the orchestrator, under the user's approval, 2026-12-03; it records them in its file):
criterion 2's bar = today's survey success rate measured by the worker on dev before any code
(`tests/survey_sweep.py` harness, N=21 starts, 7 per house x 3 houses, seed 3288), since "3.245's survey
sweep" does not exist; the cloud's live mission is a `frontier` find on uvicorn robot+brain with a real
twin-dpad hold. **Owed after it lands:** (1) deploy the twin (web-twin/app.js changes; CLAUDE.md 6 parity
check); (2) a DESKTOP-QUEUE entry for a live Survey (explore + nav2, the ROS image) with a D-pad nudge
mid-mission; (3) MERGED-STATE line; its stale branches (`plan/3.288-b-pause`, `-r`, ...) to D-24.

## Next work (all wait on 3.288.B: they touch `control/mission_runner.py`)

1. **3.302.B** (battery check inside the tick's idle wait; risky: /code-review + Thermos; opus). Fold in
   the `"canceled"` -> `"cancelled"` spelling of `_GoalGate`'s own "mission_ended" reply
   (`control/mission_runner.py` ~566; found by 3.328, readers checked there).
2. **3.307.B2** (wire the planner; overlaps 3.302.B on the runner, so after it).
Nothing else on the board is cloud-doable now (free list is Rover/Jetson/desktop; 3.291.A and 3.306.C are
fenced by the desktop's claim/3.315.A on `robot/tilt_guard.py` / `sim/chassis_tilt.py`). The second slot
is empty for that reason, not by pacing.

## Landed this session (12-03, after 13:25 UTC)

| step | dev sha | note |
|---|---|---|
| owed records | 77264820 | 19 MERGED-STATE lines, 3b's 3.70/3.178/3.307 lines, 3.304.A-E / 3.306.A,B,D,E / 3.230.D rows done, open-step count |
| 3.307.N | 49480887 | house 36's metres raced the mission-goal-end thread in the sweep harness; N1-N4 met; no shipped code |
| 3.327 (new) | e6d5474c | FakeNav/WalkingNav bypass the end-thread poll; cancel reply `{"cancelled": live}` (the fake was wrong, not the runner) |
| 3.328 (new) | f3d76178 | SIGINT audit (no test needed a fix); RemoteNavigator's 501 reply spelled `cancelled`; no Thermos (one word, accepted) |

Records for all four are on dev (MERGED-STATE, D-24, rows) up to 68e995b0.

## Desktop

* D-24 (DESKTOP-QUEUE.md): branch deletes for 3.230, 3.302.A, 3.70.S8/S9, 3.305, 3.313, 3.318,
  3.304+3.306, 3.319, 3.178.B, 3.303, 3.307.A+B, 3.307.N, 3.327, 3.328, `claim/3.300`. No answer yet.
* The DESKTOP-QUEUE header names this scope's orchestrator: update it to your id.
* Still asked of the desktop (header): the 3.305 survey-pin check (platform vs drift).

## Quota

Every session's window read `five_hour` `allowed`, no overage (16:25 UTC). No `/usage` reading this week
since 84 % at ~03:00 UTC 12-02 (before the reset).

## Ledger (cloud, 12-03, this session)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-03 | ...r2MVb3z | ...qCfpPiD | 3.288.B | opus | 4 h | 13:28 | -- | building | |
| 12-03 | ...r2MVb3z | ...qtuX97A | 3.307.N | opus | 2.5 h | 13:28 | 14:12 | N1-N4 met | 49480887 |
| 12-03 | ...r2MVb3z | ...sSMQ3ff | 3.327 (new) | sonnet | 1.5 h | 14:13 | 15:11 | F1-F4 met | e6d5474c |
| 12-03 | ...r2MVb3z | ...sZ1kWmY | 3.328 (new) | sonnet | 1.5 h | 15:12 | 16:25 | A1-A2, B1-B2 met | f3d76178 |

## Learned

* `used_tokens` climbs fast here: the CLAUDE.md re-injections on each resume count. Check it after
  every worker report, not only per batch.
* The cloud proxy refuses every ref delete (branches and `claim/*` after `release`): list them in D-24.
* Editing a section file's Steps row needs that section's claim even for a docs push: claim, push,
  release.
