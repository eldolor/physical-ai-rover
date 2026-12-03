# Handoff 2026-12-02f: the body-agnostic orchestrator, Tier 1 done

*Written by cloud orchestrator session_01JbXvZrtYTYm12arJmkiNUb ("Refactoring Orchestrator") at
~22:30 UTC, over its context limit. Supersedes `HANDOFF-2026-12-02e-...` (read its "Learned today").
Scope: `docs/plans/PLAN-body-agnostic.md`; another cloud orchestrator runs ros-alignment steps.
**Do not accept the trusted-device card** (the user): workers send_message the orchestrator.*

## Standing orders (the user, 2026-12-02)

* **Tier 1 is DONE** (Y6 3.270, Y7 3.277, Y8 3.278 `01675e59`, Y9 3.294 `21dd13d9`). **Tier 2
  waits for the user's review**; do not start it.
* **Keep 4 workers always working this week** (to Mon 2026-12-07) on Tier 3 and follow-ups. A
  worker blocked on the user pushes, writes the question in its section file, sends "PARKED: ...";
  park it and fill the slot.
* Proceed on recommendations except spending; Lambda/CloudFormation deploys are asked. The twin
  deploy is the orchestrator's (bucket `vision-picar-serverless-staticbucket-2jbqpgdcnvtv`,
  distribution `E1VYDK2ACPS00K`; the deployer IAM user cannot describe stacks).

## Learned today (put in every brief)

* Only the claim holder pushes its section to dev; the orchestrator checks and says "push to dev".
* After one `ready`, a rejected push is retried with `git fetch origin dev && git rebase
  origin/dev && git push origin HEAD:dev`, nothing in between: the gate keeps the pass across a
  clean rebase (change id). A hand-resolved conflict needs `ready` again. Appending to
  `MERGED-STATE.md` in the branch changes the change id on every dev move: leave the line in the
  section file for the orchestrator to add at merge.
* Other sessions' claims cover shared files; the gate names them and the user runs
  `python3 tools/plan_claims.py allow <step> --session <worker's s-id>` (one per session).

## Workers

| Session | Step | State |
|---|---|---|
| session_01JbXvZqyQe7edE5PB2cerMJ | 3.295 Y16 policy registry | approved; parked on 3.263's claim; the user is running `allow 3.263 --session s-d2025fa2e08a`; then it pushes |
| session_01JbXvZqdtskHcTk2pow1pFp | 3.285 Y19 follow-ups 1, 2, 5 | approved; told to push after Y8 (landed) |
| session_01JbXvZtLzUBHR4Uv288efcJ | 3.279 test hygiene | approved; told to push after Y8 |
| session_01JbXvZrtwmW6tbSxKmxRnaf | 3.289 Y20 part A lockfiles | `ready` passed but **criterion a FAILED**: the lock pins playwright 1.65.3, which cannot launch the cloud image's Chromium (549 UI errors). Not approved. Recommend: pin playwright to the version the session-start hook installs (or exempt it, recorded), re-run a |

Done today: Y17 3.284 `a49aba47`; 3.292 `99cb68fe` (twin deployed from it, parity checked);
Y8; Y9. Ledger lines for each are in `.git/orchestrator/ledger.md` (desktop's; cloud copies lost).

## Next for the slots

Y18 (mission ID end to end), Y20 part B (VERSION in `/health`, versioned twin prefix), 3.267's
item 3 (robot `allowed_origins` reader) with 3.268's follow-up 1 (nav2 goal end at shutdown),
`control/admin_server.py` `compare_digest` (code only), `robot/retrace.py`'s hardcoded Rover
outline (12.65/11.55; Y8's grep missed it, Y9 recorded it), and Y16's follow-up (brain_server's
own CLOUD_POLICIES, after 3.285).

## Waiting on the user

* For the review: Tier 1's results (sections 3.277, 3.278, 3.294); retrace.py; Y9 covers no lag
  or D500 timing; Y8's rebase over 3.230.C needed four call-site fixes (caught by a test).
* `allow 3.263 --session s-d2025fa2e08a` (Y16).
* Remote deletes (cloud cannot): `plan/3.278-y8-description-consumers{,-r1..-r10}`,
  `plan/3.294-y9-geometry-conformance{,-r1,-r2,-r3}`, `claim/3.294`,
  `plan/3.284-y17-models-config{,-r1,-r2}`, `claim/3.284`, `plan/3.279-test-hygiene-1202*` once
  3.279 lands, plus the earlier handoff's list.
* Deploy of Y17's Lambda zips / serverless.yaml (no model change).
* Jetson before the next brain update: no `hardware.track_scrub` in the board config; secrets
  file mode 600.
