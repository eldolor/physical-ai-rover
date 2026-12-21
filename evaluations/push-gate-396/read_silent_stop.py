# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.D: what the traces of the standing-command test show, per run: metres
in the 0.4 s setup window, the advances in it, and the time the wheel loop let
go by without giving it to the body (gap between advances less the next dt).
`python evaluations/push-gate-396/read_silent_stop.py OUT`"""
import json
import os
import sys

SPEED, CELL = 0.30, 0.30
for arm in ("idle", "load4"):
    path = os.path.join(sys.argv[1], f"{arm}.jsonl")
    if not os.path.exists(path):
        continue
    rows = []
    for line in open(path):
        d = json.loads(line)
        pose, adv = d["pose"], d["advance"]
        # The window is the one pair of reads 0.4 s apart.
        k = next(i for i in range(1, len(pose)) if pose[i][0] - pose[i - 1][0] >= 0.39)
        (t0, x0, y0), (t1, x1, y1) = pose[k - 1], pose[k]
        moved = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 * CELL
        pairs = [(a[0], b[0], b[1]) for a, b in zip(adv, adv[1:]) if t0 < b[0] <= t1]
        lost = sum(max(0.0, (b - a) - dt) for a, b, dt in pairs if (b - a) - dt > 0.02)
        rows.append((moved, len(pairs), lost, sum(p[2] for p in pairs), t1 - t0, d["outcome"], d["line"]))
    rows.sort()
    print(f"{arm}: {len(rows)} runs, {sum(r[5] != 'passed' for r in rows)} failed, "
          f"{sum(r[2] > 0 for r in rows)} with lost time")
    print("  moved m  advances  lost s  dt given s  lost m  window s  outcome")
    for m, n, lost, given, win, o, ln in rows[:10] + [r for r in rows[10:] if r[5] != "passed" or r[2]]:
        print(f"  {m:.4f}   {n:2d}        {lost:.3f}   {given:.3f}       {lost * SPEED:.4f}  {win:.3f}     {o} {ln or ''}")
