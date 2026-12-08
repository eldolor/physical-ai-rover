# Handoff 2026-12-08: desktop orchestrator

From local_b05461a3 (took over 2026-12-06 from local_5f37b690). The user clears this same session and pastes the successor prompt into it, so the session id stays the same. Scope: desktop (home machines, `DESKTOP-QUEUE.md`), plus every Jetson and Rover step (the user, 2026-11-30).

## Standing orders in force (the user)

* **Workers: ONE, for 3.353 only** (the user, 2026-12-08 ~01:50 UTC: "one worker on B then C"). Every other worker stays paused (12-06) until the user says.
* **Start the 3.353 worker first thing.**
  * `start_session` is refused on Remote Control turns. Use it if the user is on the desktop app; otherwise a background Agent (worktree isolation, the session's model; C touches the mission loop).
  * Its brief is below.
* Ask the user only about spending, their hands or presence, or calls reserved to their word: one pop-up each, recommendation first. Workers never ask the user.
* Never: a force push, `PICAR_CLAIM_BYPASS`, `PICAR_SKIP_GATE`, `release --force`, `allow`. Do NOT approve the `confirm_repository_trust` card.
* A second opinion before any safety or motion change (3.353.D's tilt threshold, if it comes to that).
* `python` is not on PATH: use `/home/anshu/vision-picar/.venv/bin/python`. The Rover helper is `python -m tools.rover.test_day` (not `tools/jetson/`).

## The Rover and the board, right now

* **The Rover leaves on Wednesday 12-09** (return; the replacement arrives late January). Tuesday 12-08 evening is the last chance for physics-sim's day 2/3a list (`DESKTOP-QUEUE.md`, "calibrate THIS EVENING"): edges first, then the rug. That is the user's to schedule; ask once.
* **The board is in the MISSION set-up:**
  * `test_day board` at `d47ab132`, drive and world `ros`, camera hazards, Wi-Fi command route.
  * It holds the board lock. Put it back (`test_day putback --keep-code`) before any other board work.
  * The battery read 11.32 V before the gym missions; the user was told to charge.
* The Wi-Fi command route drops about 2.3 % of commands on this unit (3.353.A).

## Landed 12-06 to 12-08 (dev)

* **3.352** `5c532361e` (fit-only D on hardwood: D2 about 42 deg per 90 commanded, lidar; hand check 90.1). The physics-sim answer is in the queue at `687b7f03d`. 3.105 request (c) is recorded: nav2 active about 1.6 s after SLAM on a cold start.
* **3.353.A** `29eb8a7b9`: the record of the three gym find missions, plus open steps B-E.
* Claims 3.352, 3.105 and 3.353 are released. Branch `plan/3.352-rover-d-fit` is deleted locally (it never existed on origin).
* **Owed:** MERGED-STATE and CLAUDE.md 3b lines for 3.352 (bookkeeping subagent).
* **Owed:** delete the local branches `desktop-queue-3352` and `plan/3.353-find-gym-tuning` once the worker has its own branch.

## The 3.353 worker's brief (paste as its prompt)

You are a worker for the desktop orchestrator, on plan section 3.353 (`docs/plans/ros-alignment/3.353-find-gym-tuning.md`). Start with `git fetch -q origin && git checkout -B plan/3.353-b origin/dev`, then read the section file whole.

1. **Claim first:** `python tools/plan_section.py claim 3.353.B`. If refused, stop and report.
2. **3.353.B:** split the "the wheels did not carry it out" turns by cause: the pivot guard, dropped Wi-Fi commands, or the floor.
   * Mission 2's 37 blocks first, then missions 1 and 3.
   * Sources (desktop only, never committed):
     * `~/picar-rover-3329/20261208/gym.log`: the server, brain and local-VLM lines;
     * `~/picar-rover-3329/20261208/frames-20261208T010524Z-16007.jsonl`: every command (`dir: tx`, `ok`, `refused`) and every motor-board frame.
   * Write the criteria before measuring. Commit only derived counts.
3. **Then claim and do 3.353.C:** the cold-search spin guard in `brain/tiered.py` counts commanded turning. Make it count the turn measured, so "720" means 720.
   * Write the criteria first.
   * Prove it in the simulator with a pivot scrub of about 0.45 (`track_scrub`, if it is modelled), plus one mission through the brain's HTTP API.
   * Pin the numbers in a test.
   * Run `/code-review` and `/thermos-bug-pass`, then `plan_section.py reviewed --thermos`.
4. Nothing moves the Rover: no `test_day`, no board lock.
5. Report to the orchestrator before pushing: the branch, the sha, criteria met or failed, and the numbers. Push on its word only. Release your claims when done.

## Questions for the user

* Tuesday 12-08 evening: run physics-sim's edge and rug list before the Rover leaves? (Not asked yet.)
