# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/timing_tests.py

3.255: the tests whose verdict is a wall-clock number, marked `timing` by
tests/conftest.py. The push gate's fast tier (parallel, beside every other
session's load) leaves them out; a serial pass under the exclusive desktop
lock runs them right after (tools/plan_section.py run_tests), so they
measure the code, not the neighbours (3.79: a number taken at load above
~4 is invalid).

An entry is a node id without its parameters (`tests/f.py::test_x` marks
every `test_x[...]`; a class's tests are `tests/f.py::Class::test_x`) or a
whole file (`tests/f.py`). `tests/test_timing_gate.py` fails on an entry
that matches no collected test, so a rename cannot drop one back into the
fast tier unseen. Tests in SLOW_FILES, the UI and the live files are not
listed: the fast tier never runs them, and the nightly runs them serially.

Classes, from the 2026-11-30 inventory (3.255's file has the reasons):
R -- a real-time behaviour bar (a stop, heartbeat or reply within X s);
B -- a micro-benchmark (a cost under X ms).
New tests: mark them inline with `@pytest.mark.timing` instead.
"""

TIMING_TESTS = [
    # 3.296.B: the whole file starts the body's and sensors' own programs (SimPrograms);
    # see PARAM_MARKED below for why those run apart from the parallel fast tier.
    "tests/test_sim_body_process.py",
    "tests/test_board_http.py::test_a_connection_the_board_closed_while_idle_is_not_a_failure",  # R
    "tests/test_board_http.py::test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels",  # R
    "tests/test_board_http.py::test_a_stop_returns_at_once_and_lands_within_150_ms",  # R
    "tests/test_board_http.py::test_a_wheel_command_never_waits_on_the_network",  # B
    "tests/test_board_http.py::test_it_drives_a_metre_and_the_serial_line_carries_no_command",  # R
    "tests/test_board_http.py::test_one_lost_request_does_not_trip_the_heartbeat",  # R
    "tests/test_bridge_keepalive.py::test_a_timeout_is_reported_as_a_timeout_and_not_retried",  # R
    "tests/test_camera_stream.py::test_a_source_that_stops_is_stale_within_one_second",  # R
    "tests/test_camera_stream.py::test_an_unplugged_camera_delivers_again_within_three_seconds_of_replug",  # R
    "tests/test_camera_stream.py::test_serves_the_newest_frame_with_its_capture_stamp",  # R
    "tests/test_camera_stream.py::test_the_factory_builds_the_fake_camera_under_sim_camera_fake",  # R
    "tests/test_cloud_health.py::test_13_the_arrival_tick_stays_within_b32s_deadline",  # R
    "tests/test_cloud_health.py::test_2_once_started_the_watch_still_skips_a_cloudless_mission",  # R
    "tests/test_cloud_health.py::test_2_the_watch_probes_only_while_active_and_no_faster_than_its_interval",  # R
    "tests/test_cloud_health.py::test_3_a_dead_health_with_a_live_navigate_changes_nothing",  # R
    "tests/test_cloud_health.py::test_4_during_the_late_wait_only_the_late_check_probes",  # R
    "tests/test_cloud_health.py::test_7_and_9_a_hanging_cloud_parks_sooner_with_one_call_in_flight",  # R
    "tests/test_cloud_health.py::test_review_a_spent_cap_refuses_without_waiting_for_a_call_still_out",  # R
    "tests/test_failsafes.py::test_the_tick_hang_drill_runs_a_step_before_freezing",  # R
    "tests/test_fake_esp32.py::test_a_severed_host_stops_on_the_boards_own_heartbeat",  # R
    "tests/test_fake_esp32.py::test_t130_sends_one_base_frame",  # R
    "tests/test_fake_esp32.py::test_t131_turns_continuous_feedback_off_and_on",  # R
    "tests/test_fake_esp32.py::test_wheels_over_the_wire",  # R
    "tests/test_fast_stall.py::test_c2_nav2_held_against_a_wall_reads_as_vetoed_on_the_goal_route",  # R
    "tests/test_goal_lease.py::test_a_silent_brains_goal_ends_within_its_lease_and_latches_autonomy",  # R
    "tests/test_goal_lease.py::test_another_navigator_beating_as_brain_does_not_keep_a_dead_ones_lease",  # R
    "tests/test_intervention_log.py::test_a_hung_pose_read_holds_the_writer_only_its_own_deadline",  # R
    "tests/test_intervention_log.py::test_the_stop_does_not_wait_on_the_pose_read",  # R
    "tests/test_local_vlm.py::test_d9_a_deadline_after_the_decision_keeps_the_score_without_a_box",  # R
    "tests/test_local_vlm.py::test_d9_box_no_ends_at_the_decision_with_no_box",  # R
    "tests/test_local_vlm.py::test_deadline_cancels_and_the_driver_stays_usable",  # R
    "tests/test_local_vlm.py::test_f_direction_deadline_and_identity_unchanged_after",  # R
    "tests/test_local_vlm.py::test_http_answers_and_reports_health",  # R (a load flake, 2026-11-30)
    "tests/test_local_vlm.py::test_the_deadline_bounds_the_reply_even_before_the_first_token",  # R
    "tests/test_local_vlm.py::test_yes_is_scored_and_cancelled_at_the_decision",  # R
    "tests/test_local_vlm_down.py::test_c2_a_refused_connection_is_quick_with_the_real_client",  # R
    "tests/test_local_vlm_down.py::test_c3_up_within_one_probe_and_asked_first_again",  # R
    "tests/test_local_vlm_down.py::test_review3_generations_are_even_at_rest",  # R
    "tests/test_map_persist.py::test_at_rest_with_no_goal_the_swap_is_at_once",  # R
    "tests/test_map_persist.py::test_the_swap_waits_for_rest_and_no_live_goal",  # R
    "tests/test_map_reply_off_loop.py::test_a_big_map_reply_never_stalls_the_event_loop",  # B
    "tests/test_mission_ends.py::test_a_draining_board_ends_a_mission_out_of_budget_within_two_seconds",  # R
    "tests/test_mission_ends.py::test_stop_ends_cancelled_by_stop_with_the_wheels_at_zero",  # R
    "tests/test_mission_ends.py::test_stop_never_waits_on_the_report_s_map_read",  # R
    "tests/test_mission_ends.py::test_the_fake_board_drains_its_battery_and_the_host_reads_it",  # R
    "tests/test_oakd_depth.py::test_fresh_frames_are_published_and_aged",  # R
    "tests/test_oakd_depth.py::test_freshness_is_arrival_and_age_is_capped",  # R
    "tests/test_offline_mode.py::test_4_a_hanging_cloud_parks_for_a_bounded_time",  # R
    "tests/test_pan_tilt.py::test_a_look_while_the_wheels_turn_does_not_wait",  # R
    "tests/test_pan_tilt.py::test_a_lost_command_is_never_reported_reached_and_raises_a_fault",  # R
    "tests/test_pan_tilt.py::test_a_step_adds_to_the_last_goal_and_stops_at_the_limit",  # R
    "tests/test_pan_tilt.py::test_at_rest_the_frame_carries_the_measured_pan",  # R
    "tests/test_pan_tilt.py::test_every_gimbal_command_is_inside_the_limits",  # R
    "tests/test_pan_tilt.py::test_the_command_moves_the_servos_in_any_module_type_at_their_speed",  # R
    "tests/test_pan_tilt.py::test_the_look_buttons_route_turns_the_camera",  # R
    "tests/test_pan_tilt.py::test_the_set_up_turns_the_report_on_and_centres_the_camera",  # R
    "tests/test_pan_tilt.py::test_tilt_steps_stay_inside_the_limits_and_looks_level_them",  # R
    "tests/test_pan_tilt.py::test_while_moving_the_report_is_where_the_servo_is_not_the_goal",  # R
    "tests/test_person_stop.py::test_a_persons_goal_or_a_scripts_after_a_stop_is_accepted_and_drives",  # R
    "tests/test_person_stop.py::test_a_persons_second_press_is_not_muted_by_the_first_ones_end",  # R
    "tests/test_person_stop.py::test_a_persons_verb_during_the_stops_loop_drives_then_the_hold_returns",  # R
    "tests/test_person_verb_ends_goal.py::test_under_ros_drive_a_persons_move_runs_and_nav2_stays_held",  # R
    "tests/test_refused_goal_hold.py::test_a_stop_during_a_goal_in_flight_ends_whichever_goal_nav2_holds",  # R
    "tests/test_refused_goal_hold.py::test_an_accepted_goal_after_a_stop_drives_and_is_never_cancelled_by_it",  # R
    "tests/test_refused_goal_hold.py::test_of_two_taps_around_a_stop_only_the_later_one_is_sent",  # R
    "tests/test_review_376a.py::test_a_second_stop_answers_while_the_bridge_hangs",  # R
    "tests/test_review_376b.py::test_a_malformed_feedback_line_does_not_kill_the_reader",  # R
    "tests/test_review_376b.py::test_a_non_finite_wheel_speed_is_dropped_not_integrated",  # R
    "tests/test_review_376b.py::test_an_overflowing_speed_is_dropped_too",  # R
    "tests/test_review_376f.py::test_f3_a_replay_stops_sending_frames_at_its_deadline",  # R
    "tests/test_review_376g.py::test_g1_a_probe_never_waits_on_a_call_still_out",  # R
    "tests/test_review_376h1.py::test_f4_the_fallback_clock_starts_at_the_first_usable_pair",  # R
    "tests/test_review_376h1.py::test_q2_a_slow_board_still_gets_a_start_truth_and_is_not_polled_hard",  # R
    "tests/test_review_376h1.py::test_r4_r5_mid_turn_with_no_new_odometry_the_anchor_still_holds",  # R
    "tests/test_review_376k1.py::test_a_reading_no_pack_gives_is_no_reading",  # R
    "tests/test_review_376m2.py::test_a_slow_reply_is_aged_from_its_snapshot_when_the_program_says",  # R
    "tests/test_room_prior.py::test_a_late_reply_misses_the_start_and_is_cached_for_the_next",  # R
    "tests/test_room_prior_start.py::test_a_failed_call_starts_the_mission_with_no_prior",  # R
    "tests/test_ros_drive.py::test_a_hung_bridge_does_not_delay_the_stop",  # R
    "tests/test_ros_fallback.py::test_criterion_1_the_mission_ends_when_ros_dies",  # R
    "tests/test_ros_fallback.py::test_criterion_2_a_person_can_drive_on_the_fallback",  # R
    "tests/test_ros_silent_stop.py::test_a_hiccup_under_ros_silence_changes_nothing",  # R
    "tests/test_ros_silent_stop.py::test_a_standing_ros_command_stops_at_ros_silence",  # R
    "tests/test_ros_silent_stop.py::test_the_fallback_drives_after_the_silent_stop",  # R
    "tests/test_rover_hazard_kit.py::test_a_hung_detector_is_never_queued_behind",  # R
    "tests/test_rover_tools.py::test_the_camera_check_reads_the_fake_camera_through_the_stream",  # R
    "tests/test_serial_open.py::test_a_port_that_never_drains_configures_within_the_bound",  # R
    "tests/test_serial_open.py::test_open_serial_leaves_a_blocking_raw_port",  # R
    "tests/test_serial_open.py::test_the_lidar_open_never_waits_on_the_line",  # R
    "tests/test_shutdown.py::test_powering_off_is_announced_before_the_command_runs",  # R
    "tests/test_sim_body_process.py::test_a_forward_verb_moves_the_simulated_body",  # R
    "tests/test_sim_body_process.py::test_the_physics_program_dying_stops_the_wheels",  # R
    "tests/test_sim_body_process.py::test_the_sensor_program_dying_blinds_the_vet_in_time",  # R
    "tests/test_speed_limit_3250.py::test_c2_ross_wheel_commands_ride_at_or_under_the_cap",  # R
    "tests/test_speed_limit_3250.py::test_c3_the_cap_lapses_within_one_tick_of_its_ttl",  # R
    "tests/test_stairs_guard.py::test_the_wheel_loop_stops_a_standing_command_at_the_line",  # R
    "tests/test_stairs_watch.py::test_a_slow_vlm_never_holds_the_caller",  # R
    "tests/test_stairs_watch.py::test_an_eye_that_fails_or_hangs_with_stairs_in_marks_nothing",  # R
    "tests/test_stale_scan_forward.py::test_the_wheel_loop_stops_it_and_it_does_not_resume",  # R
    "tests/test_stall_and_scrub.py::test_a_blocked_pivot_on_the_fake_board_ends_stalled",  # R
    "tests/test_stall_and_scrub.py::test_a_snagged_wall_clock_verb_ends_stalled_promptly",  # R
    "tests/test_stall_and_scrub.py::test_the_fake_board_ignores_a_scrub_setting",  # R
    "tests/test_stop_cancels_goal.py::test_a_new_goal_after_a_stop_drives",  # R
    "tests/test_stop_cancels_goal.py::test_a_stop_never_waits_on_the_bridge",  # R
    "tests/test_teleop_robot.py::test_get_camera_frame_is_a_repeatable_read_not_a_single_use_cursor",  # R
    "tests/test_teleop_robot.py::test_get_camera_frame_stalls_immediately_once_past_the_deadline",  # R
    "tests/test_tiered_frames.py::test_review2_on_the_clouds_turn_the_arrival_does_not_wait_for_a_frame_question",  # R
    "tests/test_tiered_frames.py::test_review2_the_arrival_does_not_wait_out_a_frame_questions_cloud_call",  # R
    "tests/test_tilt_guard.py::test_the_fake_boards_imu_reaches_hardware_robot_within_half_a_degree",  # R
    "tests/test_tilt_guard.py::test_the_wheel_loop_trips_backs_away_and_holds",  # R
    "tests/test_watchdog_integration.py::test_commands_faster_than_the_timeout_keep_it_quiet",  # R
    "tests/test_watchdog_integration.py::test_the_watchdog_loop_reports_that_it_is_still_running",  # R
    "tests/test_watchdog_reason.py::test_a_brain_that_goes_silent_mid_mission_is_a_trip",  # R
    "tests/test_watchdog_reason.py::test_a_close_stops_retrying_at_its_window",  # R
    "tests/test_watchdog_reason.py::test_a_hang_is_caught_while_the_actuator_keeps_the_watchdog_fed",  # R
    "tests/test_watchdog_reason.py::test_a_lost_final_stop_is_no_false_trip",  # R
    "tests/test_watchdog_reason.py::test_a_normal_end_sends_exactly_one_close",  # R
    "tests/test_watchdog_reason.py::test_a_persons_stop_is_kept_beside_the_watchdogs_record",  # R
    "tests/test_watchdog_reason.py::test_a_verbs_end_is_the_brains_last_word",  # R
    "tests/test_watchdog_reason.py::test_the_watchdog_records_one_firing_per_silence",  # R
    "tests/test_wheels_command.py::test_criterion_1_a_standing_forward_command_stops_short_of_the_wall",  # R
]


# 3.296.B: a parameter, not a test. A test run against `hardware_remote_body`
# drives a body whose motor board and sensors are separate PROCESSES
# (tests/conftest.py SimPrograms). On a loaded box an unscheduled process is
# silent for longer than the 0.25 s wheel-feedback window (3.34), and the
# product correctly refuses to move: four failures in about ten real `ready`
# runs on 2026-12-02, each from a different container, on branches that touch
# nothing under robot/ or sim/ (WheelFeedbackLost "no feedback 0.25 s"; once
# "camera pan unknown"). The verdict depends on that process getting the CPU, so
# these copies run in the serial timing pass; the other backends' copies of the
# same tests stay in the fast tier. Sightings: 3.282
# `test_distance_travelled_never_goes_backwards`, 3.260.H
# `test_turn_methods_return_a_dict_named_after_themselves` and
# `test_turns_accept_an_angle`, 3.293 `test_sim_body_process.py::
# test_the_sim_extras_answer_through_the_process_boundary`. Limits untouched.
PARAM_MARKED = ("hardware_remote_body",)


def is_listed(nodeid: str) -> bool:
    """Whether `nodeid` (pytest's, relative to the repo) is in TIMING_TESTS, or
    runs against a parameter in PARAM_MARKED."""
    path, _, rest = nodeid.partition("::")
    params = rest.partition("[")[2].rstrip("]")
    return (path in _FILES or f"{path}::{rest.split('[', 1)[0]}" in _IDS
            or params in PARAM_MARKED)


_FILES = {e for e in TIMING_TESTS if "::" not in e}
_IDS = {e for e in TIMING_TESTS if "::" in e}
