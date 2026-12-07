# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C: results.html from results/*.json, and the same tables as Markdown.

    python evaluations/mujoco-3329/C/results_page.py [--md]

Static: no script, nothing fetched, readable at 390 px (the wide tables
scroll). C1's verdict is the record's, never this script's own reading; a
record that is missing shows NOT RUN. C2, C3, the shag and the corner have
no bar until E: they are tables, the predictions D's runs judge (C4).
B-1's page (`../B/results_page.py`) is the model and lends its style.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
PAGE = HERE / "results.html"
VIDEO_PREFIX = "evaluations/mujoco-3329/C/videos/"
VIDEOS = ("hardwood.mp4", "edge.mp4", "shag.mp4", "corner.mp4", "board.mp4")
FILES = {"c1": "c1.json", "c2": "c2_board.json", "c3": "c3_edges.json", "shag": "shag.json",
         "corner": "corner.json"}


def _b1_page():
    spec = importlib.util.spec_from_file_location("b1_page", HERE.parent / "B" / "results_page.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load() -> dict:
    out = {}
    for k, f in FILES.items():
        p = RESULTS / f
        out[k] = json.loads(p.read_text()) if p.exists() else None
    return out


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def f1(x, unit="", nd=1):
    return "-" if x is None else f"{x:.{nd}f}{unit}"


# -- the summaries ------------------------------------------------------------------

C1_ROWS = 24                      # 12 scenes x 2 houses (runs.py c1_jobs)


def c1_verdict(rec) -> bool | None:
    """MET only on the whole record: a partial one is NOT RUN (review)."""
    if not rec or rec.get("_rows") != C1_ROWS or len(rec["rows"]) != C1_ROWS:
        return None
    return all(r["met"] for r in rec["rows"])


def c1_table(rec) -> list:
    return [[r["scene"], r["house"], f1(r["max_displacement_m"] * 1000, "", 3),
             f1(r["max_penetration_m"] * 1000, "", 3), "met" if r["met"] else "NOT MET"] for r in rec["rows"]]


C1_HEAD = ["scene", "house", "largest move (mm)", "deepest pair (mm)", "C1"]


def c2_table(rec) -> list:
    out = []
    for v in sorted({r["speed_m_s"] for r in rec["rows"]}):
        rs = [r for r in rec["rows"] if r["speed_m_s"] == v]
        resp = {}
        for r in rs:
            resp[r["response"]] = resp.get(r["response"], 0) + 1
        out.append([f"{v:.1f}", str(len(rs)), ", ".join(f"{k} {n}" for k, n in sorted(resp.items())),
                    f1(med(r["board_tilt_max_deg"] for r in rs)),
                    f1(med(r["board_travel_m"] * 100 for r in rs)),
                    f1(med(r["deck_corner_rise_max_m"] * 1000 for r in rs)),
                    f1(med(r["deck_corner_over_plate_at_deepest_m"] * 1000 for r in rs
                           if r["deck_corner_over_plate_at_deepest_m"] is not None)),
                    f1(max(r["deck_corner_over_plate_max_m"] for r in rs) * 1000),
                    f"{sum(r['scan_saw_board'] for r in rs)}/{len(rs)}",
                    f1(med(r["wheel_travel_m"] for r in rs), "", 2) + " / " + f1(med(r["body_travel_m"] for r in rs), "", 2),
                    f1(med(r["rover_pitch_max_deg"] for r in rs)),
                    f"{sum(r['stalled'] for r in rs)}/{len(rs)}",
                    f"{sum(r['board_met_house'] for r in rs)}/{len(rs)}"])
    return out


C2_HEAD = ["m/s", "runs", "response", "tilt deg", "travel cm", "corner rise mm",
           "corner over plate at deepest mm", "most over plate mm", "scan saw it", "wheel / body m",
           "Rover pitch deg", "stalled", "met the house"]

def edge_order(rows) -> list:
    """The record's own (edge, height) pairs: hard, soft, shag, each by height."""
    rank = {"hard": 0, "soft": 1, "shag": 2}
    return sorted({(r["edge"], r["height_m"]) for r in rows}, key=lambda k: (rank.get(k[0], 9), k[1]))


def c3_cell(rs) -> str:
    """crossed n/N, median time held, the largest pitch."""
    if not rs:
        return "-"
    c = sum(r["outcome"] == "crossed" for r in rs)
    return (f"{c}/{len(rs)} · {f1(med(r['held_s'] for r in rs))} s · "
            f"{f1(max(r['pitch_max_deg'] for r in rs))}°" + (" · stuck " + str(sum(r["stuck"] for r in rs))
                                                              if any(r["stuck"] for r in rs) else ""))


def c3_table(rec) -> list:
    rows = rec["rows"]
    speeds = sorted({r["speed_m_s"] for r in rows})
    out = []
    for kind, h in edge_order(rows):
        for ang in sorted({r["angle_deg"] for r in rows}):
            line = [kind, f"{h * 1000:.0f}", str(ang)]
            for v in speeds:
                line.append(c3_cell([r for r in rows if r["edge"] == kind and abs(r["height_m"] - h) < 1e-9
                                     and r["angle_deg"] == ang and r["speed_m_s"] == v]))
            out.append(line)
    return out


def c3_head(rec) -> list:
    return ["edge", "mm", "deg"] + [f"{v:g} m/s" for v in sorted({r["speed_m_s"] for r in rec["rows"]})]


def shag_table(rec) -> list:
    out = []
    rows = rec["rows"]
    keys = []
    for r in rows:
        k = (r["floor"], r["test"], r["angle_deg"], r["speed_m_s"])
        if k not in keys:
            keys.append(k)
    for floor, test, a, w in keys:
        rs = [r for r in rows if (r["floor"], r["test"], r["angle_deg"], r["speed_m_s"]) == (floor, test, a, w)]
        if test == "straight":
            what = f"1 m straight at {w:g} m/s"
            res = (f"slip {f1(med(r['slip'] for r in rs), '', 3)}; rest height "
                   f"{f1(med(r['z_rest_m'] * 1000 for r in rs))} mm; stuck {sum(bool(r['stuck']) for r in rs)}")
        else:
            what = f"pivot {a} deg, wheels {w:g} m/s"
            res = (f"turned {f1(med(r['turned_deg'] for r in rs))} deg as the encoders said "
                   f"{f1(med(r['encoders_said_deg'] for r in rs))} (ratio {f1(med(r['turn_ratio'] for r in rs), '', 3)})")
        out.append([floor, what, f"{sum(r['completed'] for r in rs)}/{len(rs)}", res,
                    f1(max(r["pitch_max_deg"] for r in rs))])
    return out


SHAG_HEAD = ["floor", "run", "completed", "median result", "pitch max deg"]


def corner_table(rec) -> list:
    out = []
    for v in sorted({r["speed_m_s"] for r in rec["rows"]}):
        rs = [r for r in rec["rows"] if r["speed_m_s"] == v]
        n = len(rs)
        touched = sorted(set().union(*[set(r["rover_on_step"]) for r in rs]))
        out.append([f"{v:g}", str(n), f"{sum(r['touched_step'] for r in rs)}/{n} ({', '.join(touched) or 'none'})",
                    f"{sum(r['touched_wall'] for r in rs)}/{n}", f"{sum(r['stalled_at_step'] for r in rs)}/{n}",
                    f1(med(r["push_slip"] for r in rs), "", 3), f1(max(r["pitch_max_deg"] for r in rs)),
                    f1(max(r["climb_max_m"] for r in rs) * 1000),
                    f1(med(r["astern_m"] for r in rs), "", 3) + f" of {rs[0]['astern_commanded_m']:.2f}",
                    str(max(r["scan_step_rays_max"] for r in rs)),
                    f1(med(r["scan_wall_min_range_m"] for r in rs), "", 3)])
    return out


CORNER_HEAD = ["m/s", "runs", "touched the step (by)", "touched the wall", "stalled at the step",
               "slip pushing", "pitch max deg", "climb mm", "astern m", "scan rays on step", "wall range m"]


def prov_line(rec) -> str:
    return (f"commit {rec['_commit']}, seed {rec['_seed']}, friction {rec['_friction']}, "
            f"MuJoCo {rec['_env']['mujoco']}, {rec['_rows']} rows")


# -- the page -------------------------------------------------------------------------

def _table(head, rows) -> str:
    e = html.escape
    return ('<div class="scroll"><table><tr>' + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
            + "".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in r) + "</tr>" for r in rows)
            + "</table></div>")


def build(recs: dict) -> str:
    b1 = _b1_page()
    e, _v = html.escape, b1._v
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.C scenes</title>', f'<style>{b1.STYLE}</style></head><body>',
           '<h1>3.329.C &mdash; the scenes on the MuJoCo body</h1>',
           '<p class="muted">Hardwood, mat, rug and tile edges, shag, a corner and the balance board, '
           'laid into scaled_house and home_first_floor by 3.263\'s seeded rule, the Rover driven at the '
           'board\'s wheel-command level (its speed PID in the loop, no safety veto: these are physics '
           'predictions). Every scene value is a [PLACEHOLDER] until the Rover session (D); the tables '
           'below are the predictions D\'s runs judge (C4), committed before it. Only C1 has a bar.</p>']
    c1 = recs.get("c1")
    out.append('<h2>C1 &mdash; sane at rest</h2><div class="bar">')
    out.append('<p>Bar: each scene, the Rover parked 1 m off for 60 s: nothing moves more than 1 mm, '
               'no interpenetration over 2 mm.</p>')
    out.append(f'<p><b>C1: {_v(c1_verdict(c1))}</b></p>')
    if c1:
        out.append(_table(C1_HEAD, c1_table(c1)))
        out.append(f'<p class="muted">{e(prov_line(c1))}.</p>')
    out.append('</div>')
    sections = (("c2", "C2 &mdash; the balance board responds", C2_HEAD, c2_table,
                 'Pushed square at 0.1, 0.2, 0.3 m/s, five runs each, the Rover\'s front 0.32 m short of '
                 'the deck. Rocks: the board tilts 2&deg;; slides: it travels 10 mm; neither: a wall. '
                 '"Over plate" is the highest deck corner above the top plate\'s top (negative: below '
                 'it). The scan column is the truth about the sensor (each ray\'s geom id).'),
                ("c3", "C3 &mdash; the edges respond", None, c3_table,
                 'Each cell: crossed of runs (the chassis centre 0.20 m past the edge within its nominal '
                 'time plus 10 s), the median time held (seconds under half the commanded speed after '
                 'first touching the edge), the largest pitch. hard = a tile or mat lip, soft = a rug '
                 'edge (rests 0.3 of its height deep), shag = the 20 mm pile\'s edge. Angle: the edge\'s '
                 'normal off the heading.'),
                ("shag", "The shag (and hardwood as its control)", SHAG_HEAD, shag_table,
                 'D5\'s straight runs and D2\'s pivots, five each; a pivot stops when the encoders say '
                 'the angle at the nominal track. Slip: 1 &minus; body travel / rim travel. Hardwood\'s '
                 'rows are unpredicted for C4 (D early measured them on 12-06).'),
                ("corner", "The corner (3.248's S5)", CORNER_HEAD, corner_table,
                 'A 0.10 m step ahead (under the 0.12 m scan plane) and a wall 3 cm alongside; driven '
                 'square, pushed 4 s past the first touch, then 0.1 m/s astern for 3 s.'))
    for key, title, head, fn, note in sections:
        rec = recs.get(key)
        out.append(f'<h2>{title}</h2><div class="bar"><p>{note}</p>')
        if rec:
            out.append(_table(head or c3_head(rec), fn(rec)))
            out.append(f'<p class="muted">{e(prov_line(rec))}.</p>')
        else:
            out.append('<p>' + _v(None) + '</p>')
        out.append('</div>')
    out.append('<h2>Videos</h2><div class="bar"><p>One a scene type, in the folder '
               f'<code>{e(VIDEO_PREFIX)}</code>: ' + ", ".join(f"<code>{v}</code>" for v in VIDEOS) + '.</p></div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md; '
               'records: c1.json, c2_board.json, c3_edges.json, shag.json, corner.json beside this page; '
               'scene values: sim/mujoco_body/scenes/scenes.yaml.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    return build(load())


def markdown() -> str:
    recs = load()
    out = []

    def md(head, rows):
        out.append("| " + " | ".join(head) + " |")
        out.append("|" + "---|" * len(head))
        out.extend("| " + " | ".join(str(c) for c in r) + " |" for r in rows)
        out.append("")
    for key, head, fn in (("c1", C1_HEAD, c1_table), ("c2", C2_HEAD, c2_table), ("c3", None, c3_table),
                          ("shag", SHAG_HEAD, shag_table), ("corner", CORNER_HEAD, corner_table)):
        rec = recs[key]
        if rec:
            out.append(f"**{key}** ({prov_line(rec)})")
            out.append("")
            md(head or c3_head(rec), fn(rec))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", action="store_true")
    a = ap.parse_args()
    if a.md:
        print(markdown())
        return
    PAGE.write_text(render())
    print(PAGE)


if __name__ == "__main__":
    main()
