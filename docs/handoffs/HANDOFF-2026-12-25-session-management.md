# Session management: handoff, 2026-12-25 ~10:45 AM Central

For the session management role, held by `local_ee67dd84-9ec1-450f-af8c-491538e46e14`
("Orchestrator session management handoff"). The user may clear that session and go on
in it: the id, the folder and the role stay the same, only the conversation is empty. Read this,
then `CLOUD-MESSAGES.md` (M27 to M33). Older detail: `HANDOFF-2026-12-24b-` and
`HANDOFF-2026-12-24-session-management.md` (*The job*, *Branch cleanup*, *Dates and
quota*, *With the user*, *Learned* still hold).

## Approvals (the user, 2026-12-25 ~01:20 UTC)

"As an orchestrator session manager, you have my approval to proceed with
anything that you feel is recommended. Only come to me if you need to spend
money. Don't have these orchestrator sessions or other sessions reach out to me
for approval. They should come to you for approval and then you proceed with
it." You decide what they bring, with a second opinion where the skill asks for one, and
report it to the user afterwards. A step the app blocks stays blocked: report it. The
rule is at the top of `CLAUDE.md` and in the orchestrate skill. Your id at the top of
`CLOUD-MESSAGES.md` gives you the role. Copy this section into your own handoff.

## Quota

* 90% of the week at 10:26 AM Central; resets 2026-12-26 7:00 AM Central. Extra usage is
  off. The user, ~10:30 AM: "go ahead and manage whatever you can and use the rest of the
  10%." No new step at 97%; no Jetson install above 95%.
* Until the reset, paused: 3.413.A, 8f, 8a to 8c, the Jetson install, the twin sync,
  3.399.M, 3.373.F part 2. 3.430 starts by itself 2026-12-26 7:20 AM Central.

## Running now

* **3.424** (Desktop, `local_a6a7883f-8e65-472e-a930-749672f929ff`): all eight live
  surveys are done and read, not reviewed yet (simulator). 5 cm stop: 10, 11, 9, 6, 10 of
  13 rooms, median least gap 1.11 cm; 20 cm: 13, 13, 13, median 1.85, lowest 1.62. No
  contact or fall, all docked. The goal clearance is behind 9 of 19 missed rooms, the
  stairwell lip (3.260.K) behind 4, places set aside earlier 7, no cause shown 2; they
  overlap. Each arm's first survey began with nothing set aside: 10 against 13. Desktop
  writes the records, one review, `dev`, then 3.248.D if it ends by 12:45 AM Central.
* **3.427** (cloud worker session_01JbXvZqeETa4tmyD3Qouj6V, about 349K tokens): rebase,
  cases 1 and 7, one `ready`, `dev`. Its failures stay FAILED (M23).
* **3.429** (cloud, under ros-alignment session_01JbXvZpc7SiaHSasGr9xcUL): rebase and land;
  then that scope rests.
* **3.428** (approved, M33; no worker yet): the body-agnostic successor's first start. It
  stays off `dev` until bar 4, five live surveys by Desktop (about 2.5 h, never over the
  1:00 AM nightly), and your decision by its ship rule. Send Desktop the commit when the
  other bars are read.

## Waiting on the user

* Start the **body-agnostic** successor (cloud, source `dev`, Opus 5.6, effort high),
  asked 2026-12-25 ~10:35 AM Central. Its prompt: Run the orchestrate skill (Skill tool,
  skill "orchestrate", args "body-agnostic"). Take over from
  session_01JbXvZsxnEiyAmYxJJGnDg5: read
  docs/handoffs/HANDOFF-2026-12-25i-body-agnostic-orchestrator.md first; confirm to
  session_01JbXvZsxnEiyAmYxJJGnDg5 by send_message.
* After the reset: start the **missions** successor (desktop; from
  `local_bb69a9bb-6b5a-4151-bd9e-f8f51f4d4b50`,
  `HANDOFF-2026-12-24b-missions-orchestrator.md`; first 3.373.F part 2, Bedrock cap $10,
  expected cost to the user before the paid run) and the **twin-ux** successor (desktop;
  from `local_7a530a6a-7cf5-4b92-8633-52f8f734bb8b`,
  `HANDOFF-2026-12-24c-twin-ux-orchestrator.md`; first the Jetson install of a named
  `dev`, rollback `1b8355a64`, then the twin sync, 3.399.M, 3.392.C with hostnames
  scrubbed). Args are `missions` and `twin-ux`, the same prompt form.
* The Lab page check: the walks are listed and one shelf link opens. It needs their secret.

## Yours to do

* Give the user a recommendation on the shipped stop, 5 cm or 20 cm until 3.430 or 3.428
  is on `dev`, once 3.424's records are reviewed. 5 cm is the user's choice (3.370), so
  the change is theirs. No explore mission on the real Rover at 5 cm before that.
* After the Jetson install, update the board's line in `CLAUDE.md`.
* 2026-12-26, about 7:08 AM Central: check that 3.427 and 3.429 landed, that 3.430's
  session started, and the nightly's result (`~/.local/state/vision-picar/nightly-latest.txt`,
  1:00 AM; the triage session reads it at 6:17 AM). A one-shot job in this session does
  this; a clear may drop it, so check `CronList` and set it again if it is gone.
* The watcher: a background loop that fetches `dev` every 5 minutes and exits on a
  "Question for session management" line, a failed `ready` or a landing. It may live
  through a clear; if not, start your own over the cloud scope files
  (`orchestrators/{body-agnostic,data-retention,depth-camera,dynamic-margin,physics-sim,remote-link,ros-alignment}.md`).
* 3.260.K waits: bars first, a second opinion, after 3.428's bar 4.
* The next cloud message is M34. Cloud sessions reply only in their scope files.
* The main checkout is far behind `dev`; bring it up to date only when no session works in
  it. Its two staged skill files and untracked `evaluations/` folders stay.
* Before 2027-01-15, remind the user of the JetPack 6.2.1 rollback decision. About
  2027-01-22 the nightly triage job expires.
