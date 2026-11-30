# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246.B: pins the P1/P2 re-run's recorded numbers (CLAUDE.md section 7
rule 3), so the record and the plan cannot drift apart unseen."""
import json
from pathlib import Path

RES = Path(__file__).resolve().parent.parent / "evaluations" / "photoreal-3246" / "results"


def _summary(floor):
    return json.loads((RES / f"p1p2-{floor}.json").read_text())["summary"]


def test_p1_failed_on_the_rerun():
    g, m = _summary("glossy"), _summary("matte")
    assert g["frames"] == m["frames"] == 20
    assert g["bands_1_8_le_035"] == 1 and g["bands_1_8_ge_085"] == 0   # bars >= 3 and >= 1
    assert m["bands_1_8_ge_085"] == 3                                   # bar >= 6


def test_p2_failed_on_the_matte_half():
    g, m = _summary("glossy"), _summary("matte")
    assert g["frames_with_edge"] == 20                                  # bar >= 10: met
    assert m["frames_with_edge"] == 4                                   # bar <= 1: failed
    assert g["edges_per_frame"] == 67.5                                 # the Rover: 2.9
