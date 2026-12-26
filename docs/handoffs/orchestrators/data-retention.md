---
scope: data-retention
kind: cloud
session: session_01JbXvZsbqQBT8jU6Du3Hxog (lineage 1 of 8; took over from session_01JbXvZpzijVYaxLPZLhfhzg, 2026-12-23 18:24 UTC)
handoff: HANDOFF-2026-12-23-data-retention-orchestrator.md
slots: 0 (2026-12-22: no cloud step left; the user's standing count is 1)
running: none (3.407 on dev 529c10baf, 2026-12-22 18:20 UTC); no cloud step left in the queue. Item 12 (the walks Lambda deploy at `529c10baf`) done: live 2026-12-24 16:19 UTC, its last check met 2026-12-26. 3.380.E is the desktop's, claim released (dev `2f71718d9`): criteria 6, 7, 16 and 10's isolation on AWS recorded, the Backups tab at 390 px done; open: `IfMatch` (a `fleet_retention` line that rewrites a pointer), item 7 (3.385's snapshot and restore check), a second real rover for criterion 10
paused: no (started by the user, 2026-12-13)
updated: 2026-12-26 09:50 (session_01JbXvZsbqQBT8jU6Du3Hxog)
---

# data-retention

The board's data: backup to S3, snapshots, restore, retention and the fleet
of rovers (the user, 2026-12-13). Steps G to J are code and simulator tests
and run in cloud sessions. Step E runs on the Jetson and belongs to the
desktop scope; the deploys in it are asked of the user one by one.

## Queue

The user, 2026-12-18 ~16:55 UTC, by pop-up: freeing may cover `recordings`, `logs` and `frame-log`, 30 days after a file reaches S3; never `maps`, `config` or `hw-metrics`. It stays off until turned on under E with a second opinion. Copy into 3.380's Log asked of the desktop (DESKTOP-QUEUE.md).

The user, 2026-12-18 ~17:00 UTC, by pop-up: criterion 10 on real AWS is checked with a test rover enrolled from the desktop, then revoked (E item 9 in DESKTOP-QUEUE.md).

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

8. Done 2026-12-19 (dev `40f3f8f5f`..`d5c63bb15`; bars a-c met; rides the next walks Lambda deploy): 3.389 (the orchestrator, under the user's approval of 2026-12-03): a new section for explicit connect and read timeouts on the S3 clients in `control/evaluation_shelf.py` and `control/inventory_store.py`, the follow-up step M named. Worker session_01JbXvZrjksaVcp9pR58526t, Sonnet, est 2 h, about 3 h with the gate triage. Open follow-ups from its reviews, not queued: the shelf's `list()` has no overall deadline across pages (one stalled page 39-45 s); the shelf's presign has no `s3v4` pin; an inventory put on a slow uplink is unmeasured.

9. Done 2026-12-20 (dev `20f81461c`; bars a-c met; the 2026-12-19 request withdrawn): 3.393: `tools/rover/contact_runs.py` restores SIGINT's default handler so Ctrl-C stops the driver when it starts with SIGINT ignored (3.389's gate evidence). Worker session_01JbXvZqpzN4mkyEWC9gsbMM, Opus, est 1.5 h, actual about 1.5 h. `/code-review` and Thermos clean; an independent second opinion agreed. `test_day.py` has the same gap with no motion stop at risk; not queued.
10. Done 2026-12-20 (dev `7edc9e3df`; bars 1-5 met; rides the next walks Lambda deploy): 3.394 (section `3.394-usage-unreadable`): an unreadable `fleet/<rover>/usage.json` is rebuilt or skipped with a logged error (3.386's limit).
11. Done 2026-12-20 (dev `8b5e43c26`; bars 1-6 met with a stubbed S3; rides the next walks Lambda deploy and the twin's sync): 3.395, the shelf's `list()` has a 20 s overall deadline across pages (3.389's review). Worker session_01JbXvZtgr4urghPDS1QUBde, Sonnet, est 2 h, about 1.6 h. Open, not queued: no single-flight guard on repeated refreshes during a stall; a complete listing can be labeled partial at the deadline instant.
12. Done 2026-12-26. Deployed 2026-12-24 16:19 UTC by the desktop from exactly `529c10baf` (health 200; the retention run showed `usage` for `jetson`, no `usage_errors`, no pointer rewrite, so 3.380.E's `IfMatch` stays open). Check 3 met: the user opened an evaluation file from the Lab page (2026-12-26, on the later `a7a503e78` deploy). As queued 2026-12-20 ~23:05 UTC (DESKTOP-QUEUE.md): one code-only walks Lambda deploy from dev `7f83f9d98` or later, carrying 3.394, 3.395 and the missions scope's 3.374.B (3.389 was already live in `36df4a6a5`), then the twin's sync with a parity check. A fresh Sonnet reviewer agreed (the orchestrator, under the user's approval of 2026-12-03): no template, route, env var or IAM change; `robot.yaml` and `brain_config.py` move together; 3.395's thread is bounded by 3.389's client timeouts. No cost. 2026-12-22: the deploy is now asked from dev `529c10baf` or later, so it carries 3.407. 2026-12-23: the user approved it in chat; asked at exactly `529c10baf` (a fresh reviewer: safe), and without the twin's sync, since the twin is live from `da8f36490`.
13. Done 2026-12-22 (dev `529c10baf`; bars 1-6 met with a stubbed S3; live 2026-12-24 with item 12): 3.407, one S3 listing in flight in `S3EvaluationShelf.list()` and presign pinned to s3v4.

Every step gets `/code-review` and the Thermos bug pass (each writes stored
data or touches routes). Workers deploy nothing: the walks Lambda deploy and
the template changes are E's, the user's yes for each.

Handed to another owner: 3.380.E (desktop). I to M are done; what is open is in
`running` above and in the desktop's scope file.
