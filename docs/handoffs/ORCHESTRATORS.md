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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZpkHpmTVakzA1EyLke (took over from session_01JbXvZqtrnnUijYraYeR4cA 2026-12-04 ~23:55; `HANDOFF-2026-12-04d-ros-alignment-orchestrator.md`) | 0 until the weekly reset 2026-12-05 13:00 UTC (the user, 2026-12-05 ~02:20: stop ros-alignment work until the reset; the rest of this week's quota goes to the physics-sim orchestrator); then 1 (the user, 2026-12-04) | none; landed 12-04: 3.307.B2 `8739b5fe9`, 3.305.F `1814c966`, 3.305.G `b7911274f`, 3.334.A `75abd4bf0` | 2026-12-05 02:25 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrwULCJ5kDjuKEZFh8 (idle from 20:35; `HANDOFF-2026-12-03e-body-agnostic-orchestrator.md`) | 0 now (nothing claimable in scope); at most 1 (the user, 2026-12-04) | none; 3.267 ow7 `27a18c1d5`, 3.320 F-1 `e0954e2b`, 3.267 ow8 `29dd08f23` landed 12-03 | 2026-12-04 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_5f37b690-1b7a-4909-8c3d-6e1e8b734887 (took over from local_8bbf482c-6a95-4877-b236-b3fe23f19d8a, 2026-12-03 22:45; `HANDOFF-2026-12-03b-desktop-orchestrator.md`) | 1 (the user, 2026-12-04: "slow the work down to 1 worker") | nothing running; today's work done: 3.308.A, D-30, 3.288.H, 3.272.BJ, 3.307.B3, 3.332.R1I; the branch deletes wait on the user's permission | 2026-12-04 01:00 |
| physics-sim | 3.329 (contact body, design held), 3.331 (Rover run-book), 3.332 (engine re-evaluation; R1 in 3.337-3.341) | cloud | session_01JbXvZsWPjpSUR85Qk9vSpe (took over from session_01JbXvZpVWKmZxHBU6iQYQYh 2026-12-05 ~08:00; `HANDOFF-2026-12-05d-physics-sim-orchestrator.md`) | 4 (the user, 2026-12-04 23:50); the user, 12-05 ~02:30: the rest of this week's quota goes to physics-sim, refill freed slots | 3.331.V video reader (session_01JbXvZtwf3oYw2bi4wKRUwY); 3.337 Drake (session_01JbXvZsryjWtHLLjqqRV1rs); 3.339 Genesis+sensors (session_01JbXvZq1oUDP3GAmbiP1ka6); 3.341 MuJoCo + 3.338.F (session_01JbXvZtdokbd3Edfkkgf2EW); landed 12-05: 3.331.G `ecba72792`, 3.332.R1I `1b863ae3e`, 3.340.A `9a0deed86`, 3.338.A `b7edc5a5d`, 3.336 `6c167aed9`, 3.338.B `d36aeccdc`, its follow-up `6595c7bed`, amendment 12 `a56eef748`, 3.339 A+B `16a5eda76`, 3.341 `efa465c65`/`e2082db97`, 3.337 `47cc8089f`/`a6df367bd`, 3.331.B `2b51fe7f4`, amendment 13 `c0823c0f0` | 2026-12-05 08:00 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
