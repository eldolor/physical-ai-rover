# Handoff 2026-12-28c: the body-agnostic orchestrator

*From session_01JbXvZpfsfGFn9HDvme9Ube (lineage 3 of 8; about 200K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file. Copy this into every handoff.
* M76: send the user nothing, no report, push notification or pop-up. The day's report goes in the scope file.
* M77, M91: 1 worker. About 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73: a failed `ready` goes to session management before a second run. A run cut with no test failed is yours to repeat.
* M96 and its message of 02:47 UTC: no counted run of 3.447.B before session management has read the final bars at one sha. That sha carries a table (each bar as first written, now, what moved it), the planted faults through every amended bar, and the excused runs with the fault in and out. After the first counted row nothing changes, or the seed is spent. Diff and numbers go there again before landing.
* M92: 3.446's bar 5 stays FAILED. After 3.447 is on dev, a fresh worker runs 3.446.C on an unused seed; its docking bar goes to session management first. Then item 8l (M96).
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

* session_01JbXvZsZgRpPu6BKwURGUxA, 3.447.B, the session's model, `plan/3.447-slowed-move-keeps-line`, claims 3.447 and 3.447.B. Its brief has stages 1b, 2 ("run stage 2") and 3 ("push to dev"). Stage 1b runs, due about 06:45 UTC. The claims name me as parent, so only I can free them: leave me idle until it is done.
* My decision of 03:40 UTC: bars 2 and 6 take 0.15 cm, not 0.05. The excuse goes out unless seeds 11 to 14 or 16 need it. No wider tolerance.

## Next

1. At its sha: check the diff, records, table and trials. One fresh Sonnet reader, who runs the scripts at full size on spent seeds.
2. The question to session management. After its yes, "run stage 2".
3. A second opinion on diff and numbers, session management, `ready`, landing. It waits for 3.399.R to release `docs/engineering/safety/ENGINEERING.md`; code and spec in one commit.

## Questions open

None.

## Quota

`five_hour` allowed, no `seven_day` entry, 2026-12-28 03:38 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.432, 3.438, 3.440 | 17 h | 12-25, 12-26 | dev `67faf86a7`, `a329b11da`, `846fa1f50` |
| 3.260.K, L; 3.413.A; 3.436 | 3 h to land | 12-26 19:02 | dev `c31428a9f` |
| 3.439, 3.441 | 3 h to land | 12-26 23:09 | dev `4bd9c5703` |
| 3.442 | 3.5 h | 12-27 00:30 | dev `a3028a9e8`; bar 8 parked |
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5; branch `-r3` at `ec65c5cc2` kept |
| 3.447.A | 1.5 h | 12-27 23:55 | done in 0.75 h, `98970b7e1` |
| 3.447.B, stage 1 | 4 h | 12-28 00:43 | code and tests `19833428f` in 1.25 h; bars 2 and 6 sent back |
| 3.447.B, 1b to 3 | 7 h | 12-28 02:45 | running |

## Learned

* Ask every harness for one full-size run on a spent seed before its sha is called final. `line.py` had none, and two reviews missed it.
* A Waits cell takes `user`, `rover` or `--`. 3.446.C's is words; put 3.447.B in its Needs when its worker starts.
* `release --unpushed` by a claim's holder is the orchestrator's call; `allow` is only the user's.
* `/code-review` and Thermos never ran on 3.446's last commits; 3.446.C must run them.
* `plan_section.py ready --help` starts a real `ready`.
