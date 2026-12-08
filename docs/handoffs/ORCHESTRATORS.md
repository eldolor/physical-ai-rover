# Orchestrators: who orchestrates what

The registry the orchestrate skill reads at every start
(`.claude/skills/orchestrate/SKILL.md`, section 0). **Each orchestrator
edits its own row only**, in a docs-only push to `dev`: when it starts,
hands over, or changes its worker count. The daily check (skill section 5)
starts a successor for a cloud row that is 24 h old or whose session has
failed. Session ids are cloud session ids (`get_session`); the model is
`configured_model`, kept out of this file's prose by name.

| Scope | Plan | Kind | Session | Worker slots | Running workers | Last update (UTC) |
|---|---|---|---|---|---|---|
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZpkHpmTVakzA1EyLke (resumed again 2026-12-07 ~13:40 after `/clear`, the user's prompt: context ~102K, lineage 7 of 8; `HANDOFF-2026-12-06-ros-alignment-orchestrator.md` still current) | 0 (the user, 2026-12-06 ~11:40 UTC, relayed by the physics-sim orchestrator and repeated in its 12-07 handoffs: no new work, the week's quota goes to physics-sim; until the user says otherwise; the user, 2026-12-07: no scheduled check-ins while paused, the user will say when it lifts) | none running. Landed 12-06: 3.105.B `f2939cf00`, twin deployed; 3.105.BL done on the desktop (`f0f8601e8`); 3.307.C waits on 3.329.B and the pause | 2026-12-07 13:45 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0: start no work; the user, 2026-12-06 ~11:40 UTC (via the physics-sim orchestrator): the week's quota goes to physics-sim, until the user says otherwise | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed 12-03 | 2026-12-06 12:15 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586 (same session, cleared and resumed 2026-12-08 ~11:00 UTC; `HANDOFF-2026-12-08-desktop-orchestrator.md`) | 1 (the user, 2026-12-08: fix the tilt guard's rug-transition trips before tonight's edge and rug runs; other workers stay paused) | 3.353.D (tilt trip 0.6 -> 1.2 cm, background worker); tonight: physics-sim's edges then rug on the Rover, the user present | 2026-12-08 11:20 |
| physics-sim | 3.329 (B, B-4, C, C2 done; D attended + the desktop's 3.352; E, F wait on D), 3.351 done | cloud | session_01JbXvZphWtb1gY2bq5kg5Yv (took over 2026-12-07 ~11:00 UTC from session_01JbXvZtVHY5AUihjwi6rEaE, archived; started by the user, lineage 0 of 8; idle, nothing claimable in scope; `HANDOFF-2026-12-07c-physics-sim-orchestrator.md`) | 0 (nothing claimable until D's data) | none; 3.329.C2 `7f305ec45`, 3.351 `73f5da424` landed 12-07 | 2026-12-07 11:00 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
