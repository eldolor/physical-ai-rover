Desktop cleanup (written by the orchestrator, session_01JbXvZrmbW1yn8PNRX4PdSc, 2026-11-29; the user approved this brief in the orchestrator session). Report to the orchestrator by send_message to session_01JbXvZrmbW1yn8PNRX4PdSc when done. You cannot receive messages from it, so everything you need is here; anything unclear, ask the user here, one question at a time with your recommendation first (CLAUDE.md top rule).

Read first: CLAUDE.md section 3c and docs/guides/PARALLEL-SESSIONS.md rules 11 and 12. This is housekeeping only: no code, no pushes to dev, no plan edits, no board or Jetson actions. Never `release --force`, never PICAR_CLAIM_BYPASS, never a force push.

Work in the main checkout (~/vision-picar), `git fetch --prune origin` first. Before every delete, show the list you are about to delete and its check; delete only what passes.

1. Origin plan/*, docs/*, claude/* branches whose content is already in dev.
   For each origin branch B, it is deletable if ANY of these holds: `git log origin/dev..origin/B` is empty; or `git cherry origin/dev origin/B` prints only `-` lines (every commit has an equivalent on dev); or, for each file the branch changed (`git diff --name-only $(git merge-base origin/dev origin/B) origin/B`), dev already carries the branch's version or a later one (inspect `git diff origin/B origin/dev -- <file>`). If unsure, keep it and list it.
   KEEP, whatever the check says (live or reserved work):
   * plan/3.246-photoreal-sim (a cloud worker is re-running P1/P2 on it now)
   * the two newest sections (fix 4 "covered-floor-escape" and fix 5 "depth-drop-zones"; numbers 3.248/3.249 or so, created 2026-11-29 ~23:31 UTC) and their claude/* branches
   * plan/3.226-twin-live-telemetry (a reservation the user asked for)
   * claude/friendly-tesla-h0oy8j (the orchestrator's session branch)
   * anything with a commit in the last 2 hours you cannot match to dev
   Also delete, on the user's word (2026-11-29) though it holds a commit not in dev: origin claude/modest-wright-5uzl27 (2771a7ad, an orchestrate-skill wording fix superseded by dev's 6688a367).
   Expected deletable (verify, don't trust this list): plan/3.247-tilt-guard (in dev up to 9d4e9009; it still makes the board show 3.247.A as "free"), plan/3.245-fast-stall if present, and the many older plan/* branches whose sections are on dev.

2. Origin claim/* refs. A claim ref is either a live claim or a "released" marker (tools/plan_claims.py: a released record's commit message starts "released <step>", host h-released / session s-released).
   * Delete ONLY released markers, and claim/test-cloud-probe-delete-me.
   * NEVER delete a live claim (it would take another session's claim; rule 12). Live today: claim/3.246, claim/3.246.B, and the fix 4 / fix 5 sections' claims. List any other live claim you find, with its holder and age, for the user; do not touch it.
   Check each with `git log -1 --format=%B origin/claim/<step>` before deleting.
   After: `python tools/plan_section.py board` must still list 3.246.B as claimed, and 3.247.A must no longer show as free.

3. The 3.156.E leftovers (the user's go, 2026-11-29, via the orchestrator): the local branch plan/3.156-dock-deferred (7 commits, never pushed, superseded by dev's 0108e2cc, 4a80cbc1, f79dc71c, f3ad21a4) and its worktree .claude/worktrees/plan-3.156e (it has uncommitted harness changes and two invalid run files: save `git -C <worktree> diff` and `git status` output to ~/picar-cleanup-3156e-$(date +%F).txt first, then remove the worktree with `git worktree remove --force` and `git branch -D`). Docker: volumes picar-maps-3156e-hff, picar-maps-3156e-scaled, picar-maps-3160d and image vision-picar-ros:plan-3.156e. Check no container uses them (`docker ps -a --filter volume=...`); never touch picar-maps or vision-picar-ros:latest.

3b. The local branch plan/3.175-memory-moved-b (8 commits never pushed; "3.156: return to dock" session says dev's own 3.175.B superseded them). The user's standing approval of the orchestrator's recommendations (2026-11-29) covers this delete. First check: `git cherry origin/dev plan/3.175-memory-moved-b` and, for any `+` commit, that dev carries its change. Whatever the check says, save it before deleting: `git bundle create ~/picar-cleanup-3175b-$(date +%F).bundle origin/dev..plan/3.175-memory-moved-b`, then `git branch -D` (remove its worktree first if one exists and is clean; a dirty one: save `git diff` beside the bundle, then remove).

4. ~/vision-picar/.venv-perception (CPU torch + open_clip, never committed, 3.177's): remove it.

5. Local branches and worktrees whose content is in dev (rule 11), same check as step 1, same KEEP list. Leave any worktree with uncommitted changes and list it.

Report (send_message to session_01JbXvZrmbW1yn8PNRX4PdSc, and the same here): counts deleted per kind; every kept item with why; any live claim found; the board's 3.246.B and 3.247.A lines after; disk freed by steps 3-4.
