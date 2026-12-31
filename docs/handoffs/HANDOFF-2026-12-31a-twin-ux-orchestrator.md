# Handoff: twin-ux orchestrator, December 31, 2026 (a)

From `session_01JbXvZtQBhPayHgCj2WcxLS` (cloud, lineage 1 of 8), at 217K tokens. One worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* One worker. None starts at 85% of the week or on a `rate_limit_info` warning (M185).
* One `ready` on dev at a time. Before one, ask session management, and tell it and the depth-camera orchestrator (`session_01JbXvZpF1gpiSBLKgMRcKrq`) at the start and at the landing. Docs pushes hold in between (M185).
* A counted run starts only on session management's word, once, after both reviews. A miss stands and goes there (M131). A failed `ready` goes there before a second one (M136).
* No reader and no run that a bar does not ask for (M133). Reviews once per change, on Sonnet (M166).

## Workers

`session_01JbXvZqvAR34516e8YAW5Ad`, 3.399.AE stage 2, branch `plan/3.399-AE-slow-reads` (`1f67e2a6d` at 15:16 UTC). It writes the page code, takes each part out against a test, runs both reviews, and stops before the count with the page's diff. Estimate 3 h from 15:07 UTC. Its rules: M186, M187, and my yes of 15:23 UTC (the wheels' size read goes beside the five; the cap is off after 5 s with no read gone).

At its report: check the diff and the review record, then send session management the sha and the diff range, and ask for the count (70 cases, 1,630 runs, about 3 h, by its estimate). `ready` is a question of its own after that.

Next: the `why.stopped` row (M181, M185), its own number, claimed first, in a fresh session. W, F, G, H, Y and Z wait.

## Questions open

None. I told session management of three points at 15:24 UTC; an objection may come.

## Quota

72% at 14:43 UTC, December 31 (the user's, M185). Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | four before me | two sessions | 3.399.AA to AD | -- | 12-29 07:17 | 12-30 12:23 | on `dev`, AD at `d03318af1`; AD's S1 FAILED |
| 12-31 | me | session_01JbXvZqvAR34516e8YAW5Ad | 3.399.AE | 3 h, then 3 h to the count | 14:45 | runs | stage 1 `88b6616ca`: both faults shown on `dev` |

## Learned

* Hold a bar against the design's own arithmetic before any run. Two of AE's bars would have failed a right page.
* A browser record holds `OPTIONS` beside its request; a count needs a method filter.
