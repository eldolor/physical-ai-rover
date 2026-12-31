// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/net.js -- 3.399.AD: a Stop must not wait in the browser behind this
// page's own requests. Over HTTP/1.1 the browser keeps 6 connections to one address,
// and the seventh request waits for one of them. createNet() sends every request
// to the robot server and the autopilot, counts what is open, and makes room for a
// Stop among the reads. 3.399.AE: it leaves one place free of reads, for a held press's
// post. createTaps() is the cap on a person's own taps. No page in
// it: app.js says what a Stop is, and what the page says of a tap that was not sent.

// The most taps open to one robot. A choice by measurement: six quick taps of 15
// degrees all run with it (docs/plans/ros-alignment/3.399-twin-ux.md, "How N is measured").
export const TAPS_OPEN = 2;
// With more than this many open to its address, a Stop makes room: it is then the
// fifth of the browser's 6 places at the most, and /mission/stop the sixth.
export const STOP_ROOM = 4;
// A tap makes the same room if every one of the 6 places is taken. Behind slow reads it
// would wait there, and a Stop would free both at once: the tap could come second.
export const TAP_ROOM = 5;
// A read that was dropped is asked again once the Stop is answered, or after this
// long, and at most so many at a time. One that has no answer for as long again
// makes way for the next.
const READ_AGAIN_MS = 1000;
const READS_AGAIN = 2;
// 3.399.AE: a read goes to the browser only while fewer than this many requests are open
// to its address. Else it waits here, so the sixth place is free for a held press's post.
export const PLACES_FOR_READS = 5;
// If none could go for this long though one waited, requests that never end hold the
// places: the reads go anyway until fewer are open. Reads of 3 s end one by one before it.
const READS_STUCK_MS = 5000;
// A limit of its caller's stands still while a read waits here, but not for longer.
const LIMIT_STANDS_MS = 1000;

// `send(url, opts, how)` is fetch(). `how.room`: with more than so many requests open
// to that address, its reads are dropped, once this one has been handed over. `how.keep`:
// a read that is never dropped and never waits. `how.beside`: a read that goes though the places
// for reads are taken. `how.first`: one that waits before all others. `how.early`: after those, before the rest.
// None goes ahead of a Stop's hold.
// `how.waits(yes)`: this read waits here, or no longer does, so that a limit of its caller's can stand still
// and start anew. It says false after LIMIT_STANDS_MS at the latest, and again as the read goes.
// `fault(e)`: a fault in the counting. It cannot lose a request: one that is not a
// read is handed over first, as it is.
//
// A read answers with `ok`, `status` and `headers` as soon as they are in, and with
// `json()`, `text()` and `blob()`. If it is dropped, its caller waits on, and gets the
// answer to its second asking. The caller's own signal ends it for good.
export function createNet(fetcher, here, fault) {
  const at = new Map();              // address -> { open, waiting, again, hold, stuck, stuckTimer }
  let drops = 0;                     // the times that reads were dropped
  function origin(url) { return new URL(url, here()).origin; }
  function address(url) {
    const key = origin(url);
    if (!at.has(key)) {
      at.set(key, { open: new Set(), waiting: [], again: new Set(), hold: null, stuck: false, stuckTimer: null });
    }
    return at.get(key);
  }
  function opened(o, one) {
    o.open.add(one);
  }
  function closed(o, one) {
    o.open.delete(one);
    o.again.delete(one);
    if (o.open.size < PLACES_FOR_READS) o.stuck = false;
    askWaiting(o);
  }
  function safely(what) {
    try { what(); } catch (e) { fault(e); }
  }

  // ---- the room for a Stop ----
  // Each by itself: a fault at one read leaves the others dropped.
  function dropReads(o) {
    Array.from(o.open).forEach(function (one) {
      if (one.drop) safely(one.drop);
    });
  }
  // `until`: the request that the room is for. Over once every such request is answered,
  // or after READ_AGAIN_MS without a new one: a drive post that makes room just after a
  // Stop, and is answered first, does not end the Stop's (3.399.AE).
  function hold(o, until) {
    if (!o.hold) o.hold = { timer: null, left: new Set() };
    const mine = o.hold;
    const over = function () {
      if (o.hold !== mine) return;
      clearTimeout(mine.timer);
      o.hold = null;
      askWaiting(o);
    };
    clearTimeout(mine.timer);
    mine.timer = setTimeout(over, READ_AGAIN_MS);
    if (!until) return;
    mine.left.add(until);
    const answered = function () { mine.left.delete(until); if (!mine.left.size) over(); };
    until.then(answered, answered);
  }

  // ---- the reads that wait here: dropped ones, and those with no place (3.399.AE) ----
  function mayGo(o, one) {
    if (one.beside) return true;
    if (o.open.size >= PLACES_FOR_READS && !o.stuck) return false;
    return !one.dropped || o.again.size < READS_AGAIN;
  }
  // First come, first served. Nothing goes while the room for a Stop is held.
  function askWaiting(o) {
    while (!o.hold) {
      const i = o.waiting.findIndex(function (one) { return mayGo(o, one); });
      if (i < 0) break;
      const one = o.waiting.splice(i, 1)[0];
      // One that goes past the others is no sign that a place was free.
      if (!one.beside) notStuck(o);
      if (one.dropped) {
        o.again.add(one);
        clearTimeout(one.late);        // that of an asking before this one
        one.late = setTimeout(function () { if (o.again.delete(one)) askWaiting(o); }, READ_AGAIN_MS);
      }
      goesOn(one);
      one.ask();
    }
    watchForStuck(o);
  }
  function notStuck(o) {
    clearTimeout(o.stuckTimer);
    o.stuckTimer = null;
  }
  // The time runs on when the read that waited is given up: /health is, after 4 s.
  function watchForStuck(o) {
    if (o.open.size < PLACES_FOR_READS) { notStuck(o); return; }
    if (o.stuckTimer || o.stuck || !o.waiting.length) return;
    o.stuckTimer = setTimeout(function () {
      o.stuckTimer = null;
      o.stuck = true;
      askWaiting(o);
    }, READS_STUCK_MS);
  }
  function wait(o, one) {
    const turn = function (r) { return r.first || r.beside ? 0 : r.early ? 1 : 2; };
    const i = o.waiting.findIndex(function (r) { return turn(r) > turn(one); });
    o.waiting.splice(i < 0 ? o.waiting.length : i, 0, one);
  }
  // The caller's limit: it stands still from here, and starts anew.
  function standsStill(one) {
    if (!one.says) return;
    clearTimeout(one.lapse);
    one.stood = true;
    one.lapse = setTimeout(function () { one.lapse = null; one.says(false); }, LIMIT_STANDS_MS);
    one.says(true);
  }
  // It went: the limit is the robot's from here, whole, even if it ran in the list.
  function goesOn(one) {
    if (!one.says || !one.stood) return;
    clearTimeout(one.lapse);
    one.lapse = null;
    one.stood = false;
    one.says(false);
  }
  function makeRoom(url, most, until, but) {
    safely(function () {
      const o = address(url);
      if (o.open.size - (but && o.open.has(but) ? 1 : 0) <= most) return;
      drops++;
      hold(o, until);
      dropReads(o);
    });
  }

  // ---- what is sent ----
  function post(url, opts, how) {
    const out = fetcher(url, opts);
    safely(function () {
      const o = address(url), one = {};
      opened(o, one);
      const over = function () { closed(o, one); };
      // Open until its body is in, or its caller ends it. The copy is ours, and the
      // caller reads its own.
      out.then(function (res) { return res.clone().arrayBuffer(); }).then(over, over);
      if (opts.signal) opts.signal.addEventListener("abort", over);
      if (how && typeof how.room === "number") makeRoom(url, how.room, out, one);
    });
    return out;
  }

  function read(url, opts, how) {
    const o = address(url), asked = Object.assign({}, opts), signal = asked.signal;
    let head = null, ctl = null, waits = true, over = false;
    let gotHead, noHead, gotBody, noBody;
    const answer = new Promise(function (y, n) { gotHead = y; noHead = n; });
    const body = new Promise(function (y, n) { gotBody = y; noBody = n; });
    body.catch(function () {});        // a caller may want the status alone
    const one = { says: how && how.waits, beside: !!(how && how.beside), first: !!(how && how.first), early: !!(how && how.early) };
    // A fault in the counting must not cost the read either.
    function end() {
      if (over) return;
      over = true;
      if (signal) signal.removeEventListener("abort", given);
      safely(function () { closed(o, one); });
    }
    function failed(e) { end(); noHead(e); noBody(e); }        // the first of each counts
    // Given up by its caller. One that is out is told as the browser tells it, and that
    // may be never (an iPhone, 3.232.B). It counts no longer all the same.
    function given() {
      if (!waits) { ctl.abort(signal.reason); end(); return; }      // in this order: the next one takes its place
      const i = o.waiting.indexOf(one);
      if (i >= 0) o.waiting.splice(i, 1);
      clearTimeout(one.lapse);
      failed(signal.reason);
    }
    one.ask = function () {
      const mine = ctl = new AbortController();
      const stale = function () { return mine !== ctl || waits; };
      waits = false;
      safely(function () { opened(o, one); });
      if (signal && signal.aborted) mine.abort(signal.reason);
      // A fetch() that throws ends the read as one that fails: it may be asked from a timer.
      new Promise(function (yes) {
        yes(fetcher(url, Object.assign({}, asked, { signal: mine.signal })));
      }).then(function (res) {
        if (stale()) return null;
        if (head && head.status !== res.status) throw new TypeError("the answer changed as it was asked again");
        if (!head) {
          head = { ok: res.ok, status: res.status, headers: res.headers,
                   json: function () { return body.then(function (r) { return r.json(); }); },
                   text: function () { return body.then(function (r) { return r.text(); }); },
                   blob: function () { return body.then(function (r) { return r.blob(); }); } };
          gotHead(head);
        }
        return res.arrayBuffer().then(function (bytes) {
          if (stale()) return;
          end();
          gotBody(new Response(bytes, { headers: res.headers }));
        });
      }).catch(function (e) { if (!stale()) failed(e); });
    };
    if (!(how && how.keep)) {
      one.drop = function () {
        waits = true;
        closed(o, one);
        one.dropped = true;
        // Every place for reads is free after this, so it needs none beside them. A press
        // may be held by now, whose post would drop it again.
        if (one.beside) { one.beside = false; one.first = true; }
        wait(o, one);
        ctl.abort();
        standsStill(one);
      };
    }
    if (signal) signal.addEventListener("abort", given);
    // Its caller gave it up already: it must not wait for a place.
    if ((how && how.keep) || (signal && signal.aborted)) { one.ask(); return answer; }
    safely(function () {
      wait(o, one);
      askWaiting(o);
      if (waits) standsStill(one);
    });
    // Not in the list and not asked: a fault in the counting must not cost the read.
    if (waits && o.waiting.indexOf(one) < 0) one.ask();
    return answer;
  }

  return {
    send: function (url, opts, how) {
      if (opts && opts.method && opts.method !== "GET") return post(url, opts, how);
      return read(url, opts, how);
    },
    makeRoom: makeRoom,
    drops: function () { return drops; },
    // [open, reads that wait]: for a test.
    open: function () {
      let open = 0, waiting = 0;
      at.forEach(function (o) { open += o.open.size; waiting += o.waiting.length; });
      return [open, waiting];
    },
  };
}

// The taps open to each robot, by its address, as the browser's places are. take()
// gives a place, or null: the tap is not sent, ever. `done()` once it is answered or
// has failed.
export function createTaps(most) {
  const at = new Map();              // address -> how many
  return {
    most: most,
    take: function (url) {
      const n = at.get(url) || 0;
      if (n >= most) return null;
      at.set(url, n + 1);
      let held = true;
      return { done: function () {
        if (held) at.set(url, at.get(url) - 1);
        held = false;
      } };
    },
  };
}
