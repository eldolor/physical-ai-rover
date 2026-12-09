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
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586 (cleared and resumed 2026-12-09 ~11:30 UTC; `HANDOFF-2026-12-09-desktop-orchestrator.md`). Rover work belongs to the Rover session local_c4a9813d-2b71-4e9d-b6af-902f0366f263 (the user, 2026-12-09); the orchestrator asks it before taking the board lock | 0 (the user, 2026-12-09: start no workers until the user asks; then one at a time) | none (the Rover session runs 3.247.B's gyro rock, then 3.329.D's slimmed set, with the user present) | 2026-12-09 11:35 |
| physics-sim | 3.329 (D attended on the desktop's Rover session this week); 3.354, 3.355, 3.356, 3.341.B-E1F done 12-08/09; next: the E slice on D's records (rug/carpet fits, D8 held-out judging of 3.354/3.355's fits) | cloud | session_01JbXvZqC8KkRbPiAa3BHePM (since 2026-12-09 ~03:10 UTC; lineage 3 of 8; `HANDOFF-2026-12-09-physics-sim-orchestrator.md`) | 0 until the weekly reset (seven_day `allowed_warning` at 18:25 UTC 12-09; resets 2026-12-12 13:00 UTC), then 1 | none; no D records beyond `20261206-07` yet; next wake 2026-12-12 13:20 UTC | 2026-12-09 18:30 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart (the daily check then meant to restart them never
could; retired 2026-12-08).
