# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458: what moves the Drive tab's pad. The recorder alone; `probe.py` runs it. The section has the reading.

`WATCH` goes into the test's browser as an init script. It changes nothing on the page. `cause()` names a row's cause.
"""
CONTROLS = ["btn-left", "btn-right", "btn-forward", "btn-reverse", "btn-look-left", "btn-look-right", "btn-stop"]
NEAR_MS = 300                   # a scroll this long before a shift can be its cause
LEAST_PX, REST_PX = 0.5, 1.0

WATCH = """(() => {
  const ids = %s, W = window.pad = {shifts: [], calls: [], clicks: [], places: {}, frames: 0};
  const name = (e) => e.id ? '#' + e.id : e.tagName.toLowerCase() + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\\s+/).join('.') : '');
  const by = () => (new Error().stack || '').split('\\n').slice(2, 6).map((x) => x.trim().replace(/https?:[^ )]*\\//, '')).join(' < ');
  const note = (what, e) => W.calls.push([performance.now(), what, e && e.nodeType ? name(e) : '', by()]);
  for (const [of, fns] of [[window, ['scrollTo', 'scrollBy', 'scroll']], [Element.prototype, ['scrollIntoView', 'scrollTo', 'scrollBy']], [HTMLElement.prototype, ['focus']]])
    for (const fn of fns) { const real = of[fn]; of[fn] = function (...a) { note(fn, this); return real.apply(this, a); }; }
  const hit = (x, y) => { const e = document.elementFromPoint(x, y); return !e ? 'nothing' : name(e.closest('button, canvas') || e); };
  window.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('button');
    W.clicks.push([e.timeStamp, b ? '#' + b.id : name(e.target), Math.round(e.clientX), Math.round(e.clientY)]); }, true);
  // Each earlier sibling of the pad's STOP and of its ancestors, and the parts of those that hold the pad.
  const before = () => { const out = new Map();
    for (let n = document.getElementById('btn-stop'); n && n !== document.body; n = n.parentElement) {
      if (n.parentElement && n.parentElement.classList.contains('dpad')) continue;      // the pad itself
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) { const r = s.getBoundingClientRect(), c = getComputedStyle(s);
        if (c.position === 'fixed' || c.position === 'absolute') continue;
        out.set(name(s), [c.display === 'none' ? 0 : r.height + (parseFloat(c.marginTop) || 0) + (parseFloat(c.marginBottom) || 0), c.display !== 'none', (s.textContent || '').trim().slice(0, 90)]); } }
    return out; };
  const scrolls = () => { const out = {window: window.scrollY};
    for (let n = document.getElementById('btn-stop').parentElement; n; n = n.parentElement) if (n !== document.scrollingElement && n.scrollTop) out[name(n)] = n.scrollTop;
    return out; };
  const look = () => { const at = {};
    for (const id of ids) { const r = document.getElementById(id).getBoundingClientRect(); if (r.height) at[id] = [r.left, r.top, r.right, r.bottom]; }
    return {at, parts: before(), y: scrolls(), h: document.documentElement.scrollHeight, view: innerHeight,
            fpv: document.getElementById('fpv-canvas').getBoundingClientRect().height, tight: [...document.body.classList].join(' ')}; };
  let last = null;
  W.look = () => { const l = look(); return {at: l.at, y: l.y, h: l.h, parts: [...l.parts].filter((x) => x[1][1]).map((x) => [x[0], x[1][0]])}; };
  W.grid = (box) => { const [l, t, r, b] = box, xs = [l + 4, (l + r) / 2, r - 4], ys = [t + 4, (t + b) / 2, b - 4];
    return ys.flatMap((y) => xs.map((x) => hit(x, y))); };         // the fifth is the middle
  const tick = () => { requestAnimationFrame(tick); W.frames++;
    if (!document.getElementById('btn-stop')) return;
    const now = look();
    if (!Object.keys(now.at).length) { last = null; return; }
    if (last) { const moved = {};
      for (const id of ids) if (now.at[id] && last.at[id]) { const d = now.at[id][1] - last.at[id][1]; if (Math.abs(d) > %s) moved[id] = Math.round(d * 10) / 10; }
      if (Object.keys(moved).length) { const parts = [];
        for (const k of new Set([...last.parts.keys(), ...now.parts.keys()])) { const a = last.parts.get(k) || [0, false, ''], b = now.parts.get(k) || [0, false, ''];
          if (Math.abs(a[0] - b[0]) > 0.1) parts.push([k, Math.round(a[0] * 10) / 10, Math.round(b[0] * 10) / 10, b[1] ? b[2] : 'was: ' + a[2]]); }
        const old = {}; for (const id of ids) if (last.at[id]) old[id] = W.grid(last.at[id]);
        W.shifts.push({t: performance.now(), moved, parts, y: [last.y, now.y], h: [last.h, now.h], fpv: [last.fpv, now.fpv], cls: [last.tight, now.tight], old}); } }
    last = now; };
  requestAnimationFrame(tick);
})()""" % (CONTROLS, LEAST_PX)


def cause(row, own):
    """(names, layout px, scroll px, px that no part explains). `own`: the times of the driver's own scrolls, in the page's ms."""
    shift = row["moved"].get("btn-stop", next(iter(row["moved"].values())))
    was, now = row["y"]
    scroll = -(now["window"] - was["window"]) - sum(now.get(k, 0) - was.get(k, 0) for k in {*was, *now} - {"window"})
    layout = shift - scroll
    rest = layout - sum(b - a for _, a, b, _ in row["parts"])
    out = ["LAYOUT"] if abs(layout) > LEAST_PX else []
    if abs(scroll) > LEAST_PX:
        near = lambda ts: any(0 <= row["t"] - t <= NEAR_MS for t in ts)          # noqa: E731
        if near(own):                            # whether or not the layout moved too: the test's own is never the page's
            out.append("TEST SCROLL")
        elif near([c[0] for c in row.get("calls", [])]):
            out.append("PAGE SCROLL")
        else:
            out.append("BROWSER SCROLL" if out or row["h"][0] != row["h"][1] else "OPEN")
    return out or ["OPEN"], round(layout, 1), round(scroll, 1), round(rest, 1)
