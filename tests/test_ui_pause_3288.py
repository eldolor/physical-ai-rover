# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.288.B: a running mission a person's D-pad is holding reads as paused on
the phone ("paused: you are driving"), and as running again once the brain
has it back. Red first: before the twin read `status.paused`, the card said
"Surveying the house." and the outcome row "Surveying" all through the hold.
"""

import json

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_ui import browser, open_twin, open_with_brain, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3 import _connect_brain, _tab  # noqa: E402
from tests.test_ui_survey import HEALTH, survey_status  # noqa: E402


def _paused(for_s=4.2):
    s = survey_status()
    s["paused"] = {"by": "twin-dpad", "reason": "you are driving", "for_s": for_s,
                   "detail": "twin-dpad is driving -- ros is lower priority and was refused"}
    s["holds"] = {"count": 1, "held_s": for_s}
    return s


def test_a_held_survey_reads_paused_in_engineer_mode_and_running_after(browser, twin_server):  # noqa: F811
    page, errors = open_with_brain(browser, twin_server, health=HEALTH, status=_paused())
    outcome = page.locator("#brain-tel-outcome")
    sync_api.expect(outcome).to_contain_text("paused: you are driving", timeout=5000)
    sync_api.expect(outcome).to_contain_text("twin-dpad")
    page.unroute("**/brain-stub/mission/status")
    page.route("**/brain-stub/mission/status", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(survey_status())))
    sync_api.expect(outcome).to_contain_text("Surveying", timeout=8000)
    sync_api.expect(outcome).not_to_contain_text("paused")
    assert not errors, errors
    page.context.close()


def test_the_mission_card_says_paused_while_you_drive_in_one_plain_sentence(browser, twin_server):  # noqa: F811
    page, errors = open_twin(browser, twin_server, engineer=False)
    status = {"body": _paused()}
    _connect_brain(page, twin_server, status, health=HEALTH)
    _tab(page, "home")
    card = page.locator("#mission-card")
    sync_api.expect(card).to_contain_text("Paused while you drive", timeout=5000)
    text = card.inner_text()
    assert text.count(". ") == 0 and not jargon_hits(text), text
    status["body"] = survey_status()
    sync_api.expect(card).to_contain_text("Surveying the house", timeout=8000)
    assert not errors, errors
    page.close()
