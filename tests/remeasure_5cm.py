# SPDX-License-Identifier: AGPL-3.0-only
"""tests/remeasure_5cm.py -- 3.370 (the user, 2026-12-10 evening): the stop
distance (`safety.min_distance_cm`, the brain's `min_distance_cm`,
`DEFAULT_MIN_DISTANCE_CM`) became 5 cm, from 20, after the Rover's runs that
night. These tests pin numbers measured at 20 cm (safety bars, simulator
sweeps, pinned values). By the user's decision they are skipped, not
rewritten, until they are re-measured at 5 cm on 2026-12-12; each is then
updated from its new measurement or recorded as failed, and this list goes.

Re-measured and FAILED at 5 cm, kept here (each test's docstring and its
section file say why):
* `test_wheels_command.py::test_criterion_1_...`: 3.422, the progress half
  (`docs/plans/ros-alignment/3.422-remeasure-5cm-safety.md`, case 2).
"""

REMEASURE = frozenset("""
tests/test_body_outline_3325.py::test_a_small_room_clearance_in_the_goals_cells_runs_no_cut
tests/test_body_outline_3325.py::test_small_rooms_switch_off
tests/test_body_outline_3325.py::test_the_small_room_reach_is_called_at_the_bodys_clearance[body0-0.25]
tests/test_body_outline_3325.py::test_the_small_room_reach_is_called_at_the_bodys_clearance[body1-0.28]
tests/test_disc_movers.py::test_a3_one_mission_reruns_to_the_bit
tests/test_dock_navigator.py::test_g4_off_ends_as_dev_did[12]
tests/test_dock_return.py::test_no_nav2_is_skipped_never_guessed
tests/test_goal_policy_sweep.py::test_rooms_as_wired_holds_its_selection_numbers
tests/test_goal_policy_sweep.py::test_the_network_holds_its_test_set_numbers
tests/test_held_3230.py::test_two_seeded_held_missions_repeat[0]
tests/test_held_3230.py::test_two_seeded_held_missions_repeat[10]
tests/test_inventory_edge_3204.py::test_the_code_still_makes_the_recorded_rows
tests/test_inventory_precision_3167.py::test_the_floor_band_shortens_a_forward_in_the_sweeps_first_mission
tests/test_local_arrival.py::test_o_async_the_local_box_tracks_and_finds_it
tests/test_low_step_3230.py::test_b4_two_seeded_missions_repeat[scaled_house-11]
tests/test_low_step_3230.py::test_b4_two_seeded_missions_repeat[scaled_house-4]
tests/test_metered_nav.py::test_house_36_arm_r_is_the_same_whichever_way_the_end_races
tests/test_mission_ends.py::test_the_coverage_estimate_is_within_two_points_of_truth_at_the_end_of_a_search[complex_house]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.0-None]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.1-None]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.2-None]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.3-None]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.4-None]
tests/test_near_field_3252.py::test_n3a_a_sock_on_the_way_is_marked[1.5-None]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.25-box-0.05]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.25-sock-0.03]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.2-box-0.05]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.2-sock-0.03]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.35-box-0.05]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.35-sock-0.03]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.3-box-0.05]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.3-sock-0.03]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.4-box-0.05]
tests/test_near_field_3252.py::test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off[0.4-sock-0.03]
tests/test_procthor_sweep.py::test_explore_ends_cleanly_and_finds_in_new_houses
tests/test_remote_robot.py::test_return_shapes_match_the_in_process_backend
tests/test_server.py::test_health_reports_the_configured_min_distance_cm
tests/test_small_rooms_3173.py::test_3172e_a_held_refusal_is_sent_again_uncounted_then_counts_past_its_wait
tests/test_small_rooms_3173.py::test_3172e_a_held_refusal_is_waited_through_not_counted
tests/test_small_rooms_3173.py::test_amendment3_review2_a_tried_goal_never_marks_the_room_behind_a_wall
tests/test_small_rooms_3173.py::test_amendment3_review_a_region_is_tried_even_once_its_goal_cell_is_reached
tests/test_small_rooms_3173.py::test_amendment3_two_small_rooms_in_one_piece_with_goal_stops
tests/test_small_rooms_3173.py::test_a_survey_sends_one_goal_into_the_room_no_goal_can_stand_in
tests/test_small_rooms_3173.py::test_each_room_once
tests/test_small_rooms_3173.py::test_review_a_refused_goal_is_given_up_after_its_tries
tests/test_small_rooms_3173.py::test_review_a_whole_survey_sends_one_goal_into_each_small_room
tests/test_small_rooms_3173.py::test_thermos1_a_room_stood_in_stays_stood_in_once_a_stop_reaches_where_it_stood
tests/test_small_rooms_3173.py::test_thermos1_review_passing_a_room_s_door_is_not_standing_in_it
tests/test_small_rooms_3173.py::test_thermos2_a_tried_goal_whose_cell_is_no_longer_free_still_marks_its_room
tests/test_survey_sweep.py::test_label_calls_and_where_labels_land_do_not_regress[rooms]
tests/test_survey_sweep.py::test_label_calls_and_where_labels_land_do_not_regress[spacing]
tests/test_tight_home_3228.py::test_the_sweep_one_nook_before_and_after
tests/test_walk_dist_sweep.py::test_every_walk_of_the_sim_surveys_gives_the_old_distances
tests/test_wheels_command.py::test_criterion_1_a_standing_forward_command_stops_short_of_the_wall
""".split("\n")) - {""}

REASON = "3.370: measured at a 20 cm stop distance; re-measure at 5 cm (the user, 2026-12-10)"


def is_listed(nodeid: str) -> bool:
    return nodeid in REMEASURE
