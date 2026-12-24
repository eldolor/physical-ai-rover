# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Puts each part of 3.399.D back out of web-twin/ and runs the test that must fail.

    python tools/desktop_lock.py shared --priority normal --why "3.399.D" -- \
        python evaluations/twin-ux-3399/D/mutants.py [name ...]

Edits the working tree and restores it after each; run it on a clean one.
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
APP, HTML, CSS = "web-twin/app.js", "web-twin/index.html", "web-twin/twin.css"
LOG = "web-twin/js/debuglog.js"
T = "tests/test_ui_twin_engineer_3399.py"
MUTANTS = {
    # ---- criterion 6: the result line ----
    "line-never-shown": (APP, "    el.hidden = !shown;\n", "    el.hidden = true;\n", T, "running_mission"),
    "line-below-the-fold": (CSS, "  margin: 8px 0 10px; padding: 10px 12px;", "  margin: 640px 0 10px; padding: 10px 12px;",
                            T, "running_mission and 430"),
    "line-after-the-telemetry": (CSS, ".eng-result[hidden] { display: none; }",
                                 ".eng-result[hidden] { display: none; }\n#home-mission-panel { display: flex; flex-direction: column; }\n.eng-result { order: 99; }",
                                 T, "stopped and 390"),
    "policy-is-the-pickers": (APP, '    const policy = status.policy || "unknown policy";',
                              '    const policy = state.brainPolicy || "unknown policy";', T, "brains_policy or brain_reports"),
    "picker-not-named": (APP, '      && status.policy !== state.brainPolicy ? " (picker: " + state.brainPolicy + ")" : "";',
                         '      && false ? "" : "";', T, "brains_policy"),
    "no-step": (APP, '    if (status.step != null) meta.push("step " + status.step + (status.max_steps ? "/" + status.max_steps : ""));\n',
                "", T, "running_mission or stopped"),
    "no-mission-id": (APP, '    meta.push("mission " + (status.mission_id || "\\u2013"));\n', "", T, "found_mission"),
    "no-reason": (APP, '    return { head: outcome + (why ? " \\u2014 " + why : ""),', "    return { head: outcome,", T,
                  "failed_mission or found_mission"),
    "ending-not-coloured": (APP, '    const kind = status.running ? "running" : status.error ? "alert" : BRAIN_OUTCOME_CLASS[r.outcome] || null;',
                            '    const kind = status.running ? "running" : null;', T, "430 and (failed_mission or found_mission)"),
    "refusals-cumulative": (APP, "    state.refusalBase = { mission: id, total: pre != null && pre.total <= total ? pre.total : total,",
                            "    state.refusalBase = { mission: id, total: 0,", T, "refusal_count or earlier_refusals"),
    "refusals-count-stops": (APP, '      if ((k === "veto" || k === "fault") && typeof counts[reason] === "number") n += counts[reason];',
                             '      if (typeof counts[reason] === "number") n += counts[reason];', T, "refusal_count"),
    "refusals-from-first-status": (APP, "      state.preStartRefusals = state.refusalTotal == null ? null : { total: state.refusalTotal,",
                                   "      state.preStartRefusals = null && { total: state.refusalTotal,", T, "refusal_count"),
    "joined-claims-the-mission": (APP, '                          scope: pre != null || state.brainSawIdle ? "mission" : "page", final: null };',
                                  '                          scope: "mission", final: null };', T, "joins_a_running"),
    "log-button-dead": (APP, '    log.scrollIntoView({ block: "start" });\n', "", T, "log_button"),
    # ---- criterion 7: Copy debug info ----
    "copy-is-the-old-one": (APP, "      robot: Object.assign(healthSummary(robotUrl, probes[0], robotProblem),",
                            "      robot_: Object.assign(healthSummary(robotUrl, probes[0], robotProblem),", T, "what_diagnoses"),
    "no-revision": (APP, "    out.revision = ident.git_revision || null;\n", "", T, "what_diagnoses"),
    "verdict-ignored": (APP, '    out.health = problem ? "unhealthy" : "ok";', '    out.health = probe.status === "ok" ? "fine" : "ok";',
                        T, "what_diagnoses or plain_words"),
    "no-mission-in-copy": (APP, "      mission: mission,\n", "", T, "what_diagnoses or refused_clipboard"),
    "no-last-refusal": (APP, "      last_refusal: refusal ? {", "      last_refusal: false ? {", T, "what_diagnoses"),
    "log-only-the-tail": (APP, "    kept.lines = k.concat(tail.slice(overlap)).slice(-LOG_KEPT);",
                          "    kept.lines = tail.slice(-LOG_KEPT);", T, "last_50"),
    "log-overlap-ignored": (APP, "    let overlap = Math.min(k.length, tail.length);", "    let overlap = 0;", T, "last_50"),
    "log-not-capped": (APP, "    kept.lines = k.concat(tail.slice(overlap)).slice(-LOG_KEPT);",
                       "    kept.lines = k.concat(tail.slice(overlap));", T, "last_50"),
    "codes-kept": (APP, '    heldCodes().forEach(function (code) { text = text.split(code).join("[access code]"); });\n', "",
                   T, "no_code"),
    "data-url-kept": (APP, '    return scrubSecrets(text).replace(/data:[a-z]+\\/[\\w.+-]+;base64,[A-Za-z0-9+/=]*/gi, "[removed]")\n      .replace(',
                      "    return scrubSecrets(text).replace(", T, "no_code"),
    "base64-kept": (APP, '\n      .replace(/[A-Za-z0-9+/=]{200,}/g, "[removed]");', ";", T, "no_code"),
    "whole-health-copied": (APP, "    out.revision = ident.git_revision || null;\n    return out;",
                            "    out.revision = ident.git_revision || null;\n    out.body = body;\n    return out;", T,
                            "what_diagnoses or no_code"),
    "refused-says-console": (APP, "          box.value = text;\n          box.hidden = false;\n",
                             "          console.log(text);\n", T, "refused_clipboard"),
    "refused-not-selected": (APP, "          box.focus();\n          box.select();\n", "", T, "refused_clipboard"),
    "copy-mode-not-said": (APP, '              mode: engineerMode() ? "engineer" : "standard",', '              mode: "engineer",',
                           T, "plain_words"),
    "hint-in-jargon": (HTML, "        the search, its last 50 log lines and this browser's last 20 errors.",
                       "        the search, its last 50 log_tail lines and this browser's last 20 errors.", T, "plain_words"),
    # ---- 3.399.D's review ----
    "server-address-copied": (APP, "    const out = { where: addressKind(url) };   // review: a kind, never the address",
                              "    const out = { where: url };", T, "names_no_address"),
    "page-address-copied": (APP, "      twin: { version: twinVersion(), where: addressKind(location.href),",
                            "      twin: { version: twinVersion(), where: location.origin,", T, "names_no_address"),
    "private-is-tunnel": (LOG, r"  if (/^10\./.test(host)", r"  if (false && /^10\./.test(host)", T, "names_no_address"),
    "copy-waits-forever": (APP, "  var DEBUG_READ_MS = 4000;", "  var DEBUG_READ_MS = 400000;", T, "silent_server"),
    "second-tap-copies-again": (APP, "    if (debugGathering) return;\n", "", T, "silent_server"),
    "clipboard-after-the-wait": (APP, '    if (clip && clip.write && typeof ClipboardItem === "function") {',
                                 "    if (false) {", T, "in_the_tap"),
    "url-query-kept": (LOG, '(query ? "?[removed]" : "")', '(query || "")', T, "scrubs_secrets"),
    "header-value-kept": (LOG, "/(x-app-secret(?:", "/(x-app-secretXX(?:", T, "scrubs_secrets"),
    "key-value-kept": (LOG, "(?:secret|code|token|key)=)", "(?:secretXX)=)", T, "scrubs_secrets"),
    "start-baseline-never-spent": (APP, "        && id !== state.preStartRefusals.after) state.preStartRefusals = null;",
                                   "        && false) state.preStartRefusals = null;", T, "ended_start"),
    "null-ids-merged": (APP, " || (id == null && status.running && kept.running === false)", "", T, "null_mission"),
    "stale-copy-kept": (APP, "reads[2].value && gen === brainPollGen)", "reads[2].value)", T, "across_a_stop"),
    # ---- 3.399.D's second review ----
    "bare-address-kept": (LOG, '    .replace(BARE_ADDRESS, "[address]")\n', "", T, "bare_addresses"),
    "bare-ipv4-kept": (LOG, r'  "(?<![\\w./])(?:\\d{1,3}\\.){3}\\d{1,3}(?::\\d+)?\\b",' + "\n", "", T, "bare_addresses"),
    "stack-line-scrubbed": (LOG, r'  "(?<![\\w./-])[a-z]', r'  "\\b[a-z]', T, "bare_addresses"),
    "gather-failure-unsaid": (APP, "      } catch (e) {\n        failed(e);\n      } finally {", "      } finally {", T,
                              "cannot_be_gathered"),
    "unknown-after-drops": (APP, "    if (state.preStartRefusals && state.preStartRefusals.after !== undefined && !s.running",
                            "    if (state.preStartRefusals && !s.running", T, "before_the_first_status"),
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
