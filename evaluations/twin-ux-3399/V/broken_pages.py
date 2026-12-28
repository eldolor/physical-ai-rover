# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.V criterion 5: the lost-autopilot test on pages broken as it exists to
catch, and each of V's two page faults put back: every run must
fail in the test itself, not in its set-up.

    python evaluations/twin-ux-3399/V/broken_pages.py

Edits web-twin/app.js and restores it; run it on a clean tree. Three runs of a
page at a time."""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
T = "tests/test_ui_twin_stuck_3399.py::"
spec = importlib.util.spec_from_file_location("c_mutants", ROOT / "evaluations/twin-ux-3399/C/mutants.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
LOST = T + "test_the_card_stays_when_the_autopilot_is_lost_mid_search"
CASES = {n: (*C.MUTANTS[n][:3], LOST) for n in ("card-vanishes", "lost-never-said", "lost-seconds-frozen")}
CASES["shutdown-said-your-stop"] = (
    C.APP, 'return status.end_via === "loop_cancelled";', "return false;",
    T + "test_a_search_the_autopilot_ended_as_it_shut_down_is_not_said_to_be_your_stop")
CASES["cut-answer-read-as-nothing"] = (
    C.APP, 'if (method === "GET" && res.ok && !(e instanceof SyntaxError)) throw e;', "",
    T + "test_a_status_cut_off_as_the_autopilot_dies_is_contact_lost")

bad = 0
for name, (path, old, new, test) in CASES.items():
    f = ROOT / path
    src = f.read_text()
    assert src.count(old) == 1, name
    try:
        f.write_text(src.replace(old, new))
        runs = [subprocess.Popen([sys.executable, "-m", "pytest", "-q", "--tb=line", "-p", "no:cacheprovider", test],
                                 cwd=ROOT, stdout=subprocess.PIPE, text=True) for _ in range(3)]
        outs = [r.communicate()[0] for r in runs]
    finally:
        f.write_text(src)
    failed = sum(r.returncode == 1 and " failed in " in o and " error" not in o.splitlines()[-1] for r, o in zip(runs, outs))
    why = sorted({m.group(1)[:140] for o in outs for m in re.finditer(r"^/.*?:\d+: ([\w.]*(Error|Exception)\b.*)", o, re.M)})
    print(f"{name}: {failed} of 3 failed; {why}", flush=True)
    bad += failed != 3
sys.exit(bad)
