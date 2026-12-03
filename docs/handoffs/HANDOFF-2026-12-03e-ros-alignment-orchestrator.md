# Handoff 2026-12-03e: cloud orchestrator (ros-alignment scope)

From session_01JbXvZqavYMiaw89VjTXd3x at ~225K tokens (over the skill's 200K), 2026-12-03 ~20:10 UTC.
Read the orchestrate skill (origin/dev, 2caf41ea or later), CLAUDE.md and this file. `HANDOFF-2026-12-03d-orchestrator.md`
is history; its standing orders are repeated here.

## Standing orders in force

* Two cloud workers building at a time (the user, 2026-12-02 23:55 UTC).
* The user, 2026-12-03: proceed on the orchestrator's recommendations. Ask the user only what can't be settled
  alone (spending, the user's hands or presence, a call reserved to the user: `allow`, `release --force`, a
  model change). One AskUserQuestion per question, recommendation first, most blocking first; push notification
  first. Workers never ask the user (told to both running workers).
* Never approve the trust card. Never a force push, not even with a lease on a worker's own branch: a rebased
  branch is re-pushed under `-rN`; the worker pushes HEAD:dev at its turn.
* Size limits 200K (hand over) / 250K (no new batch) (the user, 2026-12-03).
* Tip for briefs (3.302.B's worker): the pre-push gate reuses a `ready` pass after a clean rebase; `ready`
  itself always re-runs (26 min). Briefs now say: after a clean rebase, push directly.

## Running

| worker | step | model | started | est | state |
|---|---|---|---|---|---|
| session_01JbXvZs6FRBQgh9QvP8Mr42 | 3.288.D re-judge arrival after a hold | opus | 20:07 | 2.5 h | starting; branch `plan/3.288-d-rejudge`; no cloud call allowed without the user (PARKED if its design needs one) |
| session_01JbXvZqLgHAWuMVhV5Sp2Hb | 3.291.A veto stall source text | opus | 20:07 | 2 h | starting; branch `plan/3.291-veto-source`; safety path: message text only, veto decisions must be unchanged (it reports how it checked) |

Both briefs say the orchestrator may hand over and will message the new id. **Tell both your id.**
Both are risky (MissionRunner; robot/ safety): check the /code-review + Thermos records. 3.288.D changes when
`found` is decided: get a second opinion (skill) before "push to dev".

## Next work

1. 3.288.E (D-pad on the trip home / charger still ends that phase cancelled/dpad; `control/mission_runner.py`,
   `brain/dock.py`): after 3.288.D lands (same file, same section: one session per section).
2. 3.307.B2 (wire the planner): after 3.288.D/E free `mission_runner.py`.
3. 3.306.C (a stale comment at `sim/chassis_tilt.py:215`; sonnet, ~20 min): any free slot; no overlap with the running two.
Everything else free is Rover/Jetson/desktop. No question for the user is open.

## Landed this session (12-03)

| step | dev sha | note |
|---|---|---|
| 3.288.B | bfc1d76d | D-pad pauses the mission; criteria 1-2 met, 3 FAILED as written for one test (test_authority's pinned end); second opinion MERGE with D, E opened; twin deployed from bfc1d76d, parity checked (base `v/2026.12.0-bfc1d76dcb9f/`, app.js + strings.js match) |
| 3.302.B | 2465620e | confirming battery read in an idle wait; E4 0/105 over 2 s (was 12/105), 100/100; `cancelled` fold-in. No twin change. |

Records: 3.288.B's done (b09d9a3c, a49dea38). 3.302.B's (MERGED-STATE line, D-24 branches, the board line) were
given to a subagent at handover: if no "3.302.B" line is in MERGED-STATE on dev when you start, redo them (REFERENCE E).

## Allows recorded today (the user's word, for the trail)

* claim/3.288.B: s-9a2a37fe3054 (3.275, desktop; DESKTOP-QUEUE ~line 400) and s-d38821ff7f99 (3.325, body-agnostic
  orchestrator's pop-up). claim/3.302.B: s-d465af3d0e16 (3.267 work 7, body-agnostic orchestrator's pop-up).
  `allow` republishes the claim as one parentless commit; nothing is lost.

## Desktop

* D-24 deletes include 3.288.B's `plan/3.288-b-pause{,-r..-r6}`, `plan/3.288-dpad-ends-mission` (rule 11), and 3.302.B's
  four branches. The desktop's classifier refuses deletes, waiting on the user.
* D-27 (3.288.B's live Survey with a D-pad nudge) was opened by the desktop as 3.288.F; its claim is released now
  (check its result in 3.288's file).
* 3.275 (Drive tab perception readout, `web-twin/`) had not landed at 20:05. When it does, the twin needs a sync
  (the desktop's handoff says the twin deploy is the desktop's; if 3b's deploy line is older than 3.275, sync it).

## Quota

five_hour `allowed`, no overage (20:07 UTC). No weekly reading this week.

## Ledger (cloud, 12-03)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-03 | ...r2MVb3z | ...qtuX97A | 3.307.N | opus | 2.5 h | 13:28 | 14:12 | N1-N4 met | 49480887 |
| 12-03 | ...r2MVb3z | ...sSMQ3ff | 3.327 | sonnet | 1.5 h | 14:13 | 15:11 | F1-F4 met | e6d5474c |
| 12-03 | ...r2MVb3z | ...sZ1kWmY | 3.328 | sonnet | 1.5 h | 15:12 | 16:25 | met | f3d76178 |
| 12-03 | ...r2MVb3z -> ...qavYMia | ...qCfpPiD | 3.288.B | opus | 4 h | 13:28 | 17:42 | 1-2 met, 3 failed as written; D, E opened | bfc1d76d |
| 12-03 | ...qavYMia | ...rfWtiTH | 3.302.B | opus | 3 h | 17:43 | 20:06 | B1-B5 met | 2465620e |
| 12-03 | ...qavYMia | ...s6FRBQg | 3.288.D | opus | 2.5 h | 20:07 | -- | building | |
| 12-03 | ...qavYMia | ...qLgHAWu | 3.291.A | opus | 2 h | 20:07 | -- | building | |

## Learned

* A claim ref rewritten as one parentless commit is `plan_claims.py allow` republishing it, not a force push;
  check `allowed:` and the user's word behind each entry (the other orchestrators send it on request).
* The board's "claimed" on a step can be a section hold by another step (3.288.D/E showed claimed under the
  desktop's 3.288.F); read the reason line before planning around it.
* A bookkeeping subagent shares your checkout: its `git checkout -B` wiped an uncommitted handoff. Write your own
  docs in a separate `git worktree` while a subagent edits.
* `used_tokens` jumped ~70K over two quiet hours (resume re-injections of CLAUDE.md): read it at every wake.
