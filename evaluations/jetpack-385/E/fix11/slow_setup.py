import time


def test_the_boards_slow_setup_between_two_params():
    """Stands in for the board's 3.6 s app set-up (pytest.log): the `late`
    call's 3 s thread is still out when the next test's env is set."""
    time.sleep(1.9)
