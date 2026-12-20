// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
/* control/backups_lab.js -- the Lab console's Backups tab (3.380.L).
 *
 * The fleet's backups, read through the walks service's fleet routes
 * (control/fleet_routes.py), with the owner's admin secret:
 *
 *   GET  /metrics/fleet/rovers               every rover and its backup status
 *   GET  /metrics/fleet/snapshots?rover=     a rover's kept days, oldest first
 *   GET  /metrics/fleet/snapshot-files?...   a day's files, paged
 *   GET  /metrics/fleet/usage?rover=         its daily volume and storage (3.386)
 *   GET  /metrics/fleet/snapshot-summary?... a day's totals by root, and the change (3.386)
 *   POST /metrics/fleet/enrol                a new token, shown once
 *   POST /metrics/fleet/revoke               after the rover id is typed
 *   POST /metrics/fleet/forget               a dry run, then the typed `<rover> <path>`
 *
 * A restore runs on the board, never from here: the tab only writes out the
 * `tools/jetson/restore.py` command for the picked day. It calls no fetch
 * route.
 *
 * The admin secret lives in one variable of this script: never in storage,
 * a cookie or a URL, and only ever in the x-fleet-admin-secret header. The
 * walks secret (Lab.secret) is never sent from here. A reload forgets it.
 *
 * Every string a rover or the store supplied (a board label, a last error,
 * a path) reaches the page through textContent, never innerHTML: K's note,
 * a rover's free text is untrusted.
 */
(function () {
  "use strict";

  var Lab = window.Lab;
  var $ = function (id) { return document.getElementById(id); };
  var ADMIN_HEADER = "x-fleet-admin-secret";
  var ROVER_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
  var RESERVED = ["tokens", "rovers"];
  var PAGE = 200;                    // entries a page of a day's files (the route allows 500)

  var admin = "";                    // the admin secret, once a list has worked with it
  var fleet = null;                  // the last fleet list
  var rover = null;                  // the picked rover's id
  var days = null;                   // its snapshot list
  var day = null;                    // the picked day's snapshot entry
  var files = { offset: 0, next: null, sha: null, prefix: "", archived: false };
  var seq = { days: 0, files: 0, usage: 0, roots: 0 };   // a newer read makes an older answer stale
  var VOLUME_DAYS = 30;              // days of upload volume shown (the pass keeps 60)

  // ---------- small helpers ----------

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }

  function bytes(n) {
    if (n == null) return "?";
    if (n < 1024) return n + " B";
    var u = ["KB", "MB", "GB", "TB"], v = n / 1024, i = 0;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return v.toFixed(v < 10 ? 1 : 0) + " " + u[i];
  }

  function count(n, one, many) {
    if (n == null) return "? " + many;
    return n + " " + (n === 1 ? one : many);
  }

  // A time as UTC; one a Date cannot hold (a rover may post any finite
  // number) is shown as its number, never thrown (review of L).
  function when(t) {
    if (t == null) return "never";
    var d = new Date(t * 1000);
    if (!isFinite(d.getTime())) return String(t);
    return d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
  }

  function setStatus(id, text, kind) {
    var s = $(id);
    s.textContent = text;
    s.className = "status" + (kind ? " " + kind : "");
  }

  function showError(msg) {
    var e = $("bk-error");
    e.textContent = msg || "";
    e.hidden = !msg;
  }

  // Every call ends: past this, body included, it fails (reviews of L: a
  // stalled read held the queue of fleet reads for good). Past the API
  // gateway's 30 s, which answers first when the service is slow.
  var API_TIMEOUT_MS = window.BACKUPS_API_TIMEOUT_MS || 35000;

  // `secret`: a secret being tried by Use, sent on that one list only.
  async function api(method, path, body, secret) {
    var headers = {};
    headers[ADMIN_HEADER] = secret === undefined ? admin : secret;
    if (body !== undefined) headers["content-type"] = "application/json";
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, API_TIMEOUT_MS);
    var opts = { method: method, headers: headers, cache: "no-store", signal: ctl.signal };
    if (body !== undefined) opts.body = JSON.stringify(body);
    // A write whose outcome the page cannot know: no answer in time, a
    // failed or cut connection, an answer it cannot read, or any 5xx (a
    // gateway's, or the service's own: enrol and revoke delete the old token
    // before the write that can fail). Only a 4xx is a write that did not
    // run. The caller keeps a warning (reviews of L).
    var write = method !== "GET" && !(body && body.dry_run === true);
    var res, data;
    try {
      res = await fetch(path, opts);
      data = await res.json().catch(function (e) {
        if (ctl.signal.aborted || res.ok) throw e;   // a 200 cut short is no answer, nor a success
        return {};
      });
      if (!data || typeof data !== "object" || Array.isArray(data)) {   // `null`, a number, a list: no answer
        if (res.ok) throw new Error("not an object");
        data = {};
      }
    } catch (e) {
      var lost = new Error(ctl.signal.aborted ? "no answer within " + Math.round(API_TIMEOUT_MS / 1000) + " s"
        : "the connection failed");
      lost.timedOut = ctl.signal.aborted;
      if (!ctl.signal.aborted && res && res.ok) lost.message = "the answer could not be read";
      lost.unknown = write;
      throw lost;
    } finally {
      clearTimeout(timer);
    }
    if (!res.ok) {
      var detail = data.detail == null ? ""
        : (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
      var err = new Error(detail || ("HTTP " + res.status));
      err.status = res.status;
      err.unknown = write && res.status >= 500;
      throw err;
    }
    return data;
  }

  // Warnings for writes whose outcome is unknown, one per write (its kind
  // and target): outside every panel, never cleared by a read or by another
  // write; only the same write succeeding, or Dismiss, takes one away
  // (reviews of L: a reload or an unrelated write erased it, or it landed
  // in a hidden panel).
  // Each warning is its own paragraph with its own Dismiss, added or
  // removed alone, so a screen reader announces only the new one.
  var warnings = {};                 // key -> its element
  function warn(key, msg) {
    var box = $("bk-warn");
    var old = warnings[key];
    if (old) { old.remove(); delete warnings[key]; }
    if (msg) {
      var item = el("div", "bk-warn-item");
      item.setAttribute("role", "alert");
      item.setAttribute("data-key", key);
      item.appendChild(el("p", null, msg));
      var b = el("button", "ghost", "Dismiss");
      b.type = "button";
      b.onclick = function () { warn(key); };
      item.appendChild(b);
      box.hidden = false;            // shown before the alert lands, so it is announced
      box.appendChild(item);
      warnings[key] = item;
    }
    box.hidden = !Object.keys(warnings).length;
  }
  // A token write that settled clears both token warnings for that rover.
  function tokenSettled(id) { warn("enrol:" + id); warn("revoke:" + id); }
  function forgetKey(id, path) { return "forget:" + id + ":" + path.replace(/\/+$/, ""); }

  function sentence(msg) {
    msg = String(msg || "");
    return /[.!?]$/.test(msg) ? msg : msg + ".";
  }

  function q(params) {
    return Object.keys(params).filter(function (k) { return params[k] !== "" && params[k] != null; })
      .map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); }).join("&");
  }

  // ---------- the admin secret ----------

  $("bk-reveal").onclick = function () {
    var f = $("bk-admin");
    var hidden = f.type === "password";
    f.type = hidden ? "text" : "password";
    this.textContent = hidden ? "Hide" : "Show";
    this.setAttribute("aria-pressed", hidden ? "true" : "false");
  };

  async function connect() {
    var tried = Lab.cleanSecret($("bk-admin").value);
    if (!tried) { setStatus("bk-status", "Paste the admin secret, then Use.", "err"); return; }
    if (tried === Lab.secret) {
      // The walks secret is never sent as the admin header (bar 7).
      setStatus("bk-status", "That is the walks secret. This tab needs FLEET_ADMIN_SECRET.", "err");
      return;
    }
    if (tried === queuedSecret) return;          // Enter, then Use: the same try, once
    queuedSecret = tried;
    if (fleetBusy) setStatus("bk-status", "Waiting for the list already being read…", "busy");
    // The secret is tried on its own list and kept only if the service
    // accepts it: `admin` only ever holds a secret a list accepted.
    var ok = await loadFleet(tried, function () {
      setStatus("bk-status", "Connecting…", "busy");   // when its own read starts, not before
    });
    if (queuedSecret === tried) queuedSecret = null;
    if (ok === true) {
      setStatus("bk-status", "Connected. The admin secret is kept in this page only.", "ok");
    }
  }
  $("bk-connect").onclick = connect;
  $("bk-admin").addEventListener("keydown", function (e) { if (e.key === "Enter") connect(); });

  function connected(on) {
    $("bk-refresh").disabled = !on;
    $("bk-enrol-rover").disabled = !on;
    $("bk-enrol").disabled = !on;
  }

  // ---------- the fleet ----------

  // One fleet read at a time: Use, Refresh and the reads after an enrol or
  // a revoke that worked wait for the one in flight, so no answer is ever
  // overtaken and a Refresh pressed during a Use is sent with the secret
  // that Use settled (reviews of L: every overtaking rule raced).
  var fleetQueue = Promise.resolve();
  var queuedSecret = null;           // a Use's secret waiting in the queue or in flight
  function loadFleet(secret, onStart) {
    var run = fleetQueue.then(function () {
      if (onStart) onStart();
      return readFleet(secret);
    }).catch(function (e) {              // every caller gets true, false or null
      showError("Could not list the rovers: " + (e && e.message));
      return null;
    });
    fleetQueue = run;
    fleetBusy++;
    run.then(function () { fleetBusy--; });
    return run;
  }
  var fleetBusy = 0;                 // fleet reads queued or in flight

  // true: listed (and `secret`, when given, kept as the admin secret);
  // false: the secret was refused; null: another failure.
  async function readFleet(secret) {
    showError("");
    try {
      var data = await api("GET", "/metrics/fleet/rovers", undefined, secret);
      if (secret !== undefined) admin = secret;
      fleet = data;
      connected(true);
      renderFleet();
      return true;
    } catch (e) {
      if (e.status === 401) {
        setStatus("bk-status", "The admin secret was refused."
          + (secret !== undefined && admin ? " The one already in use is kept." : ""), "err");
        if (!fleet) connected(false);
        return false;
      }
      showError("Could not list the rovers: " + e.message);
      // A failed read is not a lost connection: a secret already kept stays
      // kept, and a list drawn stays drawn (reviews of L).
      var kept = admin ? (secret !== undefined ? " This secret was not checked; the one already in use is kept."
        : fleet ? " The last list is shown." : "") : "";
      setStatus("bk-status", (e.status === 503 ? "The service is not ready: " + sentence(e.message)
        : admin ? "The list could not be read: " + sentence(e.message) : "Not connected.") + kept, "err");
      return null;
    }
  }
  var refreshQueued = false;         // one Refresh waiting at most: a stalled service never stacks them
  $("bk-refresh").onclick = function () {
    if (refreshQueued) return;
    refreshQueued = true;
    loadFleet(undefined, function () { refreshQueued = false; });
  };

  function line(parent, label, value, cls) {
    var p = el("span", "bk-kv" + (cls ? " " + cls : ""));
    p.appendChild(el("span", "bk-k", label));
    p.appendChild(el("span", "bk-v", value));
    parent.appendChild(p);
  }

  // A record the list could not read, so its token state is unknown.
  function recordUnread(r) {
    return r.active === undefined || !!(r.errors && r.errors.record);
  }

  // What the list knows of a rover: its token state from the record first,
  // never "revoked" for a record it could not read; then, for an active
  // rover, "status not read" when the status read failed or was cut (the
  // row's counts are then null), never "never posted" (reviews of L).
  function roverState(r) {
    if (recordUnread(r)) return ["unread", "not read"];
    if (r.revoked_at != null && !r.active) return ["revoked", "revoked " + when(r.revoked_at)];
    if (!r.active) return ["revoked", "no token"];
    if (r.pending === null || (r.errors && r.errors.status)) return ["unread", "status not read"];
    if (!r.status) return ["quiet", "enrolled, never posted"];
    return ["active", "active"];
  }

  function renderFleet() {
    var box = $("bk-fleet");
    box.textContent = "";
    var rows = (fleet && fleet.rovers) || [];
    $("bk-fleet-stats").textContent = count(rows.length, "rover", "rovers")
      + (fleet && fleet.unread ? ", " + fleet.unread + " not read in time" : "")
      + (fleet && fleet.truncated ? ", more not listed" : "");
    if (rover) $("bk-revoke").disabled = !canRevoke(rowOf(rover));
    if (!rows.length) {
      box.appendChild(el("p", "empty", "No rover is enrolled yet. Enrol one below."));
      return;
    }
    rows.forEach(function (r) {
      var card = el("div", "bk-rover" + (r.rover === rover ? " bk-picked" : ""));
      card.setAttribute("data-rover", r.rover);
      var head = el("div", "bk-rover-head");
      var pick = el("button", "bk-rover-pick", r.rover);
      pick.type = "button";
      pick.setAttribute("aria-label", "Show the days of " + r.rover);
      pick.onclick = function () { pickRover(r.rover); };
      head.appendChild(pick);
      var st = roverState(r);
      head.appendChild(el("span", "bk-badge bk-" + st[0], st[1]));
      card.appendChild(head);
      var body = el("div", "bk-rover-body");
      var lb = r.last_backup || {};
      line(body, "Last snapshot", lb.snapshot_date || "none");
      line(body, "Last sent", when(lb.sent_at));
      var p = r.pending || {}, j = r.rejected || {}, a = r.archived || {};
      line(body, "Waiting", count(p.files, "file", "files") + ", " + bytes(p.bytes));
      line(body, "Refused", count(j.files, "file", "files") + ", " + bytes(j.bytes), j.files ? "bk-warn" : "");
      line(body, "Archived", count(a.files, "file", "files") + ", " + bytes(a.bytes));
      if (r.status && r.status.board) line(body, "Board", r.status.board);
      if (r.last_error) line(body, "Last error", r.last_error, "bk-alert");
      var errs = r.errors || {};
      Object.keys(errs).forEach(function (k) { line(body, "Not read (" + k + ")", errs[k], "bk-warn"); });
      if (r.rover === "jetson") {
        // The Board health tab is the Jetson's view today (K's note).
        var link = el("a", "bk-link", "Board health");
        link.href = "#board";
        body.appendChild(link);
      }
      card.appendChild(body);
      box.appendChild(card);
    });
  }

  // Revoke is offered for an active rover, and for one whose record was not
  // read (the server answers 404 when there is no such rover).
  function canRevoke(r) {
    return !!r && (r.active === true || recordUnread(r));
  }

  function rowOf(id) {
    return ((fleet && fleet.rovers) || []).find(function (r) { return r.rover === id; }) || null;
  }

  // ---------- a rover's days ----------

  async function pickRover(id) {
    rover = id;
    day = null;
    days = null;
    $("bk-day-panel").hidden = true;
    renderFleet();
    var panel = $("bk-rover-panel");
    panel.hidden = false;
    $("bk-rover-title").textContent = id;
    $("bk-revoke").disabled = !canRevoke(rowOf(id));
    var box = $("bk-days");
    box.textContent = "";
    box.appendChild(el("p", "empty", "Loading…"));
    var mine = ++seq.days;
    loadUsage(id);
    try {
      var data = await api("GET", "/metrics/fleet/snapshots?" + q({ rover: id }));
      if (mine !== seq.days) return;
      days = data;
      renderDays();
    } catch (e) {
      if (mine !== seq.days) return;
      box.textContent = "";
      box.appendChild(el("p", "empty", "Could not list the days: " + e.message));
    }
  }

  function renderDays() {
    var box = $("bk-days");
    box.textContent = "";
    var snaps = (days && days.snapshots) || [];
    var bad = (days && days.unreadable) || [];
    if (!snaps.length && !bad.length) {
      box.appendChild(el("p", "empty", "No snapshot yet."));
      return;
    }
    var list = el("ul", "bk-days");
    snaps.forEach(function (s) {
      var li = el("li", "bk-day" + (day && day.date === s.date ? " bk-picked" : ""));
      var b = el("button", "bk-day-pick", s.date);
      b.type = "button";
      b.onclick = function () { pickDay(s); };
      li.appendChild(b);
      var meta = count(s.files, "file", "files") + ", " + bytes(s.bytes)
        + (s.archived ? ", " + s.archived + " archived" : "")
        + (s.forgotten ? ", " + s.forgotten + " forgotten" : "")
        + (s.git ? ", git " + String(s.git).slice(0, 9) : "");
      li.appendChild(el("span", "bk-day-meta", meta));
      list.appendChild(li);
    });
    bad.forEach(function (d) {
      var li = el("li", "bk-day bk-unreadable");
      li.appendChild(el("span", "bk-day-name", d));
      li.appendChild(el("span", "bk-day-meta", "unreadable: no restore offered"));
      list.appendChild(li);
    });
    box.appendChild(list);
  }

  // ---------- 3.386: a rover's upload volume and storage ----------

  async function loadUsage(id) {
    var box = $("bk-usage");
    box.textContent = "";
    box.appendChild(el("p", "empty", "Loading…"));
    var mine = ++seq.usage;
    try {
      var data = await api("GET", "/metrics/fleet/usage?" + q({ rover: id }));
      if (mine !== seq.usage) return;
      renderUsage(data.usage);
    } catch (e) {
      if (mine !== seq.usage) return;
      box.textContent = "";
      box.appendChild(el("p", "empty", "Could not read the usage: " + e.message));
    }
  }

  function num(v) { return typeof v === "number" && isFinite(v) && v >= 0 ? v : 0; }
  function part(o) { return o && typeof o === "object" ? o : {}; }

  var CLASS_NAMES = { STANDARD: "S3 Standard", STANDARD_IA: "S3 Standard-IA",
                      GLACIER_IR: "Glacier Instant Retrieval" };

  // The last VOLUME_DAYS UTC dates ending with `last` (YYYY-MM-DD), newest first.
  function lastDates(last) {
    var t = Date.parse(last + "T00:00:00Z");
    if (!isFinite(t)) return [];
    var out = [];
    for (var i = 0; i < VOLUME_DAYS; i++) out.push(new Date(t - i * 86400000).toISOString().slice(0, 10));
    return out;
  }

  function renderUsage(u) {
    var box = $("bk-usage");
    box.textContent = "";
    if (!u || typeof u !== "object") {
      box.appendChild(el("p", "empty", "Not measured yet: the retention pass writes it every 6 hours."));
      return;
    }
    var st = part(u.storage), sp = u.split && typeof u.split === "object" ? u.split : null;
    var rb = u.rebuilt && typeof u.rebuilt === "object" ? u.rebuilt : null;
    if (rb) {          // 3.394: the stored usage could not be used; its bytes are kept
      box.appendChild(el("p", "stats bk-rebuilt", "Rebuilt " + when(rb.at)
        + ": the stored usage could not be read (" + String(rb.reason || "damaged") + "). "
        + "Days before the bucket's own listing may be short. The old bytes are kept as "
        + String(rb.kept || "") + "."));
    }
    var kv = el("div", "bk-usage-kv");
    var cur = part(st.current), old = part(st.noncurrent);
    line(kv, "In S3 now", bytes(num(cur.bytes)) + " in " + count(num(cur.blobs), "blob", "blobs"));
    if (sp) {
      var named = part(sp.named), un = part(sp.unnamed), fresh = part(sp.unnamed_new);
      line(kv, "Named by kept days", bytes(num(named.bytes)) + " (" + count(num(named.blobs), "blob", "blobs") + ")");
      line(kv, "Not named", bytes(num(un.bytes)) + " (" + count(num(un.blobs), "blob", "blobs") + "), "
        + bytes(num(fresh.bytes)) + " of it sent since the newest day; the rest is freed once "
        + num(u.grace_days) + " days old");
    }
    line(kv, "Freed, kept 90 days", bytes(num(old.bytes)) + " (" + count(num(old.blobs), "version", "versions") + ")");
    var classes = part(st.classes);
    Object.keys(classes).sort().forEach(function (c) {
      line(kv, CLASS_NAMES[c] || c, bytes(num(classes[c])));
    });
    line(kv, "Measured", when(u.at) + (sp ? "; named and not named as of " + when(sp.at) : ""));
    box.appendChild(kv);

    var daysObj = part(u.days);
    var dates = lastDates(u.date);
    var max = 0;
    dates.forEach(function (d) { max = Math.max(max, num(part(daysObj[d]).bytes)); });
    var total = 0;
    var list = el("ul", "bk-vols");
    list.setAttribute("aria-label", "Bytes stored in S3 a day, newest first");
    dates.forEach(function (d) {
      var row = part(daysObj[d]), b = num(row.bytes);
      total += b;
      var li = el("li", "bk-vol" + (max > 0 && b === max ? " bk-vol-max" : ""));
      li.dataset.date = d;
      li.title = d + (d === u.date ? " (so far)" : "") + ": " + bytes(b) + " in "
        + count(num(row.blobs), "blob", "blobs");
      li.appendChild(el("span", "bk-vol-date", d.slice(5) + (d === u.date ? " now" : "")));
      var track = el("span", "bk-vol-track");
      var bar = el("span", "bk-vol-bar");
      bar.style.width = (max > 0 ? Math.max(b > 0 ? 1 : 0, Math.round(1000 * b / max) / 10) : 0) + "%";
      track.appendChild(bar);
      li.appendChild(track);
      li.appendChild(el("span", "bk-vol-bytes", bytes(b)));
      list.appendChild(li);
    });
    box.appendChild(el("p", "stats", "Stored the last " + VOLUME_DAYS + " days: " + bytes(total)
      + (max > 0 ? "; the most in a day " + bytes(max) : "") + "."));
    box.appendChild(list);
  }

  // ---------- 3.386: a day's totals by root ----------

  async function loadRoots(date) {
    var box = $("bk-roots");
    box.textContent = "";
    $("bk-roots-stats").textContent = "";
    box.appendChild(el("p", "empty", "Loading…"));
    var mine = ++seq.roots;
    try {
      var data = await api("GET", "/metrics/fleet/snapshot-summary?" + q({ rover: rover, date: date }));
      if (mine !== seq.roots) return;
      renderRoots(data);
    } catch (e) {
      if (mine !== seq.roots) return;
      box.textContent = "";
      box.appendChild(el("p", "empty", "Could not read the totals: " + e.message));
    }
  }

  function signed(n) { return (n < 0 ? "-" : "+") + bytes(Math.abs(n)); }

  function change(r) {
    if (r.added == null) return null;
    return r.added + " added, " + r.changed + " changed, " + r.removed + " removed, "
      + signed(num(r.bytes) - num(r.bytes_before));
  }

  function rootRow(r, name, cls) {
    var li = el("li", "bk-root" + (cls ? " " + cls : ""));
    li.dataset.root = name;
    li.appendChild(el("span", "bk-root-name", name));
    li.appendChild(el("span", "bk-root-meta", count(r.files, "file", "files") + ", " + bytes(r.bytes)
      + (r.archived ? ", " + r.archived + " archived" : "")));
    var c = change(r);
    if (c) li.appendChild(el("span", "bk-root-change", c));
    return li;
  }

  function renderRoots(data) {
    var box = $("bk-roots");
    box.textContent = "";
    var prev = data.previous;
    $("bk-roots-stats").textContent = prev
      ? (data.previous_error ? "The day before (" + prev.date + ") could not be read: " + data.previous_error
                             : "Change against " + prev.date + ", the kept day before.")
      : "The first kept day: nothing to compare.";
    var roots = Array.isArray(data.roots) ? data.roots : [];
    if (!roots.length) { box.appendChild(el("p", "empty", "No files that day.")); return; }
    var list = el("ul", "bk-roots");
    roots.forEach(function (r) { list.appendChild(rootRow(r, String(r.root))); });
    if (roots.length > 1) list.appendChild(rootRow(part(data.total), "all", "bk-root-total"));
    box.appendChild(list);
  }

  // ---------- a day: its restore command and its files ----------

  function pickDay(s) {
    day = s;
    renderDays();
    $("bk-day-panel").hidden = false;
    $("bk-day-title").textContent = rover + ", " + s.date;
    $("bk-forget-status").textContent = "";
    renderCommand();
    loadRoots(s.date);
    loadFiles(true);
  }

  // A path the shell takes as it is, or the path in single quotes. A leading
  // `~/` stays outside the quotes so the shell still expands it.
  function shellArg(v) {
    v = String(v);
    if (/^[A-Za-z0-9_.\/@%+=:,-]+$/.test(v)) return v;
    if (/^~\/[A-Za-z0-9_.\/@%+=:,-]*$/.test(v)) return v;
    if (v.indexOf("~/") === 0) return "~/" + shellArg(v.slice(2));
    return "'" + v.replace(/'/g, "'\\''") + "'";
  }

  function command() {
    if (!day) return "";
    var to = $("bk-opt-to").value.trim();
    var cmd = (to ? "" : "sudo ") + "python3 -m tools.jetson.restore --snapshot " + shellArg(day.date);
    // A directory starting with - is given as ./-..., never read as an option (review of L).
    if (to) cmd += " --to " + shellArg(to.charAt(0) === "-" ? "./" + to : to);
    if ($("bk-opt-archived").checked) cmd += " --archived";
    if ($("bk-opt-other").checked) cmd += " --admin --rover " + shellArg(rover);
    return cmd;
  }

  function renderCommand() { $("bk-cmd").textContent = command(); }
  ["bk-opt-archived", "bk-opt-other"].forEach(function (id) { $(id).onchange = renderCommand; });
  $("bk-opt-to").oninput = renderCommand;

  function copyText(text, button) {
    function done(ok) {
      var was = button.textContent;
      button.textContent = ok ? "Copied" : "Select and copy";
      setTimeout(function () { button.textContent = was; }, 1500);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
    } else {
      done(false);
    }
  }
  $("bk-copy").onclick = function () { copyText($("bk-cmd").textContent, this); };

  async function loadFiles(fresh) {
    if (!day) return;
    var mine = ++seq.files;
    // More sends the filter that made the list, never one typed since
    // (review of L); a fresh read takes the filter on screen.
    if (fresh) files = { offset: 0, next: null, sha: null, prefix: $("bk-prefix").value,
                         archived: $("bk-archived-only").checked };
    var box = $("bk-files");
    var at = fresh ? 0 : files.next;
    if (fresh) { box.textContent = ""; box.appendChild(el("p", "empty", "Loading…")); }
    $("bk-more").hidden = true;
    var params = { rover: rover, date: day.date, prefix: files.prefix,
                   archived: files.archived ? "true" : "", offset: at, limit: PAGE };
    try {
      var data = await api("GET", "/metrics/fleet/snapshot-files?" + q(params));
      if (mine !== seq.files) return;
      if (!fresh && files.sha && data.manifest_sha256 !== files.sha) {
        // A forget rewrote the day between two pages: start again.
        $("bk-files-stats").textContent = "The day changed while it was read. Reading it again.";
        return loadFiles(true);
      }
      if (fresh) box.textContent = "";
      files.sha = data.manifest_sha256;
      files.next = data.next;
      var list = box.querySelector("ul.bk-files");
      if (!list) { list = el("ul", "bk-files"); box.appendChild(list); }
      data.entries.forEach(function (f) { list.appendChild(fileRow(f)); });
      var shown = list.children.length;
      $("bk-files-stats").textContent = (shown ? shown + " shown" : "None match")
        + " of " + count(data.files, "file", "files") + " that day"
        + (data.archived ? ", " + data.archived + " archived" : "") + ".";
      $("bk-more").hidden = data.next == null;
    } catch (e) {
      if (mine !== seq.files) return;
      if (fresh || !files.sha) {
        files.sha = null;              // nothing drawn: the next filter change reads again
        box.textContent = "";
        box.appendChild(el("p", "empty", "Could not read the files: " + e.message));
      } else {                         // a More page failed: keep the pages read, offer More again
        $("bk-files-stats").textContent = "Could not read more: " + e.message;
        $("bk-more").hidden = files.next == null;
      }
    }
  }

  function fileRow(f) {
    var li = el("li", "bk-file" + (f.archived ? " bk-archived" : ""));
    var b = el("button", "bk-file-path", f.path);
    b.type = "button";
    b.title = "Put this path in Forget";
    b.onclick = function () { $("bk-forget-path").value = f.path; };
    li.appendChild(b);
    var mode = "0" + (f.mode & 4095).toString(8);
    var md = new Date(Math.floor(f.mtime_ns / 1e6));
    var mt = isFinite(md.getTime()) ? md.toISOString().slice(0, 10) : "?";
    li.appendChild(el("span", "bk-file-meta", bytes(f.size) + ", " + mt + ", " + mode
      + (f.archived ? ", archived" : "")));
    return li;
  }

  $("bk-more").onclick = function () { loadFiles(false); };
  var prefixTimer = null;
  $("bk-prefix").addEventListener("input", function () {
    seq.files++;                   // a page still out answers for the old filter: dropped
    $("bk-more").hidden = true;
    clearTimeout(prefixTimer);
    prefixTimer = setTimeout(function () {
      // Back to the filter on screen, with its list drawn: keep the pages
      // read. A list still loading (no hash yet) is read again (reviews of L).
      if ($("bk-prefix").value === files.prefix && files.sha) {
        $("bk-more").hidden = files.next == null;
        return;
      }
      loadFiles(true);
    }, 300);
  });
  $("bk-archived-only").onchange = function () { loadFiles(true); };

  // ---------- typed confirmations ----------

  var typed = $("bk-typed");
  var typedPending = null;

  function typedAnswer(yes) {
    var p = typedPending;
    typedPending = null;
    $("bk-typed-input").value = "";
    if (typed.open) typed.close();
    if (p) p(yes);
  }

  // Resolves true only when `words` were typed exactly and Confirm pressed.
  function askTyped(title, lines, words, okLabel) {
    if (typedPending) { var older = typedPending; typedPending = null; older(false); }
    $("bk-typed-title").textContent = title;
    var body = $("bk-typed-body");
    body.textContent = "";
    lines.forEach(function (l) { body.appendChild(el("p", null, l)); });
    $("bk-typed-label").textContent = "Type " + words + " to confirm";
    var input = $("bk-typed-input"), ok = $("bk-typed-ok");
    input.value = "";
    ok.disabled = true;
    ok.textContent = okLabel || "Confirm";
    input.oninput = function () { ok.disabled = input.value !== words; };
    ok.onclick = function () { if (input.value === words) typedAnswer(true); };
    input.onkeydown = function (e) {
      if (e.key === "Enter" && input.value === words) { e.preventDefault(); typedAnswer(true); }
    };
    return new Promise(function (resolve) {
      typedPending = resolve;
      if (!typed.open) typed.showModal();
      input.focus();
    });
  }
  $("bk-typed-cancel").onclick = function () { typedAnswer(false); };
  typed.addEventListener("cancel", function (e) { e.preventDefault(); typedAnswer(false); });

  // ---------- enrol and revoke ----------

  var tokenDialog = $("bk-token");
  function forgetToken() {
    $("bk-token-value").textContent = "";
    if (tokenDialog.open) tokenDialog.close();
  }
  $("bk-token-done").onclick = forgetToken;
  tokenDialog.addEventListener("cancel", function (e) { e.preventDefault(); forgetToken(); });
  $("bk-token-copy").onclick = function () { copyText($("bk-token-value").textContent, this); };

  $("bk-enrol-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var id = $("bk-enrol-rover").value.trim();
    if (!ROVER_RE.test(id) || RESERVED.indexOf(id) >= 0) {
      showError("A rover id is 1 to 32 of a-z, 0-9 and -, starting with a letter or digit, "
        + "and not tokens or rovers.");
      return;
    }
    showError("");
    var r = rowOf(id);
    // Confirm unless the list read this rover as holding no token: an
    // unread row, or a rover missing from a cut list, may hold a live one
    // (review of L).
    var known = r ? (r.active === false && !recordUnread(r)) : !(fleet && fleet.truncated);
    if (!known) {
      var yes = await askTyped(r ? "Enrol " + id + " again" : "Enrol " + id, [
        !r ? "The rover list was cut before it reached " + id + ", so it may be enrolled with a live token."
          : r.active && warnings["enrol:" + id] ? id + " lists as active, but its last enrol may have run "
            + "unseen: its token may be one nobody holds."
          : r.active ? id + " is enrolled and backing up with a token."
          : "The list could not read " + id + ", so it may hold a live token.",
        "A new enrol revokes that token: the board holding it stops backing up until it gets the new one.",
      ], id, r ? "Enrol again" : "Enrol");
      if (!yes) return;
    }
    var btn = $("bk-enrol");
    btn.disabled = true;
    try {
      var data = await api("POST", "/metrics/fleet/enrol", { rover: id });
      if (typeof data.token !== "string" || !data.token) {
        var bad = new Error("the answer held no token");
        bad.unknown = true;
        throw bad;
      }
      tokenSettled(id);
      try {
        $("bk-token-title").textContent = "The new token for " + data.rover;
        $("bk-token-value").textContent = data.token;
        if (!tokenDialog.open) tokenDialog.showModal();
      } catch (shown) {
        $("bk-token-value").textContent = "";   // never left in a closed dialog
        warn("enrol:" + id, "The enrol of " + id + " ran, but its token could not be shown. "
          + "Enrol " + id + " again to get a token.");
      }
      data = null;
      $("bk-enrol-rover").value = "";
      loadFleet();
    } catch (err) {
      if (err.unknown) {
        warn("enrol:" + id, "The enrol of " + id + " may have run (" + err.message + "). If it did, any token "
          + id + " had is revoked and the new one was never shown. Enrol " + id + " again to get a token.");
      } else {
        showError("Could not enrol " + id + ": " + err.message);
      }
    } finally {
      btn.disabled = false;
    }
  });

  $("bk-revoke").onclick = async function () {
    var id = rover;
    if (!id) return;
    var yes = await askTyped("Revoke " + id, [
      "The board holding " + id + "'s token stops backing up at its next call.",
      "Its backups are kept. Enrol it again to give it a new token.",
    ], id, "Revoke");
    if (!yes || id !== rover) return;
    try {
      await api("POST", "/metrics/fleet/revoke", { rover: id });
      tokenSettled(id);
      await loadFleet();
    } catch (err) {
      if (err.unknown) warn("revoke:" + id, "The revoke of " + id + " may have run (" + err.message
        + "). Refresh to see.");
      else showError("Could not revoke " + id + ": " + err.message);
    }
  };

  // ---------- forget ----------

  $("bk-forget-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var id = rover, path = $("bk-forget-path").value.trim();
    if (!id || !path) { setStatus("bk-forget-status", "Name a path to forget.", "err"); return; }
    var btn = $("bk-forget");
    btn.disabled = true;
    try {
      setStatus("bk-forget-status", "Counting what " + path + " names…", "busy");
      var dry = await api("POST", "/metrics/fleet/forget", { rover: id, paths: [path], dry_run: true });
      if (!dry.files) {
        setStatus("bk-forget-status", "Nothing to forget: no snapshot of " + id + " names " + path + ".", "");
        return;
      }
      var words = id + " " + path;
      var yes = await askTyped("Forget " + path, [
        "From every snapshot of " + id + ": " + count(dry.files, "file", "files") + ", "
          + bytes(dry.bytes) + ", named in " + count(dry.snapshots, "kept snapshot", "kept snapshots")
          + (dry.older ? " and " + count(dry.older, "older version", "older versions") : "") + ".",
        "Blobs no other snapshot uses are freed. This cannot be undone.",
      ], words, "Forget");
      if (!yes) { setStatus("bk-forget-status", "Nothing forgotten.", ""); return; }
      setStatus("bk-forget-status", "Forgetting…", "busy");
      var out = await api("POST", "/metrics/fleet/forget", { rover: id, paths: [path], dry_run: false });
      warn(forgetKey(id, path));
      var said = "Forgot " + count(out.files, "file", "files") + " under " + path + "."
        + (out.pending ? " The rest finishes at the next scheduled pass." : "");
      if (id === rover) {
        var keep = day && day.date;
        await pickRover(id);
        var again = id === rover && keep && days && (days.snapshots || []).find(function (s) {
          return s.date === keep; });
        if (again) pickDay(again);
      }
      setStatus("bk-forget-status", said, "ok");
    } catch (err) {
      // The service's own 503s that come before anything is stored.
      if (err.unknown && !(err.status === 503 && /nothing was stored|needs the S3 walk store/.test(err.message))) {
        var unsure = "The forget of " + path + " from " + id + " may have run, or may still be running ("
          + err.message + "). Pick the day again in a minute to see.";
        warn(forgetKey(id, path), unsure);
        setStatus("bk-forget-status", unsure, "err");
      } else {
        setStatus("bk-forget-status", "Could not forget " + path + ": " + sentence(err.message), "err");
      }
    } finally {
      btn.disabled = false;
    }
  });
})();
