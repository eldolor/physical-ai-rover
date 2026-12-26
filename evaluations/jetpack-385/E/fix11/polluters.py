"""Stand-ins for what earlier tests leave behind late in the board's serial
run (3.385.E fix11). Each wraps the real test function from the tree."""
import gc
import threading
import time

import tests.test_goal_policy_rooms as gpr
import tests.test_pipeline_release as plr
import tests.test_ros_down_3385e as rdn
import tests.test_stairs_guard as stg
from brain import perceive

_parked = threading.Event()


def test_stairs_under_a_slow_save(tmp_path, monkeypatch):
    """The PUT's thread slow to reach the lock, as on the board: the second
    refresh and the assertion run before it."""
    real = stg.sg.StairsGuard.set_zones

    def slow(self, *a, **k):
        time.sleep(0.3)
        return real(self, *a, **k)
    monkeypatch.setattr(stg.sg.StairsGuard, "set_zones", slow)
    stg.test_a_put_is_never_undone_by_a_refresh_that_read_the_file_before(tmp_path)


def test_goal_policy_with_another_thread_freezing(monkeypatch):
    """Another live thread freezes after the mission's house is freed, as
    robot/server.py's lifespan does when an app starts in a leftover thread."""
    T = gpr._train()
    real = T._collect

    def collect_then_another_thread_freezes():
        real()
        t = threading.Thread(target=gc.freeze)
        t.start()
        t.join(10)
    monkeypatch.setattr(T, "_collect", collect_then_another_thread_freezes)
    try:
        gpr.test_a_mission_frees_its_house_before_the_next(monkeypatch)
    finally:
        gc.unfreeze()


def test_pipeline_with_a_slow_collect(monkeypatch):
    """The build's gc.collect() as slow as a 5 h run's heap on the board."""
    monkeypatch.setattr(perceive, "_abandoned", set())
    monkeypatch.setattr(perceive, "_perceiving", set())
    real = gc.collect
    monkeypatch.setattr(perceive.gc, "collect", lambda *a: (time.sleep(6), real(*a))[1])
    plr.test_pipeline_for_waits_for_a_frame_still_in_perception(monkeypatch)


def test_ros_down_after_sixty_leaked_threads():
    """Earlier tests' threads still alive (92 on the board)."""
    for i in range(60):
        threading.Thread(target=_parked.wait, daemon=True, name=f"leaked-{i}").start()
    rdn.test_the_runner_ends_failed_naming_ros_within_two_reads()
