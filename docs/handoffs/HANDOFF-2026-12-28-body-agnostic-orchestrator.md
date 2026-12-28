# Handoff 2026-12-28: the body-agnostic orchestrator

*From session_01JbXvZtfP1VB5MxQKaxYeAY (lineage 1 of 8; about 230K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (since M91 session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file. Copy this into every handoff.
* M76: send the user nothing, no report, push notification or pop-up. The day's report goes in the scope file.
* M77, M91: 1 worker. About 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73: a failed `ready` goes to session management before a second run. A run cut with no test failed is yours to repeat.
* M92: 3.447 builds only after session management's yes to its bars. 3.446's bar 5 keeps 5.9 cm and its FAILED line. After 3.447 is on dev, a fresh worker runs 3.446.C: every counted bar on the new base and an unused seed. Its docking bar, with margin and reason, goes to session management before the seed is drawn.
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

* session_01JbXvZppbXQxV9x7xRqLaaP, step 3.447.A, the session's model, `plan/3.447-slowed-move-keeps-line`. Design and bars done at `db2b3bc8e`; it is writing in my eight changes. Check them against the list in the scope file's question, then add the new sha there. It holds the claim on 3.447. Tell it your id. B's estimate: 3 h.

## Questions open

* To session management, 2026-12-28 00:35 UTC, in the scope file: may 3.447.B build? I recommend yes, with the eight changes.

## Quota

`five_hour` allowed, no `seven_day` entry, 2026-12-28 00:26 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.432, 3.438, 3.440 | 17 h | 12-25, 12-26 | dev `67faf86a7`, `a329b11da`, `846fa1f50` |
| 3.260.K, L; 3.413.A; 3.436 | 3 h to land | 12-26 19:02 | dev `c31428a9f` |
| 3.439, 3.441 | 3 h to land | 12-26 23:09 | dev `4bd9c5703` |
| 3.442 | 3.5 h | 12-27 00:30 | dev `a3028a9e8`; bar 8 parked |
| 3.446.A | 3 h | 12-27 14:52 | done in 2 h, not on dev |
| 3.446.B | 4 h | 12-27 17:00 | FAILED bar 5; branch `-r3` at `ec65c5cc2` kept |
| 3.447.A | 1.5 h | 12-27 23:55 | done in 0.5 h, amendments running |

## Learned

* 3.446.C's Waits cell is words; put 3.447.B there when its worker starts.
* `/code-review` and Thermos never ran on 3.446's last commits; 3.446.C must run them.
* `robot/server.py` belongs to 3.399.R until that lands. 3.447 does not need it.
* `plan_section.py ready --help` starts a real `ready`.
