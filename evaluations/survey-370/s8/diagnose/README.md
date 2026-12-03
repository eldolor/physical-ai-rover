# 3.70.S8 diagnosis scripts (as run, 2026-12-02)

Scratch scripts kept for reproducibility; not imported by the product or the suite.
Run from the repo root with `PYTHONPATH=.` and the `.venv`:

    python evaluations/survey-370/s8/diagnose/trace.py houses houses.pkl          # S2's sweep, state kept
    python evaluations/survey-370/s8/diagnose/trace.py procthor procthor.pkl 200 300
    python evaluations/survey-370/s8/diagnose/classify.py houses.pkl rows.json     # every missed cell by cause
    python evaluations/survey-370/s8/diagnose/ceil.py houses.pkl                   # today / true-room / door-finder cuts
    python evaluations/survey-370/s8/diagnose/widths.py houses.pkl                 # door finder by opening width
    WALL=0.6 python evaluations/survey-370/s8/diagnose/var_doorsv.py houses.pkl   # the prototype finder, seeds fixed

The pickles (maps, seeds, poses) are not committed. Results: the section file,
"3.70.S8"; rows a room: `../diagnosis-{houses,procthor}.json`.
