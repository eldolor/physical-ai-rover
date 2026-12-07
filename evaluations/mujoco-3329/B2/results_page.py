# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-2: results.html from results/bars.json and results/v2.json.

    python evaluations/mujoco-3329/B2/results_page.py

Static: no script, nothing fetched, readable at 390 px. A bar shows MET or
NOT MET from the record, never from this script's own reading; a bar with
no record shows NOT RUN. (B-1's page, `../B/results_page.py`, is the model.)
"""

from __future__ import annotations

import html
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
PAGE = HERE / "results.html"
VIDEO_KEY = "evaluations/mujoco-3329/B2/videos/wander-scaled_house.mp4"
SHOTS_KEY = "evaluations/mujoco-3329/B2/screenshots/"


def _b1_page():
    spec = importlib.util.spec_from_file_location("b1_page", HERE.parent / "B" / "results_page.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build(bars: dict, v2: dict | None) -> str:
    b1p = _b1_page()
    _v, _prov, e = b1p._v, b1p._prov, html.escape
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.B-2 mode: mujoco</title>', f'<style>{b1p.STYLE}</style></head><body>',
           '<h1>3.329.B-2 &mdash; <code>mode: mujoco</code> behind the factory</h1>',
           '<p class="muted">The MuJoCo Rover as a robot backend (<code>MujocoRobot</code>, '
           '<code>sim/mujoco_body/robot.py</code>), in process, stepped by the robot server\'s '
           'wheel loop: the D500 cast every 1 ms step and binned by the car\'s own driver code, '
           'the depth grid by ray, the encoders and odometers, the IMU. Bars were written before '
           'measuring; a failed bar is recorded as failed. Every mass, friction, motor and PID '
           'value is a [PLACEHOLDER] until the Rover session (D).</p>']

    out.append('<h2>V2 &mdash; the twin\'s D-pad drives it</h2><div class="bar">')
    if v2:
        s = {x["step"]: x for x in v2["steps"]}
        w = s["forward_to_wall"]
        out.append(f'<p>{_v(v2["met"])}: a robot server with <code>ROBOT_MODE=mujoco</code> in '
                   f'{e(v2["house"])}, the twin in Chromium at 390 px. Forward held 2 s: the body '
                   f'moved <b>{v2["forward_moved_m"]:.2f} m</b>. Left held 2 s: it turned '
                   f'<b>{v2["left_turned_deg"]:.1f}&deg;</b> while its encoders at the nominal track '
                   f'said {v2["left_encoder_turned_deg"]:.1f}&deg; (B-1\'s scrub). Forward held toward a '
                   f'wall: {"stopped while still held" if w["stopped_while_held"] else "NOT stopped"} '
                   f'after {w["held_s"]:.1f} s, by <code>{e(str(v2["wall_stop_reason"]))}</code> '
                   f'(<code>robot/safety.py</code>\'s veto, on the D-pad\'s own path).</p>')
        out.append(f'<p class="muted">Screenshots (390 px, device scale 2) beside this page in '
                   f'<code>{e(SHOTS_KEY)}</code>: after the forward hold, and at the wall.</p>')
        out.append(_prov(v2))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    b1 = bars.get("b1")
    out.append('<h2>B1 &mdash; the contract</h2><div class="bar">')
    out.append('<p>Bar: <code>tests/test_robot_contract.py</code> passes against the MuJoCo body; '
               'the import checks pass (nothing in brain/ or control/ imports it; only the factory '
               'names it).</p>')
    if b1:
        out.append(f'<p>{_v(b1["met"])}: {b1["contract_passed"]} of {b1["contract_tests"]} contract '
                   f'tests passed, {len(b1["contract_skipped"])} skipped (nothing to close), '
                   f'{len(b1["contract_not_met"])} failed; import checks '
                   f'{"passed" if b1["import_checks_passed"] else "FAILED"}.</p><ul>')
        for k in b1["contract_not_met"]:
            out.append(f'<li><code>{e(k.split("::")[-1])}</code></li>')
        out.append('</ul><p>Why, measured: the board\'s speed PID (gains [PLACEHOLDER], not the '
                   'firmware\'s) winds up during a pivot and keeps the wheels turning for over a second '
                   'after the setpoint goes to zero, so a 90&deg; turn reads 120&deg; once the body '
                   'stops; and the two 0.1 mm odometers\' mean wobbles 1.9 mm over a pivot, where the '
                   'contract asks for exactly zero path.</p>')
        out.append(_prov(b1))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    b3 = bars.get("b3")
    out.append('<h2>B3 &mdash; the same house</h2><div class="bar">')
    out.append('<p>Bar: 50 seeded poses in each of four houses, walls only; the MuJoCo scan and the '
               'grid\'s agree within 2 cm on at least 95% of beams, in each house.</p>')
    if b3:
        out.append(f'<p>{_v(b3["met"])}.</p><div class="scroll"><table><tr><th>house</th>'
                   '<th>beams within 2 cm</th><th>worst pose</th><th>raw points vs exact ray</th></tr>')
        for h, r in b3["houses"].items():
            st = '' if r["met"] else ' style="color:#a3201b"'
            out.append(f'<tr{st}><td>{e(h)}</td><td>{r["share"] * 100:.1f}%</td>'
                       f'<td>{r["min_pose_share"] * 100:.1f}%</td>'
                       f'<td>{r["information_raw_points_vs_exact_ray_share"] * 100:.2f}%</td></tr>')
        out.append('</table></div><p>Where it fails: the geometry agrees (each raw D500 point against '
                   'the grid\'s exact ray at its own bearing, the last column, information only); the '
                   'published scan is 450 points at 0.8&deg; binned to 360 one-degree beams, nearest '
                   'point within &plusmn;0.5&deg;, as the car\'s driver bins them, and on an oblique wall '
                   'far away half a degree is more than 2 cm. The grid\'s march adds up to 1.5 cm.</p>')
        out.append(_prov(b3))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')

    b6 = bars.get("b6")
    out.append('<h2>B6 &mdash; fast enough</h2><div class="bar">')
    out.append('<p>Bar: real-time factor at least 2 for one body in scaled_house, every sensor at its '
               'rate, through the wheel loop (a 600 s survey in 300 s or less).</p>')
    if b6:
        info = b6["information_physics_and_sensors_only"]
        out.append(f'<p>{_v(b6["met"])}: <b>RTF {b6["rtf"]:.1f}</b> &mdash; {b6["sim_s"]:.0f} s of sim '
                   f'time in {b6["wall_s"]:.1f} s, on {b6["_env"].get("cpus", "?")} cores (this cloud '
                   f'container; the desktop\'s is owed). A 50 ms tick took {b6["tick_ms_p50"]:.1f} ms '
                   f'(median), {b6["tick_ms_p99"]:.1f} ms (p99). The wander drove {b6["path_m"]:.1f} m; '
                   f'the veto stopped it {b6["vet_stops"]} times.</p>')
        out.append(f'<p class="muted">Information: the body standing with its sensors cast every step, '
                   f'no vet and no brain reads, RTF {info["rtf"]:.1f}.</p>')
        out.append(f'<p>Video (the first 60 s of this wander, rendered): <code>{e(VIDEO_KEY)}</code>.</p>')
        out.append(_prov(b6))
    else:
        out.append('<p>' + _v(None) + '</p>')
    out.append('</div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md; '
               'records: bars.json, v2.json beside this page.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    bars = json.loads((RESULTS / "bars.json").read_text())
    vp = RESULTS / "v2.json"
    v2 = json.loads(vp.read_text()) if vp.exists() else None
    return build(bars, v2)


def main():
    PAGE.write_text(render())
    print(PAGE)


if __name__ == "__main__":
    main()
