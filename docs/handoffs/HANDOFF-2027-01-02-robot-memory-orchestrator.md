# Handoff: robot-memory orchestrator, January 2, 2027

From session_01JbXvZqxmvk5yTUU9UpVvr9, at its size limit. The queue and what must hold are in `orchestrators/robot-memory.md`.

## Standing orders

* M238 (the user, 2027-01-02): work starts now. One worker. All work stops at 99% until 13:00 UTC. Push at least hourly.
* One `ready` at a time across scopes. C's has the first turn: write session management when it starts and when it ends.
* M231: C may land off if 4630 meets bars 1, 2, 3, 11 and 12, with 5 "not met, no evidence" and 6 not met by blocked turns alone. Any other miss goes to session management first.
* M232, M235: after C lands, reserve two sections (the Rover recording and its replay; the object graph), design and bars only, and send the numbers to session management.

## Workers

* session_01JbXvZpFnaCTenJsbyLbrSX, 3.460.C, holds `claim/3.460.C`. Its second report is checked (branch `67d3d3a5`, last code commit `d60f50c68`). Told to start seed 4630 at 03:36 UTC on January 2, once, rows pushed hourly, about 2 h. Then: score, pin, rebase, report, `ready`. Tell it your id. Its context was over 310K and may compact.

## Questions open

* None. The user's 80% target for second searches is missions' (M237), nothing here.

## Quota

* 89% at about 03:33 UTC on January 2 (M238). Reset January 2, 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2027-01-01 | session_01JbXvZrwLe37oPfmhduuqA8 | session_01JbXvZpceBga9cd7AH5NMnf | 3.460.B | the session's | 4 h | 11:40 | 15:18 | bar 2 met, bar 4 FAILED | `6b50db8e8` | landed so, M218 |
| 2027-01-01 | session_01JbXvZqxmvk5yTUU9UpVvr9 | session_01JbXvZpFnaCTenJsbyLbrSX | 3.460.C | the session's | 5 h | 17:38 | -- | 4630 started | -- | |

## Learned

* I recounted both tuning seeds, bar 1's files and the 360-row rerun from the pushed rows: all as reported.
* The review records are in the worker's container only. Read the gate's warnings at `ready`.
* Bar 12 is the one at risk: 76% on both seeds against 72%.
* A seed repeats its judged numbers, not every field. 4630 is run once.
* The section file is the worker's while it holds the claim; the push gate refuses others.
