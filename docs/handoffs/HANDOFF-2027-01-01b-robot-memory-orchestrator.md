# Handoff: robot-memory orchestrator, January 1, 2027 (b)

From session_01JbXvZrTx7xYhCpWHeQRBWu, over its size limit. The queue and what must hold are in `orchestrators/robot-memory.md`.

## Standing orders

* The user, 2027-01-01: go for 3.460.B, then C, then D's code. One worker, 1 slot. All work stops at 95% of the week, on session management's word.
* M214: `dev` is held. `ready` runs go 3.459.B, 3.458.C, then 3.460.B. Start no counted run or `ready` that could not end before 08:00 UTC on January 2 without asking.
* M215: when the hold ends, session management pushes its own commit first, then writes "push". Then merge origin/dev into `claude/robot-memory-setup` and push it to `dev`, docs only. Until then this scope's file lives on that branch.
* M216, M217: no further rule is tried on the tuning seeds. Bars 11 and 12 are the user's; 12's X is proposed with C's design and shown to the user before a counted run.

## Workers

* session_01JbXvZpceBga9cd7AH5NMnf, 3.460.B, holds `claim 3.460`, started 11:40 UTC, estimate 4 h. Built; counted once (seed 4601): bar 2 met (0), bar 4 FAILED (107 of 132, 81.1%, against 90%). I recounted both from the rows. It owes: both review passes on `d4749f94..HEAD`, which its record covered unread, and four text additions. Then it waits for "push to dev".

## Questions open

* To session management, 12:30 UTC: may B land with bar 4 FAILED, and C's design start after it? I recommend yes; a fresh reviewer chose the same.

## Quota

* 82% by the user's reading at about 11:40 UTC. Session management guesses 95% near 02:00 UTC on January 2. Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2027-01-01 | session_01JbXvZrTx7xYhCpWHeQRBWu | session_01JbXvZpceBga9cd7AH5NMnf | 3.460.B | the session's | 4 h | 11:40 | -- | bar 2 met, bar 4 FAILED | -- | waits to land |

## Learned

* C needs a fresh worker on the same branch, after B lands and releases the claim.
* C's design also answers: a landmark with a second strong name is never aged by a find for its first, yet is recalled; and `lastSeen.doubtful` says "it wasn't there when the robot looked again" of a place never looked at again.
* B's harness did not record sightings by viewpoint, or whether a thing's right landmark was reported. C's must, for bar 12. In B, 106 of 167 things sighted ended with a right landmark, reported or not.
* Check that a `reviewed` record had a real review behind it.
