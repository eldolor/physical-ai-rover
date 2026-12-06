# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-1: results.html from results/bars.json and results/drive.json.

    python evaluations/mujoco-3329/B/results_page.py

Static: no script, nothing fetched, readable at 390 px. A bar shows MET or
NOT MET from the record, never from this script's own reading; a bar with
no record shows NOT RUN.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
PAGE = HERE / "results.html"
VIDEO_KEY = "evaluations/mujoco-3329/B/videos/drive-scaled_house.mp4"

STYLE = """
body{font:15px/1.45 system-ui,sans-serif;margin:0;padding:16px;background:#fafaf7;color:#1d1d1b}
h1{font-size:20px;margin:0 0 4px}h2{font-size:17px;margin:22px 0 6px}
p{margin:6px 0}.muted{color:#5d5d58}
.bar{border:1px solid #d6d5cf;border-radius:8px;padding:10px 12px;margin:8px 0;background:#fff}
.met{color:#0b6b2f;font-weight:700}.not{color:#a3201b;font-weight:700}.nr{color:#6b5a0b;font-weight:700}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #e4e3dd;padding:3px 4px;text-align:right}
th:first-child,td:first-child{text-align:left}.scroll{overflow-x:auto}
code{font-size:13px;background:#efeee9;padding:0 3px;border-radius:3px;word-break:break-all}
"""


def _v(ok):
    if ok is None:
        return '<span class="nr">NOT RUN</span>'
    return '<span class="met">MET</span>' if ok else '<span class="not">NOT MET</span>'


def _prov(rec: dict) -> str:
    env = rec.get("_env", {})
    return (f'<p class="muted">Run from commit {html.escape(str(rec.get("_commit", "?")))}, MuJoCo '
            f'{html.escape(str(env.get("mujoco", "?")))}.</p>')


def build(bars: dict, drive: dict | None) -> str:
    e = html.escape
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.B-1 First sight</title>', f'<style>{STYLE}</style></head><body>',
           '<h1>3.329.B-1 &mdash; first sight: the Rover in MuJoCo</h1>',
           '<p class="muted">The CAD Rover as a MuJoCo body (<code>sim/mujoco_body/</code>), '
           'a library not yet wired to the robot server (that is B-2). Bars were written '
           'before measuring; a failed bar is recorded as failed. Every mass, spring, '
           'friction and motor value is a [PLACEHOLDER] until the Rover session (D).</p>']

    out.append('<h2>V1 &mdash; the scripted drive</h2><div class="bar">')
    if drive:
        s = drive["summary"]
        out.append(f'<p>Video: <code>{e(VIDEO_KEY)}</code> (this folder\'s <code>videos/</code>).</p>')
        out.append(f'<p>Open loop through scaled_house (living room &rarr; hallway &rarr; study &rarr; '
                   f'about &rarr; hallway &rarr; kitchen): a fixed list of wheel setpoints, '
                   f'{s["sim_s"]:.1f} s of sim time, {s["path_m"]:.2f} m driven. Frames with a '
                   f'Rover-obstacle contact: <b>{s["frames_with_contact"]}</b>; deepest penetration of any '
                   f'pair {s["max_penetration_m"] * 1000:.2f} mm. Ended '
                   f'{s["end_error_m"] * 100:.1f} cm from the planned cell, '
                   f'{"in the kitchen" if s["ended_in_kitchen"] else "NOT in the kitchen"}.</p>')
        pf = s["pivot_fit"]
        out.append(f'<p class="muted">Each pivot\'s length was scripted from two calibration pivots '
                   f'before the drive, from rest and through the stop (the body turned '
                   f'{pf["deg_per_s"]:.1f}&deg;/s with its wheels at {pf["wheel_rad_s"]:g} rad/s, '
                   f'{pf["deg_offset"]:+.1f}&deg; for the spin-up and coast); nothing read the pose '
                   f'during the drive.</p>')
        out.append(_prov(drive))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    s1 = bars.get("s1")
    out.append('<h2>S1 &mdash; at rest</h2><div class="bar">')
    out.append('<p>Bar: parked 60 s, nothing moves more than 1 mm, no interpenetration over 2 mm.</p>')
    if s1:
        out.append(f'<p>{_v(s1["met"])}: largest displacement of any body '
                   f'{s1["max_displacement_m"] * 1000:.6f} mm; deepest interpenetration '
                   f'{s1["max_penetration_m"] * 1000:.3f} mm.</p>')
        out.append(_prov(s1))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    b2 = bars.get("b2")
    out.append('<h2>B2 &mdash; physics reduces to kinematics (amendment 7)</h2><div class="bar">')
    out.append('<p>Bar: <code>track_scrub</code> fitted once on a calibration pivot not among the 50, '
               'at friction high and no edge, then frozen; scrub &ge; 1.0 (above 3 is a finding); '
               '50 seeded open-loop sequences end within 2 cm and 2&deg; of a reference that '
               'integrates the true wheel angles.</p>')
    if b2:
        c = b2["calibration"]
        out.append(f'<p>{_v(b2["met"])}: {b2["within"]} of {b2["of"]} within the bar. Worst '
                   f'{b2["worst_pos_err_m"] * 100:.1f} cm and {b2["worst_yaw_err_deg"]:.1f}&deg;; median '
                   f'{b2["median_pos_err_m"] * 100:.1f} cm and {b2["median_yaw_err_deg"]:.1f}&deg;.</p>')
        out.append(f'<p>Friction {b2["friction"]}. Calibration pivot at {c["wheel_rad_s"]} rad/s: '
                   f'the body turned {c["true_yaw_deg"]:.1f}&deg; while its wheels at the nominal track '
                   f'said {c["nominal_track_yaw_deg"]:.1f}&deg;: <b>track_scrub {b2["track_scrub"]:.3f}</b>'
                   + (' &mdash; <b>above 3: a finding</b>' if b2["scrub_finding"] else '') + '.</p>')
        bk = b2.get("by_kind", {})
        if bk:
            wp, np_ = bk["with_pivots"], bk["without_pivots"]
            fr = b2["arc_radii_m"]["failing"]
            out.append(f'<p>Where it fails: sequences with a pivot {wp["within"]} of {wp["of"]} within; '
                       f'without one {np_["within"]} of {np_["of"]}. One scrub value does not cover pivots '
                       f'and arcs both: a finding about skid steer on this body, for E against D2. Arc radii '
                       f'in failing sequences: {", ".join(f"{x:.2f}" for x in fr[:12])}'
                       f'{" ..." if len(fr) > 12 else ""} m.</p>')
        out.append(f'<p class="muted">For information, against MockRobot\'s kinematic end pose '
                   f'(the bar as first written): median {b2["mock_median_pos_err_m"] * 100:.1f} cm and '
                   f'{b2["mock_median_yaw_err_deg"]:.1f}&deg;.</p>')
        out.append('<div class="scroll"><table><tr><th>seed</th><th>piv/arc/str</th><th>cm</th>'
                   '<th>deg</th><th>Mock cm</th><th>Mock deg</th></tr>')
        for r in b2["sequences"]:
            k = r["kinds"]
            bad = r["pos_err_m"] > 0.02 or r["yaw_err_deg"] > 2.0
            st = ' style="color:#a3201b"' if bad else ''
            out.append(f'<tr{st}><td>{r["seed"]}</td><td>{k["pivot"]}/{k["arc"]}/{k["straight"]}</td>'
                       f'<td>{r["pos_err_m"] * 100:.1f}</td><td>{r["yaw_err_deg"]:.1f}</td>'
                       f'<td>{r["mock_pos_err_m"] * 100:.0f}</td><td>{r["mock_yaw_err_deg"]:.0f}</td></tr>')
        out.append('</table></div>')
        out.append(_prov(b2))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    b5 = bars.get("b5")
    out.append('<h2>B5 &mdash; deterministic</h2><div class="bar">')
    out.append('<p>Bar: the same seed gives the same trajectory to the bit, 10 of 10.</p>')
    if b5:
        out.append(f'<p>{_v(b5["met"])}: {b5["same"]} of {b5["runs"]} runs gave the same SHA-256 of the '
                   f'full physics state every board loop (<code>{e(b5["digest"][:16])}&hellip;</code>).</p>')
        out.append(_prov(b5))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md; '
               'records: bars.json, drive.json beside this page. B2\'s red rows are outside the bar.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    bars = json.loads((RESULTS / "bars.json").read_text())
    dp = RESULTS / "drive.json"
    drive = json.loads(dp.read_text()) if dp.exists() else None
    return build(bars, drive)


def main():
    PAGE.write_text(render())
    print(PAGE)


if __name__ == "__main__":
    main()
