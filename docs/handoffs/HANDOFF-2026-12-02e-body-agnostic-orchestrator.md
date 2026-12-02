# Handoff 2026-12-02e: the body-agnostic orchestrator, to a fresh session

*Written by cloud orchestrator session_01JbXvZrtYTYm12arJmkiNUb ("Refactoring Orchestrator") at
~15:05 UTC, at 210K tokens of context (over the 200K limit). Supersedes
`HANDOFF-2026-12-02-body-agnostic-orchestrator.md` (still read its scope and "Waiting on the user").
Scope: `docs/plans/PLAN-body-agnostic.md`; the other cloud orchestrator runs ros-alignment steps.
**Do not accept the trusted-device card** (the user): workers send_message the orchestrator.*

## Standing orders (the user, 2026-12-02)

* **Keep 4 workers always working this week** (to Mon 2026-12-07). A worker paused on the user:
  it pushes its branch, writes the question in its section file and sends "PARKED: <question>";
  park that step until the user is home and start other work in its slot.
* Proceed on recommendations except spending; CloudFormation/Lambda deploys are asked.
* Tier 1 ends with Y9: **when Y9 lands, stop Tier 1 work for the user's review** (Tier 2 is not
  scheduled, D-1). Tier 3 and follow-ups keep the four slots busy meanwhile.
* Quota: weekly `allowed_warning`, no overage (13:30); five-hour `allowed` (15:00).

## Learned today

* **Only the claim holder can push its section to dev** (the claim hook refuses the
  orchestrator). The orchestrator checks and says "push to dev"; the worker rebases, runs
  `ready`, pushes, releases, and reports the dev sha.
* Starting a step on a landing branch's head (Y9, Y16 on Y8's `-r2`) saves the wait; they rebase
  onto dev once it lands.

## Workers (tell each the new orchestrator's session id first)

| Session | Step | Model | State at handoff |
|---|---|---|---|
| session_01JbXvZtLzUBHR4Uv288efcJ | 3.279 test hygiene | Sonnet | approved; re-running `ready` on `-r4`, then pushes to dev |
| session_01JbXvZrrAMCxZGUD2a3PpLW | 3.292 twin words + pan race | Sonnet | approved; pushing to dev. **Then the orchestrator deploys the twin** |
| session_01JbXvZrajefUMaaP32236k7 | Y8 3.278 | Opus | approved (a FAILED by the 2 reference-only names, user's decision; b-d met; digests identical on dev 1099a237). Waits for 3.279 on dev, then rebase, `ready`, push to dev itself. **Tell it when 3.279 lands** |
| session_01JbXvZqdtskHcTk2pow1pFp | 3.285 Y19 follow-ups 1, 2, 5 | Sonnet | approved; pushes after Y8 lands. **Tell it when Y8 lands** |
| session_01JbXvZrtwmW6tbSxKmxRnaf | 3.289 Y20 part A (lockfiles, digests) | Sonnet | building; criterion a's hash-locked suite run (~1 h from 13:56) |
| session_01JbXvZtdnGb1BwY8HU9kAaB | 3.294 Y9 geometry conformance | Opus | building on Y8's head |
| session_01JbXvZqyQe7edE5PB2cerMJ | 3.295 Y16 policy registry | Opus | writing criteria on Y8's head |

Done today on dev: Y17 3.284 (a49aba47, all met; Lambda zips and serverless.yaml descriptions
NOT deployed: the user's call).

## Next for the slots (after Y8 frees `robot/server.py` and `mission_runner.py`)

Y18 (mission ID end to end), Y20 part B (VERSION in `/health`, versioned twin prefix), 3.267's
item 3 (robot `allowed_origins` reader) with 3.268's follow-up 1 (nav2 goal end at shutdown),
`control/admin_server.py` `compare_digest` (code only; the walks Lambda deploy is the user's).

## Waiting on the user

* Remote branch deletes (cloud cannot): `plan/3.284-y17-models-config{,-r1,-r2}`, `claim/3.284`,
  `plan/3.279-test-hygiene-1202{,-r2,-r3,-r4}` once 3.279 is on dev, plus the earlier handoff's list.
* Deploy of Y17's Lambda zips / serverless.yaml (no model changes; no hurry).
* Jetson, before the next brain update: no `hardware.track_scrub` in the board config;
  `~/.vision-picar-local-secrets` mode 600 (run.sh and, after 3.285, the Jetson scripts refuse otherwise).
