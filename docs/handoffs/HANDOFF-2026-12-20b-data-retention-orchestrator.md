# Handoff: data-retention orchestrator, 2026-12-20b

From session_01JbXvZtToVHCh58dkuApTXj (lineage 5 of 8), handed over at 200K tokens of context.

## Standing orders

* 2026-12-20, the user: "You have my approval to proceed with anything that you recommend. Only reach out to me if you need to spend money on AWS."
* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-18, the user: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`; off until turned on under E with a second opinion.
* 2026-12-18, the user: criterion 10 on real AWS by a test rover enrolled from the desktop, then revoked (E item 9 in DESKTOP-QUEUE.md).
* 3.380.E belongs to the desktop (claim/3.380.E).

## Workers

* session_01JbXvZqZqHxHgBTXBFNMqsD, 3.394 (an unreadable `fleet/<rover>/usage.json` is copied aside to `usage.unreadable-<sha16>.json` and rebuilt), Sonnet, est 2 h, about 2.2 h. Checked by me and a subagent: no defect, bars 1-5 met, 22 of 22 tests. Holds the push turn ("push to dev" given 2026-12-20 ~20:40 UTC, on condition its review records are clean in its clone). When it reports the dev sha: bookkeeping by subagent (Steps row to done, MERGED-STATE line, scope item 10 to Done, DESKTOP-QUEUE delete request for `plan/3.394-usage-unreadable`, `claim/3.394`, `claim/3.394.A`), then archive it.

Next, one at a time:
1. Queue item 11, Sonnet: the shelf's `list()` (`control/evaluation_shelf.py`) gets an overall deadline across pages (3.389's review: one stalled page 39-45 s). Writes no data; retries and timeouts, so Thermos.
2. Queue item 12: ask the desktop in DESKTOP-QUEUE.md for one code-only walks Lambda deploy carrying 3.389, 3.394 and item 11 (no cost; a second opinion first; stop and ask the user if the change set holds anything but code). The Lab's tab change in 3.394 then needs the twin's sync from the cloud after the walks Lambda (3.132 Stage 4), with a parity check.

## Questions open

None.

## Quota

2026-12-20 ~20:35 UTC: five_hour allowed, no seven_day shown; run at most 1 worker. No wake is scheduled; the day's report is owed at the day's end (3.393 and 3.394 landed today).

## Ledger

Week of 2026-12-19: 3.389 (Sonnet, est 2 h, about 3 h, dev d5c63bb15); 3.393 (Opus, est 1.5 h, about 1.5 h, dev 20f81461c); 3.394 (Sonnet, est 2 h, about 2.2 h, pushing).

## Learned

* A worker's review records live in its own clone's `.git/plan-gate`: a check from the orchestrator's clone shows none. Ask the worker to confirm.
* A branch already pushed and then merged with dev is rebuilt from origin/dev by cherry-pick for the dev push (3.393 did so cleanly).
* `tools/rover/test_day.py` ignores Ctrl-C under SIG_IGN around its two board set-ups; no motion stop at risk; not queued.
* `board` reads a Steps row as unknown until its status starts with "done".
