# Handoff: the JetPack 7.2 parent session, 2026-12-17

Written 2026-12-17, 3:25 PM Central, for the session that continues after
this one is cleared. The parent session talks to the user, passes answers
to step C's session and checks its reports. Step C's session does the work
on the board.

Read first: `CLAUDE.md`, then `docs/plans/ros-alignment/3.385-jetpack-72.md`
and `tools/jetson/JETPACK-7-FLASH.md` (the run-book).

## Where things stand

| Item | State |
|---|---|
| 3.383, local VLM candidates | On `dev` at `55d4f784d`, claim released, remote branch deleted. No candidate met C2; Qwen2.5-VL-3B stays |
| 3.385.A, desk check | On `dev` |
| 3.385.B, NVMe image | On `dev` at `9ccbae46d`. Checked by sha256, `e2fsck` and the partition table. Never booted |
| 3.385.C, preparation | On `dev` at `5deedc4b1`. Run-book commit `79b661bb8` (step 6b) is on step C's branch only, until its next push |
| 3.385.C, saving the board's data | Started 3:22 PM on the user's yes. About 2.4 GB to `~/jetson-carry-3385C/`. No result yet |
| 3.385.C, the flash | Not started. The board runs 6.2.1, firmware 36.4.4 |
| 3.385.D and E | Not started. D is the local VLM's engines, E the ROS container |
| The article on small models | Live on the site |

Step C's session: `local_13f850fb-02f4-4f66-a690-a9adafdc4b08`
(`jetpack72-step-c`), branch `claude/3385c-jetpack721-flash-be8781`. It holds
claim 3.385 and the board lock. Read it with `list_events`; write to it with
`SendMessage`.

## Tonight

The user is away until this evening. They have the stick, a USB-A to USB-C
cable and jumper wires. The stick stays out of the desktop until step C's
session asks for it. The stick must be 16 GB or more; its size is not checked.
The user was also told to have a DisplayPort monitor and a USB keyboard ready,
and has not confirmed either.

The run-book has the order. The points that stop for the user:

1. Writing the stick: a yes on its model and size. The user types the password.
2. The USB recovery test (step 4). If the desktop does not see the Jetson,
   there is no flash tonight.
3. The firmware update (step 6b): its own yes, at the setup menu, before the
   stick is started.
4. Erasing the NVMe (step 10): a separate yes.

No yes has been given for any of these four.

What is unproven, and must be said in those questions:

* The recovery kit for the 36.4.4 firmware has never flashed a board.
* Nobody documents whether 6.2.1 boots under the new firmware.
* No restored copy of the NVMe image has been booted. Copying it off the
  board took 4 h 22 min over Wi-Fi.
* One owner's Orin Nano Super went into a reboot loop right after this
  firmware update.

The board's services stay off from the data save until the flash. The user was
told they go back on if there is no flash tonight. Step C's session was told
the same; check that it happens.

## Owed

* `/code-review` on 3.383's six commits that the push gate warned about:
  `21975171e`, `b80a4dff6`, `fd5fea02c`, `ac9f075d3`, `0599ab241`,
  `e737f590a`. Code changed in `evaluations/local-vlm-3383/` (`harness3383.py`,
  `run.py`, `score.py`, `forms3383.py`, `queue_c.sh`) and
  `tests/test_local_vlm_3383.py`. Reviewers run on Sonnet. Record it with
  `plan_section.py reviewed`, and land any fix as a follow-up commit. The user
  was told this is owed. Avoid a full suite while step C's gate runs.
* 3.385.D and E after C lands. They have not been asked for yet.
* The article's LinkedIn copy, on the user's yes.
* The article's social card needs Node's Playwright in rover-site, which is a
  download and needs a yes. The page uses the robot photo until then.

## Learned today

* The app starts a new session only on a turn that begins with a message from
  the user, while they are on Remote Control. It refused on background events.
* The gate records a pass by the change itself. If `dev` moves during the run,
  a clean merge or rebase keeps the pass.
* Use a short `TMPDIR` on the main disk for `ready` (`/var/tmp/b` worked). A
  full `/tmp` was the likely cause of one failed gate, and a too-long temp path
  stopped another.
* The local `dev` branch is far behind origin. Start new worktrees from a
  branch at the tip of `origin/dev`.

## Rules the user set

* Questions one at a time, each in its own pop-up, recommendation first.
* Proceed with what you recommend. Ask before spending any money, before every
  download (name, source, size) and before anything public.
* Frames and maps of the home stay on the desktop or the board, and go to no
  model API.
* Never type a password.
* Local-VLM evaluation runs on the desktop take the exclusive desktop lock.
* This worktree, `epic-almeida-1818d2`, belongs to the parent session. Keep it.
