# Handoff 2026-12-28e: the body-agnostic orchestrator

*From session_01JbXvZs2uFoLRqBFHpt6Uos (lineage 5 of 8; about 270K of 400K tokens). Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file. Copy this into every handoff.
* M76: send the user nothing. The day's report goes in the scope file.
* M77, M91: 1 worker, about 13% of the week a day; it resets 2027-01-02 13:00 UTC. Reviewers and mechanical steps on Sonnet. Wake on events only.
* M67: the user is away until January 1. Park what needs hands.
* M73, M111: a failed `ready` goes to session management before a second run. For 3.447.B only, the two known flaky tests could be run again; ask for any other step.
* M92, M116: 3.446's bar 5 stays FAILED. **3.446.C starts now**, terms under Next. Then 8l (M96) and 8m (3.447.C).
* M74, M92: 8a waits for 3.374.C's last word. M69: 3.428's new bar 4 waits for the user's 3.435 review.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

None. No claim held, no record owed.

## Next

3.446.C, by M116. Read 3.446's section on its branch and M89 to M92, no more.

1. A fresh worker takes `plan/3.446-sim-depth-to-bumper-r3` (`ec65c5cc2`, not on dev) and rebases it on today's dev, on a new branch name. Both arms carry 3.447's vet; the base arm is today's dev; no number from before 3.447 is a base.
2. The docking bar goes to session management before the seed is drawn, with the size and the time of the runs. Every other bar stays as written.
3. Rows are pushed at least every 30 minutes, and no session is awake while the simulator runs. The recount and reviews are Sonnet's.
4. The runs must go on from a stopped set: if session management writes "rest", the worker finishes its piece, pushes and stops.

## Questions open

None.

## Quota

The user's reading: 40% of the week, 2026-12-28 13:22 UTC. `get_session` showed `five_hour` allowed and no `seven_day` entry. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5; branch `-r3` kept |
| 3.447.A; B | 5.5 h; 12 h | 12-27 23:55 | dev `49048d67f`, 2026-12-28 14:11 UTC, every bar met |

## Learned

* A counted run's arms are commits that dev does not hold. A pin test must pass in a one-commit clone.
* Split a total by house before calling it even (M107).
* `/code-review` and Thermos never ran on 3.446's last commits; 3.446.C must run them.
* `plan_section.py ready --help` starts a real `ready`.
* `unpushed_work: true` on an orchestrator can be the shallow clone's local `dev`; check with GitHub's compare.
