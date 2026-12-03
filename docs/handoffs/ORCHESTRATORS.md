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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZrET1UAumVAuqYTM3W (took over from session_01JbXvZqavYMiaw89VjTXd3x, 2026-12-03 20:15; `HANDOFF-2026-12-03e-ros-alignment-orchestrator.md`) | 2 (1 in use: nothing else cloud-doable; 3.307.B2 waits on 3.288's `mission_runner.py`/`explore.py`) | 3.288.E then G (session_01JbXvZs4UmMe1MWL7JWvcZi, from 21:19); landed today under this id: 3.288.D `fb48168a`, 3.291.A `1f5c0931`, 3.306.C `516633c1` | 2026-12-03 22:10 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0 (nothing claimable in scope; see HANDOFF-2026-12-03e) | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed today | 2026-12-03 20:35 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_5f37b690-1b7a-4909-8c3d-6e1e8b734887 (took over from local_8bbf482c-6a95-4877-b236-b3fe23f19d8a, 2026-12-03 22:45; `HANDOFF-2026-12-03b-desktop-orchestrator.md`) | 2 (one full suite at a time) | none yet; starting 3.315.B and a board step; landed today: 3.275 `d01422c2` (twin deployed), 3.315.A `95f58fa6` | 2026-12-03 22:45 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
