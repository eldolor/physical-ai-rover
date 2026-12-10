# Orchestrators: who orchestrates what

The registry the orchestrate skill reads at every start
(`.claude/skills/orchestrate/SKILL.md`, section 0). **Each orchestrator
edits its own row only**, in a docs-only push to `dev`: when it starts,
hands over, or changes its worker count. Nothing restarts a dead
orchestrator (the daily check was switched off 2026-12-08, skill REFERENCE
F). Session ids are cloud (`session_...`, from `get_session`) or desktop
(`local_...`); the model is `configured_model`, kept out of this file's
prose by name. Rows compacted and the missions row added 2026-12-10 (the
user); each orchestrator keeps its own row this way from now on.

**Pause:** ros-alignment, body-agnostic (the user, 2026-12-06 ~11:40 UTC;
until the user lifts it); physics-sim (the user, 2026-12-10: no Rover data
to calibrate on until the replacement Rover, due late January 2027).

Every orchestrator, the desktop's too, reads the line above at every wake
(skill section 4). Whoever the user tells of a pause or a lift edits it,
dated, in a docs-only push; "none" when nothing is paused.

| Scope | Kind | Session | Current handoff | Worker slots | Running workers | Last update (UTC) |
|---|---|---|---|---|---|---|
| ros-alignment | cloud | session_01JbXvZpkHpmTVakzA1EyLke (lineage 7 of 8) | `HANDOFF-2026-12-06-ros-alignment-orchestrator.md` | 0: paused (Pause line) | none | 2026-12-07 13:45 |
| body-agnostic | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 | `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md` | 0: paused (Pause line) | none | 2026-12-06 12:15 |
| physics-sim | cloud | session_01JbXvZqC8KkRbPiAa3BHePM (lineage 3 of 8) | `HANDOFF-2026-12-09-physics-sim-orchestrator.md` | 0: paused (Pause line) | none; its 12-12 wake disabled 2026-12-10 | 2026-12-10 21:35 |
| desktop | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586 | `HANDOFF-2026-12-10-desktop-orchestrator.md` | 0: no workers until the user asks, then one at a time | none | 2026-12-10 21:00 |
| missions | desktop | local_65acc19e (the Rover Missions session) | none; its plan is `ros-alignment/3.370-mission-backlog.md` | 0: plan-only until 2026-12-12 06:00 Central (the user) | none | 2026-12-10 21:00 |

**One row per scope, one line per cell.** A row says who holds the scope
now and what it may run; history (what landed, why a count changed, past
resumes) goes in the scope's handoff, never here. `lineage` is the cloud
session's `depth of limit` from `get_session` (skill section 2).

Not an orchestrator: the Rover session (local_c4a9813d, desktop) runs the
Rover's calibration and fixes; the desktop orchestrator asks it before it
takes the board lock (skill REFERENCE D).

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

Paused until the replacement Rover (due late January 2027; the user,
2026-12-10). The simulator body is built (3.329 A to C); calibration needs
D's attended Rover runs, and D so far holds only fit-only hardwood runs (D1,
D2, D3, part of D7) and no edge or held-out runs. The R1 engine sweeps stay
stopped until the user says so.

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
