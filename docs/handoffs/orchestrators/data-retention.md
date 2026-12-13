---
scope: data-retention
kind: cloud
session: session_01JbXvZrDpoYXso2s4MdiBSk (lineage 2 of 8)
handoff: HANDOFF-2026-12-13b-data-retention-orchestrator.md
slots: 1 (the user, 2026-12-13 ~13:05 UTC: run F, J, K and I this week; one at a time, rule 8 allows one session per section)
running: 3.380.K (session_01JbXvZsfwiUdcZZz4VJcRU3, Opus, est 4 h, started 19:17 UTC); then I, L in that order
paused: no (started by the user, 2026-12-13)
updated: 2026-12-13 19:25
---

# data-retention

The board's data: backup to S3, snapshots, restore, retention and the fleet
of rovers (the user, 2026-12-13). Steps G to J are code and simulator tests
and run in cloud sessions. Step E runs on the Jetson and belongs to the
desktop scope; the deploys in it are asked of the user one by one.

## Queue

1. Done 2026-12-13 (dev `1c7807c96`): 3.380.G: fleet identity. Tokens by hash, the admin secret (never on a
   board), enrol and revoke, the 3.366 rollups on the rover token.
2. Done 2026-12-13 (dev `fdd310f28`): 3.380.H, after G: blobs by content, batched presign, daily snapshots,
   the `config` root; criteria 1-5 met again on the fleet layout. Carry
   from G: backup.py and its unit move to the rover token (the board is not
   reinstalled before then), and `service/tunnel/README.md`'s line on the
   walks secret as METRICS_SECRET is corrected.
3. Done 2026-12-13: 3.380.F (dev `dd693eca8`) and 3.380.J (dev `17f0a3849`; criteria 12 and 15 met in the simulator; the pointer race is "decide before E"). Running: 3.380.K. Then, one at a time (rule 8): 3.380.F (free after 30 days,
   `archived` entries), 3.380.J (retention, blob collection, forget, the
   two template changes as files only) and 3.380.K (status and the fleet
   list; it needs only G, so it may start right after G). Carry from G to
   K: a per-rover layout for the 3.366 rollups (a second rover's day
   rollup gets 409 today).
4. 3.380.I, after H and F: restore, `--to`, onto a new board; the runbook.
5. 3.380.L (the user, 2026-12-13): backup and restore in the admin console
   (`control/lab.html`, `control/admin.js`): the fleet and each rover's
   backup status, snapshots by day and their contents, enrol and revoke,
   forget with a typed confirmation, and for a restore the exact
   `restore.py` command (a restore runs on the board; the cloud cannot
   reach into one). After K and I. Steps row added when F lands (F's
   branch edits the section file). The pages ship with the twin's sync;
   the routes behind them ride E's walks Lambda deploy. Steps row and E's
   Needs change go in with J's first commit (a section-file edit needs
   the section's claim).

Every step gets `/code-review` and the Thermos bug pass (each writes stored
data or touches routes). Workers deploy nothing: the walks Lambda deploy and
the template changes are E's, the user's yes for each.

Handed to another owner: 3.380.E (desktop) waits on I, J and K and on the
user.
