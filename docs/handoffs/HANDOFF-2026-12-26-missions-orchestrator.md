# Handoff: missions orchestrator, 2026-12-26

From `local_e93a88b5-2b0a-4498-ba20-ac63b697e6e6` (desktop), over its context limit.

## Standing orders

* Session management is `local_896d9289-8dae-4c64-bbf9-aeefc00549d1` (M64). Reports and questions
  go there by `SendMessage`; nothing goes to the user (M76). They are away until January 1 (M67).
* One worker (M77). No paid call before the user's yes on its cost.
* One `ready` on the desktop at a time. No counted run beside one; runs stop by 12:45 AM Central.
* twin-ux (`local_6132fa8b-b561-4bc2-b09b-da8b6679f646`) writes when its `ready` ends. Then
  3.374.C's runs may start.

## Workers

* **3.374.C**, held-turn fix, branch `plan/3.374-centre-band`, claim held by this session. F0 holds.
  Bars F0 to F5 are approved as written, F3 strict, with two reporting lines (in the section). The
  worker builds, has both reviews done, pushes and stops with a list of run blocks. Runs: about
  4.4 h on four workers, base and control first; if the control fails, no fix side.
  Then C7, G2, C9. Whichever of it and 3.413.A lands second runs
  `test_the_5_cm_numbers_are_the_recorded_ones` again.
* **3.373.F part 2**, parked, `plan/3.373-replay-other` (`f87fe88d0`), no claim. Its section says
  where it stands. Open: a second reader for the bars; whether the course may move explore outside
  `robot/safety.py` (I lean to yes, with contacts never compared between the policies); one explore
  mission timed before a go; both reviews; the vision replay's cost.
* Then **3.369.J** (bars to session management first; amendment 3 has its limits), then
  **3.373.G** (the walks Lambda before the Lab page; its row has the order).

## Questions open

None.

## Quota

Weekly 14% at 11:32 AM Central, December 26; it resets January 2, 7:00 AM Central.

## Learned

* The app refused `start_session` here over Remote Control. Workers ran as background agents: they
  share this session's claims and a successor cannot resume them.
* `git fetch` before `git reset --soft origin/dev` in one command: a stale index reverted
  another scope's file once.
* Worker rules, for reuse: `missions-worker-rules.md` in the session notes folder of
  `local_ee67dd84-9ec1-450f-af8c-491538e46e14`, outside the repo.
