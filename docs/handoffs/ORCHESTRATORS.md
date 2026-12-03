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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZqavYMiaw89VjTXd3x, handing over at ~225K (successor being started; `HANDOFF-2026-12-03e-ros-alignment-orchestrator.md`) | 2 | 3.288.D (session_01JbXvZs6FRBQgh9QvP8Mr42) and 3.291.A (session_01JbXvZqLgHAWuMVhV5Sp2Hb), both from 20:07; 3.302.B landed `2465620e` | 2026-12-03 20:10 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (took over from session_01JbXvZspZNri6caSrPWiDH6, 2026-12-03 17:25; `HANDOFF-2026-12-03d-body-agnostic-orchestrator.md`) | 2 | 3.267 open work 7 landed `27a18c1d5`; 3.320 F-1 pushing (session_01JbXvZspRw93GyYggQFP5tY); 3.267 leftovers starting | 2026-12-03 19:05 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_8bbf482c-6a95-4877-b236-b3fe23f19d8a, handing over (see `HANDOFF-2026-12-03b-desktop-orchestrator.md`) | 2 (one full suite at a time) | 3.315.A (steps-up tilt fix); 3.275 landing | 2026-12-03 19:30 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
