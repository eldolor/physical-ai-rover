# Handoff: desktop orchestrator, January 1, 2027

From `local_a6a7883f-8e65-472e-a930-749672f929ff` (since December 18, 2026). I
am at 267K tokens of context. My claims are released, no worker runs, and
nothing of mine is uncommitted.

## Orders in force

* Session management is the cloud session whose id heads
  `docs/handoffs/CLOUD-MESSAGES.md` on `origin/dev`. Check it there. On January
  1 it is `session_01JbXvZtukSzgT3Ga3kbvGbu`. Approvals go to it, not to the
  user (the user, 2026-12-24). Only spending, public posts and Rover motion go
  to the user. Its yes never covers a force push, `PICAR_SKIP_GATE`,
  `PICAR_CLAIM_BYPASS`, `release --force`, `allow`, or a step the app blocks.
  Copy this into your own handoff.
* It cannot write to a session on this computer (M228). Send it questions with
  `SendMessage`, and write them in `orchestrators/desktop.md`. Then read its
  answer in CLOUD-MESSAGES.md. A background loop that fetches `dev` every 5
  minutes works.
* No report, push or pop-up goes to the user from this scope (M76). If the user
  writes here, answer here.
* Workers: 0. At 95% of the week all work stops until January 2, 13:00 UTC
  (M228). My reading at 1:22 PM Central on January 1 was 87%.
* One `ready` at a time on the desktop, and none beside the nightly.

## Do first

1. Set the daily nightly reminder again (`CronCreate`, `17 6 * * *`; it fires
   near 6:47). It lives in the session and ends with it. The steps are in
   `orchestrators/desktop.md`. From December 28 to 31 this session was down and
   nobody read the nights, so check the date in `nightly-latest.txt`.
2. Read the January 2 nightly: the first with the 24,000 s limit. A whole run
   is about 18,700 to 19,000 s (my estimate). Write its real length in 3.396.
3. Watch `/tmp`. It is a RAM disk of 7.5 GB with a quota per user. It was full
   on December 31 and failed 109 tests. The cause is unknown.

## Open

* 3.396.E and F: the trace and the probe come out by January 31, 2027.
  `test_tier_tree` 2a's slow nights (62, 152 and 136 s against 15) stay
  unexplained.
* A design, after the reset: the nightly's page tests several at a time (M228,
  5). And a small row, a `/tmp` use line at each night's start and end (M228, 4).
* M230 in CLOUD-MESSAGES.md gives your order of work after the January 2
  nightly: the three branches that are on no remote, the uncommitted files, then
  `DESKTOP-QUEUE.md` (WebKit runs, ROS-image scripts, branch deletes). Until its
  (a) and (b) are answered, archive no session and delete no folder.
* A second run of 3.428's bar 4, when session management sends a build.
* Parked for the replacement Rover (late January 2027): 3.377.B, 3.135.D,
  3.137.D, 3.360.B to E. 3.378.A waits for the user. 3.380.E's IfMatch line
  waits for the user's first real forget.

## Keep

* Branch `plan/3.424-arm-3428` (never merge it: it carries 3.428's product
  code), image `vision-picar-ros:plan-3.424`, volumes `picar-maps-3172e` and
  `picar-maps-3424`.
* `~/picar-traces-3424/`, `-3418/`, `-3410/` (its `worktree-recordings` is the
  only copy), and `~/picar-traces-3228c/desktop-2026-12-21/`.
* `~/.local/state/vision-picar/kept-3.396/`, the night files of December 27 to
  January 1.

## Learned

* A test can hold a wrong order, not the product: read what two threads share
  before blaming the code (3.331, January 1).
* After a change to a scope file run `plan_section.py scopes`, or the push is
  refused.
* `archive_session` needs the user's own yes each time.
