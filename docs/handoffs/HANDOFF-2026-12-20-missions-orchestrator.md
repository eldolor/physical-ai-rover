# Missions orchestrator handoff, 2026-12-20

From: relaxed-solomon-7d2456 (desktop; context 229K, past the 200K line).
Scope file: `docs/handoffs/orchestrators/missions.md`. Plan: `ros-alignment/3.370-mission-backlog.md`.

## Standing orders in force

* The user, 2026-12-20: "You have my approval to proceed with anything that
  you recommend. Only reach out to me if you need to spend money on AWS."
  This lifts the "nothing more without my yes" of 12-15 and 12-19.
* One worker at a time (the user, 2026-12-04 and 12-15).
* Workers are desktop sessions started with `start_session` (user_asked,
  fresh, own worktree, source the orchestrator's branch cut from origin/dev).
* Twin deploys: `AWS_PROFILE=mac-admin bash service/static/sync.sh
  vision-picar-serverless-staticbucket-2jbqpgdcnvtv E1VYDK2ACPS00K`, then the
  parity check (CLAUDE.md 6). Costs nothing extra.
* Archiving a worker is refused by auto mode in this session: ask the user
  to archive it by hand.

## Landed this run

* 3.390 (dev `97b90006d`, 12-19): `test_day restart [--tilt-record]` and the
  twin's tilt record line (on, paused, off). All six criteria met. Second
  opinion agreed. Twin deployed, parity checked (`v/2026.12.0-97b90006d1dd/`).
  The user released its stale claim with `release --force` on 12-19.
* 3.374.B (dev `3201daf7b`, 12-20): arrival for a low target behind
  `arrival_low_target`, which ships OFF. C2, C5, C7, C8 met; C3, C4, C6
  failed (numbers in the section file). Second opinion agreed after four
  fixes (default pinned off, Thermos finding 4 tested, step 3.374.D added
  for C3 and C6, finding 1's wording). No twin change.

## Worker

* local_dab76c17-a134-4b96-8fd4-0211a4c927a8 (3.374.B; the session's model):
  last task, a Thermos pass on `e8d1c8859` (it touches
  `control/brain_server.py`); fixes and pushes only if it finds a real bug.
  Then done: ask the user to archive it.
* local_946959e2 (3.390) is archived.

## Next, in order (no Rover needed for any)

1. 3.373.B (recording on every body, on by default; C1, C2). It touches
   `config/robot.yaml` and `control/brain_config.py`, which 3.374.B just
   changed: brief from current dev. "On by default" means a second opinion
   before dev.
2. 3.376.B with 3.248.C (trust the lidar astern; safety path): second
   opinion before dev.
3. 3.374.C, then 3.374.D; 3.358.C needs 3.358.B closed; 3.369.A's rerun.

## Quota

Weekly, all models: 5% at the start of 12-19, 7% before 3.374.B, 19% at
this handoff (shared with other sessions). Hold at 85%.

## Learned

* Desktop reboots (12-20, twice) drop local claims: a worker must claim
  again after a reboot before it commits.
* A worker's squash keeps its review record only if the diff is unchanged;
  check with `commit_diff_id` in `tools/plan_section.py`.
* Long sweeps: ask for run counts, an end estimate, rows written as they
  finish, and the desktop lock before the worker goes idle.
