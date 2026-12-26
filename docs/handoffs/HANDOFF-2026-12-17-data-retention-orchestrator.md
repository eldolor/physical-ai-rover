# Handoff: data-retention orchestrator, 2026-12-17

From session_01JbXvZt7KwFBBUNTEQ1DVfH (lineage 4 of 8) at 214K tokens, ~01:00 UTC. The user restarts this same session with a clear context: do not send_message it, do not archive it, keep the scope file's session field.

## Standing orders

* 2026-12-13, the user: one worker session per step; one step at a time.
* 2026-12-17, the user: open the Backups tab usage section (daily upload volume, S3 storage, per-root totals per day).
* 3.380.E belongs to the desktop, which holds claim/3.380.E. Its checklist is the 2026-12-17 request at the top of DESKTOP-QUEUE.md's Open requests; the user relays it to the desktop orchestrator.

## Workers

* session_01JbXvZpD8afDo8toq9vRYJf, Opus, started 00:54 UTC, est 5 h: new section `backups-tab-usage` (category twin, owner data-retention). Computed in the walks service (retention pass summary, manifests); must not touch tools/jetson/backup.py. No push-to-dev given yet; first in the queue. Its walks Lambda deploy needs the user's yes (the desktop runs it); the twin's sync is ours after it lands.

## Questions open

None.

## Quota

2026-12-17 00:53 UTC: five_hour allowed; no seven_day entry (run at most half the standing count, so 1).

## Ledger

Week of 2026-12-14. 3.380.M: worker ...ppAUu9mxKK4bPAKmZ, Opus, est 3 h, done dev 5980a7aba. Backups tab usage: worker ...pD8afDo8toq9vRYJf, Opus, est 5 h, from 00:54 UTC 12-17.

## Learned

* E's 24 h checks found the board re-sending today's hw-metrics file on every 30 s pause (9,186,611,847 bytes in 24 h). The fix (d9075959, 08dd3d84) is on plan/3.380-e, not on dev; the desktop is short of memory for `ready` (`PICAR_TEST_WORKERS=2` lowers it).
* A cloud check of dev 40eaa6ec plus those two commits (fast tier, 2 workers) was running at handoff; log at /tmp/claude-0/s/263412700221/scratchpad/e-check.log (may be gone after the restart). Its result is one line for the user, nothing more.
* The admin secret file holds `FLEET_ADMIN_SECRET=...`, not the bare value; the Backups tab connects with the value alone.
* Open follow-up from M, not queued: control/evaluation_shelf.py and control/inventory_store.py build default S3 clients (other scopes' files).
