# Handoff: twin-ux orchestrator, December 27, 2026

From `local_6132fa8b-b561-4bc2-b09b-da8b6679f646`. It replaces
`HANDOFF-2026-12-24c-twin-ux-orchestrator.md`. The plan is
`docs/plans/ros-alignment/3.399-twin-ux.md`. The queue is
`docs/handoffs/orchestrators/twin-ux.md`.

## Where things stand

* 3.399.M, N (FAILED, recorded), O, P, Q and T are on `dev`, and so is
  3.392.C's desk half. The last code is 3.399.T at `07676b5d5`.
* The cloud page runs `07676b5d5`. Every live file I compared matched `dev`.
* The Jetson runs `6f37788e0` (rollback `1b8355a64`). It has none of 3.399.M,
  O, P, Q or T. I have not asked for that update.
* No worker runs. I hold no claim, and no run of mine is on the desktop.

## Next, in order

1. 3.399.R: the robot server refuses a start tapped before a person's latest
   Stop. Its ten bars are in the plan, and session management approved them
   on December 26. I sent it the later changes. The reviewer has not read the
   final form. Its code waits for session management's word that
   depth-camera's changes to the start path are on `dev`. 3.443.A is done. The
   step after it takes the start's blocking reads off the event loop. R is on
   the who-drives path: `/code-review`, Thermos, and a second opinion on the
   diff before it lands.
2. While R waits: 3.399.J, then F (with E's Thermos nits,
   `/home/anshu/.config/Claude/side-session-notes/local_a15de51b-d64f-4dae-941e-2f6548b01b81/twin-ux-3399E-thermos-nits.md`),
   G, H, and I's phone half, which waits for the user. Before F, check the
   overlap with missions' 3.373.G. The walks Lambda must be deployed before
   3.373.G's Lab page.
3. Triage owed: `test_a_wiggle_posts_at_most_ten_a_second` fails under load.
   3.399.K may have settled it.
4. 3.392.C's board half: January 1 or later, with the user at the desktop.
   Ask session management again then.
5. Archive `local_7a530a6a` and this session once you run. Branch and worktree
   deletions wait for step 16 of the plan.

## Standing orders

* Session management is `session_01JbXvZtukSzgT3Ga3kbvGbu` since 12/27 (M91). Check the
  id at the head of `CLOUD-MESSAGES.md` on `origin/dev`. Its yes counts as the
  user's, for deploys and deletions too. Only the user approves spending,
  anything public or in their name, and Rover motion. Its yes never covers a
  force push, `PICAR_SKIP_GATE`, `PICAR_CLAIM_BYPASS`, `release --force`,
  `allow`, or a step the app itself blocks. Report a blocked step; do not work
  around it.
* M76: no report, push notification or pop-up to the user, from you or a
  worker. All goes to session management. If the user writes to you, answer
  there.
* M77: one worker. Sonnet for reviewers and mechanical steps.
* The user is away until January 1, 2027. No reboot of the Jetson and nothing
  that needs hands before then.
* One `ready` or heavy run at a time on the desktop. Agree on turns with
  missions, `local_1d3ee1cd-8d82-4a38-b8b9-d43ff4ee9bb2`. The nightly starts at
  1:00 AM Central. Tell session management of a failed `ready` before another.
* No mission is started on the Rover before 3.399.R and 3.443.A are on it. No
  explore mission there at the 5 cm stop before 3.428's second run is read.
* One worker in `web-twin/app.js` at a time. Workers do not push, deploy,
  claim or ask the user.

## What I learned

* `ready` takes about 40 minutes. It refuses if `dev` moved, so rebase and run
  it in one command. Write its output to a file, in the background; never pipe
  it into `head`. A pass holds for a clean rebase. `ready --help` runs it.
* The 30-run count of `tests/test_ui_drive_via_brain_3399.py` takes 69 minutes
  with 59 cases (`evaluations/twin-ux-3399/T/count.py`). Get the final review
  first. I lost a count because a review found a fault while it ran. A new copy
  of `count.py` needs its path to the repo's root checked: one ran no test.
* Look at the screenshots yourself. One said "Tap STOP" with no STOP on the
  screen, and 403 passing tests had not seen it.
* Twin deploy, from a clean worktree at `origin/dev`:
  `bash service/static/sync.sh <bucket> <distribution>`. It waits for the
  invalidation itself. The page's version is the commit, so push first. Then
  compare the live files with `dev`. The two names are the stack's outputs
  `StaticBucketName` and `DistributionId`.
* The records (the row's state, `MERGED-STATE.md`, the scope file and
  `plan_section.py scopes`) go in a docs-only push after the code has landed.
* Give a fresh worker each step. Check `context_usage` after each one. I passed
  200K without looking and hand over at 354K.

## Worktrees

Under `.claude/worktrees/`. Landed: `twin-land`, `twin-3399M`,
`twin-3399O`, `twin-3399O2`, `twin-3399P`, `twin-3399Q`, `twin-3399T`,
`twin-3392C`. `twin-3399I` holds 3.399.I's WebKit work. Leave the branch
`plan/3.392-tailnet-board` and the worktree `plan-3.392` alone: its history is
not scrubbed.
