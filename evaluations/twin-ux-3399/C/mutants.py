# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Puts each fix of 3.399.C back out of web-twin/ and runs the test that must fail.

    python tools/desktop_lock.py shared --priority normal --why "3.399.C" -- \
        python evaluations/twin-ux-3399/C/mutants.py [name ...]

Edits the working tree and restores it after each; run it on a clean one.
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
APP, HTML, STR = "web-twin/app.js", "web-twin/index.html", "web-twin/strings.js"
T = "tests/test_ui_twin_stuck_3399.py"
UI = "tests/test_ui.py"
MUTANTS = {
    # ---- criterion 3: stuck ----
    "stuck-never-said": (APP, "    if (ms < STUCK_AFTER_MS) return null;\n", "    return null;\n", T,
                         "said_stuck or stops_moving"),
    "stuck-never-clears": (APP, "    if (!still.ref || still.mission !== id || moved) {",
                           "    if (!still.ref || still.mission !== id) {", T, "stops_moving"),
    "stuck-no-reason": (APP, "      : stuck ? { text: stuck.seen || stuck.backing", "      : stuck ? { text: false",
                        T, "refused_is_said_stuck"),
    "stuck-ignores-the-back-off": (APP, "    const backing = !!(s && (s.cooling_down_s > 0 || (s.stuck_episodes || 0) > still.episodes));",
                                   "    const backing = false;", T, "refused_is_said_stuck"),
    "excuse-paused": (APP, "    if (status.paused || navHeld(status)) return true;                 // a person drives; nav2 starts\n",
                      "", T, "no_stuck_report"),
    "excuse-charging": (APP, '    if (status.charge && status.charge.state === "charging") return true;\n', "", T, "no_stuck_report"),
    "excuse-returning": (APP, '    if (status.return && (status.return.state === "returning" || status.return.state === "docked")) return true;\n',
                         "", T, "no_stuck_report"),
    "excuse-asking": (APP, "    if (status.explore && status.explore.ask) return true;             // it asks a person\n",
                      "", T, "no_stuck_report"),
    "excuse-route-hold": (APP, "    if (status.route_hold) return true;     // it waits for the motor board's route\n",
                          "", T, "no_stuck_report"),
    "excuse-cloud-check": (APP, "    if (status.tier && status.tier.in_flight) return true;             // a check in flight\n",
                           "", T, "no_stuck_report"),
    # ---- criterion 4: contact lost ----
    "card-vanishes": (APP, "    el.hidden = !state.brainConnected && !block && !lost;",
                      "    el.hidden = !state.brainConnected && !block;", T, "autopilot_is_lost"),
    "lost-never-said": (APP, "    if (!brainGone && !robotGone) return null;", "    return null;", T, "lost_mid"),
    "lost-seconds-frozen": (APP, "    if (state.brainMissionRunning) renderMissionCard();\n", "", T,
                            "lost_mid or reaches_neither"),
    "never-reached-robot-not-gone": (APP, "    const robotGone = state.connected ? !!state.robotQuiet : brainGone;",
                                     "    const robotGone = state.connected && !!state.robotQuiet;", T, "reach_nothing"),
    "stop-reaching-nothing-silent": (APP, '    else if (!stops.length) showToast(t("stop.nothingReached"), "err");\n',
                                     "", T, "reach_nothing"),
    "stop-lost-no-advice": (STR, "Stop didn't reach the robot: {why}. If it is still moving, go to it and switch it off.",
                            "Stop didn't reach the robot: {why}", T, "reaches_neither"),
    "mission-stop-no-advice": (STR, "Couldn't stop: {why}. The search may still be running. Tap STOP again, or go to the robot and switch it off.",
                               "Couldn't stop: {why} — the search may still be running.", T, "failed_mission_stop"),
    # ---- criterion 5: refusals ----
    "note-never-shown": (APP, "      el.hidden = !text;", "      el.hidden = true;", T,
                         "said_in_words or another_driver"),
    "refusal-words-raw": (APP, "    if (engineerMode()) return detail || reason || \"refused\";",
                          "    return detail || reason || \"refused\";", T, "other_refusals"),
    "clamp-words-lost": (STR, '    [/^forward clamped: [\\d.]+cm <= /, "plain.blockedAhead"],   // 3.399.C: a held move\n', "",
                         T, "real_safety"),
    "held-summary-clears": (APP, "      if (moves && r && r.at < began) state.driveRefusal = null;",
                            "      if (moves) state.driveRefusal = null;", T, "real_safety"),
    "never-cleared-by-motion": (APP, "    if (Math.abs(o.distance_m - r.odo.d) >= STILL_M || headingApart(o.heading_deg, r.odo.h) >= STILL_DEG) {\n      state.driveRefusal = null;",
                                "    if (false) {\n      state.driveRefusal = null;", T, "another_driver"),
    "log-in-standard-mode": (HTML, '<div id="log" class="eng-only" role="log"', '<div id="log" role="log"', T, "real_safety"),
    "safety-line-in-standard-mode": (HTML, '<div class="full telemetry-line eng-only" id="tel-safety">',
                                     '<div class="full telemetry-line" id="tel-safety">', T, "real_safety"),
    "ok-while-unconnected": (APP, '      const html = !state.connected ? t("safety.offline")',
                             '      const html = !state.connected ? t("safety.ok")', T, "engineer_safety"),
    "ok-while-not-answering": (APP, '        : quiet ? t("safety.quiet")', '        : quiet ? t("safety.ok")', T, "engineer_safety"),
    "ok-after-the-flash": (APP, '        : refusalKind(r.reason) === "veto" ? t("safety.vetoed")',
                           '        : refusalKind(r.reason) === "veto" ? t("safety.ok")', UI, "still_flashes_vetoed"),
    "drive-not-told-it-is-lost": (APP, "    if (quiet) {\n      // A self-stop", "    if (false) {\n      // A self-stop",
                                  T, "stops_answering"),
    # ---- the review's fixes ----
    "lost-promises-self-stop-while-driven": (APP, "      const driven = state.brainMissionRunning && state.brainConnected;",
                                             "      const driven = false;", T, "self_stop"),
    "lost-makes-up-the-lapse": (APP, '        : state.watchdogTimeoutS ? t("drive.lost", {ago: ago, n: state.watchdogTimeoutS})',
                                '        : true ? t("drive.lost", {ago: ago, n: state.watchdogTimeoutS || 1})', T, "no_lapse"),
    "switched-off-said-lost": (APP, "    const off = state.connected && !!shutdownCurrent();", "    const off = false;",
                               T, "switched_off"),
    "brain-switch-keeps-the-search": (APP, "      state.brainMissionRunning = false;\n      state.lastRunStatus = null;\n    }\n    state.brainUrl = url;",
                                      "    }\n    state.brainUrl = url;", T, "another_autopilot"),
    "new-search-keeps-last-words": (APP, "      state.lastRunStatus = null;      // 3.399.C (review): the last search's words are not this one's\n",
                                    "", T, "own_target"),
    "camera-refusal-sticks": (APP, "      if (camera && r && /^(LOOK_|TILT_)/.test(r.verb) && r.at < began) state.driveRefusal = null;",
                              "", T, "camera_refusal"),
    "veto-count-kept-on-reconnect": (APP, "    state.vetoSeen = null;             // 3.399.C (review): another count, its own baseline\n",
                                     "", T, "veto_count_afresh"),
    "stuck-says-Stop": (STR, '"card.stuck": "The robot hasn\'t moved for {s} s. It may be caught on something. Tap STOP,',
                        '"card.stuck": "The robot hasn\'t moved for {s} s. It may be caught on something. Tap Stop,', T, "stops_moving"),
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
