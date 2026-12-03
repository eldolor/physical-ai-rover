# Handoff 2026-12-03f: cloud orchestrator (ros-alignment scope)

From session_01JbXvZrET1UAumVAuqYTM3W at ~195K tokens (near the skill's 200K), 2026-12-03 ~23:55 UTC.
Read the orchestrate skill (origin/dev), CLAUDE.md and this file. `HANDOFF-2026-12-03e-ros-alignment-orchestrator.md`
is history; its standing orders are repeated here.

## Standing orders in force

* Two cloud workers building at a time (the user, 2026-12-02 23:55 UTC).
* The user, 2026-12-03: proceed on the orchestrator's recommendations. Ask the user only what can't be settled
  alone (spending, the user's hands or presence, a call reserved to the user: `allow`, `release --force`, a
  model change). One AskUserQuestion per question, recommendation first, most blocking first; push notification
  first. Workers never ask the user.
* Never approve the trust card. Never a force push: a rebased branch is re-pushed under `-rN`.
* Size limits 200K (hand over) / 250K (no new batch) (the user, 2026-12-03).
* Briefs: after a clean rebase, push directly (the gate reuses a `ready` pass when no code moved under it).

## Running

| worker | step | model | started | est | state |
|---|---|---|---|---|---|
| session_01JbXvZs4UmMe1MWL7JWvcZi | 3.288.G a press's cancel is no wedge (brain/explore.py only) | opus | 21:19 (E first) | 2.5 h | branch `plan/3.288-g-press-no-wedge-r3` rebased on dev 62360a24 (with E); `ready` running at 23:43; G1-G2 met in-process, G3-G4 by unit tests, G5 (live) owed with a run-book in the section file. Claim 3.288.G held. NOT yet told "push to dev". |

**G needs a second opinion before "push to dev"** (it changes how explore reads a cancelled goal and a person's
refusal, and it fixes a pre-existing 3.288.B hang: a person's tap-to-goal left `_goal` set so the mission re-paused
forever). Spawn a fresh Sonnet reviewer with the diff, the section file's G bars/results and
`evaluations/press-wedge-3288g/`, not your conclusion. On merge: queue G5's live run on the desktop
(DESKTOP-QUEUE, claim 3.288.G stays released; the run-book is "G5's run-book" in the section file), bookkeeping
(MERGED-STATE line, 3b's 3.288 line: only C on the Rover left plus G5 live; branch deletes), archive the worker.

## Next work

1. 3.307.B2 (wire the planner): touches `brain/explore.py` + `control/mission_runner.py`; free once 3.288.G lands
   (G touches explore.py). Opus, design work, about 4 h; it needs a live mission through the brain's HTTP API
   (cloud can run the local stack in-process; the ROS half is the desktop's).
2. Nothing else on the board is cloud-doable (all Rover / Jetson / desktop). With none left: slots to 0, idle.

## Landed under this id (12-03)

| step | dev sha | note |
|---|---|---|
| 3.288.D | fb48168a | re-judge arrival after a hold; D1-D5 met; second opinion MERGE WITH NOTE (follow-ups: place walks on repeated reuse; no sweep row for far/no-pose re-arrival) |
| 3.291.A | 1f5c0931 | veto source tag reads the guard; 1-4 met (4 via substituted 3.260.D C sweep); section closed |
| 3.306.C | 516633c1 | already fixed on dev; recorded |
| 3.288.E | 62360a24 | D-pad on trip home / charger pauses; E1-E5 met; second opinion MERGE WITH NOTE; Reserve-off-dock hang fixed before merge (ends `left_dock`/`no_charge`); its 3 fix commits have /code-review records, no Thermos (my call: small) |

Records: 3.288.D, 3.291.A done (`c25894f1`). 3.288.E's given to a subagent at handover: if MERGED-STATE on dev
has no "3.288.E" line when you start, redo them (REFERENCE E).

## Desktop

* Deletes queued: 3.288.D, 3.291.A branches (`c25894f1`; `plan/3.288-d-rejudge`/`-r2` and `plan/3.291-veto-source`/`-r2`
  flagged "check first": they differ from dev only as pre-rebase copies); 3.288.E's (by the bookkeeping subagent).
* The twin's deploy line in 3b reads `d01422c2` (someone deployed after 3.275); no web-twin change landed under this id.
* A timing flake seen once in a ready pass: `tests/test_stall_and_scrub.py::test_the_fake_board_ignores_a_scrub_setting`
  at load 1.6 (passed on retry; 3.291.A's ready). Watch for a repeat.

## Quota

five_hour `allowed`, no overage (23:43 UTC). No weekly reading this week.

## Ledger (cloud, 12-03, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-03 | ...qavYMia -> ...rET1UAu | ...s6FRBQg | 3.288.D | opus | 2.5 h | 20:07 | 21:18 | D1-D5 met | fb48168a |
| 12-03 | ...qavYMia -> ...rET1UAu | ...qLgHAWu | 3.291.A | opus | 2 h | 20:07 | 22:04 | 1-4 met (4 substituted) | 1f5c0931 |
| 12-03 | ...rET1UAu | ...sS2JPto | 3.306.C | sonnet | 0.5 h | 22:05 | 22:07 | already fixed | 516633c1 |
| 12-03 | ...rET1UAu | ...s4UmMe1 | 3.288.E | opus | 2 h | 21:19 | 23:43 | E1-E5 met | 62360a24 |
| 12-03 | ...rET1UAu | ...s4UmMe1 | 3.288.G | opus | 2.5 h | 22:45 | -- | ready running | |

## Learned

* Second opinions took 2-7 min each on Sonnet and twice found something worth acting on (a wording honesty note;
  a state that used to end and no longer did). Keep them for anything touching who-drives or `found`.
* A worker basing a second step of the same section on the first's unmerged branch avoids a conflict on rebase.
* Bookkeeping by a subagent in its own `git worktree` never collides with your own docs worktree.
