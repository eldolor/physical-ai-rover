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
| ros-alignment | `PLAN-ros-alignment.md` | cloud | session_01JbXvZtFYJGwZHveCfeUJDa | 2 | see `HANDOFF-2026-12-03b-orchestrator.md` | 2026-12-03 05:35 (from its handoff; the orchestrator updates) |
| body-agnostic | `PLAN-body-agnostic.md` (Y steps, 3.266 on) | cloud | session_01JbXvZrtYTYm12arJmkiNUb | 2 | see `HANDOFF-2026-12-03c-body-agnostic-orchestrator.md` | 2026-12-03 11:40 (from its handoff; the orchestrator updates) |
| desktop | home machines, `DESKTOP-QUEUE.md` | desktop | see `HANDOFF-2026-12-03-desktop-orchestrator.md` | locks decide | -- | 2026-12-03 (from its handoff; the orchestrator updates) |

Rows seeded 2026-12-03 from the newest handoffs by the session that wrote
3.323; each orchestrator corrects its own on its next start. At 12:20 UTC
both cloud rows' sessions were idle over the 200K limit (239K and 289K),
waiting for a restart: the daily check (scheduled task "Orchestrator daily
check", 12:37 Chicago) starts successors if they are still so.
