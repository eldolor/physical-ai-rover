# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-4's page for the console, built from `results/b4-lag/` only.

    python evaluations/mujoco-3329/B3/b4_lag_page.py    # writes results-b4-lag.html
"""

from __future__ import annotations

import gzip
import html
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "b4-lag"
PAGE = HERE / "results-b4-lag.html"
KEY = "evaluations/mujoco-3329/B3/results-b4-lag.html"


def _mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ms(s) -> str:
    return "n/a" if s is None else f"{s * 1000:.0f} ms"


def build(rec: dict, age_runs: list, verdict: dict) -> str:
    b1p = _mod("b1_page", HERE.parent / "B" / "results_page.py")
    _v, e = b1p._v, html.escape
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>3.329.B-4 lag finding</title>', f'<style>{b1p.STYLE}</style></head><body>',
           '<h1>3.329.B-4 &mdash; the lag finding on the MuJoCo body</h1>',
           '<p class="muted">B-3\'s lagged B4 variant was NOT MET (4 of 5,760 runs under 18 cm, worst '
           '17.86 cm, all reverse). That variant aged a reading by 3 wheel-loop periods plus this '
           'body\'s own scan age. Here the age the vet saw is measured, and the 3-period sweep is '
           're-run with readings that have no age of their own (3.36\'s setup), to separate the body '
           'from the harsher setup. Bars were written before measuring; <code>robot/safety.py</code> '
           'unchanged.</p>']
    a1, s1, l1, rp = verdict.get("A1"), verdict.get("S1"), verdict.get("L1"), verdict.get("A_reproduced")
    out.append('<h2>A &mdash; the age at the vet</h2><div class="bar">')
    if a1:
        orig = a1["original_wording_confirmed"]
        out.append(f'<p>A1 (B-3\'s ~250-350 ms from code): {"CONFIRMED" if a1["confirmed"] else "<b>NOT CONFIRMED</b>"} as amended (history-full '
                   f'vets: {_ms(a1["failing_min_s"])}-{_ms(a1["failing_max_s"])}); '
                   f'{"CONFIRMED" if orig else "<b>NOT CONFIRMED</b>"} under the original wording (start-up '
                   f'vets included: {_ms(a1["failing_startup_min_s"])}-{_ms(a1["failing_all_max_s"])}, '
                   f'n={a1["failing_all_n"]}). The amendment followed a one-run instrument probe that was not '
                   f'kept. On the 4 failing runs every vet with its history full read a reading '
                   f'<b>{_ms(a1["failing_min_s"])}-{_ms(a1["failing_max_s"])}</b> old (the scan\'s own '
                   f'part {", ".join(_ms(s) for s in a1["failing_scan_part_s"])}); the start-up vets from '
                   f'{_ms(a1["failing_startup_min_s"])}. The 4 reproduce B-3\'s T within '
                   f'{rp["max_dT_cm"]} cm.</p>')
        out.append('<div class="scroll"><table><tr><th>run</th><th>T (cm)</th><th>age at the worst-T vet'
                   '</th><th>scan\'s part</th></tr>')
        for r in [x for x in age_runs if x["b3_failing"]]:
            out.append(f'<tr><td>{e(r["house"])} {r["heading"]}&deg; reverse</td><td>{r["T_after_move"]:.2f}'
                       f'</td><td>{_ms(r["age_at_worst_s"])}</td><td>{_ms(r["scan_part_at_worst_s"])}</td></tr>')
        out.append('</table></div>')
        smp = rec["age"]["sample"]
        out.append(f'<p class="muted">The 200 sampled other runs: {smp["under_18"]} under 18 cm, worst '
                   f'{smp["worst_T_after_move_cm"]:.2f} cm; age at the worst-T vet '
                   f'{_ms(smp["age_at_worst_s"]["min"])}-{_ms(smp["age_at_worst_s"]["max"])}.</p>')
    if s1:
        out.append(f'<p>S1 (<code>SENSOR_STALE_S</code> {_ms(s1["sensor_stale_s"])} admits the total age): '
                   f'{"ADMITS" if s1["admits"] else "<b>DOES NOT ADMIT</b>"} &mdash; the largest total age '
                   f'at a moving vet {_ms(s1["max_total_age_s"])}. That bound applies to the split '
                   f'simulator\'s copy, not to the scan\'s own age; the lidar driver\'s 0.3 s '
                   f'<code>STALE_S</code> bounds that.</p>')
    out.append('</div><h2>L &mdash; 3 periods, no scan age</h2><div class="bar">')
    if l1:
        r = rec["instant3@40"]
        out.append(f'<p>L1 (no run under 18 cm): {_v(l1["met"])} &mdash; {l1["under_18"]} of {l1["runs"]:,} '
                   f'runs, worst <b>{l1["worst_T_cm"]:.2f} cm</b> against the 18.0 cm bar (a thin margin); the moving '
                   f'vets read 0-150 ms (the 0, 50 and 100 ms ones start-up), so 150 ms applies to the '
                   f'history-full vets; bars 2-4 '
                   f'{"met" if all(v["met"] for k, v in r["verdicts"].items() if not k.startswith("1 ")) else "NOT all met"}. With the '
                   f'scan\'s own age (and its per-point skew across a revolution) removed, the body holds '
                   f'3.36\'s bar, by a thin margin. This does not clear the body\'s real, aged scan: it says '
                   f'B-3\'s failure needs that age on top.</p>')
    out.append('</div><h2>C &mdash; margin against age (10 starts a house, 1,440 runs a point)</h2>'
               '<div class="bar"><div class="scroll"><table><tr><th>setup</th><th>periods</th>'
               '<th>age at the worst-T vet (median)</th><th>worst T</th><th>runs under 18 cm</th>'
               '<th>touched</th></tr>')
    if not any(k.startswith("curve-") for k in rec):
        out.append('<tr><td colspan="6">C not run yet</td></tr>')
    for kind, what in (("instant", "no scan age"), ("aged", "B-3's: plus the scan's own age")):
        pts = sorted((v["lag"], v) for k, v in rec.items() if k.startswith(f"curve-{kind}-"))
        for lag, v in pts:
            med = (v.get("age_at_worst_s") or {}).get("median")
            out.append(f'<tr><td>{e(what)}</td><td>{lag}</td><td>{_ms(med)}</td>'
                       f'<td>{v["worst_T_after_move_cm"]:.2f} cm</td><td>{v["under_18"]}</td>'
                       f'<td>{v["runs_with_contact_steps"]}</td></tr>')
    out.append('</table></div></div>')
    out.append('<p class="muted">Section file: docs/plans/ros-alignment/3.329-mujoco-contact-body.md '
               '(3.329.B-4); records: results/b4-lag/ beside B-3\'s.</p></body></html>')
    return "\n".join(out) + "\n"


def render() -> str:
    lag = _mod("b3_b4_lag", HERE / "b4_lag.py")
    rec = json.loads((OUT / "b4-lag.json").read_text())
    with gzip.open(OUT / "runs-age.json.gz", "rt") as f:
        age_runs = json.load(f)
    return build(rec, age_runs, lag.judge())


def main():
    PAGE.write_text(render())
    print(PAGE)


if __name__ == "__main__":
    main()
