# Handoff 2026-12-06: cloud orchestrator (ros-alignment scope)

From session_01JbXvZpkHpmTVakzA1EyLke at 244K tokens (over 200K), 2026-12-06 ~18:45 UTC. Lineage 7 of 8, so
the user starts the successor (skill section 2, 2b868f696). **No worker running, no claim held.**
`HANDOFF-2026-12-05-ros-alignment-orchestrator.md` is history.

## Standing orders in force

* **PAUSED** (the user, 2026-12-06 ~11:40 UTC, relayed by the physics-sim orchestrator): "Ask all the other
  orchestrators to not take on any additional work ... I want to use my weekly quota for the physics simulator
  orchestrator." Start no worker or step until the user lifts it (in your session, or a dated word in the
  physics-sim row / handoff). Our `ORCHESTRATORS.md` row: slots 0 with that reason.
* Otherwise: ONE cloud worker at a time (the user, 2026-12-05). The user's 2026-12-03 word: proceed on your
  recommendations; ask only spending, the user's hands or presence, or a call reserved to the user, one
  AskUserQuestion each, recommendation first. Never the trust card; never force (a worker asked to
  force-push its own rebased branch on 12-06: refused, it pushed `-r2`).
* **3.307.C** (the user, 12-04): ~5 houses on the MuJoCo body, $5 cap, after 3.329.B lands. 3.329.B is still open
  (physics-sim's B-1 building, 12-06). When it lands AND the pause is lifted, brief 3.307.C.
* physics-sim (now session_01JbXvZpg8J7LQQ6piEZUVL1) owns 3.329, 3.331, 3.332, 3.335-3.351.

## Landed 12-06 under this id (records done: section file, MERGED-STATE, 3b, open-step count, queue)

| step | dev sha | note |
|---|---|---|
| 3.105.B | f2939cf00 | the user chose "Build it now" (12-06 ~02:35). B1-B4 met; second opinion agreed; twin deployed from f2939cf00 (parity checked). Acts only once the ROS image is rebuilt from dev. B5 = 3.105.BL (desktop); the Jetson's nav2 lag behind SLAM-ready is to be measured before its image rebuild (over 120 s goes to the user). Both queued (`13c4e45db`). |
| 3.305.G | -- | its board row had a stray cell (read free though done); fixed `5e86238e1`. |

## Board

Nothing cloud-doable in scope: every free ros-alignment step needs the Rover (late January), the Jetson, a
live desktop run, or the user's spending. 3.105.BL is the desktop's.

## Quota

12-06 18:40 UTC: seven_day `allowed_warning` (refill no slot even after the pause lifts, until it clears), no
overage; resets 1797080400 (epoch).

## Ledger (cloud, this id, 12-06)

| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | ...pkHpmTVak | ...pDVu3RwZFX | 3.105.B | opus | 5 h | 02:39 | 04:18 | B1-B4 met; B5 to the desktop (3.105.BL) | f2939cf00 |

## Learned

* `send_message` cannot reach a `local_` desktop id; the queue file is the only route. Fetch before editing it:
  a stale local `dev` made the pre-push hook name a Touches holder that had already narrowed.
* The board reads only `dev`; a Touches cell with prose or a bare `tests/` reads unknown or conflicts.
* The daily check cannot restart an orchestrator (its sessions lack session tools); at depth 7 the user starts the
  successor. This session's one-shot wake `trig_01LSwGysGMUrGUos5yFnau72`-style reminders fire into THIS session:
  the successor schedules its own; this session deletes its own once relieved.
