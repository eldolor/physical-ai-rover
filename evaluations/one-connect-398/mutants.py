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
    "b-view-at-full-width": (APP, ", Math.floor(room / FPV_ASPECT)", "", D, "share_one"),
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
    # ---- B, second review ----
    "b2-no-answer-is-waited-for": (APP, "      joy.standIn = why;\n",
                                   '      if (why !== "joystick.noAnswer") joy.standIn = why;\n', D, "do_not_answer"),
    "b2-wheels-wait-for-ever": (APP, "GEOMETRY_ANSWER_MS = 3000", "GEOMETRY_ANSWER_MS = 1e9", D, "do_not_answer"),
    "b2-no-row-for-the-stop-bar": (APP, "return tabs - STOP_BAR_ROW - VIEW_GAP", "return tabs - VIEW_GAP", D, "covers"),
    "b2-landscape-not-pinned": (CSS, ".drive-controls { position: fixed;", ".drive-controls { position: static;",
                                D, "covers and size0"),
    "b2-the-picture-comes-first": (APP, "const folded = room < VIEW_MIN_H;", "const folded = false; room = Math.max(room, 125);",
                                   D, "covers"),
    "b2-the-header-stays": (APP, 'body.add("drive-tighter")', "0", D, "covers and size3"),
    "b2-the-control-moves": (APP, 'view.style.minHeight = fills ? all + "px" : "";', "",
                             D, "covers and size1"),
    "b2-the-tab-slides-in": (CSS, "#tab-drive.active { animation: none; }", "", D, "covers"),
    "b2-last-read-ends-it": (APP, "while (driving || (hold.driving && !hold.look))", "while (driving)", D, "last_read"),
    "b2-side-reads-pile-up": (APP, "if (was && was.from === from) { was.again = true; return; }", "", D, "pile_up"),
    "b2-side-read-not-repeated": (APP, "was.again = true; return;", "return;", D, "pile_up"),
    "b2-a-hung-frame-ends-it": (APP, "fetchFrame(DRIVE_FRAME_MS)", "fetchFrame()", D, "never_answers"),
    "b2-older-frame-drawn": (APP, "return n < frameShown || from", "return from", D, "older_frame"),
    "b2-other-robots-pose": (APP, "return sideReads[name] === mine && viewSource() === from;", "return true;",
                             D, "late_pose"),
    "b2-look-buttons-under-the-bar": (CSS, ".drive-stage.fills { margin-bottom: 68px; }", "", D, "covers and size2"),
    "b2-a-reconnect-waits": (APP, "return connectGen + \"|\" +", "return state.serverUrl + \"|\" +", D, "a_reconnect"),
    "b2-a-held-pad-moves": (APP, "    pinPad();\n", "", D, "no_new_command"),
    "b2-inset-outlives-the-robot": (APP, 'document.getElementById("map-inset").hidden = true;', "", D, "inset_goes"),
    "b2-no-heading-is-east": (APP, "if (Number.isFinite(pose.heading_deg)) {", "if (true) {", D, "no_heading"),
    "b2-any-port-is-nearby": (APP, 'el.value = (isNearbyHost(v) ?', 'el.value = (/:\\d+$/.test(v) || isNearbyHost(v) ?',
                              T, "nearby"),
    "b2-one-flag-for-two-connects": (APP, "finally { connectingAll--; }", "finally { connectingAll = 0; }", T, "overtaken"),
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
