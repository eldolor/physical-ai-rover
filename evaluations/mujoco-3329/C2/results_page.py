# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C2: results.html from results/*.json (C's page is the model and
lends its tables and style).

    python evaluations/mujoco-3329/C2/results_page.py

Static: no script, nothing fetched, readable at 390 px. R1 and R2's verdicts
are the records', never this script's own reading; a missing record shows
NOT RUN. The two board tables have no bar until E: they are predictions D6
judges (C4, amendment 8 (2)).
"""

from __future__ import annotations

import html
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
PAGE = HERE / "results.html"
FILES = {"r1": "r1_rest.json", "rocked": "c2_board_rocked.json", "rug": "c2_board_rug.json"}


def _c_page():
    spec = importlib.util.spec_from_file_location("c_page_for_c2", HERE.parent / "C" / "results_page.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load() -> dict:
    out = {}
    for k, f in FILES.items():
        p = RESULTS / f
        out[k] = json.loads(p.read_text()) if p.exists() else None
    return out


R1_HEAD = ["scene", "house (preferred)", "largest move mm", "deepest pair mm", "met"]


def r1_table(rec) -> list:
    return [[r["scene"], f'{r["house"]} ({r["preferred_house"]})', f'{r["max_displacement_m"] * 1000:.3f}',
             f'{r["max_penetration_m"] * 1000:.2f}', "yes" if r["met"] else "no"] for r in rec["rows"]]


def r1_not_run(rec) -> list:
    """(scene, house) pairs R1's bar names (each scene in both houses) that
    no run took: a placement that fell back to the other house."""
    ran = {(r["scene"], r["house"]) for r in rec["rows"]}
    want = {(r["scene"], r["preferred_house"]) for r in rec["rows"]}
    return sorted(want - ran)


def build(recs: dict) -> str:
    C = _c_page()
    b1 = C._b1_page()
    e, _v = html.escape, b1._v
    r1, rocked, rug = recs.get("r1"), recs.get("rocked"), recs.get("rug")
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.C2 board additions</title>', f'<style>{b1.STYLE}</style></head><body>',
           '<h1>3.329.C2 &mdash; the balance board rocked back, and on the rug</h1>',
           '<p class="muted">Two conditions the attended Rover session (D6) may run that C2 did not '
           'predict: the board starting rocked back (its far end on the floor, the near end raised over '
           'the top plate, as in the 12-02 photo) and the board on the rug. Run exactly as C2 was: the '
           'Rover at the board\'s wheel-command level, friction 1.0, no safety veto. Every scene value is '
           'a [PLACEHOLDER] until D; the rocked board\'s rocker (radius 62.5 mm, width 0.10 m) is '
           'invented from the photo and named so.</p>']
    out.append('<h2>R1 &mdash; sane at rest</h2><div class="bar"><p>Bar (C1\'s): each new scene, the '
               'Rover parked 1 m back for 60 s: nothing moves more than 1 mm, no pair deeper than 2 mm '
               '(the rug\'s own pairs left out: their sink is the calibrated layer).</p>')
    out.append(f'<p><b>R1: {_v(r1["_r1_met"] if r1 else None)}</b> on the runs that ran.</p>')
    if r1:
        for scene, house in r1_not_run(r1):
            out.append(f'<p><b>{e(scene)} in {e(house)}: {_v(None)}</b> (that house admitted no '
                       f'placement; the run took the other house, so R1 is not met there, not re-scoped).</p>')
    if r1:
        out.append(C._table(R1_HEAD, r1_table(r1)) + f'<p class="muted">{e(C.prov_line(r1))}.</p>')
    out.append('</div>')
    out.append('<h2>R2 &mdash; the rocked start is what was built</h2><div class="bar"><p>Bar: every '
               'rocked run starts within 1.0&deg; of the computed tilt and with the raised end\'s '
               'underside over the top plate.</p>')
    q = rocked["_r2"] if rocked else None
    out.append(f'<p><b>R2: {_v(q["met"] if q else None)}</b></p>')
    if q:
        out.append(f'<p>Computed tilt {q["computed_tilt_deg"]:.2f}&deg;; worst start error '
                   f'{q["worst_tilt_error_deg"]:.2f}&deg;; least underside over the plate '
                   f'{q["least_near_underside_over_plate_at_start_m"] * 1000:.1f} mm.</p>')
    out.append('</div>')
    note = ('Pushed square at 0.1, 0.2, 0.3 m/s, five runs each, the Rover\'s front 0.32 m short of the '
            'deck\'s near end. Rocks: the board tilts 2&deg; from its start; slides: it travels 10 mm; '
            'neither: a wall. "Over plate" is the highest deck corner above the top plate\'s top.')
    for rec, title in ((rocked, "(1) The board rocked back"), (rug, "(2) The board on the rug")):
        out.append(f'<h2>{title}</h2><div class="bar"><p>{note}</p>')
        if rec:
            out.append(C._table(C.C2_HEAD, C.c2_table(rec)) + f'<p class="muted">{e(C.prov_line(rec))}.</p>')
        else:
            out.append('<p>' + _v(None) + '</p>')
        out.append('</div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md '
               '(3.329.C2); records: ' + ", ".join(FILES.values()) + ' beside this page; scene values: '
               'sim/mujoco_body/scenes/scenes.yaml.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    return build(load())


if __name__ == "__main__":
    PAGE.write_text(render())
    print("->", PAGE)
