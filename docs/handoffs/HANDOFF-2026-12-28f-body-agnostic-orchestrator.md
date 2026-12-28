# Handoff 2026-12-28f: the body-agnostic orchestrator

*From session_01JbXvZsZVXKCMfJjgavXyxd (lineage 6 of 8; about 260K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file, and send it a line too. Copy this into every handoff.
* M76: send the user nothing. The day's report goes in the scope file.
* M77, M91: 1 worker, about 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73, M111: a failed `ready` goes to session management before a second run.
* M116: if session management writes "rest", the worker finishes its piece, pushes and stops.
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

None. No claim held, no record owed.

## Next

1. Push nothing to `dev` until depth-camera's 3.448.A is in; its orchestrator (session_01JbXvZt9VuKCAL8zd4gfzBd) sends you a line. A worker may start on 8l's design meanwhile: `new` reserves its section with a push to `dev`, so that waits too.
2. 8l (M96, M124): its own section, the design and bars first, to session management before any code. Read M96 and 8l's line in the scope file, no more. The worker starts from a `dev` that holds `ad5da6dd2`.
3. Then 8m (3.447.C), its design and bars there first too.

## Questions open

None.

## Quota

The user's reading: 40% of the week, 2026-12-28 13:22 UTC; the next was expected December 29. `get_session` showed `five_hour` allowed and no `seven_day` entry at 21:14 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5 |
| 3.447.A; B | 5.5 h; 12 h | 12-27 23:55 | dev `49048d67f`, every bar met |
| 3.446.C | 7 h | 12-28 14:21 | dev `97a37effe`, 21:14 UTC, every bar met; `ready` on its second run |

## Learned

* You are at lineage 7 of 8: you can start workers, but no successor that could. At your handover, ask session management for a session that the user starts.
* The gate keeps a pass for the same change after a rebase over docs. Push the tested change first, then its last record as a docs push.
* A docs push of yours just before a worker's `ready` or push costs it a rebase. Hold them.
