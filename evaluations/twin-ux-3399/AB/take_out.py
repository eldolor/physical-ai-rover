# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AB and 3.399.AC: each part of the page's change taken out in turn. At least
one test must fail each time, or the part goes. Run it in a worktree of its own: it
rewrites web-twin/ and puts it back.

    python evaluations/twin-ux-3399/AB/take_out.py > take-out.txt
"""
import pathlib
import re
import subprocess
import sys

APP, PRESS = pathlib.Path("web-twin/app.js"), pathlib.Path("web-twin/js/press.js")
NEW = "tests/test_ui_stop_press_3399.py"
# name: file, what goes, what stands there instead, the tests (file or node, -k)
PARTS = {
    "the press": (APP, 'if (e.button === 0) land(presses.landed(e));', "", [NEW], "lands and mouse"),
    "the main button only": (APP, "if (e.button === 0) land(", "land(", [NEW], "right_button"),
    "the touch": (APP, "if (btn.contains(t.target)) land(presses.touched(t));", "", [NEW], "while_the_first_scrolls"),
    "touch and pointer are one press": (PRESS, "same(p, press)", "false", [NEW], "lands and touch or two_quick or second_finger"),
    "the mark of a used press": (APP, "press.acted = did;", "", [NEW], "lands or lift_on"),
    "the words of a scroll": (APP, 'if (press.acted === "stop") showToast', "if (false) showToast", [NEW], "that_scrolls_is"),
    "marked only once sent": (APP, "if (!did || stopsHanded >= stopsMeant) press.retry = null;", "press.retry = null;", [NEW], "throws"),
    "a retry at the lift": (PRESS, 'const press = held.get(id);\n    if (press && press.retry) press.retry();',
                            "", [NEW], "second_finger_whose"),
    "the click's retry": (APP, "press.acted || press.retry && press.retry()", "press.acted", [NEW], "leave_the_stop_to"),
    "what the Stop was, done again": (APP, "const last = was && was();", "const last = null;", [NEW], "throws"),
    "the bar off only once sent": (APP, "if (stopsMeant - stopsHanded <= unsent) holdStopBar", "holdStopBar", [NEW], "bar_stays_on"),
    "a finger still on a hold button": (APP, 'p.el.closest("[data-hold]")', "false", [NEW], "short_press or on_the_map"),
    "a held key is one tap": (APP, "if (!press.again) act(press);", "act(press);", [NEW], "enter_held"),
    "Close's press": (APP, "if (!state.guidanceViaBrain && !walkStartsVia) return null;", "return null;", [NEW], "lands and close"),
    "AC 1, a search first": (APP, "function homeStop() {",
                             'function homeStop() {\n    if (startWaiting) { startWaitCancelled = true; if (endStartWait) endStartWait(); return "cancel"; }',
                             [NEW], "while_a_start_waits_is"),
    "AC 2, the words agree": (APP, "if (startWaiting && startWaitSays && !homeStopOut) drawStartWait(isStop);", "", [NEW],
                              "becomes_stop or waiting_again"),
    "AC 3, it ends at once": (APP, "[personHolder(), ended]", "[personHolder()]", [NEW], "only_cancels"),
    "AC 4, Stopping stays": (APP, "if (turn !== brainTurn || homeStopOut) return;", "if (turn !== brainTurn) return;", [NEW],
                             "leaves_stopping"),
}


def main():
    kept, bad = 0, []
    for name, (path, old, new, tests, k) in PARTS.items():
        was = path.read_text()
        assert was.count(old) == 1, (name, was.count(old))
        path.write_text(was.replace(old, new))
        try:
            out = subprocess.run([sys.executable, "-m", "pytest", *tests, *(["-k", k] if k else []), "-q", "-n", "4",
                                  "-p", "no:cacheprovider"], capture_output=True, text=True).stdout
        finally:
            path.write_text(was)
        failed = sorted(set(re.findall(r"^FAILED [^:]+::(\S+)", out, re.M)))
        print(f"{name}: {out.strip().splitlines()[-1]}; {', '.join(failed) or 'NOTHING FAILED'}", flush=True)
        kept += bool(failed)
        bad += [] if failed else [name]
    print(f"\n{kept} of {len(PARTS)} parts are held by a test; not held: {bad or 'none'}")


if __name__ == "__main__":
    main()
