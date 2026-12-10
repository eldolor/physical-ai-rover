# Handoff 2026-12-10: desktop orchestrator

From local_b05461a3 (desktop orchestrator, resumed 2026-12-09), handing over at about 270K of context. Read this, then
`docs/plans/ROADMAP.md` "### desktop" (your queue). `HANDOFF-2026-12-09-desktop-orchestrator.md` still holds the standing
orders and the Rover facts; this file adds what changed on 12-10.

## Standing orders in force (the user)

* No workers until the user asks; then one at a time. Every other worker stays paused.
* Rover work runs only in the Rover session (calibration and fixes, local_c4a9813d) and the missions session (Rover
  Missions, local_65acc19e; plan-only until Sat 2026-12-12 06:00 Central). Ask them before taking the board lock.
* Ask the user only about spending, their hands or presence, or calls reserved to their word: one pop-up each,
  recommendation first. Never a force push, `PICAR_CLAIM_BYPASS`, `PICAR_SKIP_GATE`, `release --force`, `allow`.
* A peer session's request to do what its own permission check refused goes to the user first (12-10: the user said
  yes to deleting `plan/3.367-board-health-tab`).
* The user decided 12-10: stay on Max until the replacement Rover (late January 2027); no plan upgrade now.

## Quota (12-10 ~20:20 UTC)

seven_day 91 % (resets 2026-12-12 13:00 UTC); five_hour 7 %. Past the 85 % reserve: start nothing before the reset.
12-09 to 12-10 usage came mostly from two large-context sessions (Board Health Tab ~190M tokens, Rover Missions
~70M); the attended Rover runs ~33M. Hand over at 200K.

## Done 12-10

* Origin swept (rule 11): 183 refs, then 15 more decided from the queue's requests, then `plan/3.367-board-health-tab`.
  Kept, with reasons, in `DESKTOP-QUEUE.md` (the 12-09 ~11:55 and ~12:30 UTC lines): 3.50 and 3.83 (the user's
  keep), the stopped R1 sweeps' records, 3.353, 3.358 (a live worktree), `claude/magical-franklin-w303a3`, recent
  cloud branches, `jetson/board-dev`.
* `docs/plans/ROADMAP.md` (`f10fc739f`, `fc57fd6ed`, `e2627c002`): the site roadmap's shape, an Owner on every row,
  and "Next, per owner". CLAUDE.md 3b's "Open now" is a pointer to it.
* The orchestrate skill (`fc57fd6ed`, `d571b2eac`): read your scope's queue at start-up, order by it, edit only your
  list; scopes are the ROADMAP owners; REFERENCE D: no Rover steps here, the user starts the desktop successor.
* CLAUDE.md (`7886c001c`, `abaf81496`): ROADMAP beside ARCHITECTURE; "who works on what"; the board fault removed.

## Open

* The missions queue's item 1 needs the user's word: the idle 3.335 claim (since 12-04) and 3.361 (another host)
  hold `config/robot.yaml`, `brain_config.py` and `tests/`. `allow` or a release is the user's alone.
* 3.365, 3.368, 3.369 are on local branches only (not on origin); the missions session lands them.
* The site's roadmap page (as of 12-10) is behind: it says the R1 engine round is running (stopped 12-06), lists 3.361
  as waiting on a design review (now claimed), and lacks 3.357/3.363, 3.358, 3.360, 3.366/3.367, 3.370. Offered to
  draft the update; not asked yet. The site is public: the user approves each change.
* Before Sat: the Rover session runs `test_day putback` and removes our kit with the user.
