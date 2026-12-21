# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Puts each fix of 3.399.B back out of web-twin/ and runs the test that must fail.

    python tools/desktop_lock.py shared --why "3.399.B" -- \
        python evaluations/twin-ux-3399/B/mutants.py [name ...]

Edits the working tree and restores it after each; run it on a clean one.
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
APP, CSS, STR = "web-twin/app.js", "web-twin/twin.css", "web-twin/strings.js"
T = "tests/test_ui_twin_status_3399.py"
MUTANTS = {
    # ---- criterion 1: the card agrees with Start ----
    "card-ignores-the-block": (APP, "const block = state.brainMissionRunning ? null : startBlock();",
                               "const block = null;", T, "start_off or shut_down"),
    "start-ignores-the-block": (APP, "btn.disabled = !state.brainConnected || startBlocked()",
                                "btn.disabled = !state.brainConnected", T,
                                "start_off or shut_down or survey"),
    "robot-refusal-forgotten": (APP, "state.robotRefused = e.status === 401;", "state.robotRefused = false;",
                                T, "robot_code"),
    "unreachable-robot-starts": (APP, '      if (!heard) return { key: "card.robotUnreachable", fix: true };\n',
                                 "", T, "robot_unreachable"),
    "shut-down-robot-starts": (APP, '    if (shutdownCurrent()) return { key: "card.shutDown" };\n', "",
                               T, "shut_down"),
    "no-fix-button": (APP, "fix.hidden = !(block && block.fix);", "fix.hidden = true;", T, "start_off"),
    "fix-goes-nowhere": (APP, 'onclick = function () { switchTab("settings"); };',
                         "onclick = function () { };", T, "start_off"),
    "hint-said-twice": (APP, 'hint.style.display = engineerMode() && (!state.brainConnected || block) ? "" : "none";',
                        'hint.style.display = !state.brainConnected || block ? "" : "none";', T, "start_off"),
    "engineer-not-told": (APP, "engineerMode() && (!state.brainConnected || block)",
                          "engineerMode() && !state.brainConnected", T, "under_it"),
    "survey-never-asked": (APP, "    probeSurvey();                     // 3.399.B\n", "", T, "survey"),
    "survey-not-blocking": (APP, '    if (state.brainJob === "survey" && state.surveyCannot) return { key: "card.noSurvey" };\n',
                            "", T, "survey and not engineer"),
    # ---- criterion 1: server text in plain words ----
    "why-passed-raw": (STR, 'String(name === "why" ? plain(vars[name]) : vars[name])', "String(vars[name])",
                       T, "plain_words"),
    "engineer-loses-the-raw-text": (STR, "if (text == null || engineer()) return text;",
                                    "if (text == null) return text;", T, "plain_words_only and engineer"),
    "no-catch-all": (STR, 'return RAW.test(s) ? TABLE.op["plain.other"] : s;', "return s;", T, "plain_words_only"),
    # ---- criterion 12: the camera view's words ----
    "verb-inherits-the-body": (CSS, "line-height: 1.1; color: var(--media-ink-solid); }", "line-height: 1.1; }",
                               T, "camera and light"),
    "badge-on-thin-glass": (CSS, ".robot-action-badge { background: var(--media-glass-text); }\n", "",
                            T, "camera"),
    "caption-on-thin-glass": (CSS, "  background: var(--media-glass-text);   /* 3.399.B: over a white scene too */\n",
                              "", T, "camera"),
    "second-line-dim": (CSS, ".robot-action-target { font-size: 12px; color: var(--media-ink-soft); }",
                        ".robot-action-target { font-size: 12px; color: var(--text-dim); }", T, "camera"),
}


def main(names):
    bad = []
    for name in names or MUTANTS:
        path, old, new, test, k = MUTANTS[name]
        f = ROOT / path
        src = f.read_text()
        try:
            assert src.count(old) == 1, name
            f.write_text(src.replace(old, new))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider",
                                test, "-k", k], cwd=ROOT, capture_output=True, text=True)
        finally:
            f.write_text(src)
        line = r.stdout.strip().splitlines()[-1]
        ok = r.returncode == 1
        print(f"{'caught' if ok else 'NOT CAUGHT'}  {name}: {line}", flush=True)
        if not ok:
            bad.append(name)
    return bad


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1:]) else 0)
