// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
/* control/evaluations.js -- the Lab console's Evaluations tab (3.330).
 *
 * Lists GET /recording/evaluations (every object under the recordings
 * bucket's evaluations/ prefix) by folder, and opens one through
 * GET /recording/evaluations/url, which mints a fresh short-lived link per
 * click: the bucket stays private and the tab works at any time. A video
 * plays in place, an image shows in place, an HTML page (a Meshcat replay)
 * opens in a new tab, anything else downloads. The secret is
 * control/lab.js's (window.Lab).
 *
 * Every name shown is an S3 key someone wrote: escaped on the way into
 * innerHTML (the page keeps the secret in localStorage).
 */
(function () {
  "use strict";

  var Lab = window.Lab;
  var $ = function (id) { return document.getElementById(id); };
  var esc = Lab.escapeHtml;
  var loadSeq = 0;
  var stale = true;
  var objects = [];

  function fmtSize(n) {
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(0) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
    return (n / 1024 / 1024 / 1024).toFixed(2) + " GB";
  }

  function fmtDate(t) {
    if (t == null) return "";
    var d = new Date(t * 1000);
    return d.toISOString().slice(0, 10);
  }

  var ACTION = { video: "Play", image: "View", page: "Open", text: "Open", file: "Download" };

  // Folders with something to watch (a video, page or image) before raw
  // data, newest first within each (by their newest object); objects by
  // name inside. Without the first rule an evaluation's result JSON,
  // uploaded after its videos, opened on top and hid them (3.330.C).
  var WATCH = { video: 1, page: 1, image: 1 };
  function groups(list) {
    var by = {};
    list.forEach(function (o) { (by[o.folder] = by[o.folder] || []).push(o); });
    return Object.keys(by).map(function (f) {
      var items = by[f].sort(function (a, b) { return a.name < b.name ? -1 : 1; });
      var newest = Math.max.apply(null, items.map(function (o) { return o.modified || 0; }));
      var watch = items.some(function (o) { return WATCH[o.kind]; }) ? 1 : 0;
      return { folder: f, items: items, newest: newest, watch: watch };
    }).sort(function (a, b) {
      return b.watch - a.watch || b.newest - a.newest || (a.folder < b.folder ? -1 : 1);
    });
  }

  function render(listing) {
    objects = listing.objects || [];
    var gs = groups(objects);
    var bytes = objects.reduce(function (a, o) { return a + (o.size || 0); }, 0);
    var notes = [];
    if (listing.deadline_hit) notes.push("the listing timed out, so this is partial and may miss the newest");
    else if (listing.truncated) notes.push("the newest 5,000 only");
    if (listing.skipped) notes.push(listing.skipped + " with an unusual name not shown");
    $("ev-stats").textContent = (objects.length
      ? objects.length + " file(s), " + fmtSize(bytes) : "")
      + (notes.length ? " (" + notes.join("; ") + ")" : "");
    if (!objects.length) {
      $("ev-list").innerHTML = '<p class="empty">No evaluation media yet.</p>';
      return;
    }
    $("ev-list").innerHTML = gs.map(function (g, gi) {
      var label = g.folder.replace(/^evaluations\/?/, "") || "(top)";
      return '<details class="ev-folder"' + (gi === 0 ? " open" : "") + '>'
        + '<summary><span class="ev-folder-name">' + esc(label) + '</span>'
        + '<span class="ev-count">' + g.items.length + '</span></summary>'
        + g.items.map(function (o) {
          var i = objects.indexOf(o);
          return '<div class="ev-item" data-i="' + i + '">'
            + '<div class="ev-row">'
            + '<span class="ev-name">' + esc(o.name) + '</span>'
            + '<span class="ev-meta">' + esc(fmtSize(o.size || 0)) + ' · ' + esc(fmtDate(o.modified)) + '</span>'
            + '<button type="button" class="ev-open" data-i="' + i + '">' + ACTION[o.kind] + '</button>'
            + '</div><div class="ev-view"></div></div>';
        }).join("")
        + '</details>';
    }).join("");
  }

  function linkFor(o) {
    return fetch("recording/evaluations/url?key=" + encodeURIComponent(o.key),
                 { headers: Lab.headers() })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (d) { return d.url; });
  }

  function open(btn) {
    var o = objects[+btn.getAttribute("data-i")];
    var view = btn.closest(".ev-item").querySelector(".ev-view");
    // A new tab must be opened inside the click, or a phone blocks it; its
    // address follows once the link is minted.
    // Downloads too: a link clicked after the fetch is outside the tap, and
    // a phone's popup blocker drops it without a word.
    var tab = (o.kind === "video" || o.kind === "image") ? null : window.open("", "_blank");
    if (tab) { try { tab.opener = null; } catch (e) { /* cross-origin */ } }
    btn.disabled = true;
    linkFor(o).then(function (url) {
      btn.disabled = false;
      if (o.kind === "video") {
        view.innerHTML = "";
        var v = document.createElement("video");
        v.controls = true;
        v.playsInline = true;
        v.preload = "metadata";
        v.src = url;
        // A link lives 15 minutes; a later seek or buffer on an expired one
        // fails, so the first error mints a fresh link and resumes there.
        var reminted = false;
        v.addEventListener("error", function () {
          if (reminted) return;
          reminted = true;
          var at = v.currentTime;
          linkFor(o).then(function (fresh) {
            v.src = fresh;
            v.addEventListener("loadedmetadata", function seek() {
              v.removeEventListener("loadedmetadata", seek);
              try { v.currentTime = at; } catch (e) { /* not seekable yet */ }
              v.play().catch(function () { /* the controls are there */ });
            });
          }).catch(function () { /* the controls show the failure */ });
        });
        view.appendChild(v);
        v.play().catch(function () { /* autoplay refused: the controls are there */ });
      } else if (o.kind === "image") {
        view.innerHTML = "";
        var img = document.createElement("img");
        img.alt = o.name;
        img.src = url;
        view.appendChild(img);
      } else if (tab) {
        tab.location.href = url;
      } else {
        // A download (the link names the file), or a page whose tab a
        // popup blocker refused: never in the console's own tab.
        var a = document.createElement("a");
        a.href = url;
        a.target = "_blank";
        a.rel = "noopener";
        document.body.appendChild(a);
        a.click();
        a.remove();
      }
    }).catch(function (e) {
      btn.disabled = false;
      if (tab) tab.close();
      view.innerHTML = '<p class="err">Could not open it: ' + esc(e.message) + '</p>';
    });
  }

  function load() {
    var seq = ++loadSeq;
    stale = false;
    $("ev-error").hidden = true;
    $("ev-prompt").hidden = Lab.connected;
    if (!Lab.connected) { $("ev-list").innerHTML = ""; $("ev-stats").textContent = ""; return; }
    fetch("recording/evaluations", { headers: Lab.headers() })
      .then(function (r) {
        if (!r.ok) {
          throw new Error("HTTP " + r.status
            + (r.status === 401 || r.status === 403 ? " -- the secret was refused." : ""));
        }
        return r.json();
      })
      .then(function (d) { if (seq === loadSeq) render(d); })
      .catch(function (e) {
        if (seq !== loadSeq) return;
        $("ev-list").innerHTML = "";
        $("ev-stats").textContent = "";
        $("ev-error").hidden = false;
        $("ev-error").textContent = "Could not load the evaluations: " + e.message;
      });
  }

  $("ev-refresh").onclick = load;
  $("ev-list").addEventListener("click", function (e) {
    var btn = e.target.closest(".ev-open");
    if (btn) open(btn);
  });
  Lab.onConnect(function () {
    stale = true;
    if (Lab.tab === "evaluations") load();
  });
  Lab.onTab(function (name) {
    if (name === "evaluations" && stale) load();
  });
})();
