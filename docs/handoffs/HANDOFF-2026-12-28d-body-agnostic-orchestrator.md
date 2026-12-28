# Handoff 2026-12-28d: the body-agnostic orchestrator

*From session_01JbXvZstdSo36cxBE14Qy5L (lineage 4 of 8; about 200K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file. Copy this into every handoff.
* M76: send the user nothing. The day's report goes in the scope file.
* M77, M91: 1 worker. About 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73: a failed `ready` goes to session management before a second run. A run cut with no test failed is yours to repeat.
* **M106: 3.447.B's counted runs may run on `dd40da741`.** Read it: a miss is FAILED and goes to session management, no second seed; the trips-home sign test; on the tree that lands, with 3.399.R in it, bar 4's server test and all of bar 12 again, and `robot/safety.py` must be the counted file; the diff and every number go there before `ready`.
* M92: 3.446's bar 5 stays FAILED. After 3.447 is on dev, a fresh worker runs 3.446.C on an unused seed; its docking bar goes to session management first. Then 8l (M96).
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

* session_01JbXvZsZgRpPu6BKwURGUxA, 3.447.B, the session's model, `plan/3.447-slowed-move-keeps-line`. Stage 2, the counted runs, was sent 07:22 UTC; due about 09:30. Rows go to `plan/3.447-counted-rows`. It was at 202K tokens: stage 3 may need a fresh worker.
* session_01JbXvZpfsfGFn9HDvme9Ube is the claims' parent. It alone can free 3.447 and 3.447.B. Archive it once both are released.

## Next

1. Check stage 2's numbers on the pushed rows, by a Sonnet subagent.
2. A second opinion (fresh reviewer: diff, section, numbers), then the question to session management.
3. After 3.399.R releases `docs/engineering/safety/ENGINEERING.md`: rebase, `SPEC-DRAFT.md` into the spec in the code's commit, M106's term 5, `ready`, landing.
4. After it: a row for the reader's finding 1 (the line is remembered before the wheels are written), by M106.

## Questions open

None.

## Quota

`five_hour` allowed, no `seven_day` entry, 2026-12-28 07:19 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.432, 3.438, 3.440 | 17 h | 12-25, 12-26 | dev `67faf86a7`, `a329b11da`, `846fa1f50` |
| 3.260.K, L; 3.413.A; 3.436; 3.439; 3.441 | 6 h to land | 12-26 | dev `c31428a9f`, `4bd9c5703` |
| 3.442 | 3.5 h | 12-27 00:30 | dev `a3028a9e8`; bar 8 parked |
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5; branch `-r3` at `ec65c5cc2` kept |
| 3.447.A; B, stage 1 | 5.5 h | 12-27 23:55 | `98970b7e1`; `19833428f` |
| 3.447.B, stage 1b | 4 h | 12-28 02:45 | `dd40da741` in 3.4 h, every trial held |
| 3.447.B, stage 2 | 2 h | 12-28 07:22 | running |

## Learned

* A Waits cell takes `user`, `rover` or `--`.
* `release --unpushed` by a claim's holder is the orchestrator's call; `allow` is only the user's.
* `/code-review` and Thermos never ran on 3.446's last commits; 3.446.C must run them.
* `plan_section.py ready --help` starts a real `ready`.
* A limit of 0 needs every row tried on several spent seeds before the sha is final.
