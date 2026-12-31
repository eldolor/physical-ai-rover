# Handoff: twin-ux orchestrator, December 31, 2026 (c)

From `session_01JbXvZrMvDqYDkgrQNuPQd4` (cloud, lineage 3 of 8), at 269K tokens. One worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* No worker starts at 85% of the week or on a `rate_limit_info` warning (M185). The warning shows since 23:09 UTC, December 31.
* One `ready` on dev at a time; 3.399.AE's worker has it. Tell session management when it starts; docs pushes hold until the landing.
* A miss stands. No bar moves and nothing is counted again (M193). Reviews once per change, on Sonnet.

## Workers

`session_01JbXvZqvAR34516e8YAW5Ad`, 3.399.AE, branch `plan/3.399-AE-slow-reads`. Counted once at `7a469fa2c`: every run on the page passed; P2 `turn-remap-r3` FAILED, S1 `home-touch` NOT MET on its void tries. Before `ready` it runs an uncounted set of 200 on the void tries' cause (`AE/void_tries.py`). The reading is M193, M194 and rule (3) of M195, pushed before the first run. Two sets stopped early for faults of the probe. The third runs since 23:10 UTC at `0102d3cc4`, about 25 minutes, its first 10 runs in order; a stop goes to session management. One planted check of the reader came out MISSED before it (the worker: the planted row was wrong, not the reader). It is mended after the set, and the reading counts only once every planted check is told by a reader that has not changed. If the reading holds, it merges dev, checks `web-twin/` against `7db492451`, runs `ready` and lands with no further word. Any miss goes to session management with the times. The deploy needs the user's own yes, through session management.

## Questions open

None. M197: one slot, 3.399.AE, and nothing else starts before the reset. After it, the first step is the measurement of the moving buttons, ahead of `why.stopped`: a fresh worker, a new section of category `twin`, claimed first, about two hours, no page code, in M196's words. It tests first what 3.399.AE's worker read from the code (M197 has it). My own numbers are in the scope file at `02ac2e71`. Then its design, then `why.stopped`. W, F, G, H, Y and Z wait.

## Quota

Warning at 23:09 UTC, December 31. Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | five before me | two sessions | 3.399.AA to AD | -- | 12-29 07:17 | 12-30 12:23 | on `dev`, AD at `d03318af1`; AD's S1 FAILED |
| 12-31 | three | session_01JbXvZqvAR34516e8YAW5Ad | 3.399.AE | 3 h to the count, then 4 h | 14:45 | runs | counted 22:48, two misses named |

## Learned

* Recount from the rows. The worker's cause was an inference, and its proof of another one lay unread in them.
* Compare over all shared cases, never over those picked by their result.
