# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD: each part of the page's change taken out in turn. At least one test must
fail each time, or the part goes. A run that was void is no failure. Run it in a worktree of
its own: it rewrites web-twin/ and puts it back. Arguments pick the parts by their names.

    python evaluations/twin-ux-3399/AD/take_out.py > take-out.txt
"""
import os
import pathlib
import re
import subprocess
import sys

APP, NET = pathlib.Path("web-twin/app.js"), pathlib.Path("web-twin/js/net.js")
PAGE, UNIT = "tests/test_ui_stop_queue_3399.py", "tests/test_ui_net_3399.py"
# name: file, what goes, what stands there instead, the tests, -k
PARTS = {
    "the cap": (NET, "if (n >= most) return null;", "", PAGE, "beside_the_controls and mouse"),
    "the count goes on after a STOP": (APP, "holds ? taps.take(state.serverUrl)", "holds ? taps.take(state.serverUrl + stopsHanded)",
                                       PAGE, "older_one"),
    "the count of an address": (APP, "holds ? taps.take(state.serverUrl)", 'holds ? taps.take("")', PAGE, "another_robots"),
    "a tap on the map is a tap": (APP, "var place = taps.take(state.serverUrl); ", "var place = { done: function () {} }; ", PAGE, "goals"),
    "the place is free again": (APP, "finally { if (place) place.done(); }", "finally {}", PAGE, "fail_leave_room or direct and six"),
    "one look step at a time": (APP, "if (lookOut && lookOut.url === state.serverUrl) { await lookOut.over; continue; }", "", PAGE, "pressed_again"),
    "the room": (NET, 'if (how && typeof how.room === "number") makeRoom(url, how.room, out, one);', "", PAGE, "hold-slow or watched-bar"),
    "the Stop first, then the room": (NET, "const out = fetcher(url, opts);\n",
                                      'if (how) makeRoom(url, how.room - 1);\n    const out = fetcher(url, opts);\n', UNIT, "handed_over"),
    "one read's fault": (NET, "if (one.drop) safely(one.drop);", "if (one.drop) one.drop();", PAGE, "loses_no_stop and room"),
    "the room as a held press ends": (APP, "net.makeRoom(state.serverUrl, STOP_ROOM, zeroed);", "", PAGE, "letting_go"),
    "the room at a tap": (APP, '"/action": FOR_TAP, ', "", PAGE, "behind_slow_reads"),
    "asked again": (NET, "      o.hold = null;\n      askAgain(o);", "      o.hold = null;", PAGE, "dropped_reads and one"),
    "asked again after 1 s": (NET, "mine.timer = setTimeout(over, READ_AGAIN_MS);", "", PAGE, "dropped_reads and hangs"),
    "two at a time": (NET, "o.again.size < READS_AGAIN", "true", UNIT, "two_at_a_time"),
    "the newest Stop": (NET, "if (o.hold !== mine) return;", "", UNIT, "newer_stop"),
    "the read that is kept": (NET, "if (!(how && how.keep)) {", "if (true) {", UNIT, "is_kept"),
    "it is asked for": (APP, "ctl.signal, start.to, true)", "ctl.signal, start.to)", UNIT, "goes_through"),
    "the caller's own end": (NET, 'if (signal) signal.addEventListener("abort", given);', "", UNIT, "caller_ends"),
    "a changed status": (NET, "if (head && head.status !== res.status)", "if (false)", UNIT, "in_its_body"),
    "the 90 s": (APP, "timer = setTimeout(function () { reject(why); ctl.abort(why); }, TAP_ANSWER_MS);", "", PAGE, "leaves_its_place"),
    "the end of its request": (APP, "reject(why); ctl.abort(why);", "reject(why);", PAGE, "never_answered"),
    "by the page's own timer": (APP, "reject(why); ctl.abort(why);", "ctl.abort(why);", PAGE, "leaves_its_place and dead"),
    "a goal over the cap": (APP, 'showToast(said, "info");', "", PAGE, "said_at_the_map"),
    "a look that sent nothing": (APP, "if (!hold.stepped) {", "if (false) {", PAGE, "pressed_again"),
    "health, its body too": (APP, "health = await res.json();     //", "clearTimeout(timer); health = await res.json();     //", PAGE, "hangs_in_its_body"),
    "an ended read counts no longer": (NET, "if (!waits) { end(); ctl.abort(", "if (!waits) { ctl.abort(", UNIT, "never_settles"),
    "an ended post counts no longer": (NET, 'if (opts.signal) opts.signal.addEventListener("abort", over);', "", UNIT, "never_settles"),
    "a dropped health read's limit": (APP, "signal: ctl.signal }, { waits: limit });\n        if (!res.ok)", "signal: ctl.signal });\n        if (!res.ok)",
                                      PAGE, "loses_no_robot"),
    "a dropped battery read's limit": (APP, 'cache: "no-store" }, { waits: limit });', 'cache: "no-store" });', PAGE, "loses_no_robot"),
    "a touch that waits for no scroll": (APP, "if (press && press.acted && press.dropped && e.cancelable) e.preventDefault();", "", PAGE, "goes_at_once and touch"),
    "a STOP to go again keeps its click": (APP, "press.acted && press.dropped", "press.dropped", PAGE, "keeps_its_click"),
    "no such words under a STOP": (APP, 'if (why !== "stop") tapNotSent(', "tapNotSent(", PAGE, "pressed_again"),
    "a whole second each time": (NET, "clearTimeout(one.late);", "", UNIT, "dropped_twice"),
    "a fault stays in the counting": (NET, "try { what(); } catch (e) { fault(e); }", "what();", PAGE, "taps_room_loses"),
    "two that hang again": (NET, "one.late = setTimeout(function () { if (o.again.delete(one)) askAgain(o); }, READ_AGAIN_MS);", "", UNIT, "hang_again"),
    "never said as not sent": (APP, "if (e.noAnswer) { sayNoAnswer(actionLabel", "if (false) { sayNoAnswer(actionLabel", PAGE, "never_answered"),
    "a goal given up": (APP, 'if (e.noAnswer) { sayNoAnswer("GOAL"', 'if (false) { sayNoAnswer("GOAL"', PAGE, "leaves_its_place and goal"),
    "a look given up": (APP, "if (e.noAnswer) {\n          sayNoAnswer(", "if (false) {\n          sayNoAnswer(", PAGE, "leaves_its_place and look"),
    "no answer is no refusal": (APP, ' || reason === "no_answer") return;', ") return;", PAGE, "leaves_its_place and start"),
    "the line": (APP, "} else if (state.connected && state.tapNote && performance.now() < state.tapNote.until) {",
                 "} else if (false) {", PAGE, "beside_the_controls and mouse"),
    "gone after 3 s": (APP, "setTimeout(renderDriveNote, TAP_NOTE_MS + 10);", "", PAGE, "beside_the_controls and mouse or comes_back"),
    "the calm color": (APP, '      kind = "calm";\n    } else if (state.connected && state.driveRefusal)',
                       "    } else if (state.connected && state.driveRefusal)", PAGE, "beside_the_controls and mouse"),
    "the entry in the log": (APP, '    logEntry(label, false, words, "over_cap");\n', "", PAGE,
                             "beside_the_controls and mouse"),
    "NOT SENT": (APP, '    over_cap: "NOT SENT", ', "    ", PAGE, "beside_the_controls and mouse"),
    "its calm entry": (APP, "preempted: true, over_cap: true }", "preempted: true }", PAGE, "beside_the_controls and mouse"),
    "a refusal comes back": (APP, 'if (reason === "over_cap" || ', "if (", PAGE, "comes_back"),
    "a new refusal at once": (APP, "      state.tapNote = null; ", "      ", PAGE, "takes_the_line"),
    "Engineer mode's words": (APP, 'words = words || t("tap.overCap", {action: label, n: taps.most});', 'words = words || t("tap.overCap", {});', PAGE,
                              "beside_the_controls and mouse"),
}


def main():
    kept, bad, asked = 0, [], sys.argv[1:]
    parts = {n: v for n, v in PARTS.items() if not asked or n in asked}
    for name, (path, old, new, tests, k) in parts.items():
        was = path.read_text()
        assert was.count(old) == 1, (name, was.count(old))
        path.write_text(was.replace(old, new))
        try:
            out = subprocess.run([sys.executable, "-m", "pytest", tests, "-k", k, "-q", "-n", "4", "-p", "no:cacheprovider"],
                                 capture_output=True, text=True, env={**os.environ, "COLUMNS": "300"}).stdout
        finally:
            path.write_text(was)
        lines = re.findall(r"^FAILED [^:]+::(\S+)(.*)", out, re.M)
        failed = sorted({n for n, why in lines if "Void" not in why})
        print(f"{name}: {out.strip().splitlines()[-1]}; {', '.join(failed) or 'NOTHING FAILED'}"
              + (f" (void: {len(lines) - len(failed)})" if len(lines) > len(failed) else ""), flush=True)
        kept += bool(failed)
        bad += [] if failed else [name]
    print(f"\n{kept} of {len(parts)} parts are held by a test; not held: {bad or 'none'}")


if __name__ == "__main__":
    main()
