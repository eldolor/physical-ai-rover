---
scope: data-retention
kind: cloud
session: none (session_01JbXvZt7KwFBBUNTEQ1DVfH archived by the user 2026-12-18; the user starts the next)
handoff: HANDOFF-2026-12-18-data-retention-orchestrator.md
slots: 0 (3.386 landed 2026-12-17; nothing else queued)
running: none in the cloud (3.386 deployed and synced 2026-12-18). Also 3.380.E on the desktop (claim held): deployed and installed 2026-12-14; criterion 6 latency met, retention schedule met (5 runs, no errors); open: the hw-metrics re-send fix on plan/3.380-e (not on dev), clean daily volume (7), 24 h CPU/RSS (6), full-size restore (16), IfMatch, restore onto a new board via 3.385. Checklist queued in DESKTOP-QUEUE.md 2026-12-17
paused: no (started by the user, 2026-12-13)
updated: 2026-12-18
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
3. Done 2026-12-13: 3.380.F (dev `dd693eca8`) and 3.380.J (dev `17f0a3849`; criteria 12 and 15 met in the simulator; the pointer race is "decide before E"). 3.380.K (dev `f1b581a14`; bars 1-5 met in the simulator; the no-rover read defaults to `jetson`). Then, one at a time (rule 8): 3.380.F (free after 30 days,
   `archived` entries), 3.380.J (retention, blob collection, forget, the
   two template changes as files only) and 3.380.K (status and the fleet
   list; it needs only G, so it may start right after G). Carry from G to
   K: a per-rover layout for the 3.366 rollups (a second rover's day
   rollup gets 409 today).
4. Done 2026-12-13 (dev `e763334f6`; bars 1-8 met in the simulator, bar 9 met except its "K suite unchanged" clause, NOT MET; K's bar 3 superseded by a dated decision with a second opinion): 3.380.I, after H and F: restore, `--to`, onto a new board; the runbook.
5. Done 2026-12-14 (dev `514b1724d`; bars 1-8 met in the simulator, bar 9 NOT MET: K's route pin edited 11 to 12): 3.380.L (the user, 2026-12-13): backup and restore in the admin console
   (`control/lab.html`, `control/admin.js`): the fleet and each rover's
   backup status, snapshots by day and their contents, enrol and revoke,
   forget with a typed confirmation, and for a restore the exact
   `restore.py` command (a restore runs on the board; the cloud cannot
   reach into one). After K and I. Steps row added when F lands (F's
   branch edits the section file). The pages ship with the twin's sync;
   the routes behind them ride E's walks Lambda deploy. Steps row and E's
   Needs change go in with J's first commit (a section-file edit needs
   the section's claim).

6. Done 2026-12-14 (dev `5980a7aba`; bars 1-5 met in the simulator; E queued for the desktop ~05:50 UTC): 3.380.M (the user, 2026-12-13 ~20:45 UTC, by pop-up): the pre-E fix. The user, 2026-12-13: start I as soon as K lands, L right after I lands, M right after L lands, and queue E right after M lands (the deploys and the board install, in DESKTOP-QUEUE.md if the cloud IAM refuses the Lambda and template deploys); send the user one PushNotification when E is queued. A conditional put on the retention pass's pointer rewrite (J's open race) and explicit connect and read timeouts on walk_store's S3 client (K's gap), each with a test. Steps row added by I's first commit (a section-file edit needs the section's claim); E then needs M.

The user's answers for E (2026-12-13 ~20:45 UTC, one pop-up each; to be copied into the section Log by I's worker): (a) close the pointer race before E: yes; (b) S3 client timeouts before E: yes; (c) the walks Lambda code-only deploy at E, once I, L and M are on dev with gates passed: yes, stop and ask if the change set holds anything but code; (d) both template changes at E (schedule and role, FleetAdminSecret, version erase on fleet/, Glacier IR rule): yes, change set's resource list in the report, the user sets the secret value; (e) the board install at E (enrol as `jetson`, uploader and unit, criteria 6, 7, 16; freeing stays off): yes, by a desktop session under the board lock.

7. Done 2026-12-17 (dev `04b3907df`; bars 1-9 met in the simulator; walks Lambda live 2026-12-17 12:17 UTC by the desktop; twin synced from `5ff85f77` 2026-12-18, parity checked): (the user, 2026-12-17) a new section, "Backups tab: daily volume, S3 storage and per-root totals" (slug backups-tab-usage, category twin), worker session_01JbXvZpD8afDo8toq9vRYJf. Computed in the walks service (the retention pass's per-rover summary), not on the board: tools/jetson/backup.py stays untouched while the desktop holds claim/3.380.E. Its walks deploy and the twin's sync follow. The user's yes for the walks Lambda deploy came 2026-12-17 ~01:35 UTC (code only; the desktop runs it once 3.386 is on dev; the cloud IAM deploys the twin only). Section 3.386, branch `plan/3.386-backups-tab-usage`.

Every step gets `/code-review` and the Thermos bug pass (each writes stored
data or touches routes). Workers deploy nothing: the walks Lambda deploy and
the template changes are E's, the user's yes for each.

Handed to another owner: 3.380.E (desktop) waits on I, J and K and on the
user.
