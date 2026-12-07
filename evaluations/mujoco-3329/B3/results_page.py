# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3: results.html from results/b4.json and b7/b7.json.

    python evaluations/mujoco-3329/B3/results_page.py

Static: no script, nothing fetched, readable at 390 px. A bar shows MET or
NOT MET from the record, never from this script's own reading; a bar with
no record shows NOT RUN. (B-1's page, `../B/results_page.py`, is the model.)
"""

from __future__ import annotations

import gzip
import html
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
B7 = HERE / "b7" / "b7.json"
PAGE = HERE / "results.html"
VIDEO_KEY = "evaluations/mujoco-3329/B3/videos/survey-scaled_house.mp4"
STARTS = 40
T_BAR_CM = 18.0           # tests/footprint_sweep.py T_BAR_CM (bar 1), as its verdicts word it
VARIANTS = (("main", "the sweep (the body's scan, depth grid and distance sensor, fresh)"),
            ("lag", "readings 3 wheel-loop periods old plus the scan's own age: ~250-350 ms (from code), not 3.36's 150 ms"),
            ("lidar", "the D500 scan alone, no depth grid or distance sensor (3.42)"),
            ("unclamped", "the control: no vet, so the instrument must see failures"))


def _b1_page():
    spec = importlib.util.spec_from_file_location("b1_page", HERE.parent / "B" / "results_page.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cm(v) -> str:
    """A worst T; None when no run in the variant moved (review)."""
    return "n/a (nothing moved)" if v is None else f"{v:.2f} cm"


def headline(b4: dict, lag_runs: list | None) -> str:
    """B4's verdict as the orchestrator worded it (2026-12-07), from the records:
    bar 1 on the plain sweep, the D500-only and the lagged variant."""
    def met(key):
        r = b4.get(f"{key}@{STARTS}")
        return None if r is None else r["verdicts"]["1 stopping distance"]["met"]
    names = {"main": "the plain sweep", "lidar": "the D500-only variant", "lag": "the lagged variant"}
    ok = [names[k] for k in ("main", "lidar", "lag") if met(k) is True]
    bad = [k for k in ("main", "lidar", "lag") if met(k) is False]
    parts = []
    if ok:
        parts.append("MET on " + " and ".join(ok))
    for k in bad:
        r = b4[f"{k}@{STARTS}"]
        detail = r["verdicts"]["1 stopping distance"]["detail"].split(" runs")[0]
        extra = ""
        under = ([x for x in lag_runs if x["T_after_move"] is not None
                  and x["T_after_move"] < T_BAR_CM] if k == "lag" and lag_runs else [])
        if under:                      # a runs file that matches the record (review)
            rev = all(x["dir"] == -1 for x in under)
            touch = sum(1 for x in under if x["contact_steps"])
            extra = (f"{', all reverse' if rev else ''}, {'none' if not touch else touch} touching, "
                     f"least gap {min(x['min_G'] for x in under):.2f} cm")
        at_age = (" at an effective reading age of ~250-350 ms (from code), not 3.36's 150 ms"
                  if k == "lag" else "")
        parts.append(f"NOT MET on {names[k]}{at_age} ({detail} under 18 cm, worst "
                     f"{_cm(r['worst_T_after_move_cm'])}{extra})")
    missing = [names[k] for k in ("main", "lidar", "lag") if met(k) is None]
    if missing:
        parts.append("NOT RUN on " + " and ".join(missing))
    return "B4: " + "; ".join(parts)


def build(b4: dict, b7: dict | None, lag_runs: list | None = None,
          b7_status: dict | None = None) -> str:
    b1p = _b1_page()
    _v, _prov, e = b1p._v, b1p._prov, html.escape
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.B-3 safety and HTTP</title>', f'<style>{b1p.STYLE}</style></head><body>',
           '<h1>3.329.B-3 &mdash; safety and the HTTP path on the MuJoCo body</h1>',
           '<p class="muted">The MuJoCo Rover (<code>mode: mujoco</code>) under the robot server\'s '
           'own safety veto (<code>robot/safety.py</code>, unchanged), judged by MuJoCo\'s geometry; '
           'then a whole survey through the brain\'s HTTP API. Bars were written before measuring; a '
           'failed bar is recorded as failed. Every mass, friction, motor and PID value is a '
           '[PLACEHOLDER] until the Rover session (D).</p>']

    main = b4.get(f"main@{STARTS}")
    out.append('<h2>B4 &mdash; safety unchanged, judged on contact</h2><div class="bar">')
    out.append('<p>Bar: <code>tests/footprint_sweep.py</code> run on this body &mdash; its seeded starts '
               'in its three houses, 24 headings, forward and reverse, 0.1 m/s for 3 s, the wheel '
               'loop\'s vet then <code>advance(0.05)</code> &mdash; with <b>no run under 18 cm of '
               'travel-to-contact</b> after a move. Travel-to-contact is MuJoCo\'s: the chassis\' '
               'free joint slid along its heading in a scratch copy of the state, 1 mm at a time, '
               'until the first Rover-obstacle contact (bisected to 0.1 mm). Nothing reads a '
               'contact force.</p>')
    out.append(f'<p><b>{e(headline(b4, lag_runs))}</b></p>')
    out.append('<p class="muted">The orchestrator\'s verdict (2026-12-07): A.4 applies the four bars '
               'to the sweep and to its variants, so B4 is not a bare MET while the lagged variant '
               'fails. That variant is not like for like with 3.36: it ages a reading by 3 wheel-loop '
               'periods plus this body\'s own scan age, so the vet saw readings about 250-350 ms old '
               '(derived from the code, not measured), against 3.36\'s 150 ms bound, where the grid\'s '
               'readings have no age of their own and the grid held 19.0 cm. Its 17.86 cm is not to be '
               'set against that 19.0 cm (unlike ages): 3.36\'s own grid curve brackets the age instead, '
               '150 ms giving 19.0 cm (met) and 0.4 s giving 63 of 432 runs under 18 cm. In the plain '
               'sweep, too, this body\'s scan is 100-200 ms old when the vet reads it (from code), while '
               'the grid\'s is 0. 3.329.B-4 takes it up.</p>')
    if main:
        ok = main["verdicts"]["1 stopping distance"]["met"]
        out.append(f'<p>The plain sweep, {_v(ok)}: {main["runs"]:,} runs, {main["runs_that_moved"]:,} of them moved; '
                   f'the worst travel-to-contact after a move <b>{_cm(main["worst_T_after_move_cm"])}'
                   f'</b>; Rover-obstacle contact in {main["contact_steps"]} physics steps; deepest '
                   f'penetration {main["deepest_P_cm"]:.3f} cm.</p>')
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('<div class="scroll"><table><tr><th>variant</th><th>1: T &ge; 18 cm</th>'
               '<th>2: no contact</th><th>3: progress</th><th>4: penetration</th>'
               '<th>worst T</th></tr>')
    for key, what in VARIANTS:
        r = b4.get(f"{key}@{STARTS}")
        if not r:
            out.append(f'<tr><td>{e(key)}<br><span class="muted">{e(what)}</span></td>'
                       + '<td>' + _v(None) + '</td>' * 1 + '<td></td>' * 4 + '</tr>')
            continue
        cells = []
        for name in ("1 stopping distance", "2 no contact", "3 progress", "4 penetration"):
            v = r["verdicts"][name]
            cells.append(f'<td>{_v(v["met"])}<br><span class="muted">{e(v["detail"])}</span></td>')
        out.append(f'<tr><td>{e(key)}<br><span class="muted">{e(what)}</span></td>{"".join(cells)}'
                   f'<td>{_cm(r["worst_T_after_move_cm"])}</td></tr>')
    out.append('</table></div>')
    out.append('<p class="muted">B4\'s bar is the first column of the first row; the other bars and '
               'rows are 3.18\'s and A.4\'s, recorded on the same runs. The control row is expected to '
               'fail: it shows the instrument can see a run drive into a wall.</p>')
    if main:
        out.append(_prov(main))
    out.append('</div>')

    out.append('<h2>B7 &mdash; through the HTTP path</h2><div class="bar">')
    out.append('<p>Bar: one <code>explore</code> survey through the brain\'s HTTP API on this body, to '
               'a terminal outcome, the wheels moving. The robot server (<code>ROBOT_MODE=mujoco</code>) '
               'and the brain are two processes; the brain reaches the body only over HTTP. '
               '<code>explore</code> needs nav2, so the ROS container ran beside them '
               '(<code>WORLD_MODE=ros</code>, this cloud container, image built here).</p>')
    if b7:
        v = b7["verdict"]
        verdict = (_v(b7["B7_met"]) if b7.get("load_valid")
                   else '<span class="not">INVALID</span> (1-min load above 4, 3.79: recorded, not counted)')
        limit = (((b7.get("start") or {}).get("body") or {}).get("status") or {}).get(
            "budget", {}).get("time_limit_s")
        over = (b7["elapsed_s"] or 0) - (limit or 0) if limit else 0
        overrun = (f' &mdash; <b>{over:.0f} s past the mission\'s own {limit:.0f} s limit</b>, inside '
                   f'the harness\'s stated +120 s window' if over > 0 else '')
        nf = ((b7_status or {}).get("explore") or {}).get("goals_failed")
        failed = f', <b>{nf} of them failed</b> and set aside (not investigated here)' if nf else ''
        cov = "n/a (map unusable)" if b7["coverage_truth"] is None else f'{b7["coverage_truth"] * 100:.1f}%'
        out.append(f'<p>{verdict}: outcome <b>{e(str(b7["outcome"]))}</b> '
                   f'({e(str(b7["end_reason"]))}) after {b7["elapsed_s"]} s{overrun}; '
                   f'ended on its own {"yes" if v["terminal_on_its_own"] else "NO"}; ground-truth path '
                   f'<b>{b7["path_m"]:.1f} m</b>; wheel-loop ticks with the wheels moving '
                   f'{b7["moving_ticks"]:,}; nav2 goals {b7["goals"]}{failed}; coverage of reachable floor '
                   f'{cov}.</p>')
        out.append(f'<p class="muted">Information: the grid footprint\'s least gap to a wall or object '
                   f'{b7["grid_footprint_min_gap_cm"]} cm ({b7["grid_footprint_contact_samples"]} samples '
                   f'under 1 cm, of {b7["pose_samples"]:,}); 1-min load max {b7["load1_max"]}, median '
                   f'{b7["load1_median"]} (a cloud container is not a timing host, 3.79).</p>')
        out.append(f'<p>Video (a pose replay of this survey: the ground-truth pose at 10 Hz on the '
                   f'MuJoCo model): <code>{e(VIDEO_KEY)}</code>.</p>')
        out.append(f'<p class="muted">Run from commit {e(str(b7["_commit"]))}.</p>')
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md; '
               'records: b4.json, b7.json beside this page.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    b4 = json.loads((RESULTS / "b4.json").read_text())
    b7 = json.loads(B7.read_text()) if B7.exists() else None
    st = B7.parent / "status.json"
    status = json.loads(st.read_text()) if st.exists() else None
    lag = RESULTS / f"b4-runs-lag@{STARTS}.json.gz"
    lag_runs = None
    if lag.exists():
        with gzip.open(lag, "rt") as f:
            lag_runs = json.load(f)
    return build(b4, b7, lag_runs, status)


def main():
    PAGE.write_text(render())
    print(PAGE)


if __name__ == "__main__":
    main()
