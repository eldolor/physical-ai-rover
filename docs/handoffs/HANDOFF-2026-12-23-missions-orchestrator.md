# Handoff: missions orchestrator, 2026-12-23

From local_0c4baabf-4421-4004-bc56-6b42ab29cf21 (desktop). No worker is running and no claim of mine is held.

## Standing orders

* The user, 2026-12-22: "You have my approval to proceed with your recommendations. Ask for my permission if it is about spending money".
* The user, 2026-12-20: "Only reach out to me if you need to spend money on AWS." One worker at a time (2026-12-04).
* Ask before any force push, plan branches included. No unattended Rover motion. The brain on the board is updated only when the user asks.
* `plan/3.376-reverse-refused` (`29c09c61e`) is kept. Only the user may have it deleted.
* The user's word to edit inside the 3.353 claim was for 3.376.F only. It is used up.
* No question for the user is open.

## Landed since the last handoff

| Step | dev | Result |
|---|---|---|
| 3.376.E, 3.376.F, 3.373.H, 3.373.D | see the scope file | done |
| 3.373.I | `2b71ebb5b` | closed with its desktop tick bar failed (18.0% against 10%) |
| 3.373.J | `ad9fb10f1` | met on the Jetson, but no perception load ran |
| 3.373.K | `df681b57d` | met with perception running: tick p90 +3.7% (bar 10%, 95% interval -4.7 to 12.6%) |
| 3.373.F, C4 | `560d8be8c` | FAILED, 73.5% against 95%; the step stays open |

## Next

1. 3.373.L: its criteria are in the section file, committed before building. A design commit first, a Thermos pass, C1's replay unchanged.
2. 3.373.F: C4 again on new missions, by the rules of `7b863aded`. Vision replay calls a paid model: ask the user first.
3. 3.373.E and G. E's judges are paid model calls: ask first. K cleared E for the board only up to its own revision; after L the Jetson is measured again.
4. 3.373.C: check the claim on `tools/rover/`. Then 3.374.C, 3.374.D; 3.358.C needs 3.358.B closed; 3.369.A's rerun.

## What I learned

* A turn the user's message did not begin cannot start a session. A background Agent with worktree isolation works, and dies with this session.
* A new step's row must be on `dev` before it can be claimed. Take a free step's claim in the same section for the docs push, then release it.
* The Waits column takes only `user`, `rover` or `--`.
* Check a push by the sha on `origin/dev`, never by the exit code of a pipe.
* A bench checkout on the board has no `recordings/`. `tools/jetson/README.md` section 4 has the links. The harness now stops without them.
* C1's 25 simulator records and 3.376.F's raw rows are on the desktop in `~/.local/state/vision-picar/mission-records/`. They are not in Git.
* CLAUDE.md 3b names `9591e5aa7` as the board's brain. The board runs `7b951bab1` (checked 2026-12-23). The digital twin session installed it and was asked to correct the line.
