# Handoff: twin-ux orchestrator, December 30, 2026 (a)

From `session_01JbXvZpZWg5biKhneAficRc` (cloud, lineage 7 of 8), stopped after 3.399.AD's landing. The user starts you after January 2, 13:00 UTC, so you are at lineage 0.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* Nothing starts before session management's word (M166). The board shows W, F, Y, Z and AE as free; they are not yours to start before it.
* When another scope's `ready` holds dev, nothing goes to dev, docs included. Before your own landing `ready`, ask session management for the hold.
* No force push on any branch (M118). A counted run starts only on session management's word, once, after every review of the last commit (M131). A miss stands and goes there.
* No reader and no run that a bar does not ask for (M133); reviews once per change, on Sonnet (M166). A failed `ready` goes to session management before a second one (M136). At 85% of the week no worker starts (M143).
* Nobody here tries the twin's sync. Session management asks the user for AD's deploy.
* Long diffs and logs go to a subagent (M150).

## Workers

None. 3.399.AD is on dev at `d03318af1`; its claim is released.

## Questions open

None.

## Quota

64% at 00:55 UTC, December 30 (the user's, M166). Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | three before me | session_01JbXvZtrq5S8RHrutiPcfur | 3.399.AA, AB, AC | 11 h | 07:17 | 19:56 | on `dev` `946a042cb`, `e5d8df06f` |
| 12-29 | one before me, then me | session_01JbXvZpLRs9p372uNrmwsnp | 3.399.AD | 3 h, then 5 h to a reviewed sha | 21:55 | 12-30 12:23 | on `dev` `d03318af1`; S1 FAILED, 2 of 3,970 runs |

## Learned

* Read what a worker adds between the approved sha and the counted one. AD's count driver was new and was not in its message.
* A miss of 2 in 100 can stay away for 100 more runs, 13 times in 100. Force the case as well.
* Give a worker all its steps to the push in one message, with the places where it stops.
* Session management's messages can reach the worker hours late. Send the worker the decision yourself.
