# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.O: every `select` of the twin and the Lab, against a field beside it.

    python tools/desktop_lock.py shared --priority normal --why "3.399.O" -- \
        timeout 300 python evaluations/twin-ux-3399/webkit/selects.py [label]

Both engines, both themes, 390 px, device scale 2. No servers: the shipped
index.html and lab.html with their own stylesheets, their scripts left out and
every hidden row holding a `select` shown. One long label is planted in each
list. Writes results/selects[.label].json and, per page, engine and theme, a
screenshot to PICAR_SHOTS (default: this directory)."""
import json
import os
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHOTS = pathlib.Path(os.environ.get("PICAR_SHOTS", HERE))
LABEL = f".{sys.argv[1]}" if len(sys.argv) > 1 else ""
PAGES = {"twin": ("web-twin/index.html", ["web-shared/ui.css", "web-twin/twin.css"]),
         "lab": ("control/lab.html", ["web-shared/ui.css", "control/lab.css"])}

GATHER = """() => {
  // The page's own lists, the Lab's two script-made ones, and a text field,
  // moved into one panel: the styles that apply to them are the page's.
  const mk = (cls, id) => { const s = document.createElement('select'); s.className = cls; s.id = id; return s; };
  const lists = [...document.querySelectorAll('select')];
  if (document.querySelector('.lab, .tabs, #filter-label'))
    lists.push(mk('select-input label-select', 'js-label'), mk('select-input replay-select', 'js-replay'));
  const panel = document.createElement('div');
  panel.className = 'panel'; panel.style.margin = '12px';
  const field = document.createElement('input');
  field.type = 'text'; field.className = 'text-input'; field.id = 'the-field'; field.value = 'red backpack';
  panel.append(field);
  for (const s of lists) {
    const row = document.createElement('div');
    row.className = 'btn-row'; row.style.marginTop = '8px';
    const o = document.createElement('option');
    o.textContent = (s.options[0] ? s.options[0].textContent + ' ' : '') + 'and a long label that runs on past the end';
    s.prepend(o); s.selectedIndex = 0;
    row.append(s); panel.append(row);
  }
  document.body.replaceChildren(panel);
}"""
MEASURE = """() => {
  const css = e => { const c = getComputedStyle(e);
    return {background: c.backgroundColor, border: c.borderTopWidth + ' ' + c.borderTopStyle + ' ' + c.borderTopColor,
            corners: c.borderTopLeftRadius, font: c.fontSize + ' ' + c.fontFamily.slice(0, 20), color: c.color}; };
  const field = css(document.getElementById('the-field'));
  return {field, scroll: document.documentElement.scrollWidth, width: document.documentElement.clientWidth,
          selects: [...document.querySelectorAll('select')].map(s => ({
            id: s.id, height: Math.round(s.getBoundingClientRect().height * 100) / 100, appearance: getComputedStyle(s).appearance,
            arrow: getComputedStyle(s).backgroundImage !== 'none', padding_right: getComputedStyle(s).paddingRight,
            disabled: s.disabled,
            differs: Object.entries(css(s)).filter(([k, v]) => v !== field[k]).map(([k, v]) => k + ': ' + v + ' / ' + field[k])}))};
}"""

result = {}
with sync_playwright() as p:
    for engine in ("webkit", "chromium"):
        b = getattr(p, engine).launch()
        for name, (html, sheets) in PAGES.items():
            text = re.sub(r"<script\b.*?</script>|<link\b[^>]*>|<base\b[^>]*>", "", (ROOT / html).read_text(), flags=re.S)
            for theme in ("light", "dark"):
                ctx = b.new_context(viewport={"width": 390, "height": 664}, device_scale_factor=2, color_scheme=theme)
                page = ctx.new_page()
                page.set_content(text)
                for sheet in sheets:
                    page.add_style_tag(content=(ROOT / sheet).read_text())
                page.evaluate(GATHER)
                page.keyboard.press("Tab")
                page.locator("select:not([disabled])").first.focus()   # the focus ring, in the picture
                page.wait_for_timeout(400)     # the field's own border transition, after Tab left it
                got = page.evaluate(MEASURE)
                got["ring"] = page.evaluate("getComputedStyle(document.activeElement).boxShadow")
                result[f"{engine} {name} {theme}"] = got
                page.screenshot(path=SHOTS / f"selects-{name}-{engine}-{theme}.png", full_page=True)
                ctx.close()
        b.close()
(HERE / "results" / f"selects{LABEL}.json").write_text(json.dumps(result, indent=1) + "\n")
for key, got in result.items():
    print(key, "scroll", got["scroll"], "/", got["width"], "ring", got["ring"][:60])
    for s in got["selects"]:
        print("   ", s["id"], s["height"], s["appearance"], "arrow" if s["arrow"] else "NO ARROW",
              "disabled" if s["disabled"] else "", s["differs"])
