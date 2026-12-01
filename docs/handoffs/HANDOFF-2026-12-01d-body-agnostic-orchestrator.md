# Handoff 2026-12-01 (d): the body-agnostic orchestrator, to a fresh context

*Written by cloud orchestrator session_01JbXvZpGk7N61XDW8DkErMo at ~23:30 UTC, context 273K
(over the 150K line). Scope: `docs/plans/PLAN-body-agnostic.md` only. A second cloud
orchestrator (session_01JbXvZtFYJGwZHveCfeUJDa, `HANDOFF-2026-12-01c-orchestrator.md`) runs the
ros-alignment steps; neither touches the other's.*

## Scope and standing decisions (the user, 2026-12-01)

* Run the plan **through Tier 1** (Y7, Y8, Y9 in sequence), then stop for the plan's review
  before Tier 2 (D-1). Tier 3 not scheduled.
* "Proceed with your recommendations unless it's about spending money." CloudFormation deploys
  still asked (the skill).
* Quota: the user said not to worry (they can reset it); last reading 67% weekly at 09:55. At
  23:25 UTC `get_session` shows `seven_day: allowed_warning`.
* Stale remote refs: give the user ONE list plus a `git push --delete` command at day's end
  (cloud sessions cannot delete refs).

## Done today (on dev)

| Phase | Section | dev | Result |
|---|---|---|---|
| Y5 layering test | 3.266 | 583a60a6 | met; open: `PlainSimHouseSwapper.pick` IndexError (pre-existing) |
| Y19 security | 3.267 | 1372bff5 | met; **deployed** 19:16 UTC (IAM scope only; one /navigate OK, f54c9a45); 5 follow-ups in its file |
| Y1B blind pivots | 3.271 | 287435a8 | bar FAILED (contact 518/600) -> Y1C (plan entry added) |
| Y2 config schema | 3.269 | e9a1e951 | met; Y3 list in its file |
| Y6 safety types | 3.270 | 83e678ff | (a) FAILED for 3 geometry constants -> Y7/Y8 (Y8 note added) |
| Y4 shutdown stop | 3.268 | 8ce9e8f8 | met, (b) max 2.1 ms; scope widened (signal-time stop + latch); 3 follow-ups |

## Running

* **Y3** (3.273), session_01JbXvZsUabB86faZmHvs83y: reviewed, told "push to dev" after Y4
  (Y4 is in). On its report: check dev sha, MERGED-STATE line, plan line; ledger.
* **Y1C** (blind-pivot refusal, risky), session_01JbXvZqqMh2j4Eowa55YS8K, started 22:10. Bars
  written first (no contact on Y1B's dropout arm; gap >= min(G0, 1.0 cm) on 100%; progress pair;
  footprint_sweep min before/after; mission sweep). Check its diff closely (safety veto), both
  reviews, then "push to dev".

## Next

1. **Y7** (BodyDescription, risky) after Y1C lands: needs Y1, Y2, Y6, Y1C (all but Y1C on dev).
   D-5 (calibration in `bodies/<body>/calibration/<unit>.yaml`), D-8 (aliases until Y8). One fresh
   Opus worker; brief from the plan's Y7 entry plus the conventions below.
2. Y8, then Y9, each after the previous lands. Then stop and report (Tier 2 not scheduled).

## Conventions learned today (put in every brief)

* Workers push their plan branch for review; "push to dev" from the orchestrator; merges of
  robot/server.py changes one at a time.
* **Commit the merge records (plan status line, MERGED-STATE, open work) BEFORE the one `ready`.**
  The pre-push gate keys its pass on the whole branch diff; a commit after ready forces another
  ~25-min run. A later clean rebase then re-runs only the timing tier (~5 min).
* Never cap a push with a timeout shorter than the gate; never force push (one worker tried; it was
  blocked): push a new branch name instead.
* Cloud sessions cannot delete remote refs (proxy 403/hang-up).

## Stale remote refs (all content in dev; for the user's one delete)

```
git push origin --delete plan/3.266-y5-layering-test claim/3.266 plan/3.267-y19-security \
  claim/3.267 plan/3.271-y1b-blind-pivots claim/3.271 plan/3.269-y2-config-schema \
  plan/3.269-y2-config-schema-rebased plan/3.269-y2-config-schema-merge claim/3.269 \
  plan/3.270-y6-safety-types claim/3.270 plan/3.268-y4-shutdown-stop \
  plan/3.268-y4-shutdown-stop-r1 plan/3.268-y4-shutdown-stop-r2 plan/3.268-y4-shutdown-stop-r3 \
  claim/3.268
```

Add Y3's and Y1C's refs when they merge. Check `release` worked (the board) before deleting a
`claim/*` ref.

## Follow-up candidates (not scheduled)

* Y19's five (3.267: brain refusal without a secret; `!=` secret compares, also Y3's finding).
* Y4's three (3.268: nav2 goal end not awaited; the twin's words for 409; the
  `test_sim_body_process` pan race under xdist, for 3.220's owner).
* Y5's `PlainSimHouseSwapper.pick` IndexError.
* Jetson: `stat -c %a ~/.vision-picar-local-secrets` must be 600 before the next board update.
* Y19 IAM: the Fable (us-east-1) and walks judge calls not yet exercised under the new scope.
