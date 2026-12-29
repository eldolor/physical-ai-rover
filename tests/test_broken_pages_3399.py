# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.X: how `evaluations/twin-ux-3399/V/broken_pages.py` judges a run. Its
first form counted a server that never started as a caught page, missed a caught
page when pytest's summary named a warning, and cut its reasons at 140
characters. Each case is a real pytest run of a small file."""
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "evaluations/twin-ux-3399/V/broken_pages.py"
LONG = "said " + "x" * 400 + " end"
RUNS = {
    "no server": ('import pytest\ndef test_it():\n    pytest.fail("control.brain_server:app exited early with code 3")\n',
                  False, "exited early with code 3"),
    "slow server": ('import pytest\ndef test_it():\n    pytest.fail("robot.server:app was not healthy within 60s")\n',
                    False, "was not healthy"),
    "a warning beside it": ('import warnings\ndef test_it():\n    warnings.warn("an error of old")\n'
                            '    assert False, "caught"\n', True, "caught"),
    "a long reason": (f"def test_it():\n    assert False, {LONG!r}\n", True, LONG),
    "the set-up": ('import pytest\n@pytest.fixture\ndef broken():\n    raise RuntimeError("no browser")\n'
                   "def test_it(broken):\n    pass\n", False, "no browser"),
    "a pass": ("def test_it():\n    pass\n", False, "none failed"),
}


@pytest.fixture(scope="module")
def judged(tmp_path_factory):
    d = tmp_path_factory.mktemp("judged")
    (d / "pytest.ini").write_text("[pytest]\n")
    files = []
    for i, (body, _, _) in enumerate(RUNS.values()):
        (d / f"test_{i}.py").write_text(body)
        files.append(f"test_{i}.py")
    spec = importlib.util.spec_from_file_location("broken_pages", PATH)
    pages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pages)
    return dict(zip(RUNS, pages.run(files, cwd=d)))


@pytest.mark.parametrize("case", RUNS)
def test_a_run_is_caught_only_when_the_test_itself_failed(judged, case):
    _, caught, words = RUNS[case]
    assert judged[case][0] is caught and words in judged[case][1], judged[case]
