# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_schedule_policies.py

3.322: a schedule may name any registered mission policy
(`docs/plans/ros-alignment/3.322-schedule-registered-policies.md`). The
config load checks only that each `brain.schedule_*_policy` is a name; the
brain server looks it up in the registry when it starts, and a survey
schedule meets the "takes surveys" rule when it is saved or fires.
"""

import json
from datetime import timedelta

import pytest

from brain.agent import ObjectSearchAgent
from brain.explore import ExploreAgent
from control import mission_policies
from control import scheduler as sch
from control.brain_config import load_brain_config
from tests.test_schedule import FIND, MON_9, Brain, brain_config, one, robot_client  # noqa: F401


@pytest.fixture
def toy_find():
    """A registered (non-built-in) policy that finds: frontier's agent under its own name."""
    p = mission_policies.register(mission_policies.BuiltinPolicy("toy-find", ObjectSearchAgent))
    yield p
    mission_policies.unregister(p.name)


@pytest.fixture
def toy_survey():
    """A registered policy that takes surveys (explore's goal loop)."""
    p = mission_policies.register(mission_policies.BuiltinPolicy(
        "toy-survey", ExploreAgent, runs_survey=True, always_explores=True))
    yield p
    mission_policies.unregister(p.name)


def plant(b, *schedules):
    """Store schedules as an earlier brain saved them, past the save's checks."""
    body = {"enabled": True, "schedules": [
        {**s, "since": (MON_9 - timedelta(days=1)).isoformat()} for s in schedules]}
    b.sched.store.path.parent.mkdir(parents=True, exist_ok=True)
    b.sched.store.path.write_text(json.dumps(body))


def ended(b, at):
    """The due times' final lines after a tick at `at`, read from the run log:
    the app's own schedule loop may take the tick once the clock is moved."""
    b.tick(at)
    return [x for x in b.sched.store.lines() if x["outcome"] != sch.FIRING]


# ---------- a: a registered policy is scheduled and fires through MissionRunner ----------

def test_a_registered_policy_can_be_scheduled_for_a_find_and_fires(tmp_path, robot_client, toy_find):
    b = Brain(tmp_path, robot_client, schedule_find_policy="toy-find")
    try:
        b.set(FIND)
        lines = b.tick(MON_9 + timedelta(seconds=5))
        assert [x["outcome"] for x in lines] == [sch.FIRED], lines
        status = b.status()
        assert status["started_by"] == "schedule:keys"
        assert status["policy"] == "toy-find", status       # the runner ran the toy
        end = b.wait_end()
        assert end["policy"] == "toy-find" and end["outcome"] not in ("error", None), end
    finally:
        b.close()


def test_a_registered_survey_policy_may_be_saved_for_a_survey(tmp_path, robot_client, toy_survey):
    b = Brain(tmp_path, robot_client, schedule_survey_policy="toy-survey")
    try:
        r = b.client.put("/schedules", json={"enabled": True, "schedules": [one()]})
        assert r.status_code == 200, r.text
    finally:
        b.close()


# ---------- b: an unknown name is refused when the brain starts ----------

@pytest.mark.parametrize("key", ["schedule_find_policy", "schedule_survey_policy"])
def test_an_unknown_policy_refuses_the_brain_naming_key_value_and_what_is_known(tmp_path, key):
    from control.brain_server import create_app
    with pytest.raises(ValueError) as e:
        create_app(config_path=brain_config(tmp_path, **{key: "nope"}))
    msg = str(e.value)
    assert msg.startswith(f"brain.{key}: Unknown policy: 'nope'. Known: "), msg
    assert all(n in msg for n in ("frontier", "vision", "tiered", "explore")), msg


def test_the_known_list_names_registered_policies_too(tmp_path, toy_find):
    from control.brain_server import create_app
    with pytest.raises(ValueError) as e:
        create_app(config_path=brain_config(tmp_path, schedule_find_policy="nope"))
    assert str(e.value).endswith("Known: " + ", ".join(mission_policies.names())), e.value
    assert "toy-find" in str(e.value)


@pytest.mark.parametrize("bad", [3, "", "  ", None, ["tiered"], " tiered", "tiered\n"])
def test_a_policy_that_is_not_a_name_is_refused_at_load(tmp_path, bad):
    with pytest.raises(ValueError, match=r"brain\.schedule_find_policy must be a policy name"):
        load_brain_config(brain_config(tmp_path, schedule_find_policy=bad))


def test_the_load_alone_takes_any_name_the_lambda_way(tmp_path):
    # The walks Lambda loads this config without the registry: a name it
    # cannot know is the brain server's to refuse, not the load's.
    cfg = load_brain_config(brain_config(tmp_path, schedule_find_policy="someone-elses"))
    assert cfg["schedule_find_policy"] == "someone-elses"


# ---------- c: a survey under a policy that cannot survey ----------

def survey_refused():
    # Built from the registry, so a policy another test left registered
    # changes the expectation with the message.
    return (f"a survey runs under a policy that takes surveys "
            f"({mission_policies.quoted('runs_survey')}), not 'frontier'")


def test_a_survey_schedule_under_a_policy_that_cannot_survey_is_refused_on_save(tmp_path, robot_client):
    b = Brain(tmp_path, robot_client, schedule_survey_policy="frontier")
    try:
        r = b.client.put("/schedules", json={"enabled": True, "schedules": [FIND, one()]})
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == f"schedule morning: {survey_refused()}"
        assert b.sched.store.load()["schedules"] == []          # nothing saved
        # A find under the same config is saved as before (bar d).
        assert b.client.put("/schedules", json={"enabled": True, "schedules": [FIND]}).status_code == 200
    finally:
        b.close()


def test_a_stored_survey_under_a_policy_that_cannot_survey_is_skipped_unstarted(tmp_path, robot_client):
    b = Brain(tmp_path, robot_client, schedule_survey_policy="frontier")
    try:
        plant(b, one())                        # saved before 3.322's check, say
        lines = ended(b, MON_9 + timedelta(seconds=5))
        assert [(x["outcome"], x.get("reason"), x.get("detail")) for x in lines] == \
            [(sch.SKIPPED, sch.START_REFUSED, survey_refused())], lines
        status = b.status()
        assert status.get("running") is not True and not status.get("started_by"), status
    finally:
        b.close()


def test_a_policy_unregistered_after_start_skips_its_find_unstarted(tmp_path, robot_client):
    p = mission_policies.register(mission_policies.BuiltinPolicy("toy-gone", ObjectSearchAgent))
    try:
        b = Brain(tmp_path, robot_client, schedule_find_policy="toy-gone")
    finally:
        mission_policies.unregister(p.name)
    try:
        plant(b, FIND)                         # saved while it was registered
        lines = ended(b, MON_9 + timedelta(seconds=5))
        assert [(x["outcome"], x.get("reason")) for x in lines] == [(sch.SKIPPED, sch.START_REFUSED)]
        assert lines[0]["detail"].startswith("Unknown policy: 'toy-gone'"), lines
        assert b.status().get("running") is not True
    finally:
        b.close()


def test_schedule_policy_for_each_builtin():
    for name in mission_policies.names():
        assert mission_policies.schedule_policy("find", name).name == name
    assert mission_policies.schedule_policy("survey", "explore").name == "explore"
    for name in ("frontier", "vision", "tiered"):
        with pytest.raises(ValueError, match="takes surveys"):
            mission_policies.schedule_policy("survey", name)
    with pytest.raises(ValueError, match="Unknown policy"):
        mission_policies.schedule_policy("find", "nope")


def test_a_schedule_this_brain_cannot_run_may_still_be_switched_off(tmp_path, robot_client):
    # The twin sends the whole list: an unfit survey must not block the
    # person's way of stopping it (3.322 review).
    b = Brain(tmp_path, robot_client, schedule_survey_policy="frontier")
    try:
        plant(b, FIND, one())
        off = b.client.put("/schedules", json={"enabled": True,
                                               "schedules": [FIND, one(enabled=False)]})
        assert off.status_code == 200, off.text
        all_off = b.client.put("/schedules", json={"enabled": False, "schedules": [FIND, one()]})
        assert all_off.status_code == 200, all_off.text
        on = b.client.put("/schedules", json={"enabled": True, "schedules": [FIND, one()]})
        assert on.status_code == 422 and "schedule morning" in on.text, on.text
    finally:
        b.close()
