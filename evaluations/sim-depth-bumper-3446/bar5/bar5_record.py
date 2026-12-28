"""3.446.C bar 5: a pytest plugin that takes the skip off 3.422's progress test and
writes what `_criterion_1()` read, one JSON line a test. The test file is not changed.

    PYTHONPATH=<this folder> BAR5_OUT=<file> pytest -p bar5_record tests/test_wheels_command.py -k criterion_1
"""
import json
import os
from pathlib import Path


def pytest_collection_modifyitems(items):
    for item in items:
        if "test_criterion_1_progress" in item.name:
            item.own_markers = [m for m in item.own_markers if m.name != "skip"]
        module = getattr(item, "module", None)
        if getattr(module, "__name__", "").endswith("test_wheels_command") and not hasattr(module, "_bar5_real"):
            module._bar5_real = module._criterion_1

            def record(placed, _real=module._criterion_1):
                got = _real(placed)
                row = {k: v for k, v in got.items() if k != "health"}
                row["test"] = os.environ["PYTEST_CURRENT_TEST"].split("::")[-1].split(" ")[0]
                with Path(os.environ["BAR5_OUT"]).open("a") as out:
                    out.write(json.dumps(row) + "\n")
                return got

            module._criterion_1 = record
