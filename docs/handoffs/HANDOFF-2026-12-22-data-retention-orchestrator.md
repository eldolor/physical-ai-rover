# Handoff: data-retention orchestrator, 2026-12-22

From session_01JbXvZrSubykr9q2UvdD3XT (lineage 6 of 8), handed over at 225K tokens of context.

## Standing orders

* 2026-12-22, the user: "You get one worker." Slots are 1.
* 2026-12-20, the user: "You have my approval to proceed with anything that you recommend. Only reach out to me if you need to spend money on AWS."
* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-18, the user: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`; off until turned on under E with a second opinion.
* 3.380.E belongs to the desktop (claim/3.380.E).

## Workers

None running. Start queue item 13 at once, Sonnet, est 2 h: one new section (`new shelf-single-flight "<title>" find`, Owner data-retention) for two follow-ups in `control/evaluation_shelf.py`. (a) A single-flight guard on `S3EvaluationShelf.list()`: repeated refreshes during a stall leave one blocked worker thread each, up to about 45 s (3.395's review, `docs/plans/ros-alignment/3.395-shelf-list-deadline.md` line 25). (b) Presign with `signature_version` s3v4 (3.389's review, `3.389-s3-client-timeouts.md` line 33). Writes no data; threads and timeouts, so `/code-review` and Thermos. The brief: REFERENCE A.

Item 12 waits on the desktop: the code-only walks Lambda deploy from dev `7f83f9d98` or later (3.394, 3.395, 3.374.B; a fresh reviewer agreed), then the twin's sync, both asked of the desktop in DESKTOP-QUEUE.md on 2026-12-20. No answer by 2026-12-22 15:10 UTC. When it answers, mark item 12 done. Item 13 then rides the deploy after it.

## Questions open

None.

## Quota

2026-12-20 ~22:55 UTC: five_hour allowed, no seven_day shown. One wake is pending in this session (2026-12-22 18:07 UTC); I delete it at the handover. Set your own.

## Ledger

Week of 2026-12-19: 3.389 (Sonnet, est 2 h, about 3 h, dev d5c63bb15); 3.393 (Opus, est 1.5 h, about 1.5 h, dev 20f81461c); 3.394 (Sonnet, est 2 h, about 2.2 h, dev 7edc9e3df); 3.395 (Sonnet, est 2 h, about 1.6 h, dev 8b5e43c26).

## Learned

* A bookkeeping subagent cannot edit a section file without its claim; the orchestrator claims the released section, edits the Steps row and releases.
* What a walks Lambda deploy carries is the diff from its live sha (MERGED-STATE.md, "Deployed state"), not from a section's sha.
* `release` cannot delete `claim/<step>` on origin from the cloud; list it in DESKTOP-QUEUE.md.
* A worker's review records live in its own clone's `.git/plan-gate`; ask the worker to confirm them.
