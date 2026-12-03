// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/reading.js -- 3.275: "What the robot read" under Drive's camera frame.
//
// Polls the brain's read-only GET /mission/reading (the last frame it analysed:
// its seq and time, the detector's candidates, which tier answered, the
// hazards marked and what the policy did) and says it in plain words. The
// analysed frame's OWN thumbnail comes in the same answer, so a reading is
// never drawn beside a different frame; the page names the picture it holds
// (?have=) and it is not sent again. The module only declares (3.132 Stage
// 2B's rule): app.js makes the asker and hands it the redraw.
//
// States: "idle" (never asked), "ok" (an answer), "old" (a brain without the
// route), "error" (no answer, or none within the limit).
export function createReading(ask, onChange, limitMs) {
  let seq = 0;
  const r = { status: "idle", answer: null, picture: null, error: null };
  const limit = limitMs || 8000;
  let busy = false, flight = null, heardAt = 0;
  function set(fields) { Object.assign(r, fields); onChange(r); }
  // A request that never settles (a stalled tunnel) must not leave the last
  // reading on screen looking fresh: past the limit it is a miss, and it is
  // aborted -- left open, each one would hold one of the browser's few
  // connections to the brain, which a Stop also needs.
  function bounded(have) {
    const mine = flight = new AbortController();
    return new Promise(function (resolve, reject) {
      const timer = setTimeout(function () { mine.abort(); reject(new Error("no answer in time")); }, limit);
      ask(have, mine.signal).then(function (v) { clearTimeout(timer); resolve(v); },
                                  function (e) { clearTimeout(timer); reject(e); });
    });
  }
  // Nothing held, and nothing in flight can still land: a late reply was asked
  // with the dropped picture's name, so it would bring words with no picture.
  function drop(status, error) {
    seq++; busy = false;
    if (flight) flight.abort();
    set({ status: status, answer: null, picture: null, error: error });
  }
  function clear() { drop("idle", null); }
  async function poll() {
    // An answer not refreshed for that long (the tab or the page was away)
    // carries an age that has stopped counting: it is not drawn again.
    // With a poll still out, nothing has been heard for the limit: that is a
    // miss, and that poll is given up too. With none out, just ask afresh.
    if (r.status === "ok" && Date.now() - heardAt > limit) {
      if (busy) drop("error", "no answer in time"); else drop("idle", null);
    }
    if (busy) return;                          // a slow tunnel is not outrun by the timer
    busy = true;
    const mine = ++seq;
    try {
      const got = await bounded(r.picture ? r.picture.id : "");
      if (mine !== seq) return;                // an older poll's reply is never shown
      if (!got || typeof got.state !== "string") throw new Error("not an answer from the robot");
      let picture = null;
      if (got.picture_id && got.image_jpeg_base64) {
        picture = { id: got.picture_id, src: "data:image/jpeg;base64," + got.image_jpeg_base64 };
      } else if (r.picture && got.picture_id === r.picture.id) {
        picture = r.picture;
      }
      heardAt = Date.now();
      set({ status: "ok", answer: got, picture: picture, error: null });
    } catch (e) {
      if (mine !== seq) return;
      if (e && e.status === 404) {          // the route is this poll's only 404
        set({ status: "old", answer: null, picture: null, error: null });
        return;
      }
      set({ status: "error", answer: null, picture: null, error: (e && e.message) || String(e) });
    } finally { if (mine === seq) busy = false; }
  }
  return { reading: r, poll: poll,
           clear: clear };
}

function pct(v) { return typeof v === "number" ? Math.round(v * 100) + "%" : "?"; }

// What to draw. `connected`: the brain is connected. Returns
// {text (HTML, escaped), stale, src (the read frame's picture, or null)}.
export function readingView(r, connected, t, esc, engineer) {
  const none = function (why) { return { text: esc(t(why)), stale: false, src: null }; };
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
    if (p.status === "unavailable") {
      lines.push(esc(t("reading.couldNot") + (engineer && p.reason ? ": " + p.reason : "")));
    } else if (c.length) {
      lines.push(esc(t("reading.saw", { what: c.slice(0, 5).map(function (k) {
        return k.label + " " + pct(k.p) + (engineer ? " (detector " + pct(k.confidence) + ", box " + k.box.join(",") + ")" : "");
      }).join("; ") })));
    } else if (p.status === "detected") {      // plain explore's sight hands over no crops
      lines.push(esc(t("reading.saw", { what: (p.label || "?") + " " + pct(p.match_probability) })));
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
           src: r.picture && r.picture.id === a.picture_id ? r.picture.src : null };
}
