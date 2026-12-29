// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/press.js -- 3.399.AA: when a tap's press began, and for how long
// after a Stop has gone a press is still meant as one. No page in it: app.js
// says what a Stop is and what such a press does.

// A choice, not a measurement of a person: twice the 1 s that the test tool may
// take to see a button change (docs/plans/ros-alignment/3.399-twin-ux.md).
export const STOP_MEANT_MS = 2000;
// How long after the finger has lifted its click may still come.
const PRESS_KEPT_MS = 1000;

// Every finger's and key's press, by its own ID, until its click has used it.
// Read at the window, before the page's own handlers: a busy button takes no
// pointer, so its press is reported on whatever lies under it.
export function createPresses(win, doc, now) {
  const held = new Map();            // "key", or a pointer's ID -> its press
  const met = new WeakMap();         // a click -> what of() said of it
  // The event's own time is the finger's, also on a page that was busy. One that
  // is missing, 0 or later than this clock (another clock's) is not used.
  function when(e) {
    const at = now();
    return e && e.timeStamp > 0 && e.timeStamp <= at ? e.timeStamp : at;
  }
  function lift(id) {
    const press = held.get(id);
    if (!press) return;
    press.up = now();
    press.lost = false;
    if (press.used) held.delete(id);
  }
  function fresh(press) { return press.up === null || now() - press.up <= PRESS_KEPT_MS; }
  function button(e) { return e.target && e.target.closest ? e.target.closest("button") : null; }

  win.addEventListener("pointerdown", function (e) {
    held.set(e.pointerId, { at: when(e), x: e.clientX, y: e.clientY, up: null, used: false });
  }, true);
  win.addEventListener("pointerup", function (e) { lift(e.pointerId); }, true);
  win.addEventListener("pointercancel", function (e) { held.delete(e.pointerId); }, true);
  win.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    const key = held.get("key");
    if (!e.repeat) held.set("key", { at: when(e), x: null, y: null, up: null, used: false, repeat: false, lost: false, button: button(e) });
    else {
      // Whatever has the focus by now. With no press on record, Enter's is a repeat
      // all the same, and Space's one click is still to come.
      if (!key) held.set("key", { at: when(e), x: null, y: null, up: null, used: e.key === "Enter" });
      Object.assign(held.get("key"), { button: button(e), repeat: true, lost: false });
    }
  }, true);
  win.addEventListener("keyup", function (e) {
    if (e.key === "Enter" || e.key === " ") lift("key");
  }, true);
  // Its keyup may go elsewhere. It judges no click until the key is heard again.
  win.addEventListener("blur", function () { if (held.has("key")) held.get("key").lost = true; });
  doc.addEventListener("visibilitychange", function () { if (doc.hidden) held.clear(); });

  // The press a click came from, or null. A click that names no pointer (an older
  // WebKit), or none that pressed, is the finger's that lifted last: one still down
  // has not clicked. A key's press that has clicked clicks again only at a repeat,
  // so one whose keyup was lost takes no screen reader's click.
  function find(e) {
    if (!e) return null;
    if (e.detail === 0) {
      const key = held.get("key");
      return key && !key.lost && fresh(key) && key.button === button(e) && (!key.used || key.repeat) ? ["key", key] : null;
    }
    const own = held.get(e.pointerId);
    if (own) return fresh(own) ? [e.pointerId, own] : null;
    let last = null;
    held.forEach(function (press, id) {
      if (id !== "key" && press.up !== null && fresh(press) && (!last || press.up >= last[1].up)) last = [id, press];
    });
    return last;
  }
  return {
    began: when,
    // { at: when it began, x, y (null: no finger), again: a held key's repeat }.
    // A click with no press of its own (a screen reader) began when it came.
    of: function (e) {
      if (e && met.has(e)) return met.get(e);
      const hit = find(e);
      let tap = { at: when(e), x: null, y: null, again: false };
      if (hit) {
        const press = hit[1];
        tap = { at: press.at, x: press.x, y: press.y, again: press.used };
        press.used = true;
        press.repeat = false;
        if (hit[0] !== "key" || press.up !== null) held.delete(hit[0]);
      }
      if (e) met.set(e, tap);
      return tap;
    },
  };
}

// A Stop has gone: for STOP_MEANT_MS, a press is meant for it. `what` is the
// caller's, and says what it did. If the page was hidden then, the time counts
// from when it shows again. `from`: a press that began before it was for something else.
export function createClock(doc, now) {
  let left = null, what = null, since = 0, unseen = false;
  doc.addEventListener("visibilitychange", function () {
    if (!doc.hidden && unseen) { left = now(); unseen = false; }
  });
  return {
    start: function (was, from) { left = now(); what = was; since = from || 0; unseen = !!doc.hidden; },
    clear: function () { left = what = null; unseen = false; },
    // What a press that began at `at` was meant for, or null.
    at: function (at) { return left !== null && at >= since && at < left + STOP_MEANT_MS ? what : null; },
  };
}
