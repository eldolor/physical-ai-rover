# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.O: every list in the twin and the Lab is drawn like the field beside
it, and opening a tab moves nothing (docs/plans/ros-alignment/3.399-twin-ux.md).

Engineer mode's Home put Start under the tab bar in WebKit: its own `select`
was 51 px tall, and the tab's opening slide held every control up to 6 px low.
The suite runs Chromium, so these pin the CSS that ended both; the WebKit
measurements are in evaluations/twin-ux-3399/webkit/README.md."""
import pathlib
import re

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, open_twin, twin_server  # noqa: F401,E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
SELECTS = """() => {
  const field = document.createElement('input');
  field.className = 'text-input';
  document.getElementById('tab-home').append(field);
  const look = e => { const c = getComputedStyle(e);
    return [c.backgroundColor, c.borderTopColor, c.borderTopWidth, c.borderTopLeftRadius, c.minHeight].join(' | '); };
  const want = look(field);
  field.remove();
  return [...document.querySelectorAll('select')].map(s => { const c = getComputedStyle(s);
    return {id: s.id, appearance: c.appearance, arrow: c.backgroundImage.includes('gradient'),
            room: parseFloat(c.paddingRight), look: look(s), want}; }); }"""


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_list_looks_like_a_field_and_shows_its_arrow(browser, twin_server, theme):  # noqa: F811
    page, errors = open_twin(browser, twin_server, engineer=True)
    page.emulate_media(color_scheme=theme, reduced_motion="reduce")   # a border's change ends in a frame
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    # Two frames are not always enough: wait for the transitions themselves.
    page.evaluate("""() => Promise.allSettled(document.getAnimations()
      .filter(a => a instanceof CSSTransition).map(a => a.finished)).then(() => null)""")
    rows = page.evaluate(SELECTS)
    assert len(rows) >= 8, rows
    for r in rows:
        assert r["appearance"] == "none" and r["arrow"] and r["room"] >= 30, r
        assert r["look"] == r["want"], r
    assert not errors, errors
    page.context.close()


def test_every_list_in_both_pages_carries_a_field_class():
    """The rule reaches a list by its class: one without it keeps WebKit's look."""
    for name in ("web-twin/index.html", "control/lab.html"):
        tags = re.findall(r"<select\b[^>]*>", (ROOT / name).read_text())
        assert tags, name
        for tag in tags:
            assert re.search(r'class="[^"]*\b(select|text)-input\b', tag), (name, tag)


def test_opening_a_tab_moves_no_control(browser, twin_server):  # noqa: F811
    page, errors = open_twin(browser, twin_server, engineer=True, tab="settings")
    moved = page.evaluate("""() => {
      document.querySelector('.tab-btn[data-tab="home"]').click();
      const a = document.getElementById('tab-home').getAnimations()[0];
      if (!a) return 'no animation';
      a.pause(); a.currentTime = 0;                    // its first frame, held
      const top = () => document.getElementById('brain-job').getBoundingClientRect().top;
      const first = top();
      a.finish();
      return top() - first; }""")
    assert moved == 0, moved
    assert not errors, errors
    page.context.close()
