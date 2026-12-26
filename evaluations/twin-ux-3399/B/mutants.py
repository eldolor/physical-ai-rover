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
LS = "tests/test_ui_last_seen.py"
UI = "tests/test_ui.py"
MUTANTS = {
    # ---- criterion 1: the card agrees with Start ----
    "card-ignores-the-block": (APP, "const block = state.brainMissionRunning ? null : startBlock();",
                               "const block = null;", T, "start_off or shut_down"),
    "start-ignores-the-block": (APP, "btn.disabled = !state.brainConnected || (startBlocked() && !startWaiting)",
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
    # ---- the review of 1c7237924 ----
    "r1-off-at-load-stays-off": (APP, "      if (!state.connected && !state.connecting && !state.robotRefused\n"
                                 "          && Date.now() - robotRetryAt >= ROBOT_RETRY_MS) {",
                                 "      if (false) {", T, "off_at_load"),
    "r2-go-check-ignores-the-block": (APP, "go.disabled = findStarting || startBlocked();",
                                      "go.disabled = findStarting;", LS, "off_while_start"),
    "r2-go-handler-ignores-the-block": (APP, "|| findStarting || startBlocked()) return;",
                                        "|| findStarting) return;", LS, "off_while_start"),
    "r3-abort-anywhere": (STR, "[/^(?:AbortError: )?(?:signal is aborted",
                          "[/abort|^(?:AbortError: )?(?:signal is aborted", T, "plain_words_only and standard"),
    "r3-safety-reason-lost": (STR, '    [/^Blocked [A-Z_]+: distance=/, "plain.blockedAhead"],\n', "",
                              T, "plain_words_only and standard"),
    "r4-waiting-start-goes-off": (APP, "(startBlocked() && !startWaiting)", "startBlocked()", T, "hold"),
    "r4-waiting-start-untappable": (CSS, "button.is-busy.is-waiting { pointer-events: auto; }\n", "", T, "hold"),
    "r5-connect-keeps-the-old-card": (APP, '    renderStartState();                  // 3.399.B: "Connecting..." on the card\n',
                                      "", T, "says_connecting"),
    "r5-connect-keeps-the-refusal": (APP, "    state.robotRefused = false;          // 3.399.B: the last code's refusal is not this one's\n",
                                     "", T, "says_connecting"),
    "r6-switch-it-back-on": (STR, "To search again, restart the Rover; this page reconnects by itself.",
                             "Switch the Rover back on to search again; this page reconnects by itself.", T, "shut_down"),
    # ---- the whole UI set's one failure ----
    "r7-auto-try-overwrites-connects-words": (APP, "if (!(auto && !e.status)) setVoicedConnStatus(",
                                              "setVoicedConnStatus(", UI, "network_advice"),
    "r7-auto-try-says-reconnecting": (APP, 'if (!auto) setConnStatus(statusEl, "busy"', 'setConnStatus(statusEl, "busy"',
                                      UI, "network_advice"),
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
