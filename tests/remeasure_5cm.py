# SPDX-License-Identifier: AGPL-3.0-only
"""tests/remeasure_5cm.py -- 3.370 (the user, 2026-12-10 evening): the stop
distance (`safety.min_distance_cm`, the brain's `min_distance_cm`,
`DEFAULT_MIN_DISTANCE_CM`) became 5 cm, from 20, after the Rover's runs that
night. These tests pin numbers measured at 20 cm (safety bars, simulator
sweeps, pinned values). By the user's decision they are skipped, not
rewritten, until they are re-measured at 5 cm on 2026-12-12; each is then
updated from its new measurement or recorded as failed, and this list goes.

3.422 split `test_wheels_command.py::test_criterion_1_...` (session
management, M14, 2026-12-25): its safety half runs again; its progress half,
FAILED at 5 cm, is `test_criterion_1_progress_...`, skipped in place with
its own reason (`docs/plans/ros-alignment/3.422-remeasure-5cm-safety.md`,
case 2).

3.423 (2026-12-25) took the 20 of the body outline, small rooms, dock, remote
robot and server (`docs/plans/ros-alignment/3.423-remeasure-5cm-rooms.md`).
Its 16 small-room cases (4 of the body outline, 12 of small rooms) left the
list but were NOT re-measured at 5 cm (session management, M17): the
small-room goal is off at the shipped 5 cm, so they run at a 20 cm stop
distance set by name and prove the code there. A new test pins the goal as
off. Two bars of 3.423's own criterion 4 FAILED at 5 cm and are skipped in
place in `tests/test_small_rooms_3173.py`, waiting on item 8d.

3.427 (2026-12-25) took the third group, missions and sweeps
(`docs/plans/ros-alignment/3.427-remeasure-5cm-missions.md`): 11 of its 13
cases. The bars five of them missed stand in place, a skip or a strict xfail
that names 3.427 and 3.424. The other two, `test_disc_movers` and
`test_inventory_precision_3167`, drive `frontier` and wait for 3.425; item 8f
may move them again (session management, M21). The last three below are 3.413.A's.
"""

REMEASURE = frozenset("""
tests/test_disc_movers.py::test_a3_one_mission_reruns_to_the_bit
tests/test_inventory_precision_3167.py::test_the_floor_band_shortens_a_forward_in_the_sweeps_first_mission
tests/test_survey_sweep.py::test_label_calls_and_where_labels_land_do_not_regress[rooms]
tests/test_survey_sweep.py::test_label_calls_and_where_labels_land_do_not_regress[spacing]
tests/test_walk_dist_sweep.py::test_every_walk_of_the_sim_surveys_gives_the_old_distances
""".split("\n")) - {""}

REASON = "3.370: measured at a 20 cm stop distance; re-measure at 5 cm (the user, 2026-12-10)"


def is_listed(nodeid: str) -> bool:
    return nodeid in REMEASURE
