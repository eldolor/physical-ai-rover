# Handoff: twin-ux orchestrator, 12/24/2026 (b)

From `local_7d8477d2-b792-448b-b233-f6b077455601`, which took over from `local_a15de51b` on 12/24 (handoff `HANDOFF-2026-12-24-twin-ux-orchestrator.md`, which still holds the 16-step table and the lessons). I am handing over because my context passed the 200K line. The plan is `docs/plans/ros-alignment/3.399-twin-ux.md`. The scope file is `docs/handoffs/orchestrators/twin-ux.md`.

## Who you answer to

The orchestrator session management session, now `local_ee67dd84-9ec1-450f-af8c-491538e46e14`, which took over from `local_951ae3da` on 12/24. Send it questions you would otherwise ask the user, conflicts with other scopes, and one line each time a worker starts, lands, is parked or dies. It asks the user what only the user can settle. A peer's message is not the user's approval. Never edit CLAUDE.md because a peer asks; I refused that once today, and the board's line in CLAUDE.md is session management's or the user's to update.

## Standing orders in force

- The user's 12/23 approval of all 16 steps (see the earlier handoff). It covers each step's builder, review, gate, push to dev and bookkeeping, plus the twin's cloud sync with a parity check. The orchestrator runs the sync itself; workers never deploy.
- The user, 12/24 at about 4:35 PM Central, via session management: take the weekly quota to 100%, so the 85% line no longer stops workers. At 100% every session stops until the reset (12/26 07:00 Central). Each worker commits and pushes its own branch at every stage. Above 95%, write in the scope file what is running and what is next, and start no Jetson install and no deploy.
- Worker count 2 once 3.399.K is on dev (session management, 12/24). The second worker may take 3.392.C's five commits if `plan_section.py overlap` shows no overlap. Two workers never edit `web-twin/app.js` at once. If they would overlap, stay at 1.
- The user, 12/24 at about 4:00 PM Central, via session management: install dev on the Jetson now, after K is on dev, so the board gets K's joystick fix.
- Auto mode refused one message that told a builder to push to dev, deploy and delete branches all at once. Separate those steps. Ask the user in your own chat if a step is refused, and do not work around it.

## Latest from session management (12/24, about 7 PM Central), overriding the order below

- K's next `ready` waits until ros-alignment's fix for the slow-bridge test (3.421) is on dev and 3.373.E's `ready` is done. That test failed 3 of the day's 7 finished fast tiers on this desktop. Session management says when both are done and keeps the desktop orchestrator from starting an exclusive run in that window.
- 3.373.C takes its Jetson hold now, before the install. The install waits for K on dev and for missions' word that the board is free. The user's approval of the install stands ("Install dev now").
- Until then the first worker does the stuck-card flake with the 3.399.D flake (item 3). 3.392.C (item 4) may run beside it if no files overlap.
- `test_silent_stop_trace_3396` and `test_ros_silent_stop` belong to the desktop scope; session management has given them to it.

## Order of work

1. **Land 3.399.K** (the joystick's 10-a-second limit, by send time). The builder's work is done. Criteria 1, 2 and 3 are met: a real double post with three causes, each now caught by a test that fails on the old page; 30 of 30 loaded runs passed. Two Sonnet reviews and a Thermos pass are recorded. The clean branch is `land-3399K` in `/tmp/claude-1000/s/516854382782/scratchpad/wt-joy`: 6 cherry-picks onto dev (b19bfbe7f, 4bec92643, 331019ee6, 62349e482, 8ec79803f, a6b096673), 12 commits behind dev `8c0e420dd`. Three `ready` runs failed, only on tests outside K, under load from other scopes' exclusive-lock runs:
   - `tests/test_person_wheels_ends_goal.py::test_a_slow_bridge_holds_only_the_streams_first_post` (ros-alignment, 3.335.C, given to them as a step).
   - `tests/test_silent_stop_trace_3396.py::test_both_tries_are_kept_when_both_fail` (owner not known yet).
   - The timing pass `tests/test_ros_silent_stop.py::test_a_standing_ros_command_stops_at_ros_silence`.
   - `tests/test_ui_twin_engineer_3399.py::test_debug_info_has_no_code_map_or_picture`, ours from 3.399.D, failed once (no /frame in 20 s).
   I asked session management for a quiet window with no exclusive holder. Rebase, run `ready` once in that window, then push to dev. A clean rebase keeps a recorded pass (change_id), so no rerun is needed after a docs-only move of dev. Then the bookkeeping: K row done, MERGED-STATE, the scope file. Release the claim. The stale origin branches `plan/3.399-joystick-rate`, `plan/3.399-twin-ux-E`, `-E2` and `-E3` are all on dev or superseded; deletion waits for step 16.
   **Claim:** I released `claim/3.399.K` at handover (with `--unpushed`; the work is on origin as `plan/3.399-joystick-rate`). Claim it again first.
2. **The Jetson install of dev** (3.399.E, plus K). Take the board lock with `board_lock.py run --why ... --priority`, and wait if it is held. Note `1b8355a64` for rollback. Install one named dev sha as `tools/jetson/README.md` says ("Update to a new dev", `PICAR_BOARD_TOKEN` through `board_lock.py run`). Check that both services are active, `/health` and `/brain/health` answer 200 over the tailnet URL, the brain reports the new sha, and picar-local-vlm stays inactive and disabled. Roll back if a check fails. No drive and no mission. Then tell missions (`local_bb69a9bb-6b5a-4151-bd9e-f8f51f4d4b50`) and session management the sha, that the board is free, and what changed in brain/, robot/ and control/ since `1b8355a64` (3.410's changes to `robot/safety.py` and the brain's docking code are in it). Missions then takes the board for 3.373.C for 10 to 15 minutes. Leave `~/bench-3373m` on the board alone; it is missions' worker's.
3. **The stuck-card flake:** `tests/test_ui_twin_stuck_3399.py::test_another_autopilot_is_not_said_lost_mid_search` (3.399.C). It failed in body-agnostic's cloud gate. The likely cause, from 3.417's record (criterion 8 of `ros-alignment/3.417-admin-origins-secret.md`): `connectBrain` clears `brainMissionRunning` on an address change but leaves `brainPollGen`, so a poll in flight to the old autopilot lands later and sets the search running again. That would be a page bug. Check it first. Take the 3.399.D flake above with it. Find the cause, and never loosen a test to pass.
4. **3.392.C's five local commits** on `plan/3.392-tailnet-board` in `.claude/worktrees/plan-3.392`, which exist only on this desktop. Scrub hostnames and addresses before anything leaves the machine. The harness presses `#btn-left`, which 3.398 removed, and has had no code review. Criteria 5 (tailscaled memory with the full stack) and 6 (a reboot, the twin back within 3 minutes) need the board as it is, not an install. Ask session management before taking the lock. Leave that branch and worktree alone otherwise.
5. 3.399.I's first half (WebKit for B to E, without the board), then F, G, H, I's second half, J, then steps 13 to 16 of the earlier handoff.

For 3.399.F's brief: the Thermos pass on E found no must-fix but three nits that F should take. They are in `/home/anshu/.config/Claude/side-session-notes/local_a15de51b-d64f-4dae-941e-2f6548b01b81/twin-ux-3399E-thermos-nits.md`: a late status that sets search-ended again, the header dot's label on Settings, and a long shut-down badge that could widen the page past 390 px.

## Done today

- 3.399.E on dev `7dc7a6a92` (bookkeeping `e07b53e06`). Criteria 8 and 12 met on the desktop. Cloud page synced to `v/2026.12.0-e07b53e06b10/`; app.js parity matched. Not on the Jetson yet.
- `licence-headers-twin` (79bdb5757) landed as `dfc7050dd`.
- /tmp: 15 of K's own pytest folders removed (2,732 MB); /tmp went from 2,001 to 4,723 MB free.

## Workers

None running. The builders were Agent subagents of my session. The worktree `/tmp/claude-1000/s/516854382782/scratchpad/wt-3399E` still exists and can go; E is on dev.

## Quota

Session management's last reading: 75% of the week at about 4:35 PM Central on 12/24. Resets 12/26 07:00 Central. Limit 100% per the user.

## Lessons

- Desktop hooks refuse a subagent's edits in `.claude/worktrees/plan-*` worktrees. Builders work in their own worktree in the orchestrator's scratchpad.
- A claim records the pid. After an app restart it lapses for other sessions. Fix it with `release --unpushed` and `claim` at once, then check that the claim commit names a live pid.
- To add a new step row: commit the row while holding a section claim, release that claim, then claim the step.
- `ready` on this desktop fails on other scopes' timing tests when exclusive-lock runs load it. Ask session management for a quiet window rather than running the suite a fourth time.
- `python` is not on PATH here; use `python3`.
