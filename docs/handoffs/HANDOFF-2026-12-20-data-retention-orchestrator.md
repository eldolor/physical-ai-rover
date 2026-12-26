# Handoff: data-retention orchestrator, 2026-12-20

From session_01JbXvZt7KwFBBUNTEQ1DVfH (lineage 4 of 8), handed over at 215K tokens of context. Nothing is running.

## Standing orders

* 2026-12-20, the user: "You have my approval to proceed with anything that you recommend. Only reach out to me if you need to spend money on AWS."
* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-18, the user: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`; off until turned on under E with a second opinion.
* 2026-12-18, the user: criterion 10 on real AWS by a test rover enrolled from the desktop, then revoked (E item 9 in DESKTOP-QUEUE.md).
* 3.380.E belongs to the desktop (claim/3.380.E); its checklist is in DESKTOP-QUEUE.md's Open requests.

## Workers

None. Recommended queue, in order, one worker each:
1. The Ctrl-C fix in `tools/rover/contact_runs.py` (a bug with evidence; 3.389's Log): `signal.signal(signal.SIGINT, signal.default_int_handler)` before the SIGTERM handler (about line 1305), and a test that starts the driver with SIGINT ignored (a `nohup`-style launch) and expects exit 130. New section, owner data-retention, category tooling. A stop path: a second opinion before it lands. Then withdraw the 2026-12-19 request in DESKTOP-QUEUE.md. `overlap` on 2026-12-20: no branch touches the file; re-check, since Rover sessions hold 3.252, 3.374 and 3.376.B.
2. 3.386's limit: an unreadable `fleet/<rover>/usage.json` stops that rover's usage until removed. Rebuild or skip it with a logged error instead. Sonnet.
3. The shelf's `list()` gets an overall deadline across pages (3.389's review: one stalled page 39-45 s). Sonnet.
4. Queue for the desktop: 3.389 and items 2-3 ride one code-only walks Lambda deploy (no cost; a second opinion first). The twin needs no sync for them.

Not recommended now: a restore that checks out git itself, multipart over 5 GB (no file near it), a rover picker (one real rover), the shelf's `s3v4` pin, millions of versions.

## Questions open

None.

## Quota

2026-12-20 ~17:25 UTC: no rate_limit_info shown; run at most 1 worker. No wake is scheduled.

## Ledger

Week of 2026-12-19: 3.389 (Sonnet, est 2 h, about 3 h with gate triage, dev d5c63bb15).

## Learned

* Launch `ready` with the Bash tool's run_in_background, never `nohup ... &`: SIGINT starts ignored and `test_c8_ctrl_c` fails (exit 0, not 130). Put this in every brief until item 1 lands.
* 3.385.C restored the board from the desktop's copy, not from S3; the S3 restore onto a new board is still open under E.
* Criteria 6 and 7's window ended 2026-12-19 ~11:52 UTC; the desktop had not posted them by 2026-12-20 17:25 UTC.
