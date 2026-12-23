# 3.408 font probe

The probe I ran on 2026-12-23 (a cloud container). Save the block below as
`tests/font_probe_test.py` (it needs `tests/conftest.py`'s fixtures), run
`pytest -s tests/font_probe_test.py`, and delete it after.

```python
"""3.408: the tab bar's height and the look row against the STOP bar, as
served and with the tab label's font swapped. A record, not part of the
suite: copy it into tests/ to run (it needs tests/conftest.py's fixtures),
`pytest -s tests/font_probe_test.py`, and delete it after."""
import json, pytest
from tests.test_ui_drive_view_3398 import drive, ALL_SIZES, IN_THE_ROW  # noqa: F401
from tests.test_ui_drive_view_3398 import *  # noqa: F401,F403

M = """() => { const t = document.querySelector('.tab-bar').getBoundingClientRect(); const s = document.getElementById('stop-bar'); const w = s.hidden; s.hidden = false;
  const b = s.getBoundingClientRect(); s.hidden = w; const l = document.getElementById('btn-look-left').getBoundingClientRect();
  return {tab_h: t.height, tab_top: t.top, bar: [b.top, b.bottom], look_top: l.top}; }"""

@pytest.mark.parametrize("css", ["", ".tab-btn{font-family:'DejaVu Sans'}", ".tab-btn{font-family:'Liberation Sans'}", ".tab-btn{line-height:12px}"])
@pytest.mark.parametrize("size", ALL_SIZES)
def test_font(drive, size, css):
    page, robot, _ = drive(size, control="pad")
    if css:
        page.add_style_tag(content=css)
        page.set_viewport_size({"width": size[0], "height": size[1] + 1})
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.wait_for_timeout(400)
    print("\nFONT", size, css or "as served", json.dumps(page.evaluate(M)), page.evaluate(IN_THE_ROW))
```
