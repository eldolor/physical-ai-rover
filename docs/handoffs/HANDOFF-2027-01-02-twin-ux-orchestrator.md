# Handoff: twin-ux orchestrator, January 2, 2027

From `session_01JbXvZrg7quohEywW8yUFfT` (cloud, lineage 1 of 8). One worker runs.

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Questions: a "Question for session management" line in the scope file on dev, and send_message. No force push, gate or claim bypass, release --force, allow, deploy, spending, Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* One slot. At 99% of the week all work stops until 13:00 UTC (M238); push at least once an hour.
* One `ready` on dev at a time. From 05:58 UTC dev is held for 3.462.B (M249): push nothing, docs included, until it lands or fails.
* A miss stands. No bar moves and nothing is counted again. Reviewers on Sonnet.

## Workers

`session_01JbXvZqAi1Pq817yGfHm6Ua`, 3.462.B, branch `plan/3.462-stopped-says-who`. Counted once, ten bars met; I recounted the rows. First `ready` red at 05:36 UTC on `test_covered_floor.py` (3.248's, not ours). The second starts at 05:58 UTC and takes over an hour. Its result stands.

* Tell session management when it starts and when it ends.
* Green: it pushes its commit to dev, then docs, and releases. You owe: the MERGED-STATE line, 3.462's line in this scope's queue, its ROADMAP line if it has one, the branch and released claims in `DESKTOP-QUEUE.md`, the worker's archive.
* Red, on anything: bring it to session management. No third run; robot-memory gets the turn.

The page's deploy waits for the user's yes, which session management asks. 3.462.C is open, not started. W, F, G, H, Y and Z wait for its word.

## Questions open

None.

## Quota

The user's reading: 89% at 03:33 UTC, January 2. Session management checks usage at 07:30 UTC. Reset 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker | step | estimate | started | ended | outcome |
|---|---|---|---|---|---|---|---|
| 01-01 | five | session_01JbXvZrZENRJUN1e2f884h2 | 3.458.A | 2 h | 01:46 | 02:12 | measured |
| 01-01 | five, six | session_01JbXvZs2VCuwijHuHLKidgh | 3.458.B | 6 h | 02:13 | 10:34 | landed, every bar met |
| 01-01 | one (new lineage) | session_01JbXvZshLo7UgoWdj2u5CG8 | 3.458.C | 6 h and `ready` | 10:38 | 17:32 | landed, every bar met |
| 01-02 | two | session_01JbXvZqAi1Pq817yGfHm6Ua | 3.462.A | 1.5 h | 03:37 | 03:46 | design approved (M239) |
| 01-02 | two | the same | 3.462.B | 2 h and `ready` | 03:48 | | counted 04:29, every bar met; `ready` red once |

## Learned

* A planted clock jump of 1 s or more on plain dev gives the red test's 3.0 cm; load alone does not (simulator). That one happened in the `ready` is inferred.
* `test_the_stop_goes_at_once[goals]` can void itself under load. If it fails: alone on the branch and on dev, both to session management.
* The worker's claims name my session as parent: `release --child` from yours is refused.
