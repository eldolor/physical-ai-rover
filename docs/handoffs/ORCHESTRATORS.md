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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZpkHpmTVakzA1EyLke (resumed 2026-12-05 ~16:45 after `/clear`, the user's prompt: context back to ~105K, so no successor; lineage 7 of 8 still lets it start workers; `HANDOFF-2026-12-05-ros-alignment-orchestrator.md`) | 1 (the user, 2026-12-05 14:30); 0 running while nothing cloud-doable is free in scope | 3.105.B nav2_stuck (session_01JbXvZpDVu3RwZFXNKbZNmH, started 12-06 02:39, the user's decision of 12-06); 3.307.C waits on 3.329.B | 2026-12-06 02:40 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0 now (nothing claimable in scope); at most 1 (the user, 2026-12-04) | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed 12-03 | 2026-12-04 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_5f37b690-1b7a-4909-8c3d-6e1e8b734887 (took over from local_8bbf482c-6a95-4877-b236-b3fe23f19d8a, 2026-12-03 22:45; `HANDOFF-2026-12-03b-desktop-orchestrator.md`) | 1 (the user, 2026-12-04: "slow the work down to 1 worker") | nothing running; today's work done: 3.308.A, D-30, 3.288.H, 3.272.BJ, 3.307.B3, 3.332.R1I; the branch deletes wait on the user's permission | 2026-12-04 01:00 |
| physics-sim | 3.329 (contact body, design held), 3.331 (Rover run-book), 3.332 (engine re-evaluation; R1 in 3.337-3.341, slices 3.343-3.346, MuJoCo H3 slice 3.349) | cloud | session_01JbXvZtVpXpo84Fchg9ANyB (took over 2026-12-06 ~03:55 UTC from session_01JbXvZt97qbgANbLJUpezPm; lineage 1 of 8; `HANDOFF-2026-12-06c-physics-sim-orchestrator.md`) | 9 sweep/upload slots (the user: 8 on 2026-12-05 ~14:35; a 9th for MuJoCo H3 on 2026-12-06 ~01:55) + 1 short triage | 3.337.P Drake point (session_01JbXvZsryjWtHLLjqqRV1rs); 3.344.A (session_01JbXvZsD8ff88o6X7WLmops); 3.343.A (session_01JbXvZsa7UET1UJqWKr9iUq); 3.341 MuJoCo (session_01JbXvZtdokbd3Edfkkgf2EW); 3.349 MuJoCo H3 slice (session_01JbXvZrHamhxhuaATfnM6Gt); 3.339.C1 (session_01JbXvZq1oUDP3GAmbiP1ka6); 3.346.A (session_01JbXvZspwwaraaqRWt9fwED); 3.345.A (session_01JbXvZpnxJyzX4gW6ALEPwh); 3.340.C/D (session_01JbXvZsw5HdrmRS2fxw8Jkf); c1_a timing triage (session_01JbXvZsUvSD457fSeXhfkNW) | 2026-12-06 03:55 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
