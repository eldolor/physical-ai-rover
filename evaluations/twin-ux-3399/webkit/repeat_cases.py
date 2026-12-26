# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.O: N's 6 failing cases, ten runs in each engine, one run at a time.

    python evaluations/twin-ux-3399/webkit/repeat_cases.py [runs]

Writes results/repeat.<engine>.json: per case, how many bodies and teardowns
passed, and the reason of each that did not."""
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 10
OUT = HERE / "results" / "one_run.tmp.json"

for engine in ("webkit", "chromium"):
    cases = {}
    lost = []                              # runs that ended before writing a result
    for n in range(RUNS):
        OUT.unlink(missing_ok=True)
        done = subprocess.run(
            [sys.executable, "tools/desktop_lock.py", "shared", "--priority", "normal", "--why", "3.399.O cases", "--",
             "timeout", "300", sys.executable, "-m", "pytest", "-p", "webkit_plugin", "-q", "-p", "no:cacheprovider",
             "tests/test_ui_twin_home_3399.py", "-k", "test_after_a_search and engineer and 390x664"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={**os.environ, "PYTHONPATH": str(HERE), "PICAR_ENGINE": engine, "PICAR_WEBKIT_OUT": str(OUT)})
        if not OUT.exists():
            lost.append({"run": n + 1, "exit": done.returncode, "output": done.stdout[-600:]})
            print(engine, "run", n + 1, "LOST, exit", done.returncode, flush=True)
            continue
        for name, row in json.loads(OUT.read_text())["tests"].items():
            c = cases.setdefault(name.split("[")[1].rstrip("]"), {"runs": 0, "body": 0, "teardown": 0, "why": []})
            c["runs"] += 1
            c["body"] += row["body"] == "passed"
            c["teardown"] += row["teardown"] == "passed"
            c["why"] += row.get("why", [])
        OUT.unlink()
    (HERE / "results" / f"repeat.{engine}.json").write_text(json.dumps({**cases, **({"lost": lost} if lost else {})}, indent=1) + "\n")
    for name, c in cases.items():
        print(engine, name, c["body"], "/", c["runs"], "teardown", c["teardown"])
