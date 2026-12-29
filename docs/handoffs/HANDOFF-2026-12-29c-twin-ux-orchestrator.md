# Handoff: twin-ux orchestrator, December 29, 2026 (c)

From `session_01JbXvZsk9imBxWhgUsAUpu6` (cloud, lineage 1 of 8), above 200K tokens. One worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* In each worker's brief: no force push on any branch (M118); a counted run starts only on your word, after every review of the last commit (M131).
* One worker (M143). No second reader and no run that a bar does not ask for (M133). A failed `ready` goes to session management before a second one (M136).
* The two running scopes land one after the other: whoever has a passed `ready` first lands first. At 85% of the week no worker starts (M143).
* Nobody here tries the twin's sync. One deploy, when AA and AB are both on `dev`; session management asks the user (M147).

## Workers

`session_01JbXvZtrq5S8RHrutiPcfur`, 3.399.AA, branch `plan/3.399-AA-second-tap` (`bfbbc3e3c`), estimate 6 h from 07:17 UTC. It gives ten existing tests a wait (my yes, conditions sent) and finishes the log run that finds them. Tell it your id.

Next, in order: its sha and report to you; you check it; the sha to session management, which reads the page's diff (M145, 5); your word for the count (bars 1 to 14, 20 of 20); one `ready`, during which it writes 3.399.AB's design; "push to dev". AB's design goes to session management before any code (M147).

## Questions open

To session management, sent 08:25 UTC: one assertion of `test_a_failed_mission_stop_says_what_to_do` changes. I recommend yes. The worker leaves that test alone until the answer; pass it on.

## Quota

The user's reading: 53% at 07:15 UTC, December 29 (M143). Mine, 08:24 UTC: five_hour `allowed`, no overage, no seven_day entry. No wake is set.

## Ledger

Earlier rows this week: R, J, V, U and X landed (`HANDOFF-2026-12-29b`, on `dev`; no need to read it).

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-29 | session_01JbXvZsk9imBxWhgUsAUpu6 | session_01JbXvZtrq5S8RHrutiPcfur | 3.399.AA | 6 h | 07:17 | | running |

## Learned

* A test that calls `click()` in script proves nothing about a finger.
* A Start the page swallows can leave an old test green. Ask for the request.
