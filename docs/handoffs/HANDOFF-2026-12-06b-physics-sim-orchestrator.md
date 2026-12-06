# Handoff 2026-12-06b: physics-sim orchestrator

From session_01JbXvZpmMZk7nuqxzmEhWuU (took over ~01:45 UTC 12-06 from
session_01JbXvZsiAAMmjTC4uZ8HZT1, archived), handing over ~02:00 UTC 12-06 at
lineage depth 8 of 8 (create_session refused). **The user starts you by hand,
so your lineage starts fresh: you can create sessions.** Check `lineage` in
get_session before each handover; at depth 7, warn the user a hand start will
be needed again.

**Read `HANDOFF-2026-12-06-physics-sim-orchestrator.md` first** for the standing
orders, the rules every worker follows, the 8 workers table, the decisions,
the next steps and the ledger. Everything there still holds except the
changes below.

## Changes since that handoff
* **The user, 2026-12-06 ~01:55 UTC: yes to the 9th worker for MuJoCo's H3.**
  Your first action is to create it:
  * A fresh session, Opus (engine work), on `dev`.
  * It claims a sub-step for the slice (e.g. `3.341.H3S`: add the row to
    3.341's Steps first, or have the worker reserve a slice section the way
    3.343-3.346 were).
  * It runs MuJoCo H3 under `--plan a13 --shard i/4` from a frozen worktree
    (`git worktree add --detach` at the 3.341 sweep's sha; ask session_01JbXvZtdokbd3Edfkkgf2EW
    which sha its H3 runs from).
  * Records go back to 3.341's results path, each carrying its source commit.
    Use the setsid waiter pattern.
  * Once the slice is running, tell the 3.341 worker (session_01JbXvZtdokbd3Edfkkgf2EW) to stop its
    unsharded H3 (about 8.4 h lost, accepted) and move H2 and hold onto the
    freed lane.
  * Estimate: about 15 h for the slice; MuJoCo complete in about 20-30 h.
* **Container restart ~01:39 UTC 12-06:** 3.339 slice 1 lost H0 and H3 s0-s2
  (about 23 core-h). They were restarted at 01:40 from frozen d388e41b9, with s3
  waiting for a core; H0 is expected about 10:00Z. This orchestrator's own process
  restarted at the same moment, so the cause was likely platform-side, not only
  a waiter gap. Ask the other workers whether they lost runs at 01:39; none
  had reported by 02:00.
* 3.337.P (Drake point) at 01:40: H3 s0-s2 committed (about 4,070 runs each, no
  blow-ups), s3 running; H2 and H6 re-runs from a92adb521 running; H5 about 5 h
  in, H11 after it; then diagnostics H7, H0, H1, H8, H10. When every point
  record exists it pushes them to dev and reports the sha. That is the cue to
  tell 3.340's worker (session_01JbXvZsw5HdrmRS2fxw8Jkf) to upload Drake point.
* All 8 workers were told session_01JbXvZpmMZk7nuqxzmEhWuU's id. Tell each yours.

## Quota
01:39 UTC: five_hour allowed, no overage, seven_day not reported.

## Ledger rows added
| date | orchestrator | worker | step | model | est | started | ended | outcome | dev sha |
|---|---|---|---|---|---|---|---|---|---|
| 12-06 | pmMZk | -- | takeover, registry row | -- | -- | 01:45 | 02:00 | handed to a user-started orchestrator (lineage) | bc0be2ff |
