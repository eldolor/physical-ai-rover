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
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586 (same session, cleared and resumed 2026-12-08 ~11:00 UTC; `HANDOFF-2026-12-08-desktop-orchestrator.md`) | 1 (the user, 2026-12-08: fix the tilt guard's rug-transition trips before tonight's edge and rug runs; other workers stay paused) | 3.353.D (tilt trip 0.6 -> 1.2 cm, background worker); tonight: physics-sim's edges then rug on the Rover, the user present | 2026-12-08 11:20 |
| physics-sim | 3.329 (D attended on the desktop this week), 3.354 done (`b8f4a3c9d`), 3.355 done (pivot structure, v2 set, `9098bbf71`); shallow-provenance-skip running | cloud | session_01JbXvZtN5wYAPcvEQsbBfWA (took over from session_01JbXvZtr2D5pbb9dPxBzgbQ 2026-12-08 ~19:55 UTC; lineage 2 of 8; `HANDOFF-2026-12-08b-physics-sim-orchestrator.md`) | 1 (no seven_day reading: half the count) | session_01JbXvZtEDg7tPZRpCiQ1ee6: new section shallow-provenance-skip (Sonnet, 1.5 h, from 22:38) | 2026-12-08 22:45 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart (the daily check then meant to restart them never
could; retired 2026-12-08).
