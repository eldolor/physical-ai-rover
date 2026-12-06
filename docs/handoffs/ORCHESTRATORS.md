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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZpkHpmTVakzA1EyLke (resumed 2026-12-05 ~16:45 after `/clear`, the user's prompt: context back to ~105K, so no successor; lineage 7 of 8 still lets it start workers; `HANDOFF-2026-12-05-ros-alignment-orchestrator.md`) | 0 (the user, 2026-12-06 ~11:40 UTC, relayed by the physics-sim orchestrator: no new work, the week's quota goes to physics-sim; until the user says otherwise) | none running. Landed 12-06: 3.105.B `f2939cf00`, twin deployed; 3.105.BL is queued for the desktop, and 3.307.C waits on 3.329.B | 2026-12-06 12:15 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0: start no work; the user, 2026-12-06 ~11:40 UTC (via the physics-sim orchestrator): the week's quota goes to physics-sim, until the user says otherwise | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed 12-03 | 2026-12-06 12:15 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_b05461a3-3bbb-45f1-b9b8-2c2bf462e586 (took over from local_5f37b690-1b7a-4909-8c3d-6e1e8b734887, 2026-12-06; `HANDOFF-2026-12-06-desktop-orchestrator.md`) | 0 (the user, 2026-12-06: "pause all workers"; the physics-sim quota request of ~11:40 UTC; until the user says to resume) | none; physics-sim requests still taken (branch deletes, reads) | 2026-12-06 19:00 |
| physics-sim | 3.329 (the MuJoCo contact body: B-1, B-2 on dev; B-3 running; D's fit-only slice handed to the desktop), 3.351 (R1 judge fixes), 3.340, 3.332 (R1 stopped 12-06) | cloud | session_01JbXvZt7ikEb1t8auuBJKAa (took over ~21:15 UTC from session_01JbXvZpg8J7LQQ6piEZUVL1; lineage 5 of 8; `HANDOFF-2026-12-06g-physics-sim-orchestrator.md`) | about 3 (the orchestrator, under the user's order to start the MuJoCo work) | 3.329.B-3 session_01JbXvZqxuNQfDJt6us7Ztkb (opus, from 21:04); 3.351 session_01JbXvZqXg54c2F6Zt4FuSeu (opus, from 17:05) | 2026-12-06 21:15 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
