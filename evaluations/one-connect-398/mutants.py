# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Puts each bug of 3.398 back in web-twin/ and runs the test that must fail.

    python evaluations/one-connect-398/mutants.py [name ...]

Edits the working tree and restores it after each; run it on a clean one.
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
APP, HTML = "web-twin/app.js", "web-twin/index.html"
T = "tests/test_ui_one_connect.py"
D, CSS = "tests/test_ui_drive_view_3398.py", "web-twin/twin.css"
MUTANTS = {
    # ---- B ----
    "b-view-at-full-width": (APP, ", Math.floor(fpvHeightLeft() / FPV_ASPECT)", "", D, "share_one or banner"),
    "b-picture-stands-still": (APP, "    followDrive();\n", "", D, "during_a_held_turn"),
    "b-inset-does-not-turn": (APP, "ctx.rotate((pose.heading_deg - 90) * Math.PI / 180);    //",
                              "ctx.rotate(-Math.PI / 2);    //", D, "during_a_held_turn"),
    "b-operator-gets-the-saved-buttons": (APP, "if (engineerMode()) return state.driveControls;",
                                          "return state.driveControls;", D, "no_switch"),
    "b-the-page-saves-a-choice": (APP, "    state.driveControls = mode;\n",
                                  "    state.driveControls = mode; prefSet(PREF.driveControls, mode);\n", D, "no_switch"),
    "b-no-stand-in": (APP, 'return joy.standIn ? "buttons" : "joystick";', 'return "joystick";', D, "stand_in"),
    "b-geometry-asked-once": (APP, "GEOMETRY_AGAIN_MS = 5000", "GEOMETRY_AGAIN_MS = 1e9", D, "stand_in"),
    "b-flips-on-a-dropped-link": (APP, 'if (!state.connected) why = "joystick.offline";',
                                  'if (!state.connected) { why = "joystick.offline"; joy.standIn = null; }',
                                  D, "never_flips"),
    "b-swapped-under-a-finger": (APP, "&& (driveFingers.size || hold.action)", "&& false", D, "under_a_finger"),
    "b-landscape-stacks": (CSS, "(max-height: 480px) and", "(max-height: 1px) and", D, "landscape"),
    "b-words-always-joystick": (APP, 't(state.driveView === "buttons" ? "control.buttons" : "control.joystick")',
                                't("control.joystick")', D, "battery_message"),
    # ---- A ----
    "connect-robot-only": (APP, "const brain = same || !brainUrl ? null", "const brain = true ? null",
                           T, "test_one_tap_connects"),
    "open-health-is-enough": (APP, "catch (e) { if (e.status === 401) throw e; }", "catch (e) { }",
                              T, "wrong_code_is_said_on_both"),
    "reload-forgets-the-guess": (APP, "prefGet(PREF.brainUrl) || prefGet(PREF.brainAuto)",
                                 "prefGet(PREF.brainUrl)", T, "that_is_down"),
    "tap-waits-for-ever": (APP, "setTimeout(r, BRAIN_ANSWER_MS)", "setTimeout(r, 1e9)",
                           T, "never_answers"),
    "guess-overwrites-address": (APP, "return !url || (!!brainAutoUrl && url === brainAutoUrl);",
                                 "return true;", T, "custom_autopilot"),
    "robot-code-overwrites": (APP, 'if (codeOf("brain") && !brainCodeAuto) return;', "",
                              T, "custom_code"),
    "code-goes-anywhere": (APP, "return !!a.hostname && a.hostname === b.hostname",
                           "return true || a.hostname === b.hostname", T,
                           "autopilot_elsewhere or new_robot_address"),
    "no-scheme-added": (APP, "if (!v || /^[a-z]", "if (true || /^[a-z]", T, "no_http"),
    "notice-above-connect": (HTML, None, None, T, "moves_connect"),
    "card-stays": (APP, "    if (state.firstRun) showFirstRun(false);", "", T, "first_run_card_is_one_tap"),
    "vision-false-green": (APP, "if (!isVisionHealth(body))", "if (false)", T, "only_the_vision"),
    "vision-guessed-on-a-robots-page": (
        APP, 'if (location.protocol === "file:" || robotServesThisPage()) return "";',
        'if (location.protocol === "file:") return "";', T, "asks_for_no_vision"),
    "ready-for-any-address": (APP, "connected = checked === true;", "connected = !!visionUrl;",
                              T, "records_header"),
    "toast-beside-the-card": (APP, "if (!silent && !onCard && failure.toast)",
                              "if (!silent && failure.toast)", T, "stack_toasts"),
    "toasts-stack": ("web-twin/js/ui.js", "if (old.textContent === String(message)) old.remove();", "",
                     T, "stack_toasts"),
    "codes-in-plain-text": (HTML, '<input type="password"', '<input type="text"', T, "masked"),
    "always-8001": (APP, 'return u.origin + "/brain";', 'return u.protocol + "//" + u.hostname + ":8001";',
                    T, "no_port"),
}


def main(names):
    bad = []
    for name in names or MUTANTS:
        path, old, new, test, k = MUTANTS[name]
        f = ROOT / path
        src = f.read_text()
        try:
            if name == "notice-above-connect":
                note = '      <div class="endpoint-note" id="cfg-server-url-mismatch" hidden></div>\n'
                at = '      <label class="field-label" for="cfg-server-secret">'
                out = src.replace(note, "").replace(at, note + at)
            else:
                assert old in src, name
                out = src.replace(old, new)
            if name == "codes-in-plain-text":
                app = (ROOT / APP).read_text()
                (ROOT / APP).write_text(app.replace('show ? "text" : "password"', '"text"'))
            f.write_text(out)
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=no", test, "-k", k],
                               cwd=ROOT, capture_output=True, text=True)
        finally:
            f.write_text(src)
            if name == "codes-in-plain-text":
                (ROOT / APP).write_text(app)
        line = r.stdout.strip().splitlines()[-1]
        ok = r.returncode == 1
        print(f"{'caught' if ok else 'NOT CAUGHT'}  {name}: {line}", flush=True)
        if not ok:
            bad.append(name)
    return bad


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1:]) else 0)
