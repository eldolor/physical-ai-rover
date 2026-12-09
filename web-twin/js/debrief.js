// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/debrief.js -- 3.359: the end-of-mission debrief on Home.
//
// After a find or a survey ends, the brain's status carries `debrief`
// (control/debrief.py): the headline, how close the robot came to the target
// (its best local score, the sightings that did not become the find), every
// question put to the cloud and what it said, and where the time went. This
// module only declares (3.132 Stage 2B's rule): `debriefView` turns a debrief
// into the card's words and rows; app.js draws them and fetches the pictures.
//
// Everything a server sent is data: it reaches the page through `esc` or as a
// placeholder of `t`, never as markup.

const BUCKET_ORDER = ["driving", "turning", "navigating", "waiting", "blocked",
                      "held_by_person", "cooldown", "returning", "charging", "other"];

export function clock(s) {
  if (s == null || !isFinite(s)) return "–";
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60), r = s % 60;
  return m >= 60 ? Math.floor(m / 60) + ":" + String(m % 60).padStart(2, "0") + ":" + String(r).padStart(2, "0")
                 : m + ":" + String(r).padStart(2, "0");
}

function money(cost, t) {
  if (!cost || cost.label === "none") return t("debrief.costNone");
  if (cost.usd == null) return t("debrief.costUnknown");
  const usd = cost.usd < 0.01 ? "<$0.01" : "$" + cost.usd.toFixed(2);
  return t(cost.label === "measured" ? "debrief.costMeasured" : "debrief.costEstimate", { usd: usd });
}

function modelsText(models) {
  if (!models) return "";
  return [models.detector, models.scorer, models.proposer].filter(Boolean).join(" + ");
}

// A trigger's plain words (the operator's voice), or its name in Engineer mode
// and for a trigger this page has no words for.
function triggerWords(name, t, engineer) {
  const key = "debrief.trigger." + name;
  const words = engineer ? key : t(key);
  return words === key ? String(name).replace(/_/g, " ") : words;
}

function endedWords(why, t) {
  return t("debrief.ended." + (why || "lost"));
}

// The card's content: `tiles` (label, value), `lines` (plain-words sentences,
// already escaped), and for the details: `misses`, `calls`, `time`, `curve`,
// `notes`. `engineer` adds the numbers an engineer reads.
export function debriefView(d, t, esc, engineer) {
  if (!d || !d.headline) return null;
  const h = d.headline, f = d.funnel, e = d.escalations, tm = d.time || {}, sv = d.survey;
  const survey = h.job === "survey";
  const tiles = [
    { label: t("debrief.tileTime"), value: clock(h.elapsed_s) },
    { label: t("debrief.tileDistance"), value: h.distance_m == null ? "–" : h.distance_m.toFixed(1) + " m" },
    h.coverage != null
      ? { label: t("debrief.tileCoverage"), value: Math.round(h.coverage * 100) + "%" }
      : { label: t("debrief.tileSteps"), value: String(h.steps || 0) },
    { label: t("debrief.tileCloud"), value: String(h.cloud_calls || 0) + " · " + money(h.cost, t) },
  ];
  const lines = [];
  if (f) {
    if (f.source === "sim ground truth") {
      lines.push(esc(t("debrief.simSource")));
    } else if (f.peak) {
      lines.push(esc(t("debrief.peak", {
        p: f.peak.peak_p.toFixed(2), models: modelsText(f.models) || t("debrief.theModels"),
        step: f.peak.step, at: clock(f.peak.at_s) })));
    } else {
      lines.push(esc(t("debrief.neverSeen", { target: h.target || t("word.target") })));
    }
    lines.push(esc(t("debrief.funnel", {
      frames: f.frames, cand: f.with_candidate, gate: f.passed_gate,
      local: f.local_vlm_asked, cloud: f.cloud_asked, yes: f.cloud_said_visible })));
    if (f.first_candidate_s != null) {
      lines.push(esc(f.found_s != null
        ? t("debrief.firstSeenFound", { first: clock(f.first_candidate_s), gap: clock(f.first_sighting_to_found_s) })
        : t("debrief.firstSeen", { first: clock(f.first_candidate_s), n: f.sightings })));
    }
  }
  if (e && e.cloud_calls) {
    const ag = e.agreement || {};
    const agreed = (ag["local_yes/cloud_yes"] || 0) + (ag["local_no/cloud_no"] || 0);
    const judged = agreed + (ag["local_yes/cloud_no"] || 0) + (ag["local_no/cloud_yes"] || 0);
    lines.push(esc(t("debrief.cloud", { n: e.cloud_calls,
      why: Object.entries(e.by_trigger || {}).map(([k, v]) => v + " " + triggerWords(k, t, engineer)).join(", ") })));
    if (judged) lines.push(esc(t("debrief.agree", { agreed: agreed, judged: judged })));
  } else if (!survey) {
    lines.push(esc(t("debrief.noCloud")));
  }
  if (h.cost && h.cost.room_label_calls) lines.push(esc(t("debrief.roomCalls", { n: h.cost.room_label_calls })));
  if (survey && sv) {
    const rooms = sv.rooms_named || [];
    if (rooms.length) lines.push(esc(t("debrief.rooms", { n: rooms.length, rooms: rooms.join(", ") })));
    if (sv.ninety_percent_seen_at_s != null) {
      lines.push(esc(t("debrief.ninety", { at: clock(sv.ninety_percent_seen_at_s), total: clock(h.elapsed_s) })));
    }
    if (sv.inventory && sv.inventory.length) {
      lines.push(esc(t("debrief.things", { n: sv.inventory.length,
        list: sv.inventory.slice(0, 6).map(r => r.label).join(", ") })));
    }
  }

  const misses = (d.near_misses || []).map(m => ({
    frame: m.frame || null,
    text: esc(t(m.peak_p != null ? "debrief.miss" : "debrief.missSim", {
      p: m.peak_p != null ? m.peak_p.toFixed(2) : "", label: m.label || "?",
      at: clock(m.at_s), why: endedWords(m.ended, t) })),
  }));
  if (d.found && d.found.frame) {
    misses.unshift({ frame: d.found.frame, found: true,
      text: esc(t("debrief.foundRow", { p: d.found.peak_p != null ? d.found.peak_p.toFixed(2) : "",
                                        at: clock(d.found.at_s) })) });
  }

  const calls = ((e && e.ledger) || []).slice(-12).map(r => ({
    step: r.step == null ? "–" : String(r.step),
    why: esc(triggerWords(r.trigger || "?", t, engineer)),
    local: esc(r.local_p != null ? r.local_p.toFixed(2) : (r.local_status || "–")),
    cloud: esc(t("debrief.said." + r.cloud_said)),
    followed: r.followed == null ? "–" : r.followed ? t("debrief.yes") : t("debrief.no"),
    reason: engineer && r.reasoning ? esc(r.reasoning) : "",
  }));

  const total = Object.values(tm.buckets_s || {}).reduce((a, b) => a + b, 0) || 0;
  const time = BUCKET_ORDER.filter(k => (tm.buckets_s || {})[k] > 0).map(k => ({
    key: k, label: t("debrief.bucket." + k), s: tm.buckets_s[k],
    share: total ? tm.buckets_s[k] / total : 0 }));

  const curve = sv && sv.coverage_curve && sv.coverage_curve.length > 1
    ? sv.coverage_curve.filter(c => c[1] != null).map(c => [c[0], c[1]]) : null;

  const notes = [];
  if (h.cost && h.cost.label === "estimate") {
    notes.push(esc(t("debrief.noteEstimate", { measured: h.cost.measured_calls, estimated: h.cost.estimated_calls })));
  }
  if (h.refused_moves) notes.push(esc(t("debrief.refused", { n: h.refused_moves })));
  if (tm.waiting_on_models_s) notes.push(esc(t("debrief.models", { s: tm.waiting_on_models_s.toFixed(1) })));
  if (engineer) {
    if (e && e.cloud_ms && e.cloud_ms.p50 != null) {
      notes.push(esc("cloud ms p50 " + e.cloud_ms.p50 + " / p90 " + e.cloud_ms.p90
                     + (e.frames_per_call ? " · frames per call " + e.frames_per_call : "")));
    }
    if (h.cost && h.cost.model_id) notes.push(esc("priced as " + h.cost.model_id + (h.cost.model_assumed ? " (assumed)" : "")));
    if (e) notes.push(esc("agreement " + JSON.stringify(e.agreement || {}) + " · followed "
                          + e.followed + "/" + (e.followed + e.not_followed)));
    if (d.recorder_ms) notes.push(esc("recorder ms p50 " + d.recorder_ms.p50 + " p99 " + d.recorder_ms.p99));
  }
  return { title: t(survey ? "debrief.titleSurvey" : "debrief.titleFind"), tiles, lines, misses, calls,
           time, curve, notes };
}

// A small line chart of the camera-seen floor over time, as SVG markup (the
// numbers are ours: the debrief's own floats, formatted here).
export function curveSvg(curve, w, h) {
  if (!curve || curve.length < 2) return "";
  const tMax = curve[curve.length - 1][0] || 1;
  const yMax = Math.max(...curve.map(c => c[1])) || 1;
  const pts = curve.map(c => (c[0] / tMax * (w - 4) + 2).toFixed(1) + ","
                            + (h - 2 - c[1] / yMax * (h - 4)).toFixed(1)).join(" ");
  return '<svg class="debrief-curve" viewBox="0 0 ' + w + " " + h + '" width="100%" height="' + h
    + '" preserveAspectRatio="none" aria-hidden="true"><polyline fill="none" stroke="currentColor"'
    + ' stroke-width="2" points="' + pts + '"/></svg>';
}
