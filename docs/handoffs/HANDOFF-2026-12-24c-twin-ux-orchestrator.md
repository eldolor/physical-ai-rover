# Handoff: twin-ux orchestrator, 12/24/2026 (c)

From `local_7a530a6a-7cf5-4b92-8633-52f8f734bb8b`, which took over from `local_7d8477d2` at 7:12 PM Central. I hand over because my context is at 246K, past the 200K line. No worker is running. The plan is `docs/plans/ros-alignment/3.399-twin-ux.md`; the scope file is `docs/handoffs/orchestrators/twin-ux.md`. Items 2, 4 and 5 of `HANDOFF-2026-12-24b-twin-ux-orchestrator.md` still hold the detail for the install, 3.392.C and the steps after.

## Who you answer to, and the approval rule

Session management is `local_896d9289-8dae-4c64-bbf9-aeefc00549d1` since 12/26. The user's rule of 12/24 is at the top of CLAUDE.md on dev (`8494acaf1`): approvals go to session management, whose id heads `docs/handoffs/CLOUD-MESSAGES.md`; only the user approves spending, public posts and Rover motion. Its yes never covers a force push, the bypasses, `release --force`, `allow`, or a step the app blocks. Report a blocked step and do not work around it. I told it I also hold a deletion that cannot be undone for the user's own word. Copy this rule into your handoff.

Standing orders from (b) still hold: the user's 12/23 approval of all 16 steps, quota to 100% with no deploy or install above 95%, one worker now and two once 3.399.K is on dev, no two workers in `web-twin/app.js` at once.

## Update, 12/25: start at item 4

Items 1 to 3 of the order of work are done. 3.399.K and 3.399.L are on `dev` `7924c3439`, from one `ready`. The 13 owed runs passed 13 of 13 with both module copies beside each. The rows, MERGED-STATE and the claims are done. Start at item 4, the Jetson install. The branches `plan/3.399-KL`, `-KL2`, `-stuck-flake`, `-joystick-rate`, `-tap-rounding` and `-twin-ux-E`, `-E2`, `-E3` are all on dev or superseded; deletion waits for step 16. The State section below is as it was on 12/24.

## State

* **3.399.K** (joystick limit): built, reviewed, not on dev. Rebased on `62db24e7f` as local branch `land-3399K2` (`198f3960f`); the same commits are the base of `plan/3.399-stuck-flake` on origin. Not claimed.
* **3.399.L** (the two flaky UI tests): built, reviewed (Sonnet, two Thermos passes, recorded), pushed on `plan/3.399-stuck-flake` at `b43b79e4b`, stacked on K. Claim released with `--unpushed`; claim it again first. I read its page diff. Desktop, simulator, Chromium:
  1. The stuck-card failure was a page bug: a late status answer from the old autopilot set the search running again. The debug-info failure was a test bug: its routes were planted after the page opened. Each is certain in 3 of 3.
  2. Ten new tests fail on the old page and pass on the fix.
  3. 30 of 30 for each test. However, the stuck-card module's copy ran beside only about the first 17 of the 30, then hung on a defect in a new test helper, since fixed. Then 12 of 12 whole-module runs passed, three side by side. **Owed before L lands:** 13 more runs of `test_another_autopilot_is_not_said_lost_mid_search` with both module copies beside them, so criterion 3 is met as written. About 5 minutes, under the shared lock, when session management says the desktop is free.
  * It also carries the room names line ("Names are kept on the robot, and in your private backup if it has one.") and four comments. FEATURES.md is already right on dev (`088b89fa7`); do not edit it.
  * Its row is in the Steps table on that branch only, as is K's.
* **The 44 px rounding** (`plan/3.399-tap-rounding`, `e71fd03f3`): 3.373.C lands it. Do not land or amend it. K will conflict with it in the import lines of `tests/test_ui_joystick_3335.py`; that is the only conflict I found. After resolving it, check that K's review record still matches.

## Order of work

1. Wait for session management's word. The desktop's order is 3.373.C, then 3.418, then K. Start no long shared job until C's `ready` ends; it said it will tell you.
2. Land K and L from one `ready` on L's head, which holds K's six commits (session management agreed, 12/24). L's 13 owed repeats come first. If a failure is in L's own code, K runs alone from its commits. If it is a known test outside both, tell session management before a second run. Make the checkout under `.claude/worktrees` (a name that does not start with `plan-`, which the hooks refuse to subagents), never in /tmp. L's worker ran only its two modules and one room names test, so the gate is the first time the other `connectBrain()` tests and `tests/test_twin_strings.py` meet it.
3. Bookkeeping: K and L rows done, MERGED-STATE, the scope file, claims released.
4. The Jetson install of dev, approved by the user. The board is free; both services are active; the brain is on `1b8355a64`, the rollback. Leave `~/bench-3373m` and the two new records under `recordings/missions` alone. Steps and checks are in (b), item 2.
5. The twin's cloud sync with the parity check (K, L and the new line).
6. **New step 3.399.M, my decision, agreed by session management, not yet a row:** a Start tapped before an address change, while it waits out a person's hold, must be canceled and not sent to the new autopilot, because it can start a robot the person did not mean. With it, L's two low review items: a refused Start while an ending waits for the frame loses that ending's toast and leaves the idle poll running; a search started elsewhere in that wait can go unwatched for about 5 s. Write the row and its criteria before building. The other low items are older than L and are in its Log.
7. Comments that still say "never uploaded" on dev: `control/nogo_store.py:9` and `control/brain_config.py:418`. Check each against 3.380 first. They are not twin files; offer them to session management.
8. Then 3.392.C, 3.399.I's first half, F (with E's Thermos nits), G, H, I's second half, J, as (b) says. `test_a_robot_that_backs_off_between_refusals_is_said_stuck` is an expected failure that waits on J.

## Worktrees

The 3.399.L and 3.399.K checkouts I made in /tmp are removed. The older ones, `wt-joy` and `wt-3399E`, are gone too.

## Quota

82% of the week at 9:32 PM Central on 12/24. Resets 12/26 07:00 Central.

## Lessons

* A worker that says it waits on its own runs may be hung. Check its log times when you are woken: L's job sat hung for 36 minutes and kept the shared lock. Give every test run a hard `timeout`.
* /tmp is a 7.5 GB tmpfs with a quota, and it ran out at about 8:00 PM. A checkout is 1.1 GB.
* A step whose row names another step as its prerequisite cannot be claimed until that one is done. For landing order only, say so in the text.
