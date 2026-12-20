"""3.385 probe, kept as a record; never load it in a normal run. It makes the reader's refusal win the race. Before
each advance() the reader's own _zero_if_stale() runs once, as it does when its
0.1 s poll lands just before the wheel loop's tick."""
import pytest


def pytest_configure(config):
    from robot import hardware_robot as hr
    orig = hr.HardwareRobot.advance

    def advance(self, dt):
        self._zero_if_stale()
        return orig(self, dt)
    hr.HardwareRobot.advance = advance
