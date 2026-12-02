# Handoff 2026-12-02: the body-agnostic orchestrator, to a fresh session

*Written by cloud orchestrator session_01JbXvZpGk7N61XDW8DkErMo at ~11:30 UTC, being archived at
the user's request. The user is starting a fresh orchestrator and **will not approve the
trusted-device card**, so workers can send_message it again. Supersedes
`HANDOFF-2026-12-01d-body-agnostic-orchestrator.md` (still read its "Conventions" section). Scope:
`docs/plans/PLAN-body-agnostic.md` only; the other cloud orchestrator runs ros-alignment steps.*

## Scope and standing decisions

* Run the plan **through Tier 1** (Y8 then Y9), then **stop for the user's review** before Tier 2.
* The user: proceed on recommendations except spending; CloudFormation deploys still asked.
* **The user, 2026-12-02:** the Y1C blind-turn refusal stays for every driver, the D-pad included
  (recorded in 3.274, dev 322fcd18).
* **The user, 2026-12-02:** approved one Sonnet batch of test-hygiene fixes (3.279, below).
* Quota: weekly reads `allowed_warning`, no overage (11:20 UTC).

## Done since the last handoff (on dev)

| Phase | Section | dev | Result |
|---|---|---|---|
| Y3 config parity | 3.273 | 36afe9b4 | criteria a-c met |
| Y1C blind-turn refusal | 3.274 | 7849c833 | all met; contact 518 -> 0/600 |
| Y7 BodyDescription | 3.277 | 1769fcf6 | a-f met; both reviews; footprint_sweep byte-identical |

## Running (tell each the new orchestrator's session id first)

* **Y8** (3.278, risky), session_01JbXvZrajefUMaaP32236k7, Opus, started 11:18. Scope adds Y7's
  leftovers: `robot/tilt_guard.py` `HALF_TRACK_M`, `robot/hardware_robot.py` `MOVE_M`. 3.276.C
  (another orchestrator's) touches tilt_guard: if claimed, Y8 records HALF_TRACK_M as follow-up.
  On its report: check aliases gone, the D-7 layering edge, references untouched, digests
  (`evaluations/body-y8-3278/digest.py`), the live mission (criterion d); both reviews; then
  "push to dev". Then start **Y9** in a fresh Opus worker.
* **Test hygiene** (3.279), session_01JbXvZtLzUBHR4Uv288efcJ, Sonnet, started 11:20: felt_sweep
  `SIM_FLOOR_BAND` leak; `test_arrival::test_no_range_sensor_never_ends_found_locally` (fails on
  dev; `brain/arrival.py` is Y8's, so a code change there is only a finding); Y5's
  `PlainSimHouseSwapper.pick` IndexError -> 409. Check, then "push to dev".
* Both were asked at ~11:25 for questions for the user (answer in their transcripts); none
  read yet. Both briefs say send_message is refused and to report in their final message: tell
  them the new id works.

## Waiting on the user

* Stale refs (content in dev, claims released):
  `git push origin --delete plan/3.274-y1c-blind-pivot-refusal claim/3.274
  plan/3.277-y7-body-description plan/3.277-y7-body-description-r2 claim/3.277`
* Jetson, before the next brain update: the board config must not carry `hardware.track_scrub`
  (Y7 moved it to `bodies/rover/calibration/rover-1.yaml`; the server refuses an old key), and
  `~/.vision-picar-local-secrets` must be mode 600.

## Follow-up candidates (not scheduled; ask before picking up)

* Y19's five (3.267), Y4's three (3.268).
* Y7: the ROS container reads only the `TRACK_SCRUB` env, not the calibration file.
