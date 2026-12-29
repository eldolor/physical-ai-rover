# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.V criterion 5, and 3.399.X: the lost-autopilot test on pages broken as
it exists to catch, and each of V's and X's page faults put back: every run must
fail in the test itself, not in its set-up.

    python evaluations/twin-ux-3399/V/broken_pages.py [name ...]

Edits web-twin/app.js and restores it; run it on a clean tree. Three runs of a
page at a time. `tests/test_broken_pages_3399.py` tests how a run is judged."""
import importlib.util
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
T = "tests/test_ui_twin_stuck_3399.py::"
X = "tests/test_ui_shutdown_words_3399.py::"
# What `_live()` (tests/test_ui_stage3b.py) fails a test with when a server does
# not start. A test that starts its own servers fails so in its body.
NO_SERVER = re.compile(r"exited early with code|was not healthy within")


def load(path):
    spec = importlib.util.spec_from_file_location("c_mutants", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def judge(xml):
    """(caught, why) from one run's junit file: caught is one test that failed in
    its own body, on something other than a server that never started."""
    try:
        root = ET.parse(xml).getroot()
    except (OSError, ET.ParseError):
        return False, "no report"
    cases = list(root.iter("testcase"))
    bad = [(kind, el.get("message") or el.text or "") for c in cases for kind in ("error", "failure")
           for el in c.findall(kind)]
    why = " / ".join(f"{kind}: {text}" for kind, text in bad) or f"{len(cases)} ran, none failed"
    return (len(cases) == 1 and [k for k, _ in bad] == ["failure"] and not NO_SERVER.search(bad[0][1])), why


def run(tests, cwd=ROOT):
    """Each test in a pytest of its own, all at once: [(caught, why)]."""
    with tempfile.TemporaryDirectory() as d:
        procs = [subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                   f"--junitxml={d}/{i}.xml", test], cwd=cwd, stdout=subprocess.DEVNULL)
                 for i, test in enumerate(tests)]
        for p in procs:
            p.wait()
        return [judge(f"{d}/{i}.xml") for i in range(len(procs))]


def cases():
    C = load(ROOT / "evaluations/twin-ux-3399/C/mutants.py")
    lost = T + "test_the_card_stays_when_the_autopilot_is_lost_mid_search"
    out = {n: (*C.MUTANTS[n][:3], lost) for n in ("card-vanishes", "lost-never-said", "lost-seconds-frozen")}
    out["shutdown-said-your-stop"] = (
        C.APP, 'if (via === "loop_cancelled") return "shutdown";', "",
        T + "test_a_search_the_autopilot_ended_as_it_shut_down_is_not_said_to_be_your_stop[chromium-False]")
    out["cut-answer-read-as-nothing"] = (
        C.APP, 'const read = method === "GET" && res.ok;', "const read = false;",
        T + "test_a_status_cut_off_as_the_autopilot_dies_is_contact_lost")
    out["shutdown-on-the-way-back-said-your-stop"] = (
        C.APP, "return shutdownOf(ret.via, ret.reason)\n", "return null\n",
        X + "test_a_shutdown_is_not_said_to_be_your_stop[chromium-brain-returning-standard]")
    out["robot-servers-stop-said-yours"] = (
        C.APP, '? "robotShutdown" : null;', "? null : null;",
        X + "test_a_shutdown_is_not_said_to_be_your_stop[chromium-robot-search-standard]")
    out["an-older-autopilots-stop-said-yours"] = (
        C.APP, 'ret.reason === "stop" && ret.via !== "brain_stop" ? "stopped" : ', "",
        X + "test_an_older_autopilots_stop_on_the_way_back_names_nobody[chromium-brain]")
    out["a-clean-cut-read-as-nothing"] = (
        C.APP, "if (read && /^", "if (false && /^",
        X + "test_a_status_a_proxy_cuts_off_cleanly_is_no_answer[chromium-20-gone]")
    return out


def main(names):
    bad = 0
    for name, (path, old, new, test) in cases().items():
        if names and name not in names:
            continue
        f = ROOT / path
        src = f.read_text()
        assert src.count(old) == 1, name
        try:
            f.write_text(src.replace(old, new))
            runs = run([test] * 3)
        finally:
            f.write_text(src)
        caught = sum(ok for ok, _ in runs)
        print(f"{name}: {caught} of 3 failed", flush=True)
        for why in sorted({w for _, w in runs}):
            print("    " + why.replace("\n", "\n    "), flush=True)
        bad += caught != 3
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
