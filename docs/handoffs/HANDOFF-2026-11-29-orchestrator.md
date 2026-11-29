# Handoff 2026-11-29: the orchestrator, to a fresh session

*Written by orchestrator session_01JbXvZpeQ7RiW9hJsEc7q6w at ~21:55 UTC.
That session accepted the trust card (03:01 UTC), so it can start and
message desktop sessions, but cloud workers' messages INTO it are refused
("untrusted device"). The user is starting a fresh orchestrator. Read the
orchestrate skill, CLAUDE.md's top rule, then this file.*

## Standing instructions from the user (2026-11-28/29)

* Recommendations are auto-approved; questions only when truly the user's,
  one at a time by AskUserQuestion with the recommendation first.
  Spending, Lambda/CloudFormation deploys, force push, bypass flags,
  `release --force` and another session's live claim stay the user's.
* "Not worried about the quota" (2026-11-29): use more workers when it
  speeds things up; keep Touches from overlapping.
* No cliff sensors and no extra sensors bought (3.242 parked). Glossy floor
  in daylight: attended runs with the drop guard off (`--attended`,
  `ROBOT_DEPTH_DROP=off`), stairs gated; the guard stays on by default.
* `APP_SHARED_SECRET` left as is (the user accepts the risk). 3.233 folded
  into 3.246.
* "Take over" all agents: the orchestrator manages every running worker,
  including ones the user started.

## On dev today (highlights; each section file has the numbers)

* 3.222 depth: K6/K7 met at 15 fps, decimation 1 (default now 1); K5 met;
  D blocked on glossy hardwood (stereo blind); amendment 8 = drop guard
  switchable for attended runs.
* 3.232.B twin shutdown card (deployed); live re-check owed by the user.
* 3.239 depth + camera hazards steer explore (`EXPLORE_HAZARDS`); sim:
  contacts 334 -> 74 -> 18, Kd S2 and Kb S3 FAILED; off by default.
* 3.240 test-day script (`tools/rover/test_day.py`, `--with-kit`,
  `--attended`) and checklists; "Test session 2" checklist (39102ccb).
* 3.241 claim gate: unclaimed open steps warn, not refuse.
* 3.243 stairs zones (twin Stairs tool) + `robot/stairs_guard.py` veto;
  needs a pose on the saved map. Twin deployed from 36578892.
* 3.244 stairs seen by local perception (slow and mark), capture tool and
  scorer; the house verdict waits on house frames (test session 2 item 4).
* 3.245 explore gives up on a refused goal in seconds (from test day).
* 3.137.C real Jetson power-off met (run 2); the board's brain is 591d348e.
* 3.246 photoreal sim plan; stage 1 running on CPU only (the user's go,
  no spend; a GPU is the user's call).

## Running when handed over

* **3.247 tilt guard** (session_01JbXvZsWyDM9VqMCFV1tkcm, cloud): IMU pitch
  veto, sim edges, bars, a safe-edge Rover plan.
* **3.246.B photoreal stage 1** (session_01JbXvZtzVCi7ixEvpJkMiJb, cloud):
  CPU only; stop and ask the user before any GPU.
* Both were told to push to dev themselves and end with a summary line.
  Their messages to the old orchestrator were refused; the new one should
  receive them if it does NOT accept the trust card.

## Next

1. Test session 2 (3.240 file, "Test session 2"): stairs zones, depth
   K1-K3, tight-spot trips home, stairs frames, tilt guard (after 3.247
   lands), 3.232's live check. A desktop session with the user; the board
   needs the user present.
2. MERGED-STATE lines owed: 3.222 amendments 2-8, 3.232.B, 3.239, 3.240,
   3.241, 3.243 (check which already exist).
3. Old origin refs (plan/* and claim/*) whose work is in dev: a desktop
   session deletes them (the cloud proxy refuses deletes).

## Ledger

`.git/orchestrator/ledger.md` is local to the old session's container;
this file holds what matters from it.
