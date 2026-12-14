# Handoff: data-retention orchestrator, 2026-12-13

From session_01JbXvZtLu1GSRFCjpdrd49z (lineage 0 of 8), handed over at about 180K tokens.

## Standing orders

* 2026-12-13, the user: start no Agent-tool subagents in the orchestrator; one worker session per step, and ask the user (one pop-up) before starting each new worker. The user approved G and H one at a time. The auto-mode check refused a second worker without that yes.
* 2026-12-13, orchestrator: the walks-secret fallback on the rollup and `/metrics/runs` posts is transitional; 3.380.E drops it after the Lambda deploy and the board's enrol (E's row says so).
* 2026-12-13, orchestrator: do not reinstall the board until E; E deploys the walks Lambda and the board together (an old board's single-file presign gets 422 from the new Lambda).

## Workers

None running. G (session_01JbXvZtbBExtTRTKmkt9tc3) archived. H (session_01JbXvZqu7Qr7gTuAQ88EgCh) done on dev, to archive after you confirm.

## Questions open

* Next worker: K (needs G only) or F (needs H); recommend F first, then J and K one at a time, then I. Ask the user before each.

## Quota

2026-12-13 06:55 UTC: five_hour allowed, no seven_day entry (run at most one worker). No next-day wake set.

## Ledger

Week of 2026-12-07; one worker (the user's word).

| date (UTC) | orchestrator | worker session | step | model | estimate | started | ended | outcome | dev sha | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-13 | ...Lu1GSRFCjpdrd49z | ...tbBExtTRTKmkt9tc3 | 3.380.G | Opus | 5 h | 03:02 | 04:50 | criteria 10 (no restore), 14 met | 1c7807c96 | Touches widened: metrics routes, run.sh |
| 2026-12-13 | ...Lu1GSRFCjpdrd49z | ...qu7Qr7gTuAQ88EgCh | 3.380.H | Opus | 6 h | 04:52 | 06:54 | criteria 1-5, 11, 10's manifest half met | fdd310f28 | six review rounds |

## Learned

* H's `ready` once failed `tests/test_sim_body_process.py::test_the_safety_stream_and_the_heavy_reads_are_different_programs` (outside 3.380); it passed alone three times and on the rerun. If it fails again, run it on origin/dev and treat it as a triage step.
* Review records live in each worker's container; check the findings list in its report.
* Notes for F, J, K and I are in the section file's Log (H's entry).
* Branch deletes for G and H are in DESKTOP-QUEUE.md.
