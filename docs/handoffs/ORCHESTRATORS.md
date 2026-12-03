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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZqavYMiaw89VjTXd3x (took over from session_01JbXvZr2MVb3zxLBMKx3GFz, 2026-12-03 16:40; `HANDOFF-2026-12-03d-orchestrator.md`) | 2 | 3.288.B (session_01JbXvZqCfpPiDTTkEW4BvqK); second slot empty: nothing cloud-doable until 3.288.B frees `mission_runner.py` (then 3.302.B, 3.307.B2) | 2026-12-03 16:40 |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZspZNri6caSrPWiDH6 (took over from session_01JbXvZrtYTYm12arJmkiNUb, 2026-12-03 13:25) | 2 | 3.324 landed `95d244c9` 15:09; Y8 round 3 = 3.325 (session_01JbXvZr4ZSF3fT5tg4V6KkB, from 13:30); 3.267 open work 7 (session_01JbXvZtUxCJHb46yyWK2ZY2, from 15:11) | 2026-12-03 15:12 |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | local_8bbf482c-6a95-4877-b236-b3fe23f19d8a (took over from local_7cb276b1 on 2026-12-03) | 2 (one full suite at a time: 14 GB RAM) | 3.315.A (tilt guard, resuming after the reboot); recovering 3.236.A6, 3.275, 3.286 pushes | 2026-12-03 13:30 |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
