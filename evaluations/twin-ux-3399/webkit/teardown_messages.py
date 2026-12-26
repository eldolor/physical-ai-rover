# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: every page error behind a WebKit teardown failure, in full.

    python evaluations/twin-ux-3399/webkit/teardown_messages.py

Runs the tests whose teardown failed again, in WebKit with -vv (pytest
shortens long lists without it), reads each `assert not page.errors` message
and counts the ones that are not "... due to access control checks.", which
results/probe_pageerror.json shows WebKit raising for a fetch the page
caught. Writes results/teardown_messages.json."""
import ast
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CAUGHT = re.compile(r"^/127\.0\.0\.1:\d+/\S+ due to access control checks\.$")


def main():
    nodes = [node for module in ("twin_status_3399", "twin_stuck_3399")
             for node, row in json.loads((HERE / "results" / f"{module}.webkit.json").read_text())["tests"].items()
             if row["teardown"] == "failed"]
    if not nodes:      # no ids would make pytest run the whole suite
        print("no teardown failed; results/teardown_messages.json left as it was")
        return
    log = HERE / "results" / ".teardown.tmp.log"
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    env.pop("PICAR_WEBKIT_OUT", None)
    with log.open("w") as out:
        subprocess.run([sys.executable, "tools/desktop_lock.py", "shared", "--priority", "normal", "--why",
                        "3.399.N webkit", "--", "timeout", "900", sys.executable, "-m", "pytest", "-p",
                        "webkit_plugin", *nodes, "-vv", "-p", "no:cacheprovider"],
                       cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=2400)
    text = log.read_text()
    log.unlink()
    lists = [ast.literal_eval(m) for m in re.findall(r"^E +AssertionError: (\[.*\])$", text, re.M)]
    messages = [x for found in lists for x in found]
    result = {"tests_run": len(nodes), "teardowns_with_a_list": len(lists), "messages": len(messages),
              "not_a_caught_fetch": [x for x in messages if not CAUGHT.match(x)],
              "paths": sorted({x.split()[0].split("/", 2)[2] for x in messages if CAUGHT.match(x)}),
              "summary": text.strip().splitlines()[-1]}
    (HERE / "results" / "teardown_messages.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
