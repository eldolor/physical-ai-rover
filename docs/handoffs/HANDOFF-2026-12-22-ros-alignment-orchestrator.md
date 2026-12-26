# Handoff: ros-alignment orchestrator, 2026-12-22

From session_01JbXvZr1Pgyu2fGVnN9Lq6z (lineage 0 of 8), at 222K tokens, about 06:00 UTC on December 22.

## Standing orders

* 2026-12-21, the user: "You have my approval to proceed with anything that you recommend. Reach out to me when it's about spending money."
* 2026-12-21, the user: manage every session the 3.335.C session started, as well as ros-alignment's steps.
* 2026-12-22, the user, to the 3.397 worker: pushing 3.397 with criterion 3 FAILED is accepted, 3.401 later.
* 2026-12-12, the user: "Hold 3.307.C for now". Do not ask about it until the user raises it.
* 2026-12-12, the user: MuJoCo work and the physics-sim R1 sweeps wait on the replacement Rover (late January 2027).
* Do not archive session_01JbXvZtaLeCYMBZTUE4gQes: the user's own phone session.

## Workers

* First thing: start ONE fresh worker (session's model, effort high, source dev) to land 3.397. Brief: claim 3.397 (rule 12); `git fetch origin backup/3.397-rebased-3` and work from its head on `plan/3.397-c1-pivot-short` (non-force push to that branch); rebase on origin/dev; run `tests/test_covered_floor.py::test_criterion_6_the_update_is_cheap` alone 5 times and stop and report if under 4 of 5; run `/code-review` and `/thermos-bug-pass` on the branch's commits against origin/dev (Sonnet reviewers) and record `reviewed --thermos`; full `ready`; report; push to dev only on the orchestrator's "push to dev". No skip-gate, no bar change, no edit to 3.331's file (its 3.331.H row is not claimable: waits on the user). The `hardware_robot.py`/`fake_esp32.py` Touches warning for 3.252.D is known and accepted. Estimate 3 h.
* session_01JbXvZpdYmXBuaeKy2nEciK (3.397's first worker, Opus): asked at 05:55 UTC to log its three rounds, release 3.397, 3.401 and 3.404, and reply with the backup head. Archive it once it replies and its claims are gone. Its container's CPU kept the 1 ms timing test over the bar (1 to 3 of 5 at load under 0.25); mine passed it 3 of 3 at load 0.

## Questions open

None.

## Quota

12-22 05:55 UTC: five_hour `allowed`, no overage; no seven_day reading, so one slot. No timed wake set.

## Ledger

| 12-21 | ...tgQes | ...nEciK | 3.397 (3.331.C flaky test) | opus | 4 h | 13:53 | 12-22 05:55 | handed to a fresh worker, not landed | gate: container CPU |
| 12-22 | ...nEciK | same | 3.404 (root-unwritable trace test) | opus | 1 h | 00:10 | 01:20 | on dev `bd6cdc084` | |

## Learned

* 3.397: criteria 1 and 2 MET, 3 FAILED (4 of 150 above 91.5 at four load loops; 21 at seven), not amended; two second opinions agreed to push both fixes with 3.397 left open. 3.401 (coast allowance) has criteria, no build; its real-board data waits on 3.236.
* The repo's `.venv` in a cloud checkout started from `main` was a symlink to itself; a scratchpad venv with `pip install -r requirements.txt` works for docs pushes.
* Review records live in each session's own gate dir: a session that takes over a branch has to redo the reviews.
* `board --owner ros-alignment` still reports one row with no owner; not traced.
