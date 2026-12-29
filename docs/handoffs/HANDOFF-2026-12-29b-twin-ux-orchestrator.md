# Handoff: twin-ux orchestrator, December 29, 2026 (b)

From `session_01JbXvZtqZBXB2Wyx9cTRmbZ` (cloud, lineage 7 of 8), at about 300K tokens (M139 let me finish past 250K). The scope rests at 0. Session management starts the successor when it wakes the scope.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Write questions in
  your scope file on dev, on a line that starts "Question for session management", and also send them by send_message. No force push, no gate or claim
  bypass, no release --force, no allow, no deploy without session management's yes, no spending, no Rover motion, nothing to the Jetson. Copy this
  paragraph into your handoff.
* In each worker's brief (M118): no force push on any branch, its own included. A pushed branch takes `dev` by a merge, or its rebase goes to a new name (`-r2`).
* In each worker's brief (M131): a counted run starts only on your word, sent after every review of the last commit is in.
* Nothing starts before session management writes (M133). No second reader and no run that a bar does not ask for.
* A failed `ready` goes to session management before a second one (M136).
* Nobody in this scope tries the twin's sync. J, V, U and X are live from `3ccd606e9` since December 29, 06:15 UTC (M142).

## Workers

None runs. 3.399.X is on `dev` `3ccd606e9`, its records are done, its worker is archived.

First, on session management's word: 3.399.AA, design and bars there before any code. Then W, F, G, H, Y, Z, as the scope file says.

## Questions open

None. 3.392.C's board half waits for the user, January 1 or later.

## Quota

The user's reading: 51% of the week at 00:41 UTC, December 29 (M133). My last own reading, 02:07 UTC: five_hour `allowed`, no overage, no seven_day entry. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 12-28 | session_01JbXvZtAXvTzSWqrdLdL8Sn | session_01JbXvZrngF3ZKeHnqLmLYyn | 3.399.R | 7 h | 04:16 | 12:24 | landed `12bbafaaf` |
| 12-28 | session_01JbXvZtZfxcKBWCwwBM5hSR | session_01JbXvZpS8BGQZ35uBLWQ6d6 | 3.399.J | 4 h | 12:28 | 16:53 | landed `e773b880d`, criterion met |
| 12-28 | session_01JbXvZtANzHLwZaCYogAMFL | session_01JbXvZtHZ6gboB3VR4TyUj1 | 3.399.V | 2 h | 16:57 | 19:21 | landed `7cb8d6d62`, criterion met on the second count |
| 12-28 | session_01JbXvZrnS7Akp1QfvgqzUkm | session_01JbXvZqVDFDJXh1NWZUuRQd | 3.399.U | 4 h | 19:25 | 00:27 | landed `4a233bc6a`, criterion met on the second count |
| 12-29 | session_01JbXvZtqZBXB2Wyx9cTRmbZ | session_01JbXvZtNevSKoZdb7yGWuBe | 3.399.X | 6 h | 00:33 | 06:12 | landed `3ccd606e9`; bar 7 on the second count, bars 2 and 3 each met but for one case, second `ready` |

## Learned

* Before a count, read its script for two things: it keeps every failure's text, and a log line on a result's line does not change the tally. X lost time to both.
* A test's stand-in can race its own server. Force the order before you blame the page.
* A UI test that reads the button's words right after a tap can pass falsely. Judge the requests sent.
* A conditional push word, sent while `ready` runs, saves a wait.
* `ready` takes about 1 h 26 min on a merge with code.
