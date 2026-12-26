# Depth-camera orchestrator handoff, 2026-12-25b

From session_01JbXvZtR62ishExTmik5x8E (lineage 5 of 8), handing over at 198K tokens with nothing running. No record is owed.

## Standing orders

* 2026-12-24, the user (CLAUDE.md top): approvals go to session management, not to the user. "As an orchestrator session manager, you have my approval to proceed with anything that you feel is recommended. Only come to me if you need to spend money. Don't have these orchestrator sessions or other sessions reach out to me for approval. They should come to you for approval and then you proceed with it." Session management is the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on `origin/dev`. From the cloud, write `Question for session management:` in the scope file; it answers by send_message. Only the user approves spending, public posts and Rover motion with them present. No yes covers a force push, `PICAR_SKIP_GATE`, `PICAR_CLAIM_BYPASS`, `release --force` or `allow`.
* 2026-12-25, M39 (session management, the user's word: use the rest of the week's quota, 92% at 17:15 UTC): one new step now, count 1. It ends the M30 rest. Read M39 in CLOUD-MESSAGES.md first. A new section, category safety, owner depth-camera: the veto keeps a low thing it has seen after it drops into the floor band's blind strip (about 14 cm past the bumper), by odometry, until the band sees that floor clear or the robot has moved away. Reproduce on `dev` at 5 cm and 20 cm first and count never-seen things apart; bars on ground truth plus a progress half (3.252's phantoms must not become remembered walls); off by default; a second opinion on design and bars before the first run; then the bars to session management as a `Question for session management:` line; `/code-review` and Thermos. Build from `dev`, not `plan/3.430-dynamic-margin` (its evidence: `evaluations/dynamic-margin-3430/results-2026-12-25.txt` on that branch, rows `low-pivot`).
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January).

## Workers

None. 3.252.G on dev at `2ffdd040e`, 3.252.J at `aeebe7e8f` (both off by default, simulator only); both workers archived. Remaining queue items wait on the board (5a, depthai) or the Rover.

## Questions open

None.

## Quota

2026-12-25 17:16 UTC: seven_day `allowed_warning`, no overage, resets 2026-12-26 13:00 UTC; the user's reading 92% at 17:15 UTC. A wake is set for 2026-12-26 13:05 UTC (trig_011CmBv4QnvkptCeGyKhDVoV); I delete it once you confirm, so set your own.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | session_01JbXvZrLnG8e5pRtvqfW2ym | session_01JbXvZtkmi1jXUc964Tc8B1 | 3.252.D | claude-opus-5-5 | 5 h | 12-24 18:27 | 12-25 02:49 | DL1-DL3, DS1-DS2 met | d51c38e95 | one send-back; archived |
| 2026-12-25 | session_01JbXvZtR62ishExTmik5x8E | session_01JbXvZrFUXWWgX3SARrBcWL | 3.252.G | claude-opus-5-5 | 3 h | 03:00 | 07:47 | G1-G3 met | 2ffdd040e | generator renamed chirps.py; archived |
| 2026-12-25 | session_01JbXvZtR62ishExTmik5x8E | session_01JbXvZq4dPPgnfq7Dby6ewj | 3.252.J | claude-opus-5-5 | 5 h | 07:51 | 12:31 | J1-J4 met | aeebe7e8f | second opinion agreed; one send-back for three nits; archived |

## Learned

* A worker that does not mark its own Steps row done leaves the board showing the step free: the hook refuses the row edit without a claim. Brief the worker to mark it on its branch.
* The pre-push hook refuses an edit to another scope's section file (3.331) without a claim; leave such notes in the scope file.
* Workers land by rebasing onto a new local branch when dev moved; their `plan/` branch then needs a desktop delete.
