# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.440.C: each one-sided edit of a pinned piece must fail tests/test_vision_parity.py.

    python one_sided_pins.py <a COPY of the repo's brain/ control/ service/ tests/ tools/ config/ robot/>

Edits the copy, one file at a time, and restores it. Never point it at a worktree.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
assert not (ROOT / ".git").exists(), "this edits its target: give it a copy"
NAV, PRIOR = "brain/navigate.py", "brain/room_prior.py"
VC, APP = "service/vision_analyze/vision_core.py", "service/vision_analyze/app.py"
WORDS, STOPS = '"a_few_steps", "far"', '(None, "end_turn", "stop_sequence")'
RANGE = "not 0.0 <= v <= 1.0:\n            return None\n        out[k]"
EDITS = [(NAV, WORDS, '"far"'), (VC, WORDS, '"far"'),
         (PRIOR, STOPS, '("end_turn", "stop_sequence")'), (VC, STOPS, '("end_turn", "stop_sequence")'),
         (NAV, "MAX_TARGET_CHARS = 200", "MAX_TARGET_CHARS = 300"),
         (PRIOR, "MAX_TARGET_CHARS = 200", "MAX_TARGET_CHARS = 300"),
         (APP, "MAX_TARGET_CHARS = 200", "MAX_TARGET_CHARS = 300"),
         (PRIOR, RANGE, RANGE.replace("1.0", "1.5")), (VC, RANGE, RANGE.replace("1.0", "1.5")),
         # A value changed after it is defined, which a comparison of the definitions would miss.
         (PRIOR, None, 'CLEAN_STOPS += ("max_tokens",)'), (VC, None, '_CLEAN_STOPS += ("max_tokens",)')]


def failed():
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_vision_parity.py"],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode in (0, 1), r.stdout + r.stderr
    return [x.split("::")[1].split(" - ")[0] for x in r.stdout.splitlines() if x.startswith("FAILED")]


assert failed() == [], "the untouched copy must pass"
missed = 0
for name, old, new in EDITS:
    path = ROOT / name
    before = path.read_text()
    assert old is None or before.count(old) == 1, (name, old, before.count(old))
    path.write_text(before + f"\n{new}\n" if old is None else before.replace(old, new))
    got = failed()
    path.write_text(before)
    missed += not got
    print(f"{name}: {new.splitlines()[0]} -> {', '.join(got) or 'MISSED'}")
assert failed() == [], "the copy was not restored"
print(f"{len(EDITS) - missed} of {len(EDITS)} caught")
sys.exit(bool(missed))
