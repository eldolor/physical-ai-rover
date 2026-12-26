# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: every test that did not pass in WebKit, each alone in its own
pytest run, in WebKit and in Chromium, under the shared desktop lock.

    python evaluations/twin-ux-3399/webkit/rerun_alone.py

Reads results/<module>.webkit.json, adds to results/alone.json."""
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MODULES = ["twin_status_3399", "twin_stuck_3399", "twin_engineer_3399", "twin_home_3399",
           "stage3", "one_connect", "tilt"]


def not_passed(row):
    # A module that passed whole may hold the first run's one "outcome" field.
    body = row.get("body", row.get("outcome"))
    return body != "passed" or row.get("teardown", "passed") != "passed"


def run(node, engine, scratch):
    env = {**os.environ, "PYTHONPATH": str(HERE), "PICAR_ENGINE": engine, "PICAR_WEBKIT_OUT": str(scratch)}
    scratch.unlink(missing_ok=True)
    subprocess.run([sys.executable, "tools/desktop_lock.py", "shared", "--priority", "normal", "--why",
                    "3.399.N webkit", "--", "timeout", "300", sys.executable, "-m", "pytest",
                    "-p", "webkit_plugin", node, "-q", "-p", "no:cacheprovider"],
                   cwd=ROOT, env=env, capture_output=True, timeout=1800)
    if not scratch.exists():
        return {"body": "not run", "teardown": "not run"}
    tests = json.loads(scratch.read_text())["tests"]     # empty when the id matches nothing
    return next(iter(tests.values()), {"body": "not run", "teardown": "not run"})


def main():
    scratch, done = HERE / "results" / ".alone.tmp.json", HERE / "results" / "alone.json"
    out = json.loads(done.read_text()) if done.exists() else {}
    for module in MODULES:
        path = HERE / "results" / f"{module}.webkit.json"
        if not path.exists():
            print(f"no result yet for {module}: run again after it")
            continue
        for node, row in json.loads(path.read_text())["tests"].items():
            if not_passed(row) and node not in out:
                out[node] = {e: run(node, e, scratch) for e in ("webkit", "chromium")}
                print(node, {e: (r["body"], r["teardown"]) for e, r in out[node].items()}, flush=True)
                done.write_text(json.dumps(out, indent=1) + "\n")
    scratch.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
