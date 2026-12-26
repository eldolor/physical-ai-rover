# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: why Engineer Home's search box misses the first screen at 390x664.

The failing case of tests/test_ui_twin_home_3399.py, set up by its own
fixtures, with the boxes of what stacks above the box measured in place of the
assertion. Run by path, once in each engine:

    PYTHONPATH=evaluations/twin-ux-3399/webkit PICAR_ENGINE=webkit|chromium \
        python -m pytest -p webkit_plugin evaluations/twin-ux-3399/webkit/diag_home_layout.py

Writes results/layout.<engine>.json and, in WebKit,
engineer-found-390x664-light.png."""
import json
import os
import pathlib

import pytest

from tests.test_ui_twin_home_3399 import (PLACE, _open, _status, browser,  # noqa: F401
                                          ended, expect, twin_server)

HERE = pathlib.Path(__file__).resolve().parent
ENGINE = os.environ.get("PICAR_ENGINE", "webkit")

STACK = """() => {
  window.scrollTo(0, 0);
  const vis = el => el.checkVisibility();
  const target = document.getElementById('brain-target');
  const limit = target.getBoundingClientRect().top;
  const out = [];
  const walk = (el, depth) => {
    for (const c of el.children) {
      if (!vis(c)) continue;
      const r = c.getBoundingClientRect();
      if (r.height < 0.5 || r.top >= limit) continue;
      out.push({depth, el: c.tagName.toLowerCase() + (c.id ? '#' + c.id : '')
                  + (c.className && typeof c.className === 'string' ? '.' + c.className.split(' ')[0] : ''),
                top: Math.round(r.top * 10) / 10, height: Math.round(r.height * 10) / 10,
                words: c.children.length ? '' : (c.textContent || '').trim().slice(0, 50)});
      if (depth < 3) walk(c, depth + 1);
    }
  };
  walk(document.querySelector('.tab-page.active'), 0);
  return out; }"""


@pytest.mark.parametrize("ending", ["found", "failed", "out_of_time"])
def test_layout(browser, twin_server, ended, ending):  # noqa: F811
    store, debrief = ended
    page, errors = _open(browser, twin_server, engineer=True, size=(390, 664), theme="light",
                         store=store, status=_status(debrief, ending))
    expect(page.locator("#debrief")).to_be_visible(timeout=8000)
    expect(page.locator("#eng-result")).to_be_visible(timeout=8000)
    expect(page.locator("#board-health")).to_be_visible(timeout=8000)
    page.wait_for_timeout(1500)
    if ENGINE == "webkit" and ending == "found":
        page.screenshot(path=HERE / "engineer-found-390x664-light.png")
    out = HERE / "results" / f"layout.{ENGINE}.json"
    got = json.loads(out.read_text()) if out.exists() else {}
    got[ending] = {"place": page.evaluate(PLACE), "stack": page.evaluate(STACK)}
    # Is it the select? Measure again with its native appearance switched off
    # (a probe in this page only; the twin's files are not touched).
    page.add_style_tag(content="select { -webkit-appearance: none; appearance: none; }")
    got[ending]["select_appearance_none"] = page.evaluate(PLACE)
    out.write_text(json.dumps(got, indent=1) + "\n")
    page.context.close()
