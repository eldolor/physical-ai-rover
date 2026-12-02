# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-brake-3276/sweep3247.py -- criterion 1 of 3.276: 3.247's
own bar run (`evaluations/tilt-3247/sweep.py`, unchanged), its output
written here under a label instead of over 3.247's record.

    python evaluations/tilt-brake-3276/sweep3247.py before|after
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tilt-3247"))

import sweep  # noqa: E402

if __name__ == "__main__":
    label = sys.argv[1]
    out = os.path.join(HERE, label)
    os.makedirs(out, exist_ok=True)
    sweep.HERE = out
    sweep.main(quick="--quick" in sys.argv)
