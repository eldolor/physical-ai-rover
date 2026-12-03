# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/bars.py -- 3.315's C2 bars, the earlier steps'
own instruments run unchanged, their output written here under a label
(`before` on dev, `after` on this branch) instead of over their records:

* `t1`: 3.247's bar run (`evaluations/tilt-3247/sweep.py`: T1-T5) into
  `<label>/summary.json` and `<label>/rows.json`.
* `c4`: 3.276's brake sweep (`evaluations/tilt-brake-3276/brake.py`, C2
  and C4) into `<label>/brake.json`.

    python evaluations/tilt-edges-3315/bars.py LABEL t1|c4 [--quick]
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

if __name__ == "__main__":
    label, what = sys.argv[1], sys.argv[2]
    out = os.path.join(HERE, label)
    os.makedirs(out, exist_ok=True)
    if what == "t1":
        sys.path.insert(0, os.path.join(ROOT, "evaluations", "tilt-3247"))
        import sweep  # noqa: E402
        sweep.HERE = out
        sweep.main(quick="--quick" in sys.argv)
    elif what == "c4":
        sys.path.insert(0, os.path.join(ROOT, "evaluations", "tilt-brake-3276"))
        import brake  # noqa: E402
        brake.main(os.path.join(out, "brake.json"), False)
    else:
        sys.exit(f"unknown bar {what!r}: t1 or c4")
