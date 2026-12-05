# 3.332.R1 Round 1: the simulator engine re-evaluation, results

*SKELETON. Nothing has run yet; every judgement below is `[TO BE WRITTEN]`
by the orchestrator or an Opus session after the records exist (not by the
builders). Plan: [`3.332-engine-reeval.md`](../../../docs/plans/ros-alignment/3.332-engine-reeval.md)
(the frozen bars). Raw numbers: [`results/`](results/). Table page:
[`results.html`](results.html), built by `harness/results_page.py`. Stills:
[`frames/`](frames/). Videos (not committed): the recordings bucket,
`evaluations/engine-reeval-3332/R1/videos/<engine>/`, listed in
[`videos.md`](videos.md) and in the Lab console's Evaluations tab.*

**The answer.** `[TO BE WRITTEN]` Which engines survive round 1 under the
decision rule, and what goes to round 2.

## 1. The concepts

`[TO BE WRITTEN]` The same concepts section as `results.html` (what is being
decided, the same world in every engine, P and the pivot narrowing, gate /
J / R / score, the three phases, the timed numbers), in the writer's words.

## 2. Each bar, by engine

One subsection per bar group, in `results.html`'s order, each with the
numbers from the records and one line of reading:

| Group | Bars | Where the numbers are |
|---|---|---|
| P | the pivot narrowing | `results/<engine>/pivot*.json` |
| H0-H10 | the scenes' J and R bars | `results/<engine>/H*.json` |
| H11, E4 | speed with every sensor on (timed, step 3.340.B) | `results/timed/` |
| G, E7 | the glare room and its primitives | `results/<engine>/G*.json`, `e7*.json` |
| E1, E1b, E2, E3, E5, E6, E8 | the sensors, view, bump signals, recovery, faults, battery | `results/<engine>/e*.json` |
| H12 | stable and repeatable | `results/<engine>/h12*.json`, `hash*.json` |

`[TO BE WRITTEN]` per group.

## 3. Every failure has an answer (the user's rule, 2026-12-04)

A round is not done until each failed bar and each suspected harness
artefact has a named follow-up step or a written reason for no action. The
machine-readable form is `follow-ups.json` (read by `results_page.py`, which
lists any failure without one at the top of the page).

| Engine | Bar or artefact | Answer (a new Steps row, or a written reason) |
|---|---|---|
| `[TO BE WRITTEN]` | | |

## 4. The verdict

`[TO BE WRITTEN]` By the decision rule (3.332, "Decision rule"): who is out
and why; who goes to R2; E4's numbers (timed, one engine at a time; Chrono's
is "not comparable: desktop" unless an amendment says otherwise); the J bars
missed only outside P, with the value that would meet each.

## 5. Videos and stills

See [`videos.md`](videos.md) (key, size, sha256, commit).
