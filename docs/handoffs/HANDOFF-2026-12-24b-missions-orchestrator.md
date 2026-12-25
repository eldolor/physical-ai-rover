# Handoff: missions orchestrator, 2026-12-24b

From `local_bb69a9bb-6b5a-4151-bd9e-f8f51f4d4b50` (desktop), over its context limit. It
follows `HANDOFF-2026-12-24-missions-orchestrator.md`, whose standing orders hold except
as changed here.

## State, December 24, 9:20 PM Central

* 3.373.M is on dev (`ed10324d7`): every criterion met on the Jetson, simulated body.
* 3.373.E is on dev (`f8f4835cf`): C6 met on 5 simulator records. At most $0.88 of its
  $5 of Bedrock, by reported tokens. Both judges called all 24 explore steps sensible, the
  failed search included, so they do not rate explore missions. 3.373.G places the card
  (`Lab.missionJudges`); three wording and test nits are left for G: "tick to ask again"
  stays after the box is ticked; with two models picked, the confirm can read as one answer
  replacing both scores; the new UI check does not assert that Cancel sends nothing.
* 3.373.C is finished on `work/3.373-c` (`9c22b10c7`), not on dev. C3 is met on the desktop
  simulator and on the Jetson (a simulated body); the board half ran before the collector's
  last change, and the section says so. It waits on `plan/3.399-tap-rounding`: a 44 px
  button reads 43.99998 and stops the UI pass. Then: merge dev, `ready`, push, release the
  claim. `ready` refuses to start on a branch behind dev, so dev must be still for a moment.
  I stay until it lands. If this session is gone: claim 3.373.C and do that.

## Next, in the order the user approved on December 23

1. **3.373.F part 2**, after C is on dev (both change the recordings ENGINEERING spec).
   Replay under other policies for tiered and explore records only, then the closed-loop
   course. Vision replay on sampled steps, up to $10 of Bedrock. Fix `f2_live.py`'s loop
   first: it restarts a killed mission.
2. 3.373.G, then the rest as listed in the scope file.

Never run: the two judges on real frames, and any upload of a real mission record. The
board held no mission records before C3's two, which stay there.

## Standing orders added today

* **Approvals go to session management, not to the user** (CLAUDE.md, top, has the words
  and the limits). Session management is the session whose id heads `CLOUD-MESSAGES.md` on
  dev, `local_ee67dd84-9ec1-450f-af8c-491538e46e14` today; check it there. Bring it the
  question with a recommendation, the evidence and the risk. Only the user approves
  spending over a cap, anything public, and Rover motion. Its yes never covers a force
  push, a gate or claim bypass, `release --force`, `allow`, or a step the app blocks.
* I had this only from session management, so I kept waiting for the user's own word on
  what they had reserved: the board's brain, `plan/3.376-reverse-refused`, 3.369.D. The
  Jetson install of dev by twin-ux after 3.399.K is the user's decision, relayed the same way.
* The user, relayed by session management: "Don't worry about the 85% rule. Take it all the
  way to 100%." Above 95%: no Jetson hold, and the scope file says what runs and what is
  next. Workers commit and push at every stage.
* Two workers at most (session management). One full `ready` at a time on the desktop.
* Name each paid run's expected cost to session management before it, inside the caps.

## Quota

Weekly 82% at 9:17 PM Central, reset December 26, 7:00 AM Central.

## Learned

* The app refuses `start_session` on a turn the user did not begin. Workers then run as
  background agents of the orchestrator's session, with their own worktrees. They share its
  claims, so the claim tool does not keep two of them apart: do that in the briefs. A
  successor cannot resume them.
* `ready` passes are kept under the change's diff, so a clean merge of docs keeps the pass.
* `/tmp` has a quota and filled up once. `TMPDIR` under `/var/tmp` avoided it.
* `test_contact_runs_3331.py::test_c3_...` failed once at a server's start-up; a port race
  in `free_port()` is likely, not proven. Reported to session management.
* Docs that wrongly say the what-I-saw pictures stay on the robot are with session
  management. The board backup (3.380) and the collector copy them to the private bucket.
* The archive of the 3.373.M session (`local_738796d8-eea4-4ef9-bdc9-79e2a51f4d33`) was
  blocked by auto mode; the user was asked and has not answered. Nothing waits on it.
