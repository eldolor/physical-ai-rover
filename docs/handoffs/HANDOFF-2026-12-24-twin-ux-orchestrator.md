# Handoff: twin-ux orchestrator, 12/24/2026

From the 3.392 desktop session (`local_a15de51b-d64f-4dae-941e-2f6548b01b81`), which the user started as orchestrator on 12/21. The plan is `docs/plans/ros-alignment/3.399-twin-ux.md`. The scope file is `docs/handoffs/orchestrators/twin-ux.md`.

## Standing orders (the user, this conversation)

- 12/23: "You have my approval to go with what you're recommending. Only talk to me if it's about spending money on AWS."
- 12/23: "Yes, approve all 16 steps." The 16 are below. Each code step runs the same routine:
  1. A builder, then a Sonnet review (plus Thermos where the change is risky), then the fixes.
  2. The gate, the push to dev, and the bookkeeping.
  3. The Jetson update under the board lock, then the twin's cloud sync with a parity check.
  The cloud sync of the twin is approved by this. A billed AWS change is not.
- Ask the user one question at a time, each in its own pop-up, with my recommendation first. Workers never ask the user.
- One step per fresh builder (an Agent subagent on Opus for design work, Sonnet for reviews). Keep one worker at a time; the weekly quota is shared.

## The 16 steps and where they stand

| Step | Item | State |
|---|---|---|
| 1 | 3.408.B | done, `dev` `9bb73e3b0`, on the Jetson and the cloud |
| 2 | 3.399.D | done, `dev` `c941ae78d`; the Jetson and the cloud page run `1b8355a64` |
| 3 | 3.399.E | next |
| 4 | 3.399.I, first half: WebKit for B to E | open |
| 5 | 3.399.F | open |
| 6 | 3.399.G: send the user its screenshots, no question | open |
| 7 | 3.399.H | open |
| 8 | 3.399.I, second half: WebKit for F to H; the phone check is recorded as waiting on the user | open |
| 9 | 3.399.J (false stuck reports; bar written 12/22) | open |
| 10 | Joystick rate test fix: `test_a_wiggle_posts_at_most_ten_a_second` fails 12 of 18 loaded runs on dev (worst 11) | open |
| 11 | 3.392.C: desktop STOP p90 and 5-minute holds over the tailnet and ngrok; the user types the access code once on each address | open, needs the user |
| 12 | 3.392.C: tailscaled memory and CPU with the full stack for 10 minutes (`evaluations/jetpack-385/E/headroom.sh`) | open |
| 13 | 3.392.C: a Jetson reboot, the twin back over the tailnet within 3 minutes | open |
| 14 | 3.392.D: only if criteria 2 to 6 are met, disable picar-ngrok (kept), update the docs, check the old URL reaches nothing; else record it as failed and keep ngrok. The user moves the phone's Settings | open |
| 15 | A new twin access code on the Jetson, with steps for the user to enter it on the phone | open, needs the user |
| 16 | Cleanup: branches, worktrees, claims, scratch folders | open |

## 3.392 state

- I released the claim 3.392.C at handover; claim it afresh. The work is five local commits on `plan/3.392-tailnet-board` in `.claude/worktrees/plan-3.392` (not pushed to origin, since its records name the tailnet). Work in that worktree, rebased on dev.
- Criteria 2 and 3 and the phone hand drive are met. Criteria 4 (the desktop part), 5 and 6 have not been run. An earlier reading had tailscaled at 63 to 80 MB against a 50 MB bar.
- The scripts in `evaluations/tailnet-392/C/` (`twin_link.py`, `board_sampler.py`, `analyze_hand_drive.py`) have had no code review. They press `#btn-left`, which is gone now that the Drive tab is joystick-only (3.398), so they need updating first. Set localStorage `vp_debug_readouts`=`1` for the readouts.

## Lessons

- Run claims and commits from a worktree cut from current origin/dev. Never use the main checkout: it is stale and holds others' changes.
- A commit on plan/3.399-twin-ux needs a claim in 3.399. Editing another section's file needs a claim on that section.
- The `Waits` column accepts only `user`, `rover` or `--`. Any other value makes the claim fail as "unknown".
- Parity check: look up the CloudFront domain with `aws cloudfront get-distribution --id "$D" --query Distribution.DomainName`. The sync output shows only `<dist>`. Never print the bucket, distribution or domain.
- The board install needs `PICAR_BOARD_TOKEN`, run through `board_lock.py run`. Afterwards check that picar-local-vlm is inactive and disabled, and that /, /health and /brain/health on the tailnet URL each return 200.
- Every lock call needs `--priority` (3.403). The missions orchestrator asked that I take the board lock before any install, and wait while another session holds it.
- The gate fails on the wiggle timing flake under load. Rerun once. If it is the only test that fails, it is the known flake (step 10).
- Reviews found real bugs on every step so far (C: 7, D: 5 then 3). Budget for two fix rounds.

## Quota

At the last reading (12/23), the week was at 65% (it resets 12/26 13:00 UTC) and the 5-hour window was at 2%.

## Workers

None running. Every builder so far was an Agent subagent of this session, and all have finished.
