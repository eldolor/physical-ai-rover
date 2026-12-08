# Handoff 2026-12-08: desktop orchestrator

From local_b05461a3 (took over 2026-12-06 from local_5f37b690). The user clears this same session and pastes the successor prompt into it, so the session id stays the same. Scope: desktop (home machines, `DESKTOP-QUEUE.md`), plus every Jetson and Rover step (the user, 2026-11-30).

## Standing orders in force (the user)

* **3.353.B and C are DONE (below); no worker is running.** The user's last word on workers: one, for 3.353 only (the user, 2026-12-08 ~01:50 UTC: "one worker on B then C"). Every other worker stays paused (12-06) until the user says.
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


## 3.353 results (landed 2026-12-08, background Agents)

* **3.353.B** `5f31ec620`: 44 of 51 "not carried out" blocks were the Wi-Fi route, in one outage of about 110 s (every command refused stale, across missions 2 and 3); 7 were slow starts (delivered, no motion within the 0.8 s stall timer); 0 the safety vet.
* **3.353.C** `683af486d`: the spin guard counts the odometry heading's turn (fallback: commanded, logged), with a 1,800 deg commanded ceiling.
  * C1 FAILED as written (749 deg against a bar under 740: one step late, on a cloud frame); C2-C7 met.
  * The switch is the policy's default (`spin_guard_measured`, on). The `tier_spin_guard_measured` config key could not ship: `config/robot.yaml` and `brain_config.py` are inside 3.335's claim. It waits on 3.335's release.
* **Open follow-ups (new steps, not yet written into the Steps table):**
  * (1) A route-health gate: the brain holds while motor commands are not being delivered, instead of spending steps.
  * (2) The 110 s outage's cause: a Rover run watching signal and ping, or moot on the replacement board's serial.
  * (3) Start the stall timer at the first board motion, not the first command.
  * (4) Set rover-1's `track_scrub` from 3.352's D2 (about 2.2; `rover-1.yaml` and the container's `TRACK_SCRUB`). Until then the guard sees held turns but not the 0.45 pivot scrub. It is a motion-model value: get a second opinion.
  * (5) Then a gym find on the Rover: the guard's lines read "turned N by odometry", with N within 15 % of the lidar's turn.
  * 3.353.D (tilt) and E (explore) are unchanged.

## The 3.353 worker's brief (kept for reference; B and C are done)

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
