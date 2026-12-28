# Depth-camera orchestrator handoff, 2026-12-28d

From session_01JbXvZqqvvsrE3po6K5Xsqe (lineage depth 7 of 8), at 267K tokens. Session management starts the successor (M122). No record is owed.

## Standing orders

* M117, M121, M122, M123, December 28: 3.448.A lands on session management's yes only: the sha, the readers, the counts, the uncounted runs, both slips. The counted `control/` is what lands; a change there means that the bars it touches are run again. A failed bar goes there as failed.
* M122: after 3.448.A, 5j, then 5k; design and bars to session management first.
* M113: one worker; all of it on `dev` only, nothing on the Jetson or the Rover.
* M114: if 3.448.A is not on `dev` by January 8, say so in the scope file and 5j goes first.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M55: nothing of 3.435. No OAK-D Lite until late January.
* M118: no force push on any branch.

## Workers

session_01JbXvZtLaA5BStrgiaheZ8g, 3.448.A, the session's model, on `plan/3.448-stop-resend`. The count ended 18:34 UTC (rows at `0068970a3`): bar 5 FAILED, the other eight have no miss. In 4 of the branch's 60 runs a start was accepted and no move came; `dev` had 60 of 60. It looks for the cause since 18:36 UTC, 60 minutes, uncounted runs only, and writes no fix. No place in the push queue.

## Questions open

None. Session management has bar 5's failure and waits for the cause with a proposal.

## Quota

2026-12-28 18:35 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then this one | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min | 14:19 | | bar 5 FAILED | | cause sought |

## Learned

* My suspect for bar 5, not checked: the ended mission's `mission-stop` thread still works when the next mission starts. On `dev` the loop held that start out.
* Keep session_01JbXvZpC3ayhyaoDFrJkAAX unarchived until 3.448.A lands: it is the worker's parent, so only it can run `release --child`.
* The worker twice ran counted lengths by accident. Name the forbidden lengths and seeds in every message on trials.
* Fresh reviewers found what the worker's own reviews missed, three times. Ask them to run the real command.
* The worker's context compacts itself; it needs the section and the branch up to date.
