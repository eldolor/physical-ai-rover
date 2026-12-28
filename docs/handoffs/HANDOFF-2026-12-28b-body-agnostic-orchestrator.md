# Handoff 2026-12-28b: the body-agnostic orchestrator

*From session_01JbXvZrhHJcb5JxnXnSMtyk (lineage 2 of 8; about 220K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (since M91 session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file. Copy this into every handoff.
* M76: send the user nothing, no report, push notification or pop-up. The day's report goes in the scope file.
* M77, M91: 1 worker. About 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73: a failed `ready` goes to session management before a second run. A run cut with no test failed is yours to repeat.
* M96: 3.447.B builds in `robot/safety.py` only. No counted run before session management has read the final bars. It wants one sha for bars and harness together, after the reviews (its message, 01:16 UTC). A pinned number that must change goes there first; so do the diff and numbers before landing.
* M92: 3.446's bar 5 keeps 5.9 cm and its FAILED line. After 3.447 is on dev, a fresh worker runs 3.446.C: every counted bar on the new base and an unused seed. Its docking bar, with margin and reason, goes to session management before the seed is drawn. Then item 8l (M96).
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

* session_01JbXvZtdjnVTfEt1eAEYtCo, step 3.447.B, the session's model, `plan/3.447-slowed-move-keeps-line`, claims 3.447 and 3.447.B. Stage 1: code and tests at `827de7a4f`, harness `ac5664d9b`, reviews run. It is writing amendment 3 to bars 7 and 8 on my terms (sent 01:18 UTC) and finishing. Tell it your id. Estimate 4 h from 00:43 UTC.
* It owes an answer: were the bar 12 and 13 runs in flight at 01:15 UTC trials? Session management asks.

## Next

1. At its stage 1 sha: check the diff, the Thermos record, the trials. One fresh Sonnet reader on amendments 2 and 3 and the harness.
2. Then the question to session management with that one sha. After its yes: "run stage 2" to the worker.
3. After the numbers: a second opinion on diff and numbers, `ready`, session management, then landing.
4. 3.447 lands after 3.399.R has released `docs/engineering/safety/ENGINEERING.md`. The spec text waits in `evaluations/slowed-line-3447/SPEC-DRAFT.md`. Code and spec reach dev in one commit (rule 6), no force push.

## Questions open

None yet; the next is step 2 above.

## Quota

`five_hour` allowed, no `seven_day` entry, 2026-12-28 01:17 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.432, 3.438, 3.440 | 17 h | 12-25, 12-26 | dev `67faf86a7`, `a329b11da`, `846fa1f50` |
| 3.260.K, L; 3.413.A; 3.436 | 3 h to land | 12-26 19:02 | dev `c31428a9f` |
| 3.439, 3.441 | 3 h to land | 12-26 23:09 | dev `4bd9c5703` |
| 3.442 | 3.5 h | 12-27 00:30 | dev `a3028a9e8`; bar 8 parked |
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5; branch `-r3` at `ec65c5cc2` kept |
| 3.447.A | 1.5 h | 12-27 23:55 | done in 0.75 h, `98970b7e1` |
| 3.447.B | 4 h | 12-28 00:43 | stage 1 running |

## Learned

* A Waits cell takes `user`, `rover` or `--`. 3.446.C's is words; put 3.447.B in its Needs when its worker starts.
* `release --unpushed` by the holder of a claim is the orchestrator's call; `allow` is only the user's.
* `/code-review` and Thermos never ran on 3.446's last commits; 3.446.C must run them.
* `plan_section.py ready --help` starts a real `ready`.
