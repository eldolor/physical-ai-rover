// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
/* control/lab.js -- what the Lab console's tabs share (3.132 Stage 4; the
 * Evaluations tab, evaluations.js, since 3.330).
 *
 * The walks console (admin.js) and the metrics console (metrics.js) were two
 * pages behind ONE secret (WALKS_SECRET guards /recording/*, /stats and
 * /metrics/*), each with its own field for it. They are one page now, and
 * this file holds what they share: the secret and Connect, the tabs, the
 * confirm dialog every paid action goes through, and the estimate it shows.
 * It loads first and exposes window.Lab; the other two scripts subscribe.
 */
(function () {
  "use strict";

  // The walks console's key. The metrics console kept its own, and either
  // one connects both tabs; once a secret works it is saved here only.
  var SECRET_KEY = "vp_admin_secret";
  var OLD_SECRET_KEYS = ["vp_metrics_secret"];
  var $ = function (id) { return document.getElementById(id); };

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function shortModel(modelId) {
    if (!modelId) return "";
    return modelId.replace(/^(us|global)\./, "").replace(/^anthropic\.claude-/, "")
      .replace(/-\d{8}-v\d+:\d+$/, "").replace(/^amazon\./, "").replace(/^openai\./, "")
      .replace(/-v\d+:\d+$/, "");
  }

  /* Tolerate what a phone paste actually contains (from metrics.js).
   *
   * The documented way to find this value is `grep WALKS_SECRET
   * ~/.vision-picar-serverless-secrets`, whose output is the whole LINE.
   * Pasting that sends "WALKS_SECRET=abc..." as the header and is refused,
   * with nothing on screen to suggest why -- observed on an iPhone,
   * 2026-09-13. Shell quoting and a trailing newline arrive the same way.
   * None of `KEY=`, quotes or whitespace can be part of a real secret here:
   * the value has to survive being an HTTP header and a shell variable. */
  function cleanSecret(raw) {
    var v = (raw || "").trim().replace(/[\r\n]+$/, "");
    v = v.replace(/^[A-Z_][A-Z0-9_]*\s*=\s*/, "");
    v = v.replace(/^["']|["']$/g, "");
    return v.trim();
  }

  var Lab = {
    secret: "",
    escapeHtml: escapeHtml,
    shortModel: shortModel,
    cleanSecret: cleanSecret,
  };

  // `trying`: a secret being tried by Connect, sent on that request only.
  Lab.headers = function (extra, trying) {
    var h = Object.assign({}, extra);
    var s = trying === undefined ? Lab.secret : trying;
    if (s) h["x-app-secret"] = s;
    return h;
  };

  // ---------- the secret and Connect ----------

  var connectListeners = [];
  // Called with the walk list Connect fetched, once a secret has worked.
  Lab.onConnect = function (fn) { connectListeners.push(fn); };
  Lab.connected = false;

  var statusEl = $("conn-status");
  function setStatus(text, cls) {
    statusEl.textContent = text;
    statusEl.className = "status" + (cls ? " " + cls : "");
  }

  // Only the newest Connect speaks: two attempts answering out of order
  // must not leave the older one's verdict on screen (3.76 N2).
  var connectSeq = 0;

  function connect(auto) {
    var field = $("secret");
    var tried = cleanSecret(field.value);
    if (tried !== field.value) field.value = tried;
    var seq = ++connectSeq;
    setStatus("Connecting…", "busy");
    // /recording/walks, not /health: /health is deliberately unauthenticated,
    // so it cannot tell a right secret from a wrong one. This is also the
    // first real data load. Tried on this request alone and kept only once
    // it worked (3.76 N2): a mistyped secret must not replace the saved one.
    fetch("/recording/walks", { headers: Lab.headers({}, tried) })
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (!res.ok) {
            var detail = typeof data.detail === "string" ? data.detail : "";
            var err = new Error(detail || ("HTTP " + res.status));
            err.status = res.status;
            throw err;
          }
          return data;
        });
      })
      .then(function (data) {
        if (seq !== connectSeq) return;
        Lab.secret = tried;
        Lab.connected = true;
        // Saved even when empty: an empty field that works is the answer,
        // and a stale secret left saved would come back on the next load.
        try {
          localStorage.setItem(SECRET_KEY, tried);
          OLD_SECRET_KEYS.forEach(function (k) { localStorage.removeItem(k); });
        } catch (e) { /* private mode */ }
        setStatus("Connected.", "ok");
        connectListeners.forEach(function (fn) { fn(data); });
      })
      .catch(function (e) {
        if (seq !== connectSeq) return;
        var refused = e.status === 401 || e.status === 403;
        if (auto && !tried && refused) {
          // Opening the page with nothing saved is not a failure.
          setStatus("Paste the secret, then Connect.", "");
          return;
        }
        setStatus("Failed: " + (refused
          ? "the secret was refused. Paste only the value of WALKS_SECRET, not the whole line."
          : e.message), "err");
      });
  }

  $("btn-connect").onclick = function () { connect(false); };
  $("secret").addEventListener("keydown", function (e) {
    if (e.key === "Enter") connect(false);
  });
  $("reveal").onclick = function () {
    var f = $("secret");
    var hidden = f.type === "password";
    f.type = hidden ? "text" : "password";
    this.textContent = hidden ? "Hide" : "Show";
    this.setAttribute("aria-pressed", hidden ? "true" : "false");
  };

  // ---------- the tabs ----------

  var TABS = ["walks", "metrics", "evaluations", "board", "backups"];   // 3.380.L: Backups
  var tabListeners = [];
  Lab.onTab = function (fn) { tabListeners.push(fn); };
  Lab.tab = null;

  function tabFromLocation() {
    var h = location.hash.replace(/^#/, "");
    if (TABS.indexOf(h) >= 0) return h;
    // The page is published at /admin, /metrics and /lab: each old address
    // opens where it used to.
    return /\/metrics\/?$/.test(location.pathname) ? "metrics" : "walks";
  }

  function showTab(name, focus) {
    Lab.tab = name;
    TABS.forEach(function (t) {
      var tab = $("tab-" + t);
      var on = t === name;
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      $("panel-" + t).hidden = !on;
      if (on && focus) tab.focus();
    });
    try { history.replaceState(null, "", "#" + name); } catch (e) { /* file: or sandbox */ }
    tabListeners.forEach(function (fn) { fn(name); });
  }
  Lab.showTab = showTab;

  TABS.forEach(function (t, i) {
    var tab = $("tab-" + t);
    tab.addEventListener("click", function (e) { e.preventDefault(); showTab(t, false); });
    tab.addEventListener("keydown", function (e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      var next = (i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length;
      showTab(TABS[next], true);
    });
  });
  window.addEventListener("hashchange", function () {
    var t = tabFromLocation();
    if (t !== Lab.tab) showTab(t, false);
  });

  // ---------- keeping the keyboard inside a modal ----------

  var FOCUSABLE = "button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), " +
    "textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";

  // Tab and Shift-Tab cycle inside `el`; returns the function that ends it.
  Lab.trapFocus = function (el) {
    function onKey(e) {
      if (e.key !== "Tab") return;
      var items = Array.prototype.filter.call(el.querySelectorAll(FOCUSABLE), function (x) {
        return x.offsetParent !== null || x === document.activeElement;
      });
      if (!items.length) { e.preventDefault(); return; }
      var first = items[0], last = items[items.length - 1];
      if (!el.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      } else if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKey, true);
    return function () { document.removeEventListener("keydown", onKey, true); };
  };

  // ---------- the confirm every paid action goes through ----------

  var dialog = $("confirm");
  var pending = null;        // the resolve of the question on screen

  function answer(yes) {
    var resolve = pending;
    pending = null;
    if (dialog.open) dialog.close();
    if (resolve) resolve(yes);
  }
  $("confirm-ok").onclick = function () { answer(true); };
  $("confirm-cancel").onclick = function () { answer(false); };
  dialog.addEventListener("cancel", function (e) { e.preventDefault(); answer(false); });

  // Resolves true only on Confirm. `lines` are plain text, one paragraph each.
  Lab.confirm = function (title, lines, okLabel) {
    // A newer question replaces an older one in the same open dialog: the
    // older resolves false, and the dialog is not closed, because a close
    // event fires later and would land on the newer question (both reviews
    // of Stage 4).
    if (pending) { var older = pending; pending = null; older(false); }
    $("confirm-title").textContent = title;
    $("confirm-body").innerHTML = lines.map(function (l) {
      return "<p>" + escapeHtml(l) + "</p>";
    }).join("");
    $("confirm-ok").textContent = okLabel || "Confirm";
    return new Promise(function (resolve) {
      pending = resolve;
      if (!dialog.open) dialog.showModal();
      $("confirm-cancel").focus();       // the safe answer is the default one
    });
  };

  // ---------- what an action will cost ----------

  // The server's estimate for each walk, or null where one could not be
  // had; at most four asked at once, so Score them on fifty walks does not
  // fire fifty reads together.
  Lab.estimates = function (walks, action) {
    var out = new Array(walks.length), next = 0;
    function worker() {
      if (next >= walks.length) return Promise.resolve();
      var i = next++;
      return Lab.estimate(walks[i], action).then(function (e) { out[i] = e; return worker(); });
    }
    var workers = [];
    for (var k = 0; k < Math.min(4, walks.length); k++) workers.push(worker());
    return Promise.all(workers).then(function () { return out; });
  };

  // The server's estimate for one walk, or null if it could not be had.
  Lab.estimate = function (walk, action, modelId) {
    var url = "/recording/walks/" + encodeURIComponent(walk) + "/estimate?action=" + action +
      (modelId ? "&model_id=" + encodeURIComponent(modelId) : "");
    return fetch(url, { headers: Lab.headers() })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
  };

  function dollars(usd) {
    if (usd < 0.01) return "under $0.01";
    return "about $" + usd.toFixed(2);
  }

  function calls(n) { return n + (n === 1 ? " paid call" : " paid calls"); }

  // The confirm's cost lines for one estimate, or several summed (Score
  // them). An estimate missing from the list makes the total unknown.
  Lab.costLines = function (estimates) {
    var list = Array.isArray(estimates) ? estimates : [estimates];
    if (!list.length || list.some(function (e) { return !e; })) {
      return ["The cost could not be worked out: this may make paid calls."];
    }
    var total = 0, nav = 0, upper = false, unknown = false;
    list.forEach(function (e) {
      total += e.calls;
      nav += e.navigate_calls;
      upper = upper || e.upper_bound;
      if (e.usd == null) unknown = true;
    });
    if (!total) {
      if (list[0].action !== "score") return ["Free: no frame to send."];
      return [list[0].judge_enabled
        ? "Free: no frame here for the judge to look at."
        : "Free: the judge is off here, so only the free measurements run."];
    }
    var parts = [];
    if (nav) parts.push(nav + " to " + (shortModel(list[0].model_id) || "the default model"));
    // One part per judge model: a mission can ask several (3.373.E).
    var byJudge = {};
    list.forEach(function (e) {
      if (e.judge_calls) byJudge[e.judge_model_id] = (byJudge[e.judge_model_id] || 0) + e.judge_calls;
    });
    Object.keys(byJudge).forEach(function (m) {
      parts.push(byJudge[m] + " to the judge (" + shortModel(m) + ")");
    });
    var out = [(upper ? "Up to " : "") + calls(total) + ": " + parts.join(", ") + "."];
    out.push(unknown
      ? "Price unknown for this model, so no dollar estimate."
      : "Cost: " + dollars(list.reduce(function (a, e) { return a + e.usd; }, 0)) +
        " (an estimate, at this account's Bedrock rates).");
    return out;
  };

  // ---------- 3.373.E: a mission's judges ----------

  // The gateway answers 504 at 30 s while the calls go on, so a lost answer
  // is waited for in the stored files, never asked for again. The server
  // starts no call after 240 s and one can take 90 s.
  var JUDGE_POLL_FOR_MS = 360000;

  function badge(record) {
    if (!record || record.score == null) return '<span class="score-badge none">no score</span>';
    return '<span class="score-badge ' + escapeHtml(record.verdict) + (record.stale ? " stale" : "") + '">' +
      escapeHtml(record.score) + " " + escapeHtml(record.verdict) + "</span>";
  }

  function judgeStep(s) {
    var said = "error" in s ? "no answer: " + s.error
      : (s.sensible ? "sensible" : "not sensible") +
        (!s.sensible && s.better_action ? ", better " + s.better_action : "") +
        (s.why ? ". " + s.why : "");
    return '<div class="eval-line">Step ' + escapeHtml(s.seq) + ", " + escapeHtml(s.action) + ": " +
      escapeHtml(said) + "</div>";
  }

  function judgeRow(j) {
    var line = j.score == null
      ? "answered " + j.answered + " of " + j.asked + " steps, so it has no score"
      : j.sensible + " of " + j.asked + " steps sensible";
    if (j.stale) line += ". Judged on other steps or with an older prompt";
    if (j.last_incomplete) {
      line += ". Asked again later, it answered only " + j.last_incomplete.answered + " of " +
        j.last_incomplete.asked + ", so this score stands";
    }
    if (j.not_stored) line += ". This answer could not be stored";
    return '<div class="walk judge-row"><span class="walk-name">' + escapeHtml(shortModel(j.model_id)) + " " +
      badge(j) + '</span><div class="eval-line">' + escapeHtml(line) + ".</div>" +
      "<details><summary>What it said</summary>" + j.steps.map(judgeStep).join("") + "</details></div>";
  }

  function agreementLine(a) {
    var names = a.models.map(shortModel).join(" and ");
    return '<p class="eval-line agreement-line">' + escapeHtml(a.share == null
      ? names + " are not compared: " + a.why + "."
      : names + " agreed on " + a.agreed + " of " + a.compared + " steps (" + Math.round(a.share * 100) +
        "%): both sensible on " + a.both_sensible + ", both not on " + a.both_not + ".") + "</p>";
  }

  // Draws one mission's scores in `el`: the no-model score, each judge's
  // own, how often they agree, and the pick that asks more of them. Each
  // model stands alone; nothing here adds two up.
  Lab.missionJudges = function (el, missionId) {
    var url = "/recording/missions/" + encodeURIComponent(missionId) + "/judges";
    var state = null, busy = false, note = ["", ""], ticked = {};

    function call(path, options) {
      return fetch(path, options).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (r.ok) return data;
          var err = new Error(typeof data.detail === "string" ? data.detail : "HTTP " + r.status);
          err.status = r.status;
          throw err;
        });
      });
    }
    function get() { return call(url, { headers: Lab.headers() }); }

    function say(text, cls) { note = [text, cls || ""]; draw(); }

    function picked() {
      return state.choices.map(function (c) { return c.id; }).filter(function (id) { return ticked[id]; });
    }

    function judged(id) { return state.judges.some(function (j) { return j.model_id === id; }); }

    // What the button would do; a grey "Judge" beside a score read as if
    // that model had not been asked.
    function label(button) {
      var models = picked();
      button.disabled = busy || !models.length;
      button.textContent = !models.length ? "Tick a model to ask"
        : models.every(judged) ? "Judge again\u2026" : "Judge\u2026";
    }

    function draw() {
      if (!state) {
        el.innerHTML = '<p class="status ' + note[1] + '" role="status">' + escapeHtml(note[0]) + "</p>";
        return;
      }
      var open = Array.prototype.map.call(el.querySelectorAll(".judge-row details"), function (d) { return d.open; });
      var why = !state.judge_enabled ? "The judge is off on this server."
        : !state.steps ? "No step of this mission has a frame to judge." : "";
      el.innerHTML = '<h3 class="section-label">Scores</h3>' +
        '<div class="no-model-row"><span class="walk-name">no model ' + badge(state.card) + "</span>" +
        '<div class="eval-line">' + escapeHtml(state.card.score == null
          ? "Not scored: " + state.card.not_scored + "." : "From the outcome and the robot's own log.") + "</div></div>" +
        state.judges.map(judgeRow).join("") + state.agreement.map(agreementLine).join("") +
        '<p class="hint">A judge\'s score is the share of the sampled steps it found sensible. ' +
        "It is that model's opinion.</p>" +
        (why ? '<p class="eval-line">' + escapeHtml(why) + "</p>"
          : '<p class="field-label judge-ask" id="judge-ask">' +
            (state.judges.length ? "Ask again, or ask another model" : "Ask a model to judge") + "</p>" +
            '<div role="group" aria-labelledby="judge-ask">' + state.choices.map(function (c) {
            return '<label class="row judge-choice"><input type="checkbox" class="walk-check" value="' +
              escapeHtml(c.id) + '"' + (ticked[c.id] ? " checked" : "") + (busy ? " disabled" : "") + "> " +
              "<span>" + escapeHtml(c.label) +
              (judged(c.id) ? ": asked above, tick to ask again" : "") + "</span></label>";
          }).join("") + '</div><button type="button" class="btn-judge"></button>') +
        '<p class="status ' + note[1] + '" role="status">' + escapeHtml(note[0]) + "</p>";
      el.querySelectorAll(".judge-row details").forEach(function (d, i) { d.open = !!open[i]; });
      var button = el.querySelector(".btn-judge");
      if (!button) return;
      label(button);
      button.onclick = ask;
      el.querySelectorAll(".judge-choice input").forEach(function (box) {
        box.onchange = function () { ticked[box.value] = box.checked; label(button); };
      });
    }

    // When each model's file was last written, by the server's own clock.
    function stamps(s) {
      var out = {};
      s.judges.forEach(function (j) {
        out[j.model_id] = j.judged_at + "|" + (j.last_incomplete ? j.last_incomplete.judged_at : "");
      });
      return out;
    }

    function waitFor(models, before, until) {
      return new Promise(function (r) { setTimeout(r, window.LAB_JUDGE_POLL_MS || 10000); }).then(get)
        .catch(function () { return null; }).then(function (s) {
          var now = s ? stamps(s) : {};
          // Each model that was stored is shown and unticked, whatever
          // becomes of the others: asking it again would pay for it twice.
          if (s) state = s;
          models.forEach(function (m) { if (now[m] && now[m] !== before[m]) ticked[m] = false; });
          if (models.every(function (m) { return now[m] && now[m] !== before[m]; })) return s;
          if (Date.now() < until) return waitFor(models, before, until);
          throw new Error("no answer came back. The calls may have been made and billed, so look again before asking again");
        });
    }

    function ask() {
      var models = picked(), estimate = null, before = null;
      if (busy || !models.length) return;
      busy = true;
      say("Working out the cost\u2026", "busy");
      var query = models.map(function (m) { return "model_id=" + encodeURIComponent(m); }).join("&");
      // The stamps are read before the calls, or an older file would pass
      // for the answer. Nothing is asked when either read fails.
      Promise.all([call(url + "/estimate?" + query, { headers: Lab.headers() }), get()])
        .then(function (got) {
          estimate = got[0];
          before = stamps(got[1]);
          var again = got[1].judges.filter(function (j) { return j.score != null && models.indexOf(j.model_id) >= 0; })
            .map(function (j) { return shortModel(j.model_id); });
          return Lab.confirm("Judge this mission?", [missionId,
            "Each model judges the same " + estimate.steps + " steps."]
            .concat(again.length ? ["A full new answer replaces the score of " + again.join(" and ") + "."] : [])
            .concat(Lab.costLines(estimate.estimates)), "Judge");
        })
        .then(function (yes) {
          if (!yes) return null;
          say("Asking " + models.map(shortModel).join(" and ") + "\u2026", "busy");
          return call(url, {
            method: "POST", headers: Lab.headers({ "Content-Type": "application/json" }),
            body: JSON.stringify({ model_ids: models, calls: estimate.calls }),
          }).catch(function (e) {
            // A 4xx or a 503 is the server's own refusal, before any call.
            if (e.status && (e.status < 500 || (e.status === 503 && !/^HTTP/.test(e.message)))) throw e;
            say("Still waiting for the answer\u2026", "busy");
            return waitFor(models, before, Date.now() + (window.LAB_JUDGE_POLL_FOR_MS || JUDGE_POLL_FOR_MS));
          });
        })
        .then(function (s) {
          busy = false;
          if (s) { state = s; ticked = {}; }
          say(s ? "Judged." : "", s ? "ok" : "");
        })
        .catch(function (e) {
          busy = false;
          say("Failed: " + e.message.replace(/\.$/, "") + ".", "err");
        });
    }

    say("Loading\u2026", "busy");
    return get().then(function (s) { state = s; say(""); })
      .catch(function (e) { say("Failed: " + e.message.replace(/\.$/, "") + ".", "err"); });
  };

  window.Lab = Lab;

  // The page opens on the tab its address names, then connects with whatever
  // secret is saved -- or none: a local server run without a secret needs
  // none, and a refusal then just asks for one.
  try {
    var saved = localStorage.getItem(SECRET_KEY);
    for (var i = 0; !saved && i < OLD_SECRET_KEYS.length; i++) {
      saved = localStorage.getItem(OLD_SECRET_KEYS[i]);
    }
    $("secret").value = saved || "";
  } catch (e) { /* private mode */ }
  document.addEventListener("DOMContentLoaded", function () {
    showTab(tabFromLocation(), false);
    connect(true);
  });
})();
