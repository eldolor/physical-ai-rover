# Handoff 2026-12-14: desktop orchestrator

From local_b05461a3 (desktop orchestrator), handing over at about 210K of context. Replaces
`HANDOFF-2026-12-12-desktop-orchestrator.md`; `HANDOFF-2026-12-09-desktop-orchestrator.md` still holds the older
standing orders. Read this, then `orchestrators/desktop.md` "## Queue".

## Standing orders in force (the user)

* Quota is tight (the user, 2026-12-13: five other orchestrators need capacity). This week only 3.342.B and 3.380.E;
  3.230.D-live, 3.377.A, 3.379.A, 3.378.A parked until the replacement Rover (late January 2027).
* One worker at a time, and only on the user's word. Rover work belongs to the Rover and missions sessions.
* Secrets: never pass a secret through any session, even from a file by `$(...)`; the user runs any command that
  carries one in their own terminal. (On 12-14 my message had the 3.380.E worker pass FleetAdminSecret from
  `~/.vision-picar-fleet-admin` by `$(sed ...)`; it never showed in output. The user was told; rotation is theirs.)

## Quota (2026-12-14 ~22:15 UTC)

seven_day 45 % (resets 2026-12-19 13:00 UTC); five_hour 6 %.

## Done 2026-12-13 to 12-14

* 3.342.B on dev `90339ee31` (bounds met, the miss read); MERGED-STATE line; worker archived.
* `.venv` symlink (tracked by 3.381's `2c94511e9`) untracked, `0c83b12d1`.
* 3.380.E (the user's own prompt, worker local_56af014d, Opus): Waits cleared by the data-retention orchestrator
  (`a91f2fab2`); walks code deploy 15:39 UTC, Glacier IR rule 15:44, schedule + FleetAdminSecret 20:52, step 7
  (`f17eccf58`, walks secret refused on the metrics posts) 22:01, each on the user's yes; board enrolled and
  installed; criterion 6 latency and 16 (12-14 snapshot) met; docs `56897d770`; claim released.

## Open

* 3.380.E's 12-15 measurements (in the desktop queue): sampler log, daily volume, `restore --to` on the 12-15
  snapshot, the first `fleet_retention` line. Send them to local_56af014d (it has the context) after ~22:10 UTC
  12-15, then mark E done, tell the data-retention orchestrator in DESKTOP-QUEUE, archive the worker.
* A desktop copy of both serverless secrets sits at `~/.vision-picar-serverless-secrets` (mode 600, for build.sh).
* 3.375(b) live check when ROS next runs on the desktop. The site's roadmap page is behind (public: the user's yes).
