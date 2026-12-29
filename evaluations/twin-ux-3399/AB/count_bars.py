# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AB's and 3.399.AC's counted run: 3.399.AA's (../AA/count_bars.py: 20 runs a
case, each a pytest of its own, four at a time), with this table of cases.

    python evaluations/twin-ux-3399/AB/count_bars.py <folder for each run's whole text>
    python evaluations/twin-ux-3399/AB/count_bars.py --list
"""
import importlib.util
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("count_aa", HERE.parent / "AA/count_bars.py")
aa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aa)

NEW, SECOND, STATUS = "stop_press_3399", "second_tap_3399", "twin_status_3399"
# bar: (cases, [(file, what the test's name and its case match)])
BARS = {
    "B1": (5, [(SECOND, "a_second_finger_on_a_stop_stops")]),
    "B2": (10, [(NEW, "a_stop_goes_as_the_finger_lands")]),
    "B3": (4, [(NEW, "the_lift_on_(start_after_the_presss|the_map_after_the_bars|record_after_closes)_stop")]),
    "B4": (18, [(NEW, "a_stop_with_no_press")]),
    "B4b": (3, [(NEW, "enter_held_is_one_stop")]),
    "B5": (5, [(NEW, "a_press_that_scrolls_is_a_stop_and_says_so")]),
    "B6": (2, [(NEW, "a_second_finger_while_the_first_scrolls")]),
    "B7": (3, [("dpad_hold", "stop_during_a_hold_stops_at_once_and_nothing_drives_after"),
               ("joystick_3335", "stop_wins_at_once_and_nothing_drives_after")]),
    "B8": (3, [(NEW, "two_quick_taps_by_touch")]),
    "B9": (6, [(NEW, "a_finger_down_on_start_that_scrolls|a_scroll_that_begins_beside_stop|the_mouses_right_button_on_stop"
                     "|a_tap_on_start_starts_at_the_lift|a_tap_on_a_stops_neighbor")]),
    "B11": (11, [(NEW, "a_press_whose_handler_throws_stops_as_it_lifts|a_second_finger_whose_press_throws_stops_as_it_lifts"
                      "|a_press_and_a_lift_that_throw_leave_the_stop_to_the_click")]),
    "B12": (2, [(NEW, "a_click_with_no_press_after_a_tap_stops_too")]),
    "B10": (37, [
        (STATUS, "a_second_tap_on_a_stop_the_autopilot_missed_starts_no_search"                      # 1
                 "|a_stop_that_reached_neither_server_is_tapped_again_and_ends_the_search"),         # 12
        (SECOND, "a_tap_just_after_the_end_is_a_stop.*-own-|down_on_stop_up_on_start"                # 2, 3
                 "|down_on_stopping_up_on_start|enter_held_on_stop_is_one_stop|space_down_on_stop_up_on_start"      # 3, 4
                 "|records_button_twice_by_keyboard|a_tap_where_the_stop_bar_was_is_no_goal"         # 5, 6
                 "|a_second_stop_reaches_the_autopilot|a_cancel_after_the_wait_gave_up_starts_nothing"              # 7, 8
                 "|a_wanted_(start|go_check|goal_where_the_bar_was)_goes_after_two_seconds.*(own|failed|drive-elsewhere)"  # 9
                 "|an_old_press_does_not_judge_a_later_click|a_resting_finger_is_not_another_ones_press"            # 11c, 13
                 "|two_quick_taps_on_a_stop")]),                                                     # 14
    "C1": (3, [(NEW, "a_tap_on_stop_while_a_start_waits_is_a_stop")]),
    "C2": (1, [(NEW, "waiting_becomes_stop_when_a_search_runs")]),
    "C3": (2, [(NEW, "waiting_with_no_search_only_cancels")]),
    "C4": (1, [(NEW, "the_canceled_start_leaves_stopping_alone")]),
    "C5": (3, [(NEW, "the_other_stops_while_a_start_waits")]),
    "C6": (1, [(NEW, "a_wanted_start_after_that_stop")]),
    "C7": (6, [(NEW, "waiting_turns_to_stop_under_a_press|the_waiting_start_meets_a_press")]),
}


def cases():
    files = sorted({f"tests/test_ui_{f}.py" for _, parts in BARS.values() for f, _ in parts})
    got = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", *files], cwd=aa.ROOT,
                         capture_output=True, text=True)
    every = [i for i in got.stdout.splitlines() if "::" in i]
    out, wrong = [], []
    for bar, (n, parts) in BARS.items():
        mine = [i for i in every for f, name in parts if re.match(rf"tests/test_ui_{f}\.py::test_({name})", i)]
        out += [(bar, i) for i in mine]
        wrong += [] if len(mine) == n else [(bar, n, len(mine))]
    if got.returncode or wrong or len({i for _, i in out}) != len(out):
        sys.exit(f"the cases are not the table's: exit {got.returncode}, (bar, wanted, found) {wrong}")
    return out


if __name__ == "__main__":
    aa.cases = cases
    sys.exit(aa.main())
