# Handoff 2026-12-18: desktop orchestrator

From local_b05461a3 (desktop orchestrator), handing over at 242K of context (the user's call). Replaces
`HANDOFF-2026-12-14-desktop-orchestrator.md`; `HANDOFF-2026-12-09-desktop-orchestrator.md` still holds the older
standing orders. Read this, then `orchestrators/desktop.md` "## Queue", then DESKTOP-QUEUE.md's Open requests.

## Standing orders in force (the user)

* Questions one at a time, each its own pop-up, recommendation first (repeated by the user 2026-12-17).
* One worker at a time, and only on the user's word. Rover work belongs to the Rover and missions sessions.
* Quota: this week only 3.342.B and 3.380.E; 3.230.D-live, 3.377.A, 3.379.A, 3.378.A parked until the replacement
  Rover (late January 2027).
* Secrets: never pass a secret through any session, even from a file by `$(...)`. A command that carries one is the
  user's to run in their own terminal (the 3.382 `/navigate` check went that way on 12-17).
* Requests from other sessions: act on what rule 11 or a recorded user yes covers; anything else gets the user's
  pop-up first (on 12-17 a rover-site branch delete went to a pop-up because the asking session had been refused).

## Quota (2026-12-18 ~19:40 UTC)

Weekly all models 81 % (resets 2026-12-19 13:00 UTC); 5-hour 12 %.

## Done 2026-12-15 to 12-18

* The site's roadmap page, as of December 15 (rover-site `21fe121`, the user's yes); Node 22.24.0 in `~/.local/node`.
* 3.380.E's skip fix on `dev` at `000249e28` (worker local_56af014d; `ready` with 2 workers after an oomd kill
  of GNOME Shell on 12-16 20:41 CST ended one run).
* Walks Lambda from `04b3907df` (3.386 and 3.382's judge), 12-17 12:17 UTC; vision Lambda from `04b3907df`
  (3.382) 12-17 17:37 UTC, with `NavigateModelId` moved from Opus 4.5 to Opus 5.5 on the user's yes. Verified
  12-18: no override, `/navigate/models` default Opus 5.5, the user's `POST /navigate` echoed it, both code
  hashes equal the built zips. A retention run invoked 12:18 UTC wrote `fleet/jetson/usage.json`.
* Deleted on origin: `plan/3.386-backups-tab-usage`, `claim/3.386`, `plan/3.382-opus-55-routes`; rover-site
  `claude/work-dates-groups` (the user's yes).
* `picar-backup` was stopped 12-17 17:34 UTC (the user's choice). The board is now on JetPack 7.2.1 (R39.2.1,
  3.385.C), and `picar-backup` runs there since 2026-12-18 11:52:29 UTC with the skip fix (`skip=*.jsonl`), service
  checkout `5dc263141`.

## Open

* 3.380.E (worker local_56af014d, idle; it has the context; `claim/3.380.E` still on origin though `board` reads
  it free). Items 2-6 of the user's 12-17 list run from the 7.2.1 start at 11:52:29 UTC 12-18: criterion 7's daily
  volume from the S3 listing of `fleet/jetson/` by upload time, criterion 6's 24 h mean CPU and peak RSS (check
  board_lock for overlap with 3.385's runs in that window, and record it), criterion 16 at full size (`restore --to`
  from the newest snapshot, SHA-256 file by file), the 2 unsent files of 12-15 and the 2 waiting on 12-17. Item 7:
  IfMatch stays open until a `fleet_retention` line shows a pointer rewrite. Item 8 is 3.385's (snapshot before the
  flash, SHA-256 after the restore): ask 3.385 whether it was done. Item 9: a 390 px screenshot of the Backups tab.
  Release the claim once 2-6 are met or recorded as failed. Nothing is sent to the worker yet for the 7.2.1 window.
* 3.385 is held by its own sessions (C done on 7.2.1; D and E FAILED, G planned: the ROS container to Jazzy).
  `picar-local-vlm` is inactive on the board.
* `/tmp/pytest-of-anshu` held 4.4 GB of old pytest files (in RAM) on 12-16; offered to the user, not cleared.
* The desktop copy of both serverless secrets: `~/.vision-picar-serverless-secrets` (mode 600, for build.sh).
* 3.375(b) live check when ROS next runs on the desktop.
