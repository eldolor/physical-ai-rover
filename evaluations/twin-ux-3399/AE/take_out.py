# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AE: each part of the page's change taken out in turn. At least one test must fail each time, or the part goes.
A run that was void is no failure. Run it in a worktree of its own: it rewrites web-twin/ and puts it back.
Arguments pick the parts by their names.

    python evaluations/twin-ux-3399/AE/take_out.py > take-out.txt
"""
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("ad_take_out", pathlib.Path(__file__).parents[1] / "AD/take_out.py")
ad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ad)
APP, NET, UNIT, PAGE = ad.APP, ad.NET, ad.UNIT, "tests/test_ui_slow_reads_3399.py"

ad.PARTS = {
    "the free place": (NET, "if (o.open.size >= PLACES_FOR_READS && !o.stuck) return false;", "", UNIT, "sixth_read"),
    "the posts in its count": (NET, "      opened(o, one);\n      const over", "      const over", UNIT, "post_counts_among"),
    "the order of the list": (NET, "    else o.waiting.push(one);", "    else o.waiting.unshift(one);", UNIT, "sixth_read"),
    "keep": (NET, "if ((how && how.keep) || (signal", "if ((signal", UNIT, "kept_read_waits"),
    "a limit stands still": (NET, "      if (waits) standsStill(one);\n", "", UNIT, "limit_stands"),
    "the 1 s of the limits": (NET, "one.lapse = null; one.says(false); }, LIMIT_STANDS_MS", "}, LIMIT_STANDS_MS", UNIT, "limit_stands"),
    "the room at a drive post": (APP, ', "/wheels": FOR_TAP };', " };", PAGE, "one_address"),
    "the one frame": (APP, "if (was && was.from === from &&", "if (false && was.from === from &&", PAGE, "piles_up and r3 and not h1"),
    "the frame that is asked again": (APP, "if (mine.again && state.brainPollTimerId && viewSource() === from) watchFrameOnce();", "",
                                      PAGE, "next_frame"),
    "its 8 s": (APP, "const frame = await fetchFrame(DRIVE_FRAME_MS);", "const frame = await fetchFrame();", PAGE, "makes_way"),
    "one that never settles": (APP, " && Date.now() - was.at < DRIVE_FRAME_MS + 500) {", ") {", PAGE, "makes_way"),
    "the ending's own frame": (APP, "wasRunning && !status.running ? showWatchFrame() : watchFrameOnce();", "watchFrameOnce();",
                               PAGE, "from_after_it"),
    "the poll waits for no frame": (APP, "      if (status.running) return;\n      await frame;", "      await frame;", PAGE, "piles_up"),
    "the 5 s": (NET, "      o.stuck = true;\n", "", UNIT, "five_that_hang"),
    "the 5 s run on": (NET, "if (o.stuckTimer || o.stuck || !o.waiting.length) return;",
                       "if (!o.waiting.length) notStuck(o);\n    if (o.stuckTimer || o.stuck || !o.waiting.length) return;", UNIT, "five_that_hang"),
    "the poll is no sign of a place": (NET, "if (!one.beside) notStuck(o);", "notStuck(o);", UNIT, "five_that_hang"),
    "the cap comes back": (NET, "    if (o.open.size < PLACES_FOR_READS) o.stuck = false;\n", "", UNIT, "five_that_hang"),
    "the STOP's hold, over one that waits and a new one": (NET, "while (!o.hold) {", "while (true) {", UNIT, "room_for_a_stop_is_held"),
    "the STOP's hold, as a place closes": (NET, "while (!o.hold) {", "while (true) {", UNIT, "closes_in_the_hold"),
    "the STOP's hold, over the 5 s": (NET, "while (!o.hold) {", "while (!o.hold || o.stuck) {", UNIT, "end_no_hold"),
    "the poll beside the five": (NET, "if (one.beside) return true;", "", UNIT, "beside_the_five"),
    "the poll asks for it": (APP, "undefined, statusPlace());\n    } catch", "undefined, {});\n    } catch", PAGE, "piles_up"),
    "its place at the front": (NET, "if (one.first || one.beside)", "if (one.beside)", UNIT, "before_all_others or at_the_lift"),
    "the front is asked for": (APP, "{ beside: !held, first: held }", "{ beside: !held }", PAGE, "one_address"),
    "the flag of the press": (APP, "const held = hold.driving && !hold.look;", "const held = false;", PAGE, "one_address"),
    "/health and /battery before the rest": (NET, "r.early ? 1 : 2", "2", UNIT, "before_whom"),
    "the same, on the page": (NET, "r.early ? 1 : 2", "2", "tests/test_ui_stop_queue_3399.py", "two_seconds"),
    "whole as they go": (NET, "    one.stood = false;\n    one.says(false);", "    if (one.dropped) one.says(false);", UNIT, "limit_stands"),
    "a later room does not end the hold": (NET, "if (!mine.left.size) over();", "over();", UNIT, "later_room"),
    "findPolicy() beside": (APP, "signal: ctl.signal }, { beside: true });\n      return res", "signal: ctl.signal });\n      return res",
                            PAGE, "asks_for_its_policy"),
    "a walk's status beside": (APP, "undefined, statusPlace());\n    if (state.recordByBrain", "undefined);\n    if (state.recordByBrain", PAGE, "a_walk_reads"),
    "S5: the room as the finger lifts": (APP, "      net.makeRoom(state.serverUrl, STOP_ROOM, zeroed);", "",
                                         "tests/test_ui_stop_queue_3399.py", "letting_go and post-waits"),
    "the frame's limit stands still": (APP, "Object.assign({}, how, { waits: limit })", "how", PAGE, "frame_waits_with"),
    "the wheels' size": (APP, 'apiGet("/wheels", GEOMETRY_ANSWER_MS, null, { beside: true })', 'apiGet("/wheels", GEOMETRY_ANSWER_MS)',
                         PAGE, "first_press"),
    "one given up before it was sent": (NET, " || (signal && signal.aborted)) {", ") {", UNIT, "ended_already"),
    "a fetch that throws": (NET, """      new Promise(function (yes) {
        yes(fetcher(url, Object.assign({}, asked, { signal: mine.signal })));
      }).then(""", "      fetcher(url, Object.assign({}, asked, { signal: mine.signal })).then(", UNIT, "whose_fetch_throws"),
}

if __name__ == "__main__":
    ad.main()
