# Orchestrators: who orchestrates what

The registry the orchestrate skill reads at every start
(`.claude/skills/orchestrate/SKILL.md`, section 0). **Each orchestrator
edits its own row only**, in a docs-only push to `dev`: when it starts,
hands over, or changes its worker count. Nothing restarts a dead
orchestrator (the daily check was switched off 2026-12-08, skill REFERENCE
F). Session ids are cloud session ids (`get_session`); the model is
`configured_model`, kept out of this file's prose by name.

**Pause:** ros-alignment, body-agnostic (the user, 2026-12-06 ~11:40 UTC:
the week's quota goes to physics-sim; until the user lifts it).

Every orchestrator, the desktop's too, reads the line above at every wake
(skill section 4). Whoever the user tells of a pause or a lift edits it,
dated, in a docs-only push; "none" when nothing is paused.

| Scope | Plan | Kind | Session | Worker slots | Running workers | Last update (UTC) |
|---|---|---|---|---|---|---|
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZpkHpmTVakzA1EyLke (resumed again 2026-12-07 ~13:40 after `/clear`, the user's prompt: context ~102K, lineage 7 of 8; `HANDOFF-2026-12-06-ros-alignment-orchestrator.md` still current) | 0 (the user, 2026-12-06 ~11:40 UTC, relayed by the physics-sim orchestrator and repeated in its 12-07 handoffs: no new work, the week's quota goes to physics-sim; until the user says otherwise; the user, 2026-12-07: no scheduled check-ins while paused, the user will say when it lifts) | none running. Landed 12-06: 3.105.B `f2939cf00`, twin deployed; 3.105.BL done on the desktop (`f0f8601e8`); 3.307.C waits on 3.329.B and the pause | 2026-12-07 13:45 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0: start no work; the user, 2026-12-06 ~11:40 UTC (via the physics-sim orchestrator): the week's quota goes to physics-sim, until the user says otherwise | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed 12-03 | 2026-12-06 12:15 |
| desktop | home machines, `DESKTOP-QUEUE.md`; queue below, "### desktop" | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586, resumed after `/clear` 2026-12-10 ~21:00 UTC (~122K; the user's prompt); `HANDOFF-2026-12-10-desktop-orchestrator.md` current. Rover work: the Rover session local_c4a9813d and the missions session local_65acc19e | 0 (the user: no workers until asked; then one at a time; seven_day 91 %) | none | 2026-12-10 21:00 |
| physics-sim | 3.329 (D attended on the desktop's Rover session this week); 3.354, 3.355, 3.356, 3.341.B-E1F done 12-08/09; next: the E slice on D's records (rug/carpet fits, D8 held-out judging of 3.354/3.355's fits) | cloud | session_01JbXvZqC8KkRbPiAa3BHePM (since 2026-12-09 ~03:10 UTC; lineage 3 of 8; `HANDOFF-2026-12-09-physics-sim-orchestrator.md`) | 0 until the weekly reset (seven_day `allowed_warning` at 18:25 UTC 12-09; resets 2026-12-12 13:00 UTC), then 1 | none; no D records beyond `20261206-07` yet; next wake 2026-12-12 13:20 UTC | 2026-12-09 18:30 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart (the daily check then meant to restart them never
could; retired 2026-12-08).

## Queues, per scope

Each orchestrator's ordered work, read at start-up (skill section 0):
`sed -n -E '/^### <scope>$/,/^##/p' docs/handoffs/ORCHESTRATORS.md`. Each
orchestrator edits only its own list, in a docs-only push to `dev`, when it
starts, parks or lands a step. The board (`plan_section.py board`) stays
the record of state; `docs/plans/ROADMAP.md` is the reader's view and holds
no queue. Moved here from ROADMAP.md 2026-12-10 (the user); checked against
the board 2026-12-10. Keep this section last in the file.

### missions

Running; plan-only until Sat 2026-12-12 06:00 Central (the user). Order from
`ros-alignment/3.370-mission-backlog.md`; 3.370 is claimed. No Rover until
the replacement (late January 2027), so every step is simulator or desk work.

1. Unblock and land: the stale 3.335 claim and 3.361 (another host) hold
   `config/robot.yaml`, `control/brain_config.py` and `tests/` (the user's
   allow, or a release); then 3.365, 3.368, 3.369 and 3.370 to `dev`.
2. Item 7, reversing refused (relate to 3.248.C; free to take after the
   claims clear).
3. Item 9, the turn ratio: 3.353.C (unknown on the board), then 3.353.I.
4. Item 29, simulator fidelity; then 3.358.A (free), then 3.369.A.
5. Before the replacement: recording design (22), then 3.368 (21), the
   scorecard (1) and the data store (32).

Blocked by another owner: 3.358.F and 3.357.C, 3.363.B wait on the Rover;
3.358.B to E wait on 3.358.A (own list).

### desktop

Running; no workers until the user asks, then one at a time (the user,
2026-12-09). Rover work belongs to the Rover session: ask it before taking
the board lock.

1. 3.136.B (free), board lock.
2. 3.136.C (free), board lock.
3. 3.137.D (free), board lock.
4. 3.342.B (free), board lock.
5. 3.135.D (free), board lock; ask the Rover session first while it works.
6. Then 3.230.D-live (free), under the exclusive desktop lock.

Blocked by another owner: 3.136.D, 3.136.E and 3.136.R wait on the Rover;
3.202.C waits on the exclusive lock.

### physics-sim

Paused until the weekly reset (2026-12-12 13:00 UTC), then one worker. The R1
engine sweeps stay stopped until the user says so.

1. 3.329.E (blocked by 3.329.D, the Rover's records): the next real step.
2. 3.329.F, after 3.329.E.
3. On the user's word only: the R1 sweeps 3.332.R1, 3.337.P/F/G, 3.338.E,
   3.340.C/D, 3.343.A, 3.344.A, 3.345.A, 3.347.C.

Blocked by another owner: 3.329.E waits on 3.329.D (rover); 3.329.F waits on
3.329.E.

### ros-alignment

Paused since 2026-12-06 (the user; until lifted). Steps to start when it
lifts, all free on the board:

1. 3.91.C, combining answers over time.
2. 3.260.J, the dock return gives up a vetoed goal.
3. 3.308.C, the search question every Nth free tick.
4. 3.360.A, the localisation scorer.
3.248.C (reversing on a clear lidar astern) is the missions queue's (item 7; the orchestrator, 2026-12-10).

3.361.B to C are claimed by their own session. 3.307.C waits on the user's
go-ahead on spending only (3.329.B is done).

Blocked by another owner: 3.236.C waits on 3.236.B (rover); 3.360.B to E
wait on the Rover.

### body-agnostic

Paused since 2026-12-06 (the user). None open; a second body is not
scheduled.
