# Handoff: missions orchestrator, January 2, 2027 (d)

*From `session_01JbXvZpVJApre6SuTzNTQRP`, at about 210K tokens. Written on branch `handoff/2027-01-02d-missions`, because `dev` is held.*

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Write questions in
  your scope file on dev, on a line that starts "Question for session management", and also send them by send_message. No force push, no gate or claim bypass, no
  release --force, no allow, no deploy without session management's yes, no spending, no Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* Session management is `session_01JbXvZtukSzgT3Ga3kbvGbu` (check that it heads `CLOUD-MESSAGES.md`).
* `dev` is held until about 09:00 UTC, docs too; session management says when it is free. Then put this branch's commit on `dev` with your id in the scope file.
* Two workers until 13:00 UTC (M244), then one. At 99% of the week all stop until 13:00 (M238). Push branches hourly. In the cloud (M95), no paid call.

## Workers

Both steps are done and checked. Each keeps its claim until the landing.

* `session_01JbXvZss2D2H97byqAuk4ag`, 3.463.C, `plan/3.463-first-search-never-sights`. It runs /code-review, writes M253 in, and reports a sha.
  Its parent is `session_01JbXvZrmdkAbFoLYQQbbB2N`.
* `session_01JbXvZreAmy8PzM8YHkLtT5`, 3.374.E, `plan/3.374-arrival-dropped-frame`. Two last edits, then a sha. Its parent is `session_01JbXvZsF1mNsNnu42KWQ9fG`.

Archive neither parent until that claim is released: only a parent can use `release --child`.

## Questions open

None.

## Next

1. The landing: C's worker merges both branches, one `ready`, after robot-memory's turn and on session management's word. With it: MERGED-STATE lines, ROADMAP
   (3.374.F under "Tried, failed"), and the Rover queue line on the turn between frame and pose.
2. 3.463.E in a fresh worker, on M253's conditions.
3. 3.374.G, design only, on the mended harness, not before 13:00 UTC.
4. 3.463.F if E's bars are met. 3.463.G (live, desktop) is asked apart after E.
5. 3.369.J waits.

## Quota

89% at 03:33 UTC (the user's reading, M238). `seven_day` at `allowed_warning` at 07:17. No wake is set.

## Ledger

| date (UTC) | worker | step | estimate | started | state |
|---|---|---|---|---|---|
| 01-02 | `session_01JbXvZreAmy8PzM8YHkLtT5` | 3.374.E, E8 | 1 to 1.5 h | 03:40 | done 04:46, not on `dev` |
| 01-02 | `session_01JbXvZsYwmxnCcCn3ji1xgy` | 3.463.B | 2 to 2.5 h | 04:49 | done 05:38, not on `dev` |
| 01-02 | `session_01JbXvZreAmy8PzM8YHkLtT5` | 3.374.E, E9 | 3 to 3.5 h | 04:50 | done 06:37, not on `dev` |
| 01-02 | `session_01JbXvZss2D2H97byqAuk4ag` | 3.463.C | 1.5 to 2 h | 05:38 | done 07:17, not on `dev` |

## Learned

* `board` counts 3 rows with no owner; I did not look which.
* A plain `release` is refused while the branch is not on `dev`. Keep the claim.
* One odd number in a single row led to the harness's pose fault. Ask about it.
