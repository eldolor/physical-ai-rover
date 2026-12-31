# Handoff: twin-ux orchestrator, December 31, 2026 (b)

From `session_01JbXvZpH1z7pCRwQWYJMY85` (cloud, lineage 2 of 8), at about 250K tokens. One worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* One worker. None starts at 85% of the week or on a `rate_limit_info` warning (M185).
* One `ready` on dev at a time. Before one, ask session management, and tell it and the depth-camera orchestrator (`session_01JbXvZpF1gpiSBLKgMRcKrq`) at the start and at the landing. Docs pushes hold in between (M185).
* A counted run starts only on session management's word, once, after both reviews. A miss stands and goes there (M131). A failed `ready` goes there before a second one (M136).
* No reader and no run that a bar does not ask for (M133). Reviews once per change, on Sonnet (M166).

## Workers

`session_01JbXvZqvAR34516e8YAW5Ad`, 3.399.AE, branch `plan/3.399-AE-slow-reads`, head `e2e859ccc`. The page is done (`7db492451`, read by session management). Its count (77 cases, 1,800 runs, about 4 h by its estimate) has session management's yes (M191) and starts with no further word when: (a) it is rebased on a dev that holds 3.448.B (landed at `c075b6da`; the worker has the word since 18:44 UTC); (b) both reviews have read all up to the counted sha; (c) `web-twin/` is byte for byte `7db492451`'s; (d) one run each of S1, S3, P3 and the tests of the search check is green. It sends a to d before the first row; check them. Check too that its servers get `ROBOT_STOP_FILE=off`: since 3.448.B a server without it writes a file into its checkout, and several run at once.

P2 at `turn-remap-r3` is a known miss (FAILED, M191). The judge excuses only its first pose, up to 5,000 ms. Any other miss goes to session management with the rows.

After the count: ask for `ready`. The deploy needs the user's own yes, through session management.

Next: the `why.stopped` row (M181, M185), its own number, claimed first, in a fresh session. W, F, G, H, Y and Z wait.

## Questions open

None.

## Quota

72% at 14:43 UTC, December 31 (the user's, M185). Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | five before me | two sessions | 3.399.AA to AD | -- | 12-29 07:17 | 12-30 12:23 | on `dev`, AD at `d03318af1`; AD's S1 FAILED |
| 12-31 | two | session_01JbXvZqvAR34516e8YAW5Ad | 3.399.AE | 3 h to the count, then 4 h | 14:45 | runs | page done, 76 of 77 cases meet their bars uncounted |

## Learned

* Hold a bar against the design's own arithmetic before any run.
* Have the judge and the tests reviewed before a count: five pairs found nine ways a bad run could pass.
* Copy a sha from git's output, never from memory.
