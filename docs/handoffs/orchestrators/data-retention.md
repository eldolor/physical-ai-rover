---
scope: data-retention
kind: cloud
session: session_01JbXvZtLu1GSRFCjpdrd49z (lineage 0 of 8)
handoff: none; its plan is `ros-alignment/3.380-board-backup.md`
slots: 1 (the user, 2026-12-13: one worker session, no Agent-tool subagents in the orchestrator)
running: 3.380.G (session_01JbXvZtbBExtTRTKmkt9tc3, Opus, est. 5 h)
paused: no (started by the user, 2026-12-13)
updated: 2026-12-13 03:10
---

# data-retention

The board's data: backup to S3, snapshots, restore, retention and the fleet
of rovers (the user, 2026-12-13). Steps G to J are code and simulator tests
and run in cloud sessions. Step E runs on the Jetson and belongs to the
desktop scope; the deploys in it are asked of the user one by one.

## Queue

1. 3.380.G: fleet identity. Tokens by hash, the admin secret (never on a
   board), enrol and revoke, the 3.366 rollups on the rover token.
2. 3.380.H, after G: blobs by content, batched presign, daily snapshots,
   the `config` root; criteria 1-5 met again on the fleet layout.
3. Once H is done, beside each other: 3.380.F (free after 30 days,
   `archived` entries), 3.380.J (retention, blob collection, forget, the
   two template changes as files only) and 3.380.K (status and the fleet
   list; it needs only G, so it may start right after G).
4. 3.380.I, after H and F: restore, `--to`, onto a new board; the runbook.

Every step gets `/code-review` and the Thermos bug pass (each writes stored
data or touches routes). Workers deploy nothing: the walks Lambda deploy and
the template changes are E's, the user's yes for each.

Handed to another owner: 3.380.E (desktop) waits on I, J and K and on the
user.
