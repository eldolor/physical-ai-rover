# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.O: what moves Engineer Home's search box while the page settles.

The case of tests/test_ui_twin_home_3399.py, opened by its own helpers, with a
recorder that notes, on every frame, where the box ends, how far the open tab
is shifted by a running animation, and the height of each row above the box.
Run by path, once in each engine:

    PYTHONPATH=evaluations/twin-ux-3399/webkit PICAR_ENGINE=webkit|chromium \
        python -m pytest -p webkit_plugin evaluations/twin-ux-3399/webkit/diag_tab_in.py

Writes results/tab_in.<engine>[.<PICAR_LABEL>].json: `first_read` is taken
where the test reads, `frames` holds each frame that differs from the last.
PICAR_SHOTS=<folder> also saves the found screen, light and dark."""
import json
import os
import pathlib

import pytest

import tests.test_ui_twin_home_3399 as home
from tests.test_ui_twin_home_3399 import (_open, _status, browser, ended, expect,  # noqa: F401
                                          twin_server)

HERE = pathlib.Path(__file__).resolve().parent
ENGINE = os.environ.get("PICAR_ENGINE", "webkit")
LABEL = os.environ.get("PICAR_LABEL", "")
SHOTS = os.environ.get("PICAR_SHOTS")

READ = """window.__read = () => {
  const r1 = v => Math.round(v * 10) / 10;
  const tab = document.getElementById('tab-home');
  const m = getComputedStyle(tab).transform;
  const anims = tab.getAnimations().map(a => a.animationName + ':' + a.playState);
  const rows = {};
  for (const id of ['eng-result', 'board-health', 'board-health-title', 'board-health-line', 'saw', 'brain-job']) {
    const e = document.getElementById(id);
    rows[id] = e && e.checkVisibility() ? r1(e.getBoundingClientRect().height) : 0;
  }
  const end = document.getElementById('brain-target').getBoundingClientRect().bottom;
  const shift = m === 'none' ? 0 : new DOMMatrix(m).m42;
  return {end: r1(end), shift: r1(shift), end_without_shift: r1(end - shift), anims, rows,
          scroll: window.scrollY, floor: document.querySelector('.tab-bar').getBoundingClientRect().top};
};"""
RECORD = READ + """
window.__frames = [];
(function tick() {
  if (document.body.dataset.tab === 'home') {
    const g = window.__read(), last = window.__frames[window.__frames.length - 1];
    if (!last || JSON.stringify(last.got) !== JSON.stringify(g))
      window.__frames.push({ms: Math.round(performance.now()), got: g});
  }
  requestAnimationFrame(tick);
})();"""


@pytest.mark.parametrize("ending", ["found", "failed", "out_of_time"])
def test_trace(browser, twin_server, ended, ending, monkeypatch):  # noqa: F811
    store, debrief = ended
    serve = home._serve

    def recorded(page, *args):
        serve(page, *args)
        page.evaluate("() => {" + RECORD + "}")

    monkeypatch.setattr(home, "_serve", recorded)
    if SHOTS:
        new_context = type(browser).new_context
        monkeypatch.setattr(type(browser), "new_context",
                            lambda self, **kw: new_context(self, **{**kw, "device_scale_factor": 2}))
    page, _ = _open(browser, twin_server, engineer=True, size=(390, 664), theme="light",
                    store=store, status=_status(debrief, ending))
    expect(page.locator("#debrief")).to_be_visible(timeout=8000)
    expect(page.locator("#eng-result")).to_be_visible(timeout=8000)
    expect(page.locator("#board-health")).to_be_visible(timeout=8000)
    first = page.evaluate("() => { window.scrollTo(0, 0); return window.__read(); }")
    page.wait_for_timeout(1500)
    if SHOTS and ending == "found":
        page.wait_for_timeout(7000)                    # the connect's toasts leave
        for theme in ("light", "dark"):
            page.emulate_media(color_scheme=theme)
            page.wait_for_timeout(500)
            page.screenshot(path=pathlib.Path(SHOTS) / f"engineer-found-{ENGINE}-{theme}.png")
    out = HERE / "results" / f"tab_in.{ENGINE}{'.' + LABEL if LABEL else ''}.json"
    got = json.loads(out.read_text()) if out.exists() else {}
    got[ending] = {"first_read": first, "settled": page.evaluate("window.__read()"),
                   "frames": page.evaluate("window.__frames")}
    out.write_text(json.dumps(got, indent=1) + "\n")
    page.context.close()
