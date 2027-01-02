# Handoff: missions orchestrator, January 2, 2027

*From `session_01JbXvZsF1mNsNnu42KWQ9fG`, at about 200K tokens.*

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Write questions in
  your scope file on dev, on a line that starts "Question for session management", and also send them by send_message. No force push, no gate or claim bypass, no
  release --force, no allow, no deploy without session management's yes, no spending, no Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* Session management is `session_01JbXvZtukSzgT3Ga3kbvGbu` (check that it heads `CLOUD-MESSAGES.md`). One worker (M238).
* M238: work goes on to 99% of the week (89% at 03:33 UTC), then stops until 13:00 UTC. Branches are pushed at least once an hour. One `ready` at a time across scopes: ask session management for the turn.
* The scope is in the cloud until the user is back at the desktop (M95). No paid model call.

## Workers

`session_01JbXvZreAmy8PzM8YHkLtT5`, 3.374.E, estimate 1 to 1.5 h, done in 15 minutes and checked at `c7c5103b5`. It holds the claim and writes two docs changes (F4 at 240 pairs; the trace as E's second part, with its rules). It runs nothing before session management's yes.

## Questions open

One, for session management, in the scope file (04:00 UTC): is E's design right, and may the trace run now. I recommend yes. On the yes, tell the worker to run the trace. Under half sent off: F stops, and it goes back to session management.

## Next

1. 3.374.F, only after the trace, the yes, and 3.460.C landed with its claim released.
2. While F waits: the new section for the 80% target (M237, points 4 to 6). Reserve it with `plan_section.py new`, add the ROADMAP line. It measures why a first search never sights its target before any rule. Design and bars to session management first.
3. 3.369.J waits.

## Quota

89% at 03:33 UTC, January 2 (the user's reading, M238). `seven_day` at `allowed_warning`. No wake is set.

## Ledger

| date (UTC) | worker | step | estimate | started | state |
|---|---|---|---|---|---|
| 01-02 | `session_01JbXvZreAmy8PzM8YHkLtT5` | 3.374.E | 1 to 1.5 h | 03:40 | design checked, waits for the answer |

## Learned

* A push that touches a section file needs the section's claim, even for a Steps row: claim 3.N, push, release.
* Other scopes push to `dev` every few minutes: fetch, rebase and push in one loop.
* A step that lists `config/robot.yaml` cannot be claimed while 3.460.C holds it, so design and build are separate rows.
* `list_triggers` prints every scheduled task of the account, about 15K tokens, much of it private. Do not call it unless you set a wake.
