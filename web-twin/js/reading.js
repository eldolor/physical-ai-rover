// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/reading.js -- 3.275: "What the robot read" under Drive's camera frame.
//
// Polls the brain's read-only GET /mission/reading (the last frame it analysed:
// its seq and time, the detector's candidates, which tier answered, the
// hazards marked and what the policy did) and says it in plain words. The
// analysed frame's OWN thumbnail is fetched by the reading's step number
// (GET /mission/reading/frame?step=N), so a reading is never drawn beside a
// different frame. The module only declares (3.132 Stage 2B's rule): app.js
// makes the asker and hands it the redraw.
//
// States: "idle" (never asked), "ok" (an answer), "old" (a brain without the
// route), "error" (no answer).
export function createReading(ask, onChange) {
  let seq = 0;
  const r = { status: "idle", answer: null, error: null };
  function set(fields) { Object.assign(r, fields); onChange(r); }
  let busy = false;
  async function poll() {
    if (busy) return;                          // a slow tunnel is not outrun by the timer
    busy = true;
    const mine = ++seq;
    try {
      const got = await ask();
      if (mine !== seq) return;                // an older poll's reply is never shown
      if (!got || typeof got.state !== "string") throw new Error("not an answer from the robot");
      set({ status: "ok", answer: got, error: null });
    } catch (e) {
      if (mine !== seq) return;
      if (e && e.status === 404) {          // the route is this poll's only 404
        set({ status: "old", answer: null, error: null });
        return;
      }
      set({ status: "error", answer: null, error: (e && e.message) || String(e) });
    } finally { busy = false; }
  }
  return { reading: r, poll: poll,
           clear: function () { seq++; busy = false; set({ status: "idle", answer: null, error: null }); } };
}

function pct(v) { return typeof v === "number" ? Math.round(v * 100) + "%" : "?"; }

// What to draw. `connected`: the brain is connected. Returns
// {text (HTML, escaped), stale, step (the frame to show, or null), key}.
export function readingView(r, connected, t, esc, engineer) {
  const none = function (why) { return { text: esc(t(why)), stale: false, step: null, key: null, nothing: true }; };
  if (!connected) return none("reading.notConnected");
  if (r.status === "old") return none("reading.old");
  if (r.status === "error") return none("reading.error");
  const a = r.answer;
  if (r.status !== "ok" || !a) return none("reading.waitingFirst");
  if (a.state === "none") return none("reading.noMission");
  if (a.state === "waiting") return none("reading.noFrameYet");
  const x = a.reading;
  if (!x) return none("reading.noFrameYet");
  const lines = [];
  const age = Math.round(a.age_s);
  lines.push("<b>" + esc(t(a.state === "ended" ? "reading.endedAge" : (a.stale ? "reading.staleAge" : "reading.age"),
    { n: age })) + "</b>");
  const by = { detector: "reading.byDetector", local_vlm: "reading.byLocal", cloud: "reading.byCloud",
               none: "reading.byNone" }[x.read_by] || "reading.byNone";
  lines.push(esc(t(by)));
  const p = x.perception;
  if (p) {
    const c = (p.candidates || []);
    if (c.length) {
      lines.push(esc(t("reading.saw", { what: c.slice(0, 5).map(function (k) {
        return k.label + " " + pct(k.p) + (engineer ? " (detector " + pct(k.confidence) + ", box " + k.box.join(",") + ")" : "");
      }).join("; ") })));
    } else {
      lines.push(esc(t("reading.sawNothing")));
    }
  }
  if (x.objects && x.objects.length) lines.push(esc(t("reading.objects", { what: x.objects.join(", ") })));
  if (x.hazard_boxes && x.hazard_boxes.length) {
    lines.push(esc(t("reading.floorSaw", { what: x.hazard_boxes.map(function (b) { return b.label; }).join(", ") })));
  }
  if (x.hazards && x.hazards.length) {
    lines.push(esc(t("reading.hazards", { what: x.hazards.map(function (h) {
      return h.id + (h.label ? " (" + h.label + ")" : "");
    }).join(", ") })));
  }
  if (x.says) lines.push(esc(t("reading.says", { what: x.says })));
  const d = x.did || {};
  lines.push(esc(t(d.executed ? "reading.did" : "reading.didNot", { what: d.action || "?" }) +
    (d.detail && !d.executed ? " -- " + d.detail : "")));
  if (engineer) lines.push(esc(t("reading.ids", { seq: (x.frame && x.frame.seq != null) ? x.frame.seq : "-", step: x.step })));
  return { text: lines.join("<br>"), stale: !!a.stale || a.state === "ended",
           step: a.has_image ? x.step : null,
           key: x.step + ":" + (x.frame && x.frame.captured_at), nothing: false };
}
