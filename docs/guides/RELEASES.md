# Releases

The rule for version numbers, `main` and the Jetson (the user, December 30, 2026).

**`main` holds versions we trust on the robot.** `dev` holds finished work, as before. A release moves one tested commit of `dev` to `main`, under a number.

| What | Where | Meaning |
|---|---|---|
| The number | `VERSION`, one line, `YYYY.M.N`. Both `/health`s report it (3.310) | Which release this code is, or, on `dev`, the last release or candidate it came after |
| The tag | The same number in git, no "v" | The exact commit that ran on the robot |
| The commit | `git_revision` in `/health`, and the cloud page's folder `v/<VERSION>-<sha12>/` | What runs now |

`N` starts at 0 each month and goes up by one with each release. A number is used once, also by a candidate that failed.

## Making one

Session management makes the release. Steps 3 and 5 each need the user's own yes. One yes covers one step.

1. **Candidate.** On `dev`, in one commit: raise `VERSION`, and add the release to the table below with what changed. For the first release, merge `main` into `dev` before that commit: `main` has two commits that `dev` lacks, and no difference in files.
2. **Full test run.** `python tools/plan_section.py ready` passes whole on that commit. Hold `dev` meanwhile.
3. **Trial on the Jetson**, on the user's yes. Put exactly that commit on the board (`tools/jetson/README.md`, "Update to a new `dev`"), robot server and brain together. `/health` of both names the new number and commit.
4. **Checks on the board.** Write them down in the release's row before the trial. They hold at least: a STOP from the phone page, a STOP with the robot server frozen, and one search with the simulated body. With the Rover connected, the wheels are off the ground first and the user is present.
5. **`main` and the tag**, on the user's yes. `main` moves to the candidate by a fast-forward, never a force push. Tag the same commit. The repo is public and `main` is the page that visitors see, so this step publishes.
6. **Records.** MERGED-STATE's "Deployed state", the brain's line in CLAUDE.md, and the row below.

If a check fails, the board goes back to the last tag. Before the first tag, that is the commit it ran before. `main` does not move. The fix lands on `dev`, and a new candidate takes the next number.

A cloud session may be unable to push `main` or a tag. Then the step waits for the desktop. Do not work around a refusal.

## What stays as it is

* Work lands on `dev` as `PARALLEL-SESSIONS.md` says. Nothing else is pushed to `main`.
* The cloud page can go live from `dev` between releases, each time on the user's yes. It may be ahead of the robot. Its folder names the commit, so an older page can come back.
* The board runs a tagged commit, or a candidate on trial. A bench checkout is no release and may hold any commit.

## Releases

| Number | Commit | Date | What changed | Checks on the board |
|---|---|---|---|---|
| `2026.12.0` | none, never tagged | December 2, 2026 | The number was added (3.310). It covers all of `dev` until the first release below | -- |

**Next:** the next Jetson update, `2027.1.0` if it is in January. It takes the STOP fixes to the robot (3.399.R, 3.443.A, 3.452.A and B, 3.454).

*For its note* (3.448.B): after the first start of this code, schedules wait for one Start that drives. After a rollback to an older release, remove `recordings/robot/no_stop_owed.json` before the next update. The older code does not keep it.
