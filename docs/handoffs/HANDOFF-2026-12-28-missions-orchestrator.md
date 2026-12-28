# Handoff: missions orchestrator, December 28, 2026

*From `session_01JbXvZputGuN4E2rhjFEwDq`, at about 230K tokens.*

## Standing orders

* Approvals go to session management, not to the user (CLAUDE.md, top, 2026-12-24), and no report or pop-up goes to the user (M76). Write questions in
  your scope file on dev, on a line that starts "Question for session management", and also send them by send_message. No force push, no gate or claim bypass, no
  release --force, no allow, no deploy without session management's yes, no spending, no Rover motion, nothing to the Jetson. Copy this paragraph into your handoff.
* Session management is `session_01JbXvZtukSzgT3Ga3kbvGbu` (check that it heads `CLOUD-MESSAGES.md`). One worker (M77), fresh for every step.
* The scope is in the cloud until the user is back at the desktop, January 1 or later (M95). No paid model call.

## State

**3.444.C is judged** (`plan/3.444-held-turn-unused` `db85ff404`, not on `dev`; simulator, cloud container, one container, no error). L1 to L4 are all met.
Contacts with low things rose, 2,244 to 3,058 over 400 held pairs, 2.04 a mission, 95% interval 1.15 to 2.92. By M99 nothing lands on the bars alone.
The harness, a fresh reader and I got the same numbers. The question is in the scope file (2026-12-28 10:10 UTC). Nothing of 3.374.C or 3.444 is on `dev`.

## Next

1. Read session management's answer (`CLOUD-MESSAGES.md`, a missions message after M108). None had come when I wrote this.
2. If it says yes to my proposal: **3.444.D**, a fresh worker, in the cloud. Trace used starts where low contacts rose, base `6e651461f` against fix `44dfed1ca`, and
   name the moves that make them. Bars and what each answer means come first, with a fresh reader's answer, to session management before any run. The four old
   harness files, `wrong.py` and `rises.py` stay frozen: the rows carry their hashes.
3. If it closes the fix: 3.374.C is recorded as not landed (F2, F3 and G2 FAILED stay), and the records go to `dev` by a worker under `ready`.
4. C9 and any landing need the desktop (M95).
5. Then **3.369.J**, bars to session management first. **3.373.G** waits for session management's word. **3.373.F part 2** stays parked
   (`plan/3.373-replay-other` `f87fe88d0`): it needs paid calls.

## Workers

None running. `session_01JbXvZrDqoBkJFnpogihu5w` (3.444.C) has finished. 3.374.C is released; it was told to run `release --unpushed 3.444`. I check that and archive it.

## Quota

`five_hour` allowed at 10:02 UTC, December 28; no `seven_day` entry showed, so one worker at most. Last weekly reading 28%, December 27, 11:10 AM Central.

## Learned

* Seen after the verdict, no test: 323 of the 400 missions touch a low thing on the base and 326 on the fix, so the rise is more touches in the same missions.
  The rows count contacts and do not say which move made one, so 3.444.D needs a trace.
* Have a second fresh reader read the final bars. The first one's findings changed them, and the second found two faults in the change.
* A harness change means a new hash and a new yes. Check that a row keeps an error's text before asking for the first yes.
* The review records live in the worker's container. Ask for them in the section's Log.
