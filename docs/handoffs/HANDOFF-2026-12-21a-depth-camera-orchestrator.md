# Depth-camera orchestrator handoff, 2026-12-21a

From session_01JbXvZphzfV2XRwTyzZK6AR (handed over at 245K tokens).

## Standing orders

* 2026-12-20, the user: one worker. Approval to proceed with anything I recommend; ask the user only about spending money.
* 2026-12-20, the user: no overlap allow for 3.252.D; D waits until 3.335.C lands (still open on 2026-12-21). Work E and H meanwhile; G and J follow D.
* 2026-12-21, the user: "start executing the steps that can be done in the cloud". Order after E: K, then L, then H. Do not worry about the website.
* 2026-12-21, the user: no OAK-D Lite is in hand until the replacement Rover (late January). Every live-camera arm (F, B, I) waits for it.
* Rule 8: one session per section, and every open step here is 3.252's, so steps run one at a time.

## Workers

* session_01JbXvZqDRyJBsHM2oWZYhZS, 3.252.E, Sonnet, branch `plan/3.252-board-nb-options` (holds `claim/3.252` and `claim/3.252.E`). 41 tests pass; reviewed. 5ab11d335 adds amendment 6 (K, L, M rows, bars), the orchestrator's text, verbatim. Sent back once (2026-12-21): match depth, mono and confidence frames by sequence number, with a test; then review, `ready`, push the branch, report. Not yet told "push to dev". Next: check its fix, then "push to dev". It lands amendment 6 with E.

## Next steps, in order

1. K (Sonnet, about 2 h): K1 the stereo config read back with no device; K2 filter flags in `board_nb.py`. Needs E on dev.
2. L (claude-opus-5-5, about 4 h): `replay_glare.py`, the crop, wedge and mirror rules on synthetic frames. L3 is a safety bar: a rule that hides a real lip in any frame fails. Ask for `/code-review` and the Thermos pass.
3. H (claude-opus-5-5): the veto change; both reviews, ground truth; a second opinion before it lands.
4. M (desktop): waits for L and for the desktop's answer in `DESKTOP-QUEUE.md` (2026-12-21: did the saved hardwood frames survive the flash; the board's depthai version).

## Questions open

None.

## Quota

2026-12-21 ~20:08 UTC: five_hour allowed, no overage, no seven_day entry. No next-day wake is set.

## Ledger

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-20 | session_01JbXvZphzfV2XRwTyzZK6AR | session_01JbXvZqDRyJBsHM2oWZYhZS | 3.252.E | sonnet | 3 h | 12-20 | open | sent back once (frame matching) | | went quiet a day after a `ready` died on resume |

Week of 2026-12-20; one worker, by the user's word.

## Learned

* The quoted site line's glossy-floor half is the Rover's record of 2026-11-29; the "bright sun" half has none.
* Simulators cannot judge glare here: 3.246 (path traced, our matcher) and 3.339 E7 both failed. Only real frames do.
* `board` shows six rows with no owner, or an owner with no scope file; not this scope's rows.
