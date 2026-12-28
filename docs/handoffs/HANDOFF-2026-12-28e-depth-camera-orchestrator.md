# Depth-camera orchestrator handoff, 2026-12-28e

From session_01JbXvZt59Df686pmn6EV5A5 (lineage depth 1 of 8), past 200K tokens. No record is owed.

## Standing orders

* M125: bar 5's second count is the last on this code. Any miss goes to session management, and no third count explains it away. A branch start that stood where `dev`'s brain moved goes there too, and nothing lands. The landing needs its yes, with both counts of bar 5 side by side in the section and in MERGED-STATE's line. The first stays FAILED.
* M117, M121, M122, M123: 3.448.A's landing message has the sha, the readers, the counts, the uncounted runs and both slips. The counted `control/` (`a3d1dbf35a27`) is what lands.
* M122: after 3.448.A, 5j, then 5k; design and bars to session management first.
* M113: one worker; `dev` only, nothing on the Jetson or the Rover.
* M114: if 3.448.A is not on `dev` by January 8, say so in the scope file and 5j goes first.
* M77: Sonnet for reviewers and mechanical steps. M71: a MERGED-STATE line goes in a docs push after the landing.
* M76: nothing goes to the user, who is away until January 1. M55: nothing of 3.435. No OAK-D Lite until late January.
* M118: no force push on any branch.

## Workers

session_01JbXvZtLaA5BStrgiaheZ8g, 3.448.A, the session's model, on `plan/3.448-stop-resend`. It got the word to count at 20:02 UTC, harness `c0d7fd84f`: the branch arm, then `dev`, its estimate 24 minutes each. Then it runs `bars.py` once, writes both counts in the section and reports. No place in the push queue.

## Questions open

None. The landing is the next one, to session management.

## Quota

2026-12-28 19:46 UTC: five_hour `allowed`, no `seven_day` entry. The week resets 2027-01-02 13:00 UTC. No wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-28 | session_01JbXvZtEZ1hJn9j1iZRuD8g | session_01JbXvZraVGa5VwjJMHNht4Q | 3.252.O | sonnet | 1 h | 12:25 | 14:16 | five bars met | 1ec8c1f6f | archived |
| 2026-12-28 | session_01JbXvZpC3ayhyaoDFrJkAAX, then three more | session_01JbXvZtLaA5BStrgiaheZ8g | 3.448.A | the session's | 2 h + 2 h 45 min + 2 h | 14:19 | | bar 5 FAILED, second count runs | | |

## Learned

* Bar 5's cause: a run started where the mission before left the robot. Shown in replays on both arms; for the four counted runs an inference. The corner is 3.449, for missions.
* A fresh reader found real holes in the harness twice after the worker's own reviews. Give it kill-and-resume trials.
* Keep session_01JbXvZpC3ayhyaoDFrJkAAX unarchived until 3.448.A lands (it is the worker's parent: `release --child`), and session_01JbXvZqqvvsrE3po6K5Xsqe too (session management asked).
* Session management's exceptions are exact. Pass them on word for word.
