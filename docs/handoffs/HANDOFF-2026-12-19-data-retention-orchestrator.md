# Handoff: data-retention orchestrator, 2026-12-19

From session_01JbXvZt7KwFBBUNTEQ1DVfH (lineage 4 of 8), closed at about 199K tokens of context with nothing running and nothing queued. The scope has no live session; the user starts the next with the skill's successor prompt, naming this file.

## Standing orders

* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-18, the user: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`. It stays off until turned on under E with a second opinion.
* 2026-12-18, the user: criterion 10 on real AWS by a test rover enrolled from the desktop, then revoked (E item 9 in DESKTOP-QUEUE.md).
* 3.380.E belongs to the desktop, which holds claim/3.380.E; its checklist is in DESKTOP-QUEUE.md's Open requests.

## Workers

None. 3.389 (S3 client timeouts in the evaluation shelf and inventory store) is on `dev` at `40f3f8f5f`..`d5c63bb15`; worker archived. It rides the next walks Lambda deploy.

## Questions open

None for the user. Ideas parked until the user asks: a restore that checks out the manifest's git revision; multipart upload over 5 GB; a rover picker on the Board health tab; 3.386's two recorded limits; 3.389's review follow-ups (the shelf's `list()` has no overall deadline across pages; no `s3v4` pin on its presign; an inventory put on a slow uplink unmeasured).

## Quota

2026-12-19 16:45 UTC: five_hour allowed; no seven_day entry since its 12-19 13:00 UTC reset. No wake is scheduled.

## Ledger

Week of 2026-12-14: 3.380.M (Opus, est 3 h, dev 5980a7aba); 3.386 (Opus, est 5 h, about 2 h, dev 04b3907df). Week of 2026-12-19: 3.389 (Sonnet, est 2 h, about 3 h with gate triage, dev d5c63bb15).

## Learned

* Launch `ready` with the Bash tool's run_in_background, never `nohup ... &`: a non-interactive background job starts with SIGINT ignored, and `test_c8_ctrl_c` in `tests/test_contact_runs_3331.py` then fails (exit 0, not 130). The driver fix (`tools/rover/contact_runs.py`, one line) is queued for the Rover desktop session; physics-sim is paused.
* 3.385.C restored the board from the desktop's copy, not from S3: the restore from S3 onto a new board on hardware is still open under E.
* Criteria 6 and 7's 24 h window ended 2026-12-19 ~11:52 UTC; the desktop had not posted the readings by 16:45 UTC.
