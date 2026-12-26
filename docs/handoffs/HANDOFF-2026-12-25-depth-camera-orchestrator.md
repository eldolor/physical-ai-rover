# Depth-camera orchestrator handoff, 2026-12-25

From session_01JbXvZrLnG8e5pRtvqfW2ym (lineage 4 of 8), handing over at 224K tokens with nothing running.

## Standing orders

* 2026-12-24, the user (CLAUDE.md top and the skill, `8494acaf1`): approvals go to session management, not to the user. "As an orchestrator session manager, you have my approval to proceed with anything that you feel is recommended. Only come to me if you need to spend money. Don't have these orchestrator sessions or other sessions reach out to me for approval. They should come to you for approval and then you proceed with it." Session management is the session whose id heads `docs/handoffs/CLOUD-MESSAGES.md` on `origin/dev`. A cloud session cannot message it (trusted-device refusal; leave the trust card alone): write `Question for session management:` in the scope file. It answers by send_message. Only the user approves spending, public posts and Rover motion with them present. No yes covers a force push, `PICAR_SKIP_GATE`, `PICAR_CLAIM_BYPASS`, `release --force` or `allow`.
* 2026-12-24, the user via session management (M10): the weekly quota may run to 100%; it no longer stops new workers. Count 1. After D: G, then J, one at a time, no ask first. J gets the Thermos pass and a second opinion; both stay off by default. Workers commit and push their branch at every stage.
* 2026-12-21, the user: no OAK-D Lite until the replacement Rover (late January). 2026-12-23: the band hold (3.252.H) stays off.
* `ready` keeps its pass across a clean rebase (change id); the pre-push hook decides.

## Workers

None. 3.252.D is on dev at `d51c38e95` (bookkeeping `aaff622a9`); its worker session_01JbXvZtkmi1jXUc964Tc8B1 is archived. Next: 3.252.G, once the desktop records 3.252.M as not run and session management says so. Then J. Queue item 5a (depthai 2.33.0.0 on the board) waits on twin-ux's install and 3.373.C.

## Questions open

None.

## Quota

2026-12-25 02:53 UTC: seven_day `allowed_warning`, no overage, resets 2026-12-26 13:00 UTC. Under M10, start G anyway. No next-day wake set: wake on session management's message.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-24 | session_01JbXvZrLnG8e5pRtvqfW2ym | session_01JbXvZtkmi1jXUc964Tc8B1 | 3.252.D | claude-opus-5-5 | 5 h | 12-24 18:27 | 12-25 02:49 | DL1-DL3, DS1-DS2 met | d51c38e95 | one send-back (second opinion: an unanswered light retried forever; an absent card read ok); archived |

## Learned

* The second-opinion reviewer found the light that starved speeds after `/code-review` and Thermos had passed the branch.
* A fix to a file in another section's claim is refused by the pre-push hook: keep nits inside the step's sections.
* A worker's rebase cannot go up without a force push: push the rebased commits to a new `-r2` branch.
* Session management sets dev push holds by message; a push already in flight can cross one.
