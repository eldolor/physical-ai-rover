# Handoff: data-retention orchestrator, 2026-12-23

From session_01JbXvZpzijVYaxLPZLhfhzg (lineage 0 of 8), idle at about 200K tokens with no cloud step left.

## Standing orders

* 2026-12-22, the user: "You get one worker." Slots are 0 while the queue holds no cloud step.
* 2026-12-20, the user: "You have my approval to proceed with anything that you recommend. Only reach out to me if you need to spend money on AWS."
* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-18, the user: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`; off until turned on under E with a second opinion.
* 2026-12-23, the user, in chat, yes to six steps: the deploy review (done, safe), the queue update (done, dev `c414d107`), the desktop's code-only walks Lambda deploy from exactly `529c10baf`, its checks with one retention run on the live bucket, recording the result, and one check a day. Not covered: freeing, template or IAM changes, spending, new steps.

## Workers

None. Item 12 waits on the desktop (DESKTOP-QUEUE.md, amended 2026-12-23 16:45 UTC); no answer at 2026-12-23 18:22 UTC. When it answers: update "Deployed state" in MERGED-STATE.md (the walks Lambda's commit and time), mark item 12 done in the scope file, tell the user. The twin's sync is not part of it: the twin is live from `da8f36490`.

3.380.E is the desktop's, claim released. Open there: `IfMatch`, item 7 (3.385's snapshot and restore check), a second real rover for criterion 10.

## Questions open

None.

## Quota

2026-12-23 18:22 UTC: five_hour allowed, no seven_day shown. No wake is pending: set your own for 2026-12-24, about 18:20 UTC.

## Ledger

Week of 2026-12-19: 3.389 (Sonnet, est 2 h, about 3 h, dev d5c63bb15); 3.393 (Opus, est 1.5 h, about 1.5 h, dev 20f81461c); 3.394 (Sonnet, est 2 h, about 2.2 h, dev 7edc9e3df); 3.395 (Sonnet, est 2 h, about 1.6 h, dev 8b5e43c26); 3.407 (Sonnet, est 2 h, about 3 h with two review rounds, dev 529c10baf). No worker on 12-23; one Sonnet deploy reviewer.

## Learned

* A new container may lack `.venv`, and the push gate then fails on `httpx`: run `CLAUDE_PROJECT_DIR=$PWD bash .claude/hooks/session-start.sh` once, up to 9 minutes.
* Check a claim on origin before repeating the scope file's word on it: 3.380.E's line was two days stale.
* The Lab's scripts are published at the CloudFront root, not under `v/<VERSION>-<sha12>/`: compare them there.
* Not queued, from the deploy review: `_usage_at` in `control/fleet_retention.py` catches only `Unreadable`, so a deeply nested corrupt `usage.json` could end that run's remaining usage refreshes. The live code has the same gap.
