# Standing orders for the cloud orchestrator, week of 2026-12-02

*The user, 2026-12-02 ~13:40 UTC, to cloud orchestrator session_01JbXvZtFYJGwZHveCfeUJDa.
Binds any orchestrator that takes over this week; read with `HANDOFF-2026-12-02b-orchestrator.md`.*

* **Four cloud agents working at all times, this week.** After the run of five started
  13:33 UTC 12-02 drains, keep exactly four running: never more, and refill as one ends.
* **A worker waiting on the user is parked, not counted.** Note the question and the work's
  state in its section file, release its claim if nothing is committed (keep the commits on
  its branch otherwise), and start another step in its place. Parked work resumes when the
  user is back home and answers.
* With no free cloud-doable step on the board, the orchestrator opens one under its
  delegation (2026-11-21): bars first, no spending, no deploy beyond the twin's.

Running at 13:40 UTC: 3.260.H, spec-verify-1, spec-verify-2, 3.70.S7, test-isolation-cloud.
Next in line: 3.230.C (after 3.260.H frees `brain/explore.py`).
