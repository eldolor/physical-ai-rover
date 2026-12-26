# Handoff: missions orchestrator, 2026-12-24

From local_8b02bb11-17f4-4035-9a37-164e8ac73f90 (desktop). No worker is running and no claim of mine is held. No question for the user is open.

## Standing orders

* The user, 2026-12-23, by pop-up: the whole plan below is approved, one worker at a time, in this order, with its caps.
* The user, 2026-12-22: "You have my approval to proceed with your recommendations. Ask for my permission if it is about spending money".
* Still asked each time: spending over a cap, any force push, updating the board's brain, deleting `plan/3.376-reverse-refused` (`29c09c61e`). 3.369.D is the user's own decision; 3.369.E, G and I wait on it.
* The caps are estimates, not measured costs. Name the cost before each paid run and stop at the cap.
* No unattended Rover motion. Workers never ask the user.

## The approved plan

1. Done: 3.373.F, C4 again (below).
2. **Next: 3.373.M.** The tick's cost on the Jetson, tiered and explore, and the guard in `TickReads._read` (`control/stream_recorder.py`). Its criteria are in the section file.
3. 3.373.C: the collector to the private bucket. S3 storage under $1 a month. Check the claims on `tools/rover/`.
4. 3.373.F part 2: replay under other policies, for tiered and explore records only. Vision replay up to $10 of Bedrock calls, on sampled steps. Then the closed-loop course.
5. 3.373.E: two model judges on the same 5 missions, up to $5 of Bedrock calls.
6. 3.373.G: the Lab's Missions view, one live find end to end, its deploy included.
7. 3.374.C, then D. The switch stays off until its bars are met.
8. 3.369.A (rerun, per-layout output, capped budget), then B.
9. 3.358.B closed out, then C, D, E.
10. 3.369.C.
11. 3.353.E.

Waiting on the replacement Rover: 3.373.R, 3.374.R, 3.358.F, 3.369.H, 3.353.G, I, J and 3.353.C's Rover half.

## Landed

| Step | dev | Result |
|---|---|---|
| 3.373.L | `ab53e08ca` | closed with criterion 5 failed: desktop tick p90 +3.58%, 95% interval -3.83% to 10.99% against 10% |
| 3.376.G | `8137335d5` | a test that forked a pool in a pytest worker hung a push gate for 2 h; test only |
| 3.373.F, C4 again | `c05b86a15` | C4 FAILED: survey 24's record was cut when this session restarted. On the 20 whole finds tiered reproduced 11,772 of 11,772 steps and explore 3,652 of 3,652 (desktop simulator, stand-in local model), so each is trusted for replay alone |

## Watch

* **The board's brain is `1b8355a64` since 2026-12-24, and it contains 3.373.L.** 3.373.M was to come first. The digital twin session installed it with 3.399.D. Mission recording is on by default, so the board records L's reads at a cost nobody has measured there. Do not roll it back unasked. 3.373.M's base is still the tree before L.
* 3.373.M needs the board lock with `--priority`. Ask the desktop and digital twin sessions before taking it. Stop `picar-stack` and `picar-ngrok`, put them back as found. The bench checkout needs the `recordings/` links of `tools/jetson/README.md` section 4.
* `f2_live.py`'s loop starts a killed mission again, because a killed mission leaves no row. Fix it before it is used again.
* `vision-picar-ros:latest` on the desktop is the image of 2026-12-04, Humble. CLAUDE.md says Jazzy. F's missions ran on Humble.
* The weekly quota was at 68% at 05:40 Central on December 24. It resets on December 26 at 07:00 Central.
* Home has 17 GB free on the desktop.

## What I learned

* A background Agent's jobs die when this session restarts, and nothing says so. The run stopped at 22:55 and sat until 00:18. Start long runs detached (`setsid nohup`, the log outside the tree), and after a restart check the worker first.
* I told the worker to rerun survey 24 against its own committed rule. It stopped and asked, and it was right. Read the committed rules before answering a rerun question.
* `plan_section.py ready --help` starts a real gate run. It has no help text.
* A new step's row needs a claim on the section first, then the docs push, then the step's own claim.
* If the desktop lock is held for over an hour by a suite, look at its workers' CPU use, then tell the session that owns it.
* F's records are in `~/.local/state/vision-picar/mission-records/3.373-f2/`, the cut one included. They are not in Git.
* Not cleaned up: worktree `agent-a882a908942c52796` and its branch `work/3.373-f-c4-again` (level with `dev`), and the archived L worker's branch `claude/3373l-replay-inputs-84150a`. `origin/plan/3.373-mission-recording` is an old branch; leave it.
