# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Waits the UI tests share."""

# 3.399.AA: for 2,000 ms after a search has ended on the page (STOP_MEANT_MS in
# web-twin/js/press.js) a tap on a Start is taken as a Stop.
PAST_THE_STOP_MS = 2100


def past_the_stop(page):
    """A person who saw the search end, and then wants another: their tap starts it."""
    page.wait_for_timeout(PAST_THE_STOP_MS)
