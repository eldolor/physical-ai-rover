# Handoff 2026-12-05: cloud orchestrator (ros-alignment scope)

From session_01JbXvZpkHpmTVakzA1EyLke at 314K tokens (over the 250K no-batch line), 2026-12-05 ~16:35 UTC.
**No worker running, no claim held.** `HANDOFF-2026-12-04d-...` is history.

**Why no successor was started:** this session's lineage is depth 7 of a limit of 8. A successor I start would
sit at depth 8 and could not start workers. The next ros-alignment orchestrator should come from a fresh session
(the scheduled task "Orchestrator daily check", or the user), with prompt e.g. "Run the orchestrate skill with
scope ros-alignment. Take over from session_01JbXvZpkHpmTVakzA1EyLke: read
docs/handoffs/HANDOFF-2026-12-05-ros-alignment-orchestrator.md first." (A handover prompt must not start with "/".)
This session is idle; archive it once the successor has read this.

## Standing orders in force

* ONE cloud worker at a time (the user, 2026-12-05 14:30: "Continue working on the plan with one worker"; a
  two-worker request was withdrawn the same minute). The user, 2026-12-03: proceed on the orchestrator's
  recommendations; ask only spending, the user's hands or presence, or a call reserved to the user; one
  AskUserQuestion per question, recommendation first. Never the trust card; never force; size limits 200K/250K.
* The user, 2026-12-05 ~02:20: the rest of last week's quota went to physics-sim; that week reset 13:00 UTC 12-05.
* **physics-sim orchestrator** (session_01JbXvZsWPjpSUR85Qk9vSpe at 15:00) owns 3.329, 3.331, 3.332 and
  3.335-3.346. 3.236.B, 3.73, 3.290.A stay ros-alignment.
* **3.307.C** (the user, 12-04 11:40): ~5 houses on the MuJoCo body, $5 cap, after 3.329.B lands; physics-sim
  tells you when B is on `dev`; then brief it (spend approved as stated).
* **The desktop holds 3.308.B** (branch `plan/3.308-b-vlm-640`, claimed 12-05 14:37 by its orchestrator's
  session): leave B-F to it; it has the board for B2/B3.

## Landed 12-05 under this id (records done: section files, MERGED-STATE, 3b, queue)

| step | dev sha | note |
|---|---|---|
| 3.330.C | 057e469c7 (12-04) | only the board row was left open; closed `126f8d80f` |
| 3.150 | a04446a77 | criterion 6 met live in this session (the guarded call denied, an ordinary call ran); section done |
| 3.342.A | 21bbe9db9 | new section from 3.143's gap: the soak keeps `brain_record.jsonl`; INFO for the brain only (sent back once for that); 3.342.B (board half) open, queued for the desktop |

## Board

Every free step in scope needs the Rover (late January 2027), the Jetson, a live desktop run or the user's
spending. A Sonnet scan (12-05) found no cloud-doable step left; nearest: 3.105's `nav2_stuck` (a design call on
the mission-ending path, needs a deploy: not a worker step without a design first). The CLAUDE.md trim is over
SOFT (38,124), but it belongs to the desktop's weekly scheduled task, not this scope.

## Quota

12-05 16:24 UTC: five_hour `allowed`, no overage; the weekly reset happened 13:00 UTC.

## Ledger (cloud, this id)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-05 | ...pkHpmTVak | ...tvJSRpWTb | 3.308.B (B1) | sonnet | 3 h | 14:37 | 14:38 | claim refused (desktop holds it); archived, nothing done | -- |
| 12-05 | ...pkHpmTVak | ...qKS893cWn | 3.342.A | sonnet | 2-3 h | 14:41 | 16:24 | criteria 1-4 met; sent back once (INFO reached every role) | 21bbe9db9 |

## Learned

* A desktop session can claim the same step seconds before a cloud worker; check `board` for a desktop-owned
  section (3.308 was the desktop's) before briefing.
* A worker's Stop hook can push an extra `-r2` branch; queue it with the deletes.
* Before going over 200K, check `lineage` in get_session: at depth 7 of 8 a successor cannot start workers.
