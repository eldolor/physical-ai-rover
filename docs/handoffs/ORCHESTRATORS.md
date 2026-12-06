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
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_5f37b690-1b7a-4909-8c3d-6e1e8b734887 (took over from local_8bbf482c-6a95-4877-b236-b3fe23f19d8a, 2026-12-03 22:45; `HANDOFF-2026-12-03b-desktop-orchestrator.md`) | 1 (the user, 2026-12-04: "slow the work down to 1 worker") | nothing running; today's work done: 3.308.A, D-30, 3.288.H, 3.272.BJ, 3.307.B3, 3.332.R1I; the branch deletes wait on the user's permission | 2026-12-04 01:00 |
| physics-sim | 3.329 (the MuJoCo contact body: A landed, AU answered in process by the user 12-06, B split into B-1..B-3 plus J, dev cafcb646a), 3.340.C/D (every result and video in the admin console), 3.332 (R1 stopped by the user 12-06) | cloud | session_01JbXvZtVNFRVGrYoogq14Et (took over 2026-12-06 ~14:45 UTC from session_01JbXvZsAgpifSqdFcr5Pm12, archived; lineage 3 of 8; `HANDOFF-2026-12-06e-physics-sim-orchestrator.md`) | about 3 (the orchestrator, under the user's order to start the MuJoCo work; seven_day at warning) | 3.340.C/D session_01JbXvZrb8iE6Fx2wopu2Wns (sonnet, from 15:11); 3.329.B-1 session_01JbXvZpWb4W45vY6pTX4qmF (opus, from 15:28); 3.329.J waits for 3.340.C's claim on harness/ | 2026-12-06 16:15 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
