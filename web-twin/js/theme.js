// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
/* web-twin/js/theme.js -- the twin's and the Lab's theme control (3.371).
 *
 * A classic script, not an ES module (a module would run after first paint),
 * kept in js/ because the robot server already serves that folder. The Lab
 * loads the same file as /theme.js (control/admin_server.py).
 *
 * Loaded in each page's <head>, before the body, so the saved choice is on
 * <html> before first paint (no flash of the other theme). `vp_theme` is
 * "light" or "dark"; anything else is System, which leaves data-theme off so
 * prefers-color-scheme decides (web-shared/ui.css). One key for the twin and
 * the Lab: the choice carries between them where they share an origin (the
 * deployed site, not two local ports).
 *
 * Once the page is parsed, a `#theme-toggle` button cycles System, Light,
 * Dark, keeps the choice, sets the theme-color metas to a forced theme's
 * --bg (System puts back their own media pair) and fires `vp-theme` on
 * window, on which a page redraws what it painted from the tokens.
 */
(function () {
  "use strict";
  try {
    var t = localStorage.getItem("vp_theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* private mode: System */ }

  function wire() {
    var btn = document.getElementById("theme-toggle");
    if (!btn) return;
    var ORDER = ["system", "light", "dark"], NAMES = { system: "System", light: "Light", dark: "Dark" };
    var now = "system";
    try { now = localStorage.getItem("vp_theme") || "system"; } catch (e) { /* private mode */ }
    if (ORDER.indexOf(now) < 0) now = "system";
    // The browser's own bar follows a forced theme too (review of A).
    var metas = Array.prototype.slice.call(document.querySelectorAll('meta[name="theme-color"]'));
    metas.forEach(function (m) { m.dataset.content = m.content; m.dataset.media = m.media; });
    function bar() {
      metas.forEach(function (m) {
        if (now === "system") { m.content = m.dataset.content; m.media = m.dataset.media; return; }
        m.media = "";
        m.content = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
      });
    }
    function show() {
      bar();
      btn.textContent = "Theme: " + NAMES[now];
      btn.setAttribute("aria-label", "Theme: " + NAMES[now] + ". Change theme");
    }
    btn.addEventListener("click", function () {
      now = ORDER[(ORDER.indexOf(now) + 1) % ORDER.length];
      if (now === "system") document.documentElement.removeAttribute("data-theme");
      else document.documentElement.setAttribute("data-theme", now);
      try { localStorage.setItem("vp_theme", now); } catch (e) { /* shown, not kept */ }
      show();
      window.dispatchEvent(new Event("vp-theme"));
    });
    show();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
