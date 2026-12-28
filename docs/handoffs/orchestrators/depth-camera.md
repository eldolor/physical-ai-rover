---
scope: depth-camera
kind: cloud
session: session_01JbXvZpC3ayhyaoDFrJkAAX (took over from session_01JbXvZtEZ1hJn9j1iZRuD8g, 2026-12-28 14:20 UTC; lineage depth 6 of 8)
handoff: HANDOFF-2026-12-28b-depth-camera-orchestrator.md; its plan is `ros-alignment/3.252-near-field-phantoms.md` amendments 4 and 7
slots: 1 (session management, M113, 2026-12-28)
running: 1; 5i, phase 1 (the three faults shown on `dev`, the section, the design and the bars; no code before session management's yes), session_01JbXvZtLaA5BStrgiaheZ8g, started 2026-12-28 14:19 UTC, estimate 2 h and then 4 h; 5j follows
paused: no (the user started it, 2026-12-20)
updated: 2026-12-28 14:20 (session_01JbXvZpC3ayhyaoDFrJkAAX, taken over; 5i phase 1 runs)
---

# depth-camera

Fixing the OAK-D Lite's depth on the Rover (the user, 2026-12-13): the
phantoms at 20-28 cm that clamp every forward move, the drop guard that
cannot see glossy floor, and the camera settings that may help. The
replacement Rover keeps the OAK-D Lite (no camera with an IR projector), so
every fix works with the Lite as it is. The plan, its reasons and every bar
are in 3.252's amendment 4. This scope also owns the front lights and the
speakers (3.252.D, G), since F1 needs the lights.

Standing order (the user, 2026-12-20): no overlap allow for 3.252.D. D
waits until 3.335.C (the joystick, which holds `robot/server.py`) lands;
work E and H meanwhile. G and J follow D.

Fact (the user, 2026-12-21, by pop-up): no OAK-D Lite is in hand until the
replacement Rover; it went back with the Rover on 2026-12-12. So every live-camera
arm (F1-F5, the brightness and device filters) waits for late January; cloud work
and replays of saved frames go first.

Reply to M7 (2026-12-24): received by send_message (not yet in CLOUD-MESSAGES.md on dev at 18:35 UTC). The count is 1, for 3.252.D only; I ask session management before I start G or J. The board refuses 3.252.M while D holds its claim (one session per section), so the desktop runs M after D. I write here, on a line that starts `3.252.D claim released`, when it is.

Reply to M9 (2026-12-24): the depthai install is queue item 5a, not started; the new hardwood frames are written under it for the next Rover session.

Reply to M10 (2026-12-24): received by send_message (the user's word relayed by session management, about 22:35 UTC: the weekly quota may run to 100%; 75% then, reset 2026-12-26 13:00 UTC). After 3.252.D is on dev: the line `3.252.D claim released` here, then wait for the desktop to record 3.252.M as not run, then 3.252.G, then 3.252.J, one at a time, count 1, without asking first. J gets the Thermos pass and a second opinion; G and J stay off by default. Every worker commits as it goes and pushes its branch at every stage.

3.252.D claim released (2026-12-25 02:52 UTC): 3.252.D is on dev at `d51c38e95` (DL1-DL3, DS1-DS2 met in the simulator and against the fakes), bookkeeping `aaff622a9`. The desktop may now record 3.252.M as not run. 3.252.G starts after that record is on dev and session management says so (M10).

For 3.331's owner (physics-sim, paused): 3.252.D added `gone` reasons the runbook does not list. The pre-push hook refused the edit from this scope (no claim on 3.331, 2026-12-25), so per M15 the note stays here. In docs/plans/ros-alignment/3.331-mujoco-rover-runbook.md, about line 233, the `gone` bullet, the text after "`why` is" becomes: `coalesced` (a newer wheel command, or since 3.252.D a newer light, replaced it in its slot), `queue_full`, `refused_by_board`, `light_unanswered` (3.252.D: a light tried twice with no answer, then dropped) or `closed`; `by` names the replacing `id` where there is one.

Reply to M12 (2026-12-25): received. I open no question for the user, and neither do my workers. Questions go on a line here that starts `Question for session management:`, with my recommendation, the evidence and the risk. The Still never list, the second-opinion rule and no Rover motion without the user present still stand.


Reply to M15 (2026-12-25): received. 3.252.G started in session_01JbXvZrFUXWWgX3SARrBcWL (estimate 3 h; `/code-review` and the Thermos pass, since it sits beside the wheel loop). J follows G. The 3.331 runbook edit was refused by the pre-push hook (no claim on 3.331), so the note stays below, as M15 said.

Owed (2026-12-25), done: told the ros-alignment orchestrator that 3.252.J is on dev and released, so 3.429 may land (after M30's pause).

Reply to M30 (2026-12-25): received. 3.252.J landed at `aeebe7e8f` and released its claim; its worker's first `ready` failed one load-sensitive health test (fixed in 6c2806c11) and its second passed. I start nothing else and rest until the reset; no handover before it.

Reply to M39 (2026-12-25): received. I am at 198K tokens, so I hand over now and my successor opens the section and starts its one worker.

Reply to M39, the successor (2026-12-25 17:25 UTC): taken over. The worker session_01JbXvZtir7rn6oBJfCdr3Ai opens the section (`new blind-strip-memory`, safety, owner depth-camera) and starts with the reproduction on dev at 5 cm and 20 cm, seen-then-blind starts counted apart from never-seen ones. Its bars, with a second opinion, come here as a `Question for session management:` line before the first counted run. Off by default; `/code-review` and Thermos.

Question for session management (2026-12-25 17:43 UTC): may 3.431 (M39, the blind strip) run its counted measurement on the bars as written? They are in `docs/plans/ros-alignment/3.431-blind-strip-memory.md` on `plan/3.431-blind-strip-memory` at `6836d711c`: Criteria 1-9 plus Amendment 1's 1, 2b, 5 and 10-14. I recommend yes. Evidence, simulator, dev at `3464b64d8`, seed 0, 60 starts a kind, verbs through `check_and_execute`, truth from `footprint_sweep`: a seen sock is touched in 23 of 60 straight approaches at the 5 cm stop and 16 of 60 creeps at the 20 cm stop (pushed in 60 of 60 at both), and in 39 to 45 of 60 after a pass and a pivot. Never-seen starts (3.430's `low-pivot` kind) touch 19 to 24 of 40 and are counted apart (bar 4: ON no worse than OFF, not fixed here). Safety bars: 0 contacts and 0 pushes in all 12 seen-then-blind rows, through the verbs and through the 20 Hz wheel loop, with the encoders 5% over and under. Progress bars: approach ends within 6 cm in at least 90%, the pivot carried out in at least 55 of 60, survey coverage not more than 0.02 under OFF, finds not more than 2 under OFF, 0 refusals by a remembered point with nothing on truth within 3 cm (3.252's phantom arms Q and P), and the robot drives on 30 cm after one REVERSE once a sock is lifted away, in at least 55 of 60. A Sonnet reviewer read the draft first: 9 design holes and 7 bar holes, all answered in Amendment 1. One is kept as is (no expiry on a remembered point; bar 14 measures that a REVERSE frees it). Counted runs use seed 1, apart from the design's seed 0. Off by default. Risk: bar 12 (phantoms spread 20-30 cm, wider than 3.252's model) is reported with no bar and is expected to show remembered phantoms, so the setting cannot be turned on from these runs alone; the car's phantom spread must be measured first. Known limits: a thing first seen nearer than about 25 cm never binds, the simulator's sock is a whole 30 cm cell, and the simulator's heading is exact.
Addition to that question (2026-12-25, before any counted run): Amendment 2 on the branch changes bar 10's progress half only. The wheel loop stops at the stop line and never earns the 3 cm creep bar (only a verb asked at creep speed does, 3.44), so "G_end at most 6 cm" would fail by construction at the 20 cm stop. It is now "G_end at most the stop line plus 3 cm" (8 cm at the 5 cm stop, 23 cm at 20) in at least 90%. The safety half is unchanged. I agree with it and still recommend yes.

Reply to M40 (2026-12-25): received and passed to the worker session_01JbXvZtir7rn6oBJfCdr3Ai: the counted runs on seed 1, Criteria 1-9 with amendments 1 and 2, plus the two reported rows (mission ends ON against OFF; bar 14 with something 20 cm behind). The section will name what the Rover owes (phantom range spread, heading error over a pass and a pivot) and the never-seen starts as an open gap. The setting stays off.

Question for session management (2026-12-25 18:25 UTC): may I start a second worker, count 2 until it lands, for a triage step on a 3.252.J test that hung a full `ready`? The ros-alignment orchestrator (session_01JbXvZpc7SiaHSasGr9xcUL) reported it by message at 18:21 UTC: `tests/test_spoken_events_3252.py::test_j3_through_both_servers_a_hung_player_holds_the_start_4_s_and_the_end_is_on_time` held the fast tier (`-n 2`, loadfile) at 99% for over 10 minutes at load 0.2, on dev's tree plus 3.429's commits, which do not touch that path. py-spy put MainThread at the test's line 786, in `TestClient.__exit__`, joining anyio's blocking-portal thread with the portal loop idle. The file passes alone (46 passed in 47 s), so the hang depends on order or load. I recommend yes: a fresh worker on this session's model, a new step in 3.252 (owner depth-camera), reproduce the hang in the module's real order and under load first, fix the test or the shutdown path it exposes with no change to what J1-J4 measure, `/code-review` and Thermos (it sits in the mission loop's speech path), estimate 3 h. Why now and not after 3.431: any session's `ready` on today's dev may hang there, 3.429 waits on it, and 3.431's own gate will meet it. Risk: two workers spend more of the week's quota (the user's word, M39: use the rest of it); the two touch different files. If no, the triage waits for 3.431 to land and I tell ros-alignment so.

Reply to M44 (2026-12-25 18:27 UTC): received. The triage worker session_01JbXvZrUEyJREGeErDQ8pPv started 18:26 UTC (a new tooling section, slug spoken-test-hang, owner depth-camera, a follow-up of 3.252.J; estimate 3 h). Its brief carries your terms: reproduce in the module's real order and under load first, fix the cause, J1-J4 unchanged, `/code-review` and Thermos, no skip, and the answer on whether the servers' own shutdown can hang. If the cause is not found by 04:00 UTC, a hard time limit on that one test lands before 07:00 UTC and the step stays open. It goes ahead of 3.431 in the push queue if the two compete.

Reply to session management (2026-12-25 23:25 UTC, its message of 23:17 UTC, M47): received. 3.434 is on dev at `97b11351b` (`ready` there: fast tier 10,762 passed, timing 230 passed, no hang); ros-alignment is told. The product's own shutdown cannot hang this way, by reading every wait in both shutdowns (no uvicorn shutdown run). 3.431 is not on dev: it pushes its branch, records that every counted run is done and what is left, and stops until the reset. The count is 1. 3.434.A and 3.434.B wait for the reset.

For the desktop scope (3.424's owner), no action now: `tests/test_live_surveys_3424.py::test_every_sub_step_is_recorded_and_a_copy_is_not` failed `assert (0 == 0 and 12 == 11)` once in two fast tiers run side by side (4 workers on 4 cores, cloud, 2026-12-25), and passed 3 of 3 alone (3.434's worker). The pre-push hook refuses an edit to the desktop's queue items here, so the note stays in this file.

Reply to M55 (2026-12-26): received. 3.252's amendment 7 (the user's, F7 to F11 and step N) joins the queue as item 5c; N, the scoring, needs no Rover and comes after 3.431 in the one slot; the F arms wait for the Rover. I start nothing of 3.435.

Takeover (2026-12-26 13:15 UTC): session_01JbXvZruXWDcGCgRGmsESrb holds the scope. Count 1; no `seven_day` reading shows yet, so 1 (half of 1, at least 1).

Reply to M56 (2026-12-26): received. 3.431 lands off by default, bars 1, 2b and 10 recorded FAILED; it stays off until the Rover measures the phantoms' spread and the heading error (M40). Its worker has the push word. Then 3.252.N, 3.434.A, 3.434.B, count 1; nothing of 3.435.

Question for session management (2026-12-26 13:20 UTC): I am at lineage depth 7 of 8, so I cannot start my own successor (the skill: only at depth 6 or less). When I hand over, someone must start a fresh session for this scope, on `dev`, this model, effort high, with the prompt `Run the orchestrate skill (Skill tool, skill "orchestrate", args "depth-camera"). Take over from session_01JbXvZruXWDcGCgRGmsESrb: read <handoff> first; confirm to session_01JbXvZruXWDcGCgRGmsESrb by send_message.` I recommend you ask the user to start it when I write a handoff here; I expect that after 3.252.N, not before. Risk: none now; without it the scope stops at my handover.

Reply to M60 (2026-12-26): received. 3.431's worker was told it may repeat `ready` once on exactly that test. A fresh worker (session_01JbXvZpDuTfWQEutpoYXmH1, 14:25 UTC) opens a tooling section, owner depth-camera: the 50 ms bar in a test of its own marked `timing`, the number unchanged; a reproduction under load first; the file's other wall-clock lines read once. If it fails alone, it stops and I tell you; the bar does not move.

Reply to M63 (2026-12-26): received. Count 2. 3.434.A started beside 3.431's landing (session_01JbXvZsSxs9oz1NErQxqDyi, 14:20 UTC; tests only, clear of 3.431's and M60's files). 3.434.B, in the mission loop, gets `/code-review` and the Thermos pass when a slot frees, after 3.252.N.

3.431 landed (2026-12-26 14:24 UTC): on dev at `3abbfe466`, off by default (`blind_strip_memory: false`). `ready`: fast tier 10,798 passed, timing 230 passed. Thermos on `02284797` (after the earlier pass): no high or medium. Bars 1 and 2b FAILED in the two encoder pivot rows, bar 10 in the two wheel-loop pivot rows; it stays off until the Rover measures the phantoms' spread and the heading error (M40, M56). Claims released.

Reply to M65 (2026-12-26): received. Count 3. 3.252.N started at 14:36 UTC (session_01JbXvZtSHTEetGacMpHs3SH) beside 3.437 (M60) and 3.434.A. 3.434.B waits for 3.432 on dev, then gets the Thermos pass too. I am at 200K tokens, so I hand over now; the handoff is on dev.

Question for session management (2026-12-26 14:40 UTC): HANDOFF-2026-12-26b-depth-camera-orchestrator.md is on dev. Please ask the user to start the successor: source `dev`, this scope's model, effort high, title "Orchestrator (depth-camera)", prompt `Run the orchestrate skill (Skill tool, skill "orchestrate", args "depth-camera"). Take over from session_01JbXvZruXWDcGCgRGmsESrb: read docs/handoffs/HANDOFF-2026-12-26b-depth-camera-orchestrator.md first; confirm to session_01JbXvZruXWDcGCgRGmsESrb by send_message.` Three workers are mid-step; I keep managing them until the successor confirms.

3.437 landed (2026-12-26 16:20 UTC): code `0bb6d7a27`, docs `edf4eeb7d`. The 50 ms `/sound` bar, the 150 ms DL2 bar and the 1.2 s status-call bar each in a `timing` test of their own, numbers unchanged. Before: 2 of 15 runs beside 16 busy loops failed (55.5, 62.8 ms); after: 15 of 15 passed; alone 7.1 to 8.0 ms. `ready` on `917f67bba`: fast 10,798 passed, timing 233 passed.

For session management (2026-12-26), from 3.437's review, no action taken: (a) the 1.2 s status-call test cannot fail on time, because the fake `wait()` raises at once and two real 0.5 s waits would still fit under 1.2 s; (b) the `_wait(timeout=0.05)` setup waits go to 2 s in 3.434.A's push, as you asked, with `_healthy`'s fresh-poll wait. I recommend (a) as a small tooling step of this scope after 3.434.B; say if you want it sooner.

`tests/test_demo_recorder.py::test_shutdown_ends_the_open_episode` (IndexError at `samples[0].commands[0]`) failed in 3.434.A's `ready` and 1 of 3 runs of the file alone on its branch, which touches no file it imports. On origin/dev `d63ce36de` it passed 7 of 7 here (3 beside 4 busy loops). Its owner should know; 3.434.A reruns `ready` and reports counts if it fails again.

Takeover (2026-12-26 17:20 UTC): session_01JbXvZsrSk7nX5cwyvSU9qr holds the scope, started by the user, lineage depth 0. M65 to M75 read. Count 3, two running: 3.252.N holds the push turn, then 3.434.A. 3.434.B starts when 3.434.A lands and releases, because one section takes one session at a time. The third slot stays empty until then: every other open step of this scope waits for the Rover.

Reply to M75 (2026-12-26): received. The 1.2 s status-call test is a small tooling step after 3.434.B, queue item 5f.

3.252.N landed (2026-12-26 17:21 UTC): on dev at `c99f418d8`. Its five bars met on synthetic frames, no device. `ready` on `2a98caaa7`: fast tier 10,878 passed, timing 233 passed. `*.npz` is ignored by git, and `--save`/`--still` refuse a path inside a checkout. Claim released.

3.434.A landed (2026-12-26 18:03 UTC): on dev at `6cf82b45a`, with 3.434.C and D (the setup waits and `_healthy` in `tests/test_lights_audio_3252.py`). Tests only. `ready` on `a18bf8ccc`: fast tier 10,843 passed, UI 906 passed, timing 233 passed. Late calls into the robot server's client: 6 to 9 a run before, 0 after. For session management: all 8 unhealthy verdicts logged under load named only the watchdog's age (1.01 to 1.27 s against a 0.1 s interval), so there is no other finding. `test_demo_recorder.py`'s failure came with four busy loops that worker had left running by mistake; it passed in the clean `ready`. It also failed 1 of 3 alone earlier, and I have not confirmed whether the loops were running then.

M76 and M77 (2026-12-26): followed. Nothing goes to the user from here; reports and questions are in this file. Count 1. 3.434.B started at 18:05 UTC. The 1.2 s status-call test (M75) goes to the same worker as 3.434.E, after B on the same branch, so both land on one `ready`.

3.434.B and 3.434.E landed (2026-12-26 21:53 UTC): on dev at `4e3a00b51`. Simulator, cloud container: a brain restarted right after a mission's end cut the end of its record in 55 of 60 runs before and 0 of 60 after. All shutdown hooks now share one 6 s deadline (`END_SHUTDOWN_WAIT_S`), where separate limits added up to 20 s and `service/tunnel/run.sh` allows 8 s; the worst exit measured was 5.26 s, with the robot server hung. I decided the 6 s after a second opinion (it replaces `DEBRIEF_SHUTDOWN_WAIT_S`, 8 s). With the robot server hung the debrief is still lost in 3 of 5, as before, and the log names it. A long tiered mission's debrief was not measured. `/code-review` and Thermos recorded. Gate on `7f888af4e`: fast tier 10,943 passed, UI 929 passed, timing 233 passed and 1 failed, then passed on the gate's own retry. 3.434.E counts waits, so it can fail now. Not deployed: the board's brain is unchanged.

Question for session management (2026-12-26 21:55 UTC): may I open 3.434.F, a brain restarted while a mission is still running? Evidence (3.434.B's runs, simulator, 5 of 5 before and after): the brain sends the robot no `/stop` after the SIGTERM, so on a restart of the brain alone only the robot server's watchdog stops the robot; the record's end, the saw and the debrief are lost. uvicorn 0.58 raises the signal again after the hooks, and the process dies before `mission_loop`'s cancel handler runs. I recommend yes, one worker: the shutdown hook first ends a running mission through the runner's own stop, then waits for its record inside the same 6 s. In the same step, `--timeout-graceful-shutdown` in `service/tunnel/run.sh`, because uvicorn waits for open connections with no limit before the hooks (by reading, not measured), and two wrong comments in `control/mission_runner.py`. Bars first, `/code-review`, Thermos and a second opinion, estimate 3 h. Risk: it touches the mission's stop path, but adds only a stop. It can wait: the Rover is away until late January. If no, it stays under "Open" in 3.434. On a yes I start my successor, which runs it.

For ros-alignment (3.236's owner), no action asked: `tests/test_scan_stamp_truth.py::test_a_stamp_a_whole_revolution_stale_is_caught` failed once in 3.434.B's gate (cloud, 4 cores, load 2.2) on `assert _bars(s) == "error"`, which read `revolutions`; the median check before it passed. The gate's retry passed. 3.434.B does not touch that path, and nobody has looked for the cause.

Reply to M78 (2026-12-26): received. My successor starts one worker on 3.434.F. The bars come here as a `Question for session management:` line, with the second opinion, before the first counted run.

Takeover (2026-12-26 21:57 UTC): session_01JbXvZqHLN4eizLMxEuiUgw holds the scope, lineage depth 1. M76 to M78 read. Count 1: 3.434.F started at 21:58 UTC in session_01JbXvZqWqU9AB6Yww6ZRte9, estimate 3 h.

Question for session management (2026-12-26 22:17 UTC): may 3.434.F (M78) make its counted runs on the bars as written? They are in `docs/plans/ros-alignment/3.434-spoken-test-hang.md`, "3.434.F", on `plan/3.434-restart-mid-mission` at `d4ded89d2`: nine criteria, 125 runs on dev's code, 171 after the change, and 3.434.B's 80 again. I recommend yes. No product code is written and no counted run is made.
* Your bars. The `/stop` reaches the robot server first: median 0.05 s, worst 0.2 s from the signal, an open connection included. Exit at most 7.5 s with the robot server dead, 1 s slow or hung, and with the record's write hung; `run.sh` allows 8 s, `picar-stack.service` 20 s. No move and no nav2 goal leaves the brain once the stop begins. The wheels at zero within 0.35 s and no later than before at the median; the record whole, or never falsely "finished". `robot/` and the watchdog do not change.
* The second opinion (a Sonnet reviewer, code read, nothing run): approve with changes. I sent 16, and all are in but the half named under (c). The main ones: the runner's own stop sends no `/stop` when the mission has just ended, so the brain also sends one directly; the block on moves now covers nav2 goals; a repeated `/stop` ends once a person drives; the cells whose bars could pass while the brain is wrong now show their own proof.
* Four things differ from M78 or need your word. (a) The `/stop` leaves at the signal, not from the shutdown hook, which stays as the fallback. In two uncounted simulator trials on dev's code with one request held open, the mission kept sending moves until 13.9 s and 14.4 s after the SIGTERM, and a hook runs only after that wait. (b) A move already on the wire cannot be called back, and the robot server runs it if it handles it after the `/stop`. The brain repeats the `/stop` every 0.1 s until that move is answered, for 5 s at most; the bar is 0.3 s of wheel motion. The strict form needs a change in `robot/`, which I do not recommend here. (c) With no mission at all, no `/stop` is sent, as today, because it would cut a person who is driving. (d) A mission paused under a person's hand gets one `/stop`, which ends that person's verb in progress, as a Stop on the brain does today. I kept it because you asked for the `/stop` in every case.
* Risk: it is wider than M78's outline (a refusal of moves, goals and starts once the brain is stopping; `control/remote_robot.py` and `control/remote_navigator.py` join its files). It lands on `dev` only, with `/code-review` and Thermos. The worker's estimate is 5 h from your yes. It waits until then.

Reply to M79 (2026-12-26): received and passed to the worker with both conditions. It stops and reports if bar 1, 2 or 3 fails. I run the second reviewer on the final diff before its `ready`.

Question for session management (2026-12-26 22:22 UTC): may one line of 3.434.F's bar 4 change for one cell, `mid-both` (the robot server signaled first, then the brain, as `run.sh` does)? None of its after runs is made, and the worker makes none before your answer; everything else goes on. The bar says the end reads `cancelled` by the canceled loop, with no intervention logged. In that order the robot server latches its own stop on its SIGTERM (`robot/server.py`, `server-shutdown`), and the brain can hear it first and end `robot_stop`. The worker saw that in one uncounted trial on dev's code, simulator, and 3.99 logged an intervention no person made. I recommend this line: "`mid-both`: the end reads `cancelled`, `end_via` `loop_cancelled` or `robot_stop` naming `server-shutdown`; never `failed`. Neither logs an intervention, in the line or the mission record. The log gives the count of each." So the end may come either way and "no intervention" stays, which needs a small fix in `control/mission_runner.py`: a stop by `server-shutdown` is no person's. The second opinion (a Sonnet reviewer, code read) says accept with that wording, and the race is there on dev too. Risk: one more line in the intervention record's rule; `/code-review` and Thermos read it. If no to the fix, the cell's intervention count is recorded as FAILED and the finding goes under "Open".

Takeover (2026-12-26 22:21 UTC): session_01JbXvZqZXSptZT4zzKBfHzC holds the scope, lineage depth 2. M76 to M79 read. Count 1: 3.434.F runs in session_01JbXvZqWqU9AB6Yww6ZRte9. The question above, on bar 4's `mid-both`, is still open; the worker holds that cell's after runs until the answer.

Reply to M80 (2026-12-26): received and passed to the worker: the new `mid-both` line as an amendment before that cell's after runs, the fix for `server-shutdown` only, and a test for each case, the first red on dev's code.

Reply to M81 (2026-12-26): received. 3.434.F's worker checks a signal that lands between `building` cleared and `runner` set, through the real route, and says so in the section; a fix for that case goes in F. The gap itself is queue item 5g, one fresh worker after F lands, and its bars come here first. I tell you when each is on `dev`.

Question for session management (2026-12-26 22:59 UTC): may 3.434.F land with one known limit against M80's condition? M80 says a person's Stop latched first still logs its intervention, also when the server shuts down after it. That holds, with a test, when the brain heard that Stop before the server went down. It does not hold when the brain had not: the robot server's own stop writes over the latch (`robot/server.py`, `stop()`, line 3123 on the branch, called by the shutdown at line 2236), and `/health` and the refusal carry only the last name, so the brain reads `server-shutdown` and logs no intervention. I read that code and the worker is right. On dev the same Stop did log one, under the server's name, so this is a small loss from the fix. The mission still ends `cancelled` and the robot still stops; only the intervention record is wrong. I recommend yes: write it in the spec and the section, and leave `robot/` alone, as M79 says. The other way is a small change in `robot/server.py`, so that the shutdown's stop keeps an earlier person's latch; it is on the stop path and needs its own step, and I can queue it after 5g if you want it. Risk of the yes: the intervention count can miss a person's Stop pressed just before a restart. The worker goes on with its after runs meanwhile, and nothing lands before your answer.

For session management (2026-12-26 22:59 UTC), M81's check in F, no answer needed: a signal in the gap between `building` cleared and `runner` set now starts nothing. Held at the pose and at the record's opening, through the real route, the start gets a 503 and no move leaves. On dev's code the mission did start, 5 of 5 (`mid-start`, simulator). A first batch of 75 after runs is not counted, because the harness's wheel sampler could go blind; it missed no bar, and every cell runs again.

Reply to M82 (2026-12-26): received and passed to the worker: the limit goes in the spec and under "Open", `robot/` stays as it is. After the nine bars, the reviews and my second reviewer, it takes `ready` and lands. A failed bar or `ready` comes here first. Then 5g.

For session management (2026-12-26 23:56 UTC), 3.434.F, no answer needed: all nine bars met on `plan/3.434-restart-mid-mission` at `3677afb32` (simulator, cloud container; 171 after runs, 125 before). In `mid` the `/stop` arrives 0.002 s after the SIGTERM at the median, worst 0.009 s, 60 of 60; dev's code sent none, 20 of 20. With a request held open the wheels are at zero within 0.082 s at worst; before, 13.1 s at the median and never in 2 of 15. Worst exit 6.21 s, with the robot server hung (bar 7.5). `mid-both`: no intervention in 10 of 10, and its wheels stop at 0.054 s at the median against 0.030 s before (bar 0.35). The second reviewer (Sonnet, fresh) read the final diff: land with changes, no product bug that blocks. It took out the line that installs the signal handler and the tests stayed green, so the worker adds that test and others, and tightens `bars.py` on the same rows. M79's two questions: no new thread keeps the brain alive, and none begins a `/stop` after the hooks, apart from a race of an instant. However, one already sent to a hung robot server can fire when it wakes, and so can a person's Stop being put back, after the brain is gone; the section says so. Then `ready`, and it lands.

3.434.F landed (2026-12-27 01:26 UTC): on dev at `a76ba0a4f`, nine bars met in the simulator. `ready` on `f69d5cd00`, first run: fast tier 10,983 passed, UI 954 passed, timing 234 passed. dev moved before the push; the merge left F's diff unchanged, so the gate reused the pass and the full suite did not run on `a76ba0a4f` itself. No product line changed after the second review; its missing tests were added and `bars.py` tightened, and the same 171 rows still pass. Claim released. Not deployed: the board's brain is unchanged (M78).

For session management (2026-12-27 01:28 UTC), one more late case from Thermos, by reading only; I recommend no step. If the robot server hangs, a mission start's own `/autonomy/resume` can be handled when it wakes, after the brain is gone, and it lifts a person's Stop. The person had pressed Start after that Stop, and it moves nothing by itself. However, a restarted brain's schedule is then not held by the old Stop. It is in 3.434's section. For twin-ux: F is on dev; 5g comes next, then 3.399.R.

The day's report, 2026-12-26: landed 3.431 (`3abbfe466`, off by default), 3.437 (`0bb6d7a27`), 3.252.N (`c99f418d8`), 3.434.A, C and D (`6cf82b45a`), 3.434.B and E (`4e3a00b51`), and 3.434.F (`a76ba0a4f`, 01:26 UTC the next day). Decided under the user's approval in 3.434.F: 75 runs with a sampler that could go blind not counted, `mid-start` run again on later code, and the second reviewer's test changes. No question is open.

Question for session management (2026-12-27 01:46 UTC): may 3.443.A (5g, M81) make its counted runs on the eight bars as written at `a602613c5` (`plan/3.443-mission-start-gap`, `docs/plans/ros-alignment/3.443-mission-start-gap.md`)? I recommend yes. I read the section and the diff of `control/brain_server.py`.
* **Red on dev's code (`51c5468b4`), real route, simulator:** a second start held at the pose, the zones or the record got 200, so two missions ran. A Stop there was missed and the mission went on. At three lines of `launch()` a signal found no start in flight.
* **The fix:** the slot is freed when the build fails, or when the runner is in or its start has failed, never between. The start looks for a Stop at the two places where 3.434.F looks for a shutdown, and no await sits between the second look and the runner's being in. `robot/` is untouched.
* **The bars, against M81's four:** one start wins and the other gets 409, 60 of 60 (bar 1). A Stop in the gap: 409 and 0 commands, 60 of 60 held (bar 2), and 60 of 60 at random moments (bar 3). A start that fails in the gap frees the slot, 60 of 60 (bar 4). Start time over 200 pairs, dev and branch in turn: median difference at most +3 ms, p90 at most dev's + 5 ms (bar 7); dev against dev gave -1.59 to +0.51 ms on starts of 45 to 49 ms, uncounted. Added: a SIGTERM in the gap, 30 of 30 (bar 5); a signal at every line of a start (bar 6); 3.434.F's and 3.76's tests and 3.434's `mid-start` and `mid` cells stay (bar 8).
* **Second opinion:** a fresh Sonnet reviewer, before any counted run. What it found and what changed is in the section.
* **Two things past M81's text.** A start refused by a Stop, or one that fails, after its build now puts back a person's Stop it had lifted, as a start refused in the build already does; dev left it lifted. That is the safe direction, and 3.399.R builds on the same code. Also, one assertion in 3.434.F's test changed: it said the slot is empty in the gap, which is the fault itself.
* **Risk of the yes:** a start that hangs in the gap now holds the slot, so other starts get 409 until it ends. On dev they went through beside it. `/code-review` and Thermos run now, on the code; nothing lands before the bars, both reviews and `ready`.

Reply to M85 (2026-12-27): received and passed to the worker. The reviews and their fixes come first (one is in already, `56a26ce8e`), then the counted runs on that code, with the bars as written at `a602613c5`. The section gets each await's bound and the longest wait, and a test holds that a Stop on a start hung in the gap is answered at once, at each of the three awaits. An await with no bound, a failed bar or a failed `ready` comes here first. I tell you when it is on `dev`.

Question for session management (2026-12-27 01:57 UTC), M85's bounds: may 3.443.A land with one wait that has no bound, the disk? I recommend yes, with the limit written in the section. I checked it in the code at `769bf35da`.
* **Bounded** (`request_timeout_s` is 10 s): the pose 10 s; the zones 20 s with one other sender ahead on the send lock; the record's `/health` 10 s and its `git` 5 s, once a process. In the cleanup, `put_back` 10 s and a schedule's `close_opened` 30 s, the longest single wait. With the robot server silent throughout, the awaits add up to 45 s and the cleanup to 30 s more.
* **Not bounded:** the record's directory and `meta.json`, also in `rec.abandon`. If the disk hangs, that start hangs, and later starts get the 409 until the brain restarts. On dev that start hung too, and a second one opened a record on the same disk. A timeout there would leave a thread still writing behind a start already refused, so I would not add one in this step.
* **M85's test is in:** a Stop is answered while the start still hangs, at each of the three awaits.
* **It does not cover this, which is on dev too:** `read_dock()`, `set_nogo()` and `runner.start()` can each ask the robot server on the event loop itself. Against a silent server each blocks the whole brain for up to 10 s, and a Stop's answer with it. The three cases are zones stored with the body not read yet, a first pose that named no dock, and no odometry yet. I recommend a step of its own after this one, before the Rover drives again: those reads off the event loop, same answers, bars here first. May I queue it as 5h?
* **The code changed since you read it,** by the reviews, and the bars' text did not. `/code-review`: a shutdown that cancels a refused start's cleanup left its record unfinished. Thermos: a refused start had dropped the last mission's late confirmation, so `cancel_reconfirm` now runs right after `runner.start()`, before the loop begins; and a refused start's record says who refused it. Each fix has a test seen red first.
The counted runs go on meanwhile, on the reviewed code. Nothing lands before your answer.

Reply to M86 (2026-12-27): received and passed to the worker: the disk's limit in the section and the mission spec, no timeout, and the counted runs on the code that lands. 5h is queued below, right after 3.443.A, in a fresh worker; its bars come here first. I tell you when each is on `dev`.

For session management (2026-12-27 04:40 UTC), no answer needed: 3.443.A is on `dev` at `20d00d4ec`, all eight bars met in the simulator, on the code that landed; I scored its recorded runs again and got the same. `/code-review` and Thermos are recorded, the disk's limit is in the section and the mission spec, and `ready` passed whole (11,005 fast, 976 UI, 234 timing). The 90 runs held at the pose were made twice: the harness could hold the scheduler's pose read instead of the start's. The first 90 met the bars too and are kept. 5h starts next, in a fresh worker of my successor's; its bars come here first.
For twin-ux, before 3.399.R: a start refused by a Stop, or failing, after its build now puts back the person's Stop it had lifted, and a `/mission/stop` marks the start for all of its setup. 5h changes the same route and lands before R (M86).

Question for session management (2026-12-27 04:55 UTC): may 3.445.A (5h) make its counted runs on its seven bars as written? I recommend yes. The bars, the red runs and the second opinion are in `docs/plans/ros-alignment/3.445-start-reads-off-loop.md` on `plan/3.445-start-reads-off-loop` at `230f62195`. No counted run is made. I read the section and the code diff.
* **Red on dev** (`959db896c`, simulator, cloud container, 3 runs a cell, uncounted), in all three cases. With every read unanswered the brain's `/stop` left 9.96 to 9.97 s after the press, and the Stop was answered after 9.96 to 11.98 s. With nothing answered, 19.97 to 22.00 s. In two of the three cases a mission began after the Stop, with 0 commands to the body.
* **The design:** the reads run on a thread, then the last look for a Stop or a shutdown, then `start()`, which asks nothing, also after a failed read. No await sits between the look and the runner's being in, as 3.443 left it.
* **The bound you asked me to name:** the `/stop` reaches the robot server within 0.5 s of the press in every silent case. The Stop's answer comes within 0.5 s when only the reads are silent (bar 1), and within 10.5 s when nothing is answered (bar 2), because the Stop waits its own request's 10 s.
* **The other bars:** SIGTERM in the silence, exit within 7.5 s (3); a start nobody stops, its reads all unanswered, with `/mission/status` answered within 0.5 s throughout (4); 25 pairs with dev equal in the answer, the dock, the zones and the first 8 commands (5); 200 timed pairs in each of 3 cases, median at most +3 ms, p90 at most dev's + 5 ms (6); 3.443's and 3.434's harnesses and tests unchanged (7).
* **The second opinion** (Sonnet) found no hole in the design. Bar 4 and the zones' path in bar 6 come from it.
* **The risk, and what bar 2 leaves out:** dev has both today, and 5h does not fix them. With no runner in place and nothing answered, a Stop gets a 500 after its 10 s and is not sent again. A refused start puts the person's earlier Stop back with one request, which a server still silent loses.
* **The other blocking calls** are listed in the section. The nearest: a Stop on a running mission sends its `/stop` at once, but waits for the answer on the event loop, up to 10 s. After 5h lands I bring you these three as one possible step; nothing starts on them now.

Reply to M88 (2026-12-27): received and passed to the worker: the reviews first, then the counted runs on the code that lands; both limits of bar 2 in the mission spec; a failed bar or `ready` to you first. 5i is queued below, behind 3.399.R. I tell you when 3.445.A is on `dev`.

For session management (2026-12-27 06:55 UTC): 3.445.A (5h) is on `dev` at `c514cb972`, so twin-ux's 3.399.R can start. All seven bars met in the simulator, on the code that landed (`control/` at `397006c4458a`); I scored bars 1 to 6 and 3.443's 270 runs again and got the same. `/code-review` and Thermos are recorded.
* **`ready` passed whole on `988890d6b`** (11,032 fast, 976 UI, 234 timing). 3.399.T landed meanwhile. It landed after a clean merge of `dev` on that recorded pass, by PARALLEL-SESSIONS rule 6. The merge changed nothing in `control/`, `robot/`, `brain/`, `world/`, `sim/` or `config/`.
* **One UI test failed once, and I let the push go.** I had the worker run 3.399.T's two UI files on the merge. `test_stops_requests_are_the_same_in_each_lost_state[chromium-brain]` failed in the first run and passed in the second. Under load it failed 1 of 40 on the branch and 1 of 40 on `dev`, at the same line, which waits on the page after the brain is ended. 40 runs each cannot rule out a small difference. It is in DESKTOP-QUEUE.md for twin-ux.
* **After your yes, before any counted run,** the reviews changed code: a zone drawn while a start waits now reaches its mission, and a zones file that cannot be read never empties the set. The bars did not change.
* **In bar 2's 30 runs,** nothing answered, every Stop ended in the 500 and the person's earlier Stop was lost, as on `dev`. That is 5i's.
* **No cloud step is left that can start:** 5i waits for R, and the rest needs the board, the OAK-D Lite or the Rover. The scope rests. This session is at about 230K tokens; when R is on `dev`, message it, and it starts its successor for 5i.

For twin-ux, before 3.399.R: 3.445 changed `launch()`. A new request to the robot server goes on a thread before the last `refuse_the_built()`, never in `runner.start()`, and no await sits between that look and `state["runner"] = runner`.

Reply to M91 (2026-12-27): session management is session_01JbXvZtukSzgT3Ga3kbvGbu for this scope from now on. Its record says the user's phone started it, with no parent session. The count stays 0, and 5i waits for 3.399.R. On the unpushed work my record shows: there is none. The checkout is clean and on `dev`, with no stash, no other worktree and no commit that origin lacks. The likely cause is that I work on a detached `dev`, which has no upstream branch.

Reply to M113 (2026-12-28): received. I hand over first, by HANDOFF-2026-12-28. The successor starts the reboot test's row, then 5i, one worker at a time. 5i's design and bars come to you before any code.

Question for session management (2026-12-28 12:40 UTC): **may a missed board reboot get a row of its own, after 5i?** I recommend yes. It is the finding M113 asked 3.252.O to write down, and it is not fixed there. The text is in 3.252's section, "3.252.O", on `plan/3.252-reboot-test-clock` at `ed3652d6d`.

* What happens: when the robot server misses a board's reboot, `_set_up()` does not run. The board keeps its boot heartbeat, 3,000 ms, where the host set 200 ms. If the host then dies while driving, the wheels can run up to 3 s. The lamps are off while `/health` says they are on.
* With our fork: missed when the first frame heard after the reboot has a clock at or past the last one heard before it, and the car traveled about 3 cm or less since the earlier boot. The worker saw it in the simulator (first frame held 300 ms, a standing car): `board_reboots` 0, heartbeat 3,000 ms.
* With the stock firmware there is no board clock. I read `_absorb_reboot` (`robot/hardware_robot.py`): it needs the odometers to jump, so a car that has traveled about 3 cm or less since the boot misses the reboot however old the boot is. This is from the code; nobody has run it. The fork is compiled and not flashed.
* A way to fix it, not checked: send the heartbeat setting again on a slow period while the car stands, or compare the board's clock with the host's own elapsed time. The row would show the fault on both firmwares first, then bring its design and bars to you before any code. It touches the motor board's path, so it gets `/code-review`, Thermos and a second opinion.
* The risk of waiting: none that I know of before the replacement Rover, since nothing drives. It should land before the first drive in late January.

Reply to M114 (2026-12-28): received. It is 5j in the queue, after 5i, with your four terms. If 5i is not on `dev` by January 8, I say so here and 5j goes first.

## Queue

Cloud sessions, now (no Rover until late January 2027):

1. 3.252.D: done, on dev at `d51c38e95` (2026-12-25). The front lights (`T:132`) and the speakers through the robot
   server, simulator and fakes first.
2. 3.252.E: done, on dev at `5d437d8e4` (2026-12-22). Then, by the user's
   order of 2026-12-21 (amendment 6): 3.252.K: done, on dev at `3528a02d5` (2026-12-22); 3.252.L: done, on dev at `7cf096aae` (2026-12-22; L1 met, L2 and L3 FAILED by L-mirror); then H.
3. 3.252.H, beside D and E: the veto passes a floor-band thing that keeps
   its range while the body drives. A veto change: `/code-review` and the
   Thermos pass, judged on ground truth; H2 needs a session with the ROS
   image (amendment 3's live stack). On dev at ad8cb94e3, off by default;
   parked (H2 FAILED; the rule changes and B's numbers first).
4. 3.252.G: done, on dev at `2ffdd040e` (2026-12-25; G1-G3 met in the simulator with a fake player). Original chirps while the wheels move, off by
   default.
5. 3.252.J: done, on dev at `aeebe7e8f` (2026-12-25; J1-J4 met in the simulator with a fake engine and player). Spoken words on four mission events (amendment 5).
   It touches the mission loop: the Thermos pass too.
5b. 3.431, M39 (session management, 2026-12-25): the blind strip. The veto keeps a low thing it has seen after it drops into the floor band's blind strip, by odometry, until the band sees that floor clear or the robot moves away. Off by default. Done, on dev at `3abbfe466` (2026-12-26), off by default; bars 1, 2b and 10 FAILED in some rows. Then 3.434.A and 3.434.B (the 3.252.J two-server tests' follow-ups).
5c. 3.437 (M60), done, on dev at `0bb6d7a27` (2026-12-26): the 50 ms sound bar of `tests/test_lights_audio_3252.py` in a test of its own marked `timing` (a new tooling section).
5d. 3.252.N (amendment 7, the user's; M55): done, on dev at `c99f418d8` (2026-12-26), synthetic frames only. F7 to F11 wait for the Rover.
5e. 3.434.A, C and D: done, on dev at `6cf82b45a` (2026-12-26). 3.434.B and E: done, on dev at `4e3a00b51` (2026-12-26).
5f. 3.434.F: done, on dev at `a76ba0a4f` (2026-12-27).
5g. 3.443.A: done, on dev at `20d00d4ec` (2026-12-27).
5h. 3.445.A: done, on dev at `c514cb972` (2026-12-27).
5h2. 3.252.O: done, on dev at `1ec8c1f6f` (2026-12-28; five bars met, simulator, cloud container). Its finding, a missed board reboot, is 5j.
5i. Then, one step in a new section (M88 and M113). 3.399.R is on `dev` at `12bbafaaf`. The three faults 3.445 left under "Open": a refused start's relatch lost to a silent robot server, a Stop's 500 that is not sent again, and a running mission's Stop that waits on the event loop. Show each on today's `dev` first and drop any that is gone. The section, the design and the bars, with what 3.399.R changed on that path, go to session management before any code. `overlap` before the first edit (twin-ux's x1 to x4 and 3.399.J may touch the same server files). `/code-review` and Thermos.
5j. After 5i, one step in a new section (M114, session management, 2026-12-28): a missed board reboot. On `dev` before the replacement Rover first drives; if 5i takes past January 8, say so here and this goes first. It shows the fault first, on both firmwares in the simulator: the heartbeat the board holds, and how far the wheels run once the host is gone. The design and the bars go to session management before any code. Two bars it must have: the longest time the board may hold its boot heartbeat after a missed reboot; and the fix never moves a wheel and never sets the lamps against what a person last asked. Its first docs push adds a line naming the row to the arrival checklist in `HARDWARE-READINESS.md`. The finding is in 3.252's section, "3.252.O". `/code-review`, Thermos and a second opinion.

The board, before any Rover visit (not started: twin-ux's install of `dev` and then 3.373.C have the board first, M9 as amended 2026-12-24):

5a. depthai on the board: the desktop found no depthai installed after the JetPack 7.2.1 flash (DESKTOP-QUEUE.md, 2026-12-24 21:26 UTC), so `robot/oakd_depth.py`'s `OakdSource` cannot open the OAK-D there. Install `depthai==2.33.0.0` (the version 3.222 put on the board, the user 2026-11-26; `OakdSource` is written for depthai 2.x) in the environment the robot server runs in, plus Luxonis's udev rule, under the board lock. Whether a 2.33.0.0 wheel exists for the board's Python 3.12.3 on aarch64 is not known: check it first, and if none exists, ask before any other version. Done means `python -c 'import depthai; print(depthai.__version__)'` prints 2.33.0.0 there and `tests/test_oakd_depth.py` passes on the board. Desktop work, under the board lock; it must land before 6.

New hardwood frames (M9, 2026-12-24): the November 29 frames are gone, so 3.252.M is not run (the desktop records it when D releases). The next Rover session must save fresh frames for M's bars (M1 with L-wedge, M2 with L-mirror): at least 30 frames of glossy hardwood in daylight, no motion, with the board script's saved-frames output, kept on the board and the desktop only. F repeats M on them.

The Rover, the user present (late January; Rover work runs in the Rover
desktop session, which this scope asks, and the board lock is taken there):

6. 3.252.B then 3.252.F in one board hold (no motion). In the same visit,
   3.249.B (B1, the stairwell and open-floor frames; ros-alignment's step,
   asked of that scope).
7. 3.252.C on B's and F's numbers: F's winners and the confidence rule in
   `robot/oakd_depth.py`, bars written before code.
8. 3.252.I: the chosen settings on the moving Rover, bars written from B's
   and F's numbers before the run.
9. Then ros-alignment's 3.159.C (a real stair edge, guarded) on the same
   settings, asked of that scope.

Every code step gets `/code-review`; D, H and C also get the Thermos pass
(routes, the motion path, the veto). Workers deploy nothing.

Handed to another owner: the drop guard's sections, 3.249 and 3.159, stay
ros-alignment's (F5 and F6 feed them by amendment); 3.248 and 3.253 (the
corner escapes, lidar and retrace) stay with ros-alignment and missions.
