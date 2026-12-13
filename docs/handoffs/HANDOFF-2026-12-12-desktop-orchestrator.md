# Handoff 2026-12-12: desktop orchestrator

From local_b05461a3 (desktop orchestrator), handing over at about 190K of context, on the user's request. Read this,
then your queue in `docs/handoffs/orchestrators/desktop.md` "## Queue". `HANDOFF-2026-12-09-desktop-orchestrator.md`
still holds the older standing orders; this file replaces `HANDOFF-2026-12-10-desktop-orchestrator.md`.

## Standing orders in force (the user)

* No workers until the user asks; then one at a time. Ask before each next step (the user said "Not yet" to 3.342.B
  on 2026-12-12).
* Rover work runs only in the Rover session (local_c4a9813d) and the missions orchestrator
  (`orchestrators/missions.md`). The Rover was returned 2026-12-12; the replacement is due late January 2027.
* Ask the user only about spending, their hands or presence, or calls reserved to their word: one pop-up each,
  recommendation first. Never a force push, `PICAR_CLAIM_BYPASS`, `PICAR_SKIP_GATE`, `release --force`, `allow`.

## Quota (2026-12-12 ~22:15 UTC)

seven_day 13 % (resets 2026-12-19 13:00 UTC); five_hour 49 %. Hand over at 200K.

## Done 2026-12-12

* 3.136.B closed (`8f556ce0e`): run 9 VALID (`b14d46be3`); P1, P2, P4, P11, P12 MET on runs 6 and 9; P8 FAILED
  (1.95/1.94 s against 1.5 s) into 3.377; late wheel ticks (runs 1, 2, 4, 7, 8 invalid) into 3.378. Worker
  local_709da867 archived.
* 3.136.C closed on runs 3-4 with no further run (`c16d8d040`; the user chose this): P6 MET; P7 FAILED by criterion 2
  (2.14/1.98 s against 2.0 s) into 3.379; P5 moves to 3.136.E (Rover, amendment 8). Reviewer agreed on both closes.
* 3.377, 3.378, 3.379 hold evidence only, owner desktop, step A open and free, no bars yet.
* Bookkeeping: open-step line in `PLAN-ros-alignment.md` (`bb6da4afc`); queue reordered (`33815e4f2`).

## Open

* Queue: 3.342.B (Jetson soak mission, record on) next, then 3.230.D-live, then 3.377.A / 3.379.A / 3.378.A. Start
  only on the user's word.
* 3.137.D and 3.135.D need the Rover's charger, UPS and pack: they wait for the replacement though the board shows
  them free (their section rows are not yet marked `rover`).
* The site's roadmap page is behind (offered a draft on 12-10; not asked). The site is public: each change needs the
  user's yes.
* 3.361 is still claimed by another host.
