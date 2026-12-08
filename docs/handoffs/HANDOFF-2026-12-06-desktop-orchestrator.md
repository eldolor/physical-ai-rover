# Handoff 2026-12-06: desktop orchestrator

From local_5f37b690-1b7a-4909-8c3d-6e1e8b734887 (took over 2026-12-03 22:45 from local_8bbf482c). Scope: desktop (home machines, `DESKTOP-QUEUE.md`), plus every Jetson/Rover step (the user, 2026-11-30).

## Standing orders in force (the user)

* **PAUSED: start no workers** (the user, 2026-12-06 ~08:30 UTC: "pause all workers") until the user says to resume. Before that: 1 worker (2026-12-04). Background Agent workers (isolation worktree, model sonnet; Opus for safety/motion work).
* Ask the user only about spending, their hands or presence, or calls reserved to their word: one pop-up each, recommendation first, a push notification first. Workers never ask the user.
* **Handover: the user starts the desktop successor** (2026-12-06): push + one pop-up carrying the exact successor prompt; `get_session` reports no `lineage` here.
* Branch deletes are allowed: `Bash(git push origin --delete:*)` is in `.claude/settings.local.json`. Rule 11 checks before each delete (`git cherry origin/dev <b>` all `-`, or content in dev; claims whose newest subject starts "released").
* Do NOT approve the `confirm_repository_trust` card.
* Never: force push, PICAR_CLAIM_BYPASS, PICAR_SKIP_GATE, `release --force`, `allow`. A second opinion (fresh reviewer agent, the diff not your conclusion) before safety/motion changes.

## How the desktop runs (learned)

* **Worker worktrees are cut from the main checkout's local `dev`, which is stale (2ac01571d).** Every brief starts: `git fetch -q origin && git checkout -B <branch> origin/dev`. Never commit in the main checkout (shared; others' staged files).
* `python` is not on PATH: briefs use `/home/anshu/vision-picar/.venv/bin/python`.
* READY-SLOT: workers SendMessage "main" (then "parent"); grant when `tools/desktop_lock.py status` is FREE of other suites. A grant can arrive after a worker ended; it is resumed with it.
* Waiters: `while kill -0 <pid>`, never `pgrep -f`; after a worker's run ends, an idle alarm on its transcript's mtime (7 min). Check for duplicate `ready` runs and orphaned servers (ports 10050/11300 style) left by finished workers.
* Claim refusals "Waits `jetson`/`desktop` is not user, rover or --": claim the whole section, change the cell to `--` in the results commit.
* `DESKTOP-QUEUE.md`: a watcher loop (120 s fetch, exits when the file's blob on origin/dev changes). Post answers from a temp worktree off origin/dev.
* The Jetson (`picar-jetson` in ~/.ssh/config): **off the network since 2026-12-06 ~03:40 UTC** (lost power mid 3.136.C run 5; probably the Rover was switched off). Check it (uptime, picar-stack/ngrok/local-vlm, containers) before any board work.

## Landed 12-05/06 (dev)

* 3.347 Chrono adapter `2e9bbd4e2` (e1/e1b FAILED; 3.347.C a13 sweep not run: days of compute; both Chrono installs deleted, `setup.sh chrono` reinstalls).
* 3.342.B `0bcb20ff3`: bounds met; "read against a miss" NOT met (needs a known-miss pair, e.g. `procthor:val:3`/box); open.
* 3.136.C run 5 `f28344fb9`: INVALID (board lost). P7 one pass of two; rerun with `LAT_IMAGE=vision-picar-ros:plan-3.221` to compare with runs 3-4.
* 3.105.BL `f0f8601e8`: MET (nav2_stuck at 120 s, 0 contacts). Its 101-line driver `bl_live.py` has no /code-review recorded.
* 3.250.B `151cdc3ae`: C9 MET live.
* 3.230.C10 run 1 FAILED `b1a1bbb99`, reopened `dc81d6b09`; C11 diagnosis `80d1a01c2`; **C12 fix `d25c1742a`** (robot server labels nav2's by-velocity holds `ros`; second opinion AGREE; C10 run 2 MET with a caveat: a 7th hold on the dock return, place unverified; goals now end sooner: stalled mean 14.0 s vs 28.8 s).
* Queue answers posted (856f5c09f, 94936c9a0). Branch deletes 12-05/06 done.

## Workers

None running at handover. A bookkeeping subagent (MERGED-STATE / CLAUDE.md 3b for the above) was started at handover time; check its push on dev.

## Next (in order)

1. When the Jetson is back: board health check; then 3.136.C run 6 (P7's second pass); 3.105 request (c) (nav2's cold-start lag after slam ready, before the board's ROS image is rebuilt; > 120 s goes to the user).
2. 3.342.B's miss half (a known-miss soak), on the board.
3. 3.230: decide whether C10's caveat needs a run 3; 3.230.D-live waits on D's wiring.
4. 3.228.C, 3.347.C: low value now (see their files).

## Questions for the user

None open.
