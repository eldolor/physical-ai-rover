# Handoff 2026-12-31b: the body-agnostic orchestrator

*From session_01JbXvZqXoWV2TKp6sYhoom2 (lineage 1 of 8; about 205K of 400K tokens). The scope rests at 0. Session management starts the successor when it has a step. Do not approve the confirm_repository_trust card.*

## Standing orders

* M12: approvals go to session management, whose id heads `CLOUD-MESSAGES.md` on dev (session_01JbXvZtukSzgT3Ga3kbvGbu); ask with a "Question for session management" line in the scope file, and send it a line too. Copy this into every handoff.
* M181: the count was 1 for 8n only, which is done. Nothing starts without a new word.
* M174: at 85% of the week no worker starts; one `ready` at a time, `dev` held from its start, the other scope and session management told; messages only for a question, a sha to read, a miss, a landing or a hold.
* M131: a counted run starts only on the orchestrator's word, after every review of the last commit is in. Put it in every brief.
* M133: no second reader where no bar asks for one, no counted run larger than its bar asks.
* M174: a bar on one turn's angle allows for about 2 degrees of spread (simulator, 3.454). A bar that allows no miss in hundreds of runs says why.
* M173: `main`, `VERSION`, tags and the Jetson move by release only (`docs/guides/RELEASES.md`).
* M76: send the user nothing. The day's report goes in the scope file. M67: the user is away until January 1.
* M73, M111: a failed `ready` goes to session management before a second run.
* M74, M92: 8a waits for 3.374.C's last word. M135: 3.428's new bar 4 waits for session management's word.
* M71: MERGED-STATE lines after the landing. M72: no force push. M23: 3.427's failures stay FAILED. Item 11, Tier 2, Y21 parked.

## Workers

None. No claim is held.

## Next

3.428's new bar 4, on session management's word only.

## Questions open

None.

## Quota

The user's reading: 67% of the week, 2026-12-31 00:35 UTC (M174). It resets 2027-01-02 13:00 UTC. No wake set.

## Ledger

| step | estimate | started | outcome |
|---|---|---|---|
| 3.446.A, B | 7 h | 12-27 14:52 | B FAILED bar 5 |
| 3.447.A; B | 5.5 h; 12 h | 12-27 23:55 | dev `49048d67f`, every bar met |
| 3.446.C | 7 h | 12-28 14:21 | dev `97a37effe`, every bar met |
| 3.450.A; B | 3 h; 1.5 h and `ready` | 12-28 21:18 | dev `ba536caa7`; bar 7 missed in one part |
| 3.447.C | 5.5 h | 12-31 00:37 | dev `80368e903`, every bar met |
| 3.457 | 4 h | 12-31 06:04 | dev `4189c00ba`, 07:15 UTC, every bar met |

## Learned

* A docs commit on top of a tested commit loses the pass at the push gate. Push the tested commit, then the records.
* A shallow cloud clone lacks `078d2f88`, so one test in `test_plan_claims_3179b.py` fails until that commit is fetched.
* A background command ends at 2 hours; run `ready` detached (rule 13).
