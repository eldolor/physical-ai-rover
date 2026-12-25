# Session management: handoff, 2026-12-25 ~10:50 AM Central

For the session management role, held by `local_ee67dd84-9ec1-450f-af8c-491538e46e14`. The
user may clear that session and go on in it: same id, same folder, empty conversation. Read
this, then `HANDOFF-2026-12-25-session-management.md` (its *Approvals*, *Waiting on the
user* and *Yours to do* still hold except as changed here), then `CLOUD-MESSAGES.md`, M32
to M37.

## Changed since that handoff

* **The user, ~10:35 AM:** "use this capacity to run how many other sessions you want to",
  until the reset, 2026-12-26 7:00 AM Central. 91% at 10:43 AM. No new step at 97%. Four
  Opus sessions were once measured at about 3% of the week an hour, so the five steps
  below may use it all. Every session was told to push at every stage.
* **body-agnostic** runs again: the user cleared session_01JbXvZsxnEiyAmYxJJGnDg5 and
  started it under the same id (lineage 7 of 8, so it can still start workers).
* **3.428**'s build started 10:32 AM Central, worker session_01JbXvZqjLoDhtTCBobZsqdr,
  `plan/3.428-goal-clearance-build`, estimate 5 h. Off `dev` until bar 4 (five live surveys,
  Desktop's; send it the commit) and your decision by the ship rule.
* **3.430.A** started early (M34), session_01JbXvZsfa8ibuys7Gs9A6GR. Amendment 1 approved
  with conditions (M36), amendment 2 too (M37). 3.430.C, the default, comes back to you, then to the user.
* **3.424:** its review changed two causes (M35). The half bath, 5 of the 19 missed rooms
  at the 5 cm stop, is lost to the look distance, `2 * need` in `brain/frontier.py`, not
  to the clearance. Set aside earlier 6, close goal at the kitchen spot 4, lip 4, no cause
  shown 3. `ready` was starting at 10:36 AM, then `dev`, then 3.248.D.
* **3.427, 3.429:** cloud, still to land.
* **twin-ux:** the app's auto mode refused the start of a session that held the Jetson
  install, the twin sync and 3.399.M. Do not retry it or get the install done another way;
  it is reported to the user. It waits, with missions, for the reset.

## Jobs in this session (they lived through one clear)

* One-shot, 12:37 PM Central today: the quota check, and one more step if there is room.
* One-shot, 7:08 AM Central, 2026-12-26: lift M30's pause and check what landed.
* Two background loops on `dev`, 5 minutes: questions, failed `ready` runs and the claims of
  3.424, 3.427 and 3.428; and the claims of 3.429 and 3.430. If either is gone, start it
  again over the scope files.

The next cloud message is M38. A message to a cloud session goes by `SendMessage` to its
name in `ListAgents`; read its answer in its scope file, or with the cloud `list_events`.
