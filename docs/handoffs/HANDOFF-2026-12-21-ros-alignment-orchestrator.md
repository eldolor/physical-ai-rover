# Handoff: ros-alignment orchestrator, 2026-12-21

From session_01JbXvZtaLeCYMBZTUE4gQes (the 3.335.C session), made orchestrator by the user on December 21 ("You're now the orchestrator. Manage all sessions in your context and the plan that you're working on."). It hands over at once: its context read 280K tokens, and it approved a `confirm_repository_trust` card that day, so messages into it may fail. Workers report to the successor.

## Standing orders

* 2026-12-21, the user: "You have my approval to proceed with anything that you recommend. Reach out to me when it's about spending money." This replaces the 12-12 order (slots 0, talk first): the user started work through this session on 12-20 and 12-21.
* 2026-12-21, the user: manage every session the 3.335.C session started, the physics-sim test fix included, as well as ros-alignment's steps.
* 2026-12-12, the user: "Hold 3.307.C for now". Do not ask about it until the user raises it.
* 2026-12-12, the user: MuJoCo work, and the physics-sim R1 sweeps, wait on the replacement Rover (late January 2027).
* Rover work runs only in the Rover and missions desktop sessions.

## Workers

* session_01JbXvZpdYmXBuaeKy2nEciK: "Fix the flaky 3.331.C pivot timing test" (physics-sim queue item 4, `test_c1_a_run_of_every_type_runs_to_its_end_on_the_fork`, 88.975 against 89.0 under load). opus, started 12-21 13:53 UTC, estimate 4 h. It makes and claims its own step, pushes to dev itself, and was told to report to the old id: tell it yours. First in the push queue.
* Done, to archive once checked: session_01JbXvZrcfUnxxudcZjqusBX (3.376.B, missions scope: record only on dev `2a71540a3` and `44e312e81`, criteria 1, 2, 3 any-step and 5 FAILED, code on `plan/3.376-reverse-refused`); session_01JbXvZsjGeEEkhRJwNdid7f (3.175.J: J2-J4 FAILED, not shipped, record on dev `b6c64913a`, code on `plan/3.175-j-fade` and `scratch/3175j-ji`).
* "Orchestrator (Desktop)" (session_01JbXvZpQbeFggXUfQo6XLuk) was asked on 12-21 to delete `plan/3.335-teleop-demos` (all in dev); its reply may come to the old id. Check with `git ls-remote`.

## Questions open

None.

## Quota

12-21 13:54 UTC: five_hour `allowed`, no overage; seven_day not shown. No timed wake set.

## Ledger

| 12-20 | ...tgQes | ...sBX | 3.376.B | opus | 6 h | 17:14 | 12-21 02:59 | done: record only, 4 bars FAILED | about 10 h |
| 12-20 | ...tgQes | ...dNHEG7f | 3.175.J | opus | 6 h | 17:25 | 12-21 01:05 | done: J2-J4 FAILED, not shipped | about 8 h |
| 12-21 | ...tgQes | ...nEciK | 3.331 flaky test | opus | 4 h | 13:53 | | running | |

## Learned

* 3.335.C (the joystick, and a person's `/wheels` ends a nav2 goal) is on dev `c7a8f93b6`; it took eight review rounds on the goal check, each finding a real bug. 3.335.D and E wait on the Rover.
* A fade per class (3.175.J) cut revisits 22 to 9 but cost finds; with I's rule it still failed. Both stay off.
* The ros-alignment scope's remaining free steps need the desktop or the Rover: 3.360.A, 3.260.J (L-J), 3.91.C.
