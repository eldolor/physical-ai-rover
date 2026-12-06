# Opus 5.5 against Gemini Robotics-ER 2: results (plan 3.348)

The plan, its criteria (written before any call) and its amendments are
`docs/plans/ros-alignment/3.348-gemini-er2-ab.md`. This file holds the
measured numbers. Answers are in `er2.jsonl` and `base.jsonl` (not
committed: they are per-frame answers about home frames).

## Step B, the pilot (2026-12-05)

**What was asked.** The same 50 adjudicated identity frames to both models
(the manifest's `pilot` sample: seed 3348, 25 with the target in view, 25
without, round-robin across 13 walks; the 25 without include 7 frames of
the teal storage bin the cloud once called the target 34 times). One
question per frame, the deployed `/navigate` prompt from
`service/vision_analyze/vision_core.py`, one call at a time, 8 s deadline.

* ER 2: `gemini-robotics-er-2-preview`, Gemini API v1beta, thinking
  medium, output capped at 8,192 tokens.
* Opus 5.5: `us.anthropic.claude-opus-5-5` on Bedrock from this machine,
  effort low, 1,024 tokens (amendment 5).

**A pilot is not a verdict.** 50 frames sized step C's budget; criteria
2-7 are judged on step C's 493 identity and 373 navigate frames. The
numbers below are what 50 frames can show, and no more.

### Identity

| | ER 2 | Opus 5.5 |
|---|---|---|
| Answered and parsed | 50 / 50 | 50 / 50 |
| Target in view, confirmed (recall) | 24 / 25 (96%) | 25 / 25 (100%) |
| Target absent, said "it's the target" (false confirmations) | 5 / 25 | 4 / 25 |
| ... of them the teal bin | 5 / 7 | 4 / 7 |
| ... of them any other absent frame | 0 / 18 | 0 / 18 |
| Frames where the two disagree | 4 | 4 |

The four disagreements:

| Frame | Target there? | ER 2 | Opus 5.5 |
|---|---|---|---|
| grey-backpack-opus-4-5-20260921-210743 / frame-0002 | yes | no (miss) | yes |
| blue-bottle-20260907-185007 / frame-0053 | no (teal bin) | no | yes (false) |
| blue-bottle-20260907-185007 / frame-0063 | no (teal bin) | yes (false) | no |
| blue-bottle-20260907-185007 / frame-0064 | no (teal bin) | yes (false) | no |

**Read:** both models fall for the same hard negative, the teal bin, on
most of its frames, and neither invents the target anywhere else. On this
sample they are within one frame of each other on both halves; criterion 2
would read failed (5 > 4) and criterion 3 met (96% against 100% minus 5
points), but one frame either way is noise at n = 25.

### Speed (send to parsed answer, from this machine)

| | ER 2 | Opus 5.5 |
|---|---|---|
| Median | 3.17 s | 2.35 s |
| 95th percentile | 4.90 s | 4.86 s |
| Slowest | 6.60 s | 6.05 s |
| Over the 8 s deadline, or failed | 0 | 0 |

### Tokens and cost per call

| | ER 2 | Opus 5.5 |
|---|---|---|
| Input tokens, median | 1,574 | 1,850 |
| Output tokens, median (ER 2: thinking included) | 535 | 129 |
| Output tokens, most | 1,344 | 444 |
| Price per 1M tokens, in / out | $1 / $5 (to 2026-12-31); $2 / $10 after | $4.40 / $22.00 |
| Cost per call, mean | $0.0044 (about $0.009 at 2027 prices) | $0.0109 |
| Pilot total | $0.22 | $0.55 |

ER 2 thinks: it writes about four times as many output tokens as Opus 5.5
at low effort, so it is cheaper per call only because its price is lower.
At January 2027 prices it is still about 20% cheaper than Opus 5.5.

### What went wrong, and what changed

The first ER 2 run met Google's per-minute limit on the preview model
after 7 calls: 32 of 41 calls came back at once with `429
RESOURCE_EXHAUSTED`. Those frames were never seen by the model.
Amendment 16 (written before the re-run) makes such a refusal a record,
not an answer: it costs nothing, is left out of scoring, and the frame is
asked again after 15, 30 and 60 s. The re-run asked the 32 frames again
with no further refusal. Actual Gemini spend for the pilot: $0.22.

## Step C: dropped (2026-12-05)

The user judged a full run not needed: cloud steering is rare under the
`tiered` policy, ER 2 is a slower preview whose price doubles in January,
and the pilot read as a tie on identity. Nothing is judged; Opus 5.5 stays.
The plan's 3.348.C entry has the reasons and when to reopen. Had it run:

* Remaining calls per model: 443 identity + 373 navigate = 816.
* Expected: ER 2 about $3.6 more, Opus 5.5 about $8.9 more (navigate
  answers may be longer than identity ones).
* Ceiling, per answers file and including the pilot (written here before
  step C, as the plan requires): `er2.jsonl` $4.50, `base.jsonl` $10.50,
  **$15.00 in all**. The harness stops before any call that could pass it.
* Not included: the 299-frame set from 2026-09-07 (reported only), about
  $4.60 more for both models.
