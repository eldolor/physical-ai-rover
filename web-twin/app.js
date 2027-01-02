// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/app.js -- the digital twin's whole client.
//
// Extracted verbatim from index.html, where it lived as one inline <script>
// since the twin was first written. It is served as its own asset by
// robot/server.py (GET /app.js), which means a public path, which means
// cloudformation/twin.yaml's ListenerRule had to learn about it -- the twin's
// rules match an EXACT path set (see that file), so a new asset is a
// deployment change, not just a file move. That coupling is the reason this
// stayed inline as long as it did.
//
// Served with Cache-Control: no-cache rather than a hashed filename: the
// browser revalidates against the ETag FileResponse already sends and gets a
// 304 when unchanged, so a redeploy can never leave a stale script running
// against fresh HTML. A content-hashed URL would be faster by one
// conditional request and would need HTML templating to emit; this page is
// one file served to one household.
//
// The entry module since 3.132 Stage 2B (index.html loads it with
// type="module"). Code moves out into web-twin/js/, one behaviour-identical
// move at a time; the rule a move follows is in
// docs/plans/ros-alignment/3.132-ux-redesign.md, Stage 2B. In short: a
// module's top level only declares (or, amendment 10, computes on its own
// values, as qr.js fills its tables), every statement that does something
// stays here in its original order, and no module imports this file. The
// IIFE and its indentation stay, so the move is small to review; the
// imports above it are visible inside it, and this file exports nothing.

import { qrEncode, qrRenderToCanvas } from "./js/qr.js";
import { ICON, applyStaticIcons } from "./js/icons.js";
import { PREF, prefGet, prefSet } from "./js/prefs.js";
import { escapeHtml, setEmptyState, clearEmptyState, LOG_EMPTY, showToast, setButtonBusy, TOAST_LONG_MS } from "./js/ui.js";
import { DEBUG_LOG_KEY, pushDebugLog, addressKind, scrubSecrets } from "./js/debuglog.js";
import { renderTargetHistory, saveTargetToHistory } from "./js/history.js";
import { state } from "./js/state.js";
import { redrawVoicedStatus, setVoicedConnStatus, setConnStatus } from "./js/connstatus.js";
import { createFindReader, renderFindReading } from "./js/request.js";
import { createLastSeen, lastSeenView } from "./js/last_seen.js";
import { debriefView, curveSvg } from "./js/debrief.js";
import { boardHealthView } from "./js/board_health.js";
import { createReading, readingView } from "./js/reading.js";
import { createPresses, createClock } from "./js/press.js";
import { createNet, createTaps, STOP_ROOM, TAP_ROOM, TAPS_OPEN } from "./js/net.js";

(function () {
  "use strict";

  // ---------- tester error capture ----------
  // Registered first, before any other statement in this file, so that a
  // failure during init is recorded too. These listeners used to sit near
  // the end, which meant an exception thrown on the way there was captured
  // nowhere -- and an init failure is precisely the kind of "it just looked
  // broken" report this buffer exists to explain. "Copy debug info" in
  // Settings reads it back.
  window.addEventListener("error", function (e) {
    pushDebugLog({
      type: "error",
      message: e.message,
      source: e.filename + ":" + e.lineno + ":" + e.colno,
      stack: e.error && e.error.stack,
    });
  });
  window.addEventListener("unhandledrejection", function (e) {
    const reason = e.reason;
    pushDebugLog({
      type: "unhandledrejection",
      message: String((reason && reason.message) || reason),
      stack: reason && reason.stack,
    });
  });

  // 3.132 Stage 2A: the page's words, in two voices (web-twin/strings.js,
  // loaded first). t(key, vars) answers in the operator voice, or Engineer
  // mode's (today's wording) while that switch is on.
  // After the error capture, and with a stand-in: a strings.js that failed
  // to load (a deploy that missed it, a stale cache) must cost the words,
  // never the page -- the D-pad and STOP have to keep working (review).
  const strings = window.twinStrings || {
    t: function (key) { return key; }, has: function () { return false; },
    engineer: function () { return document.body.classList.contains("debug-readouts"); },
    plain: function (text) { return text; },
  };
  if (!window.twinStrings) {
    pushDebugLog({type: "error", message: "strings.js did not load; the page shows its keys"});
  }
  const t = strings.t;
  const engineerMode = strings.engineer;
  // 3.399.B: a server's or the browser's own words, plain for a person.
  const plain = strings.plain;
  // A verb in words: "turn left" for a person, LEFT in Engineer mode.
  function actionWords(action) {
    return strings.has("action." + action) ? t("action." + action) : action;
  }
  // An outcome the page has no end-state sentence for (running, failed...):
  // the raw id in Engineer mode, as before, and a plain state otherwise.
  const OUTCOME_KEYS = {
    idle: "state.idle", running: "state.running", arrived_unconfirmed: "state.arrivedUnconfirmed",
    room_reached: "state.roomReached", failed: "state.failed", blocked: "state.blocked",
  };
  // Who drives, for a person: "the autopilot", not `brain`. Engineer mode
  // keeps the arbitration's own names.
  const DRIVER_KEYS = {
    brain: "driver.brain", "twin-dpad": "driver.dpad", "twin-local-brain": "driver.localBrain",
    ros: "driver.ros", "teleop-operator": "driver.operator",
  };
  function driverWords(driver) {
    if (engineerMode()) return driver;
    return DRIVER_KEYS[driver] ? t(DRIVER_KEYS[driver]) : t("driver.someone");
  }
  function outcomeWords(outcome) {
    if (engineerMode()) return outcome;
    return OUTCOME_KEYS[outcome] ? t(OUTCOME_KEYS[outcome]) : t("state.other");
  }

  // Called here rather than at the end of this file. Everything below is
  // wiring that assumes a fully parsed document -- 26 top-level
  // getElementById().onclick assignments among it -- and a single one of
  // those throwing (a truncated response, an element that moved) used to
  // abort the whole init before the icons were ever drawn, leaving every
  // data-icon span blank. The tab bar is the most visible casualty, and it
  // comes back on reload, which makes it look intermittent rather than
  // structural. This script tag is at the end of <body>, so the elements
  // it fills already exist.
  applyStaticIcons();

  // ---------- robot/server.py client -- the twin's "brain" side of the ----------
  // ---------- MacBook<->Pi split, talking to the robot over HTTP just  ----------
  // ---------- like brain/agent.py's MissionAgent talks to RobotInterface ----------

  // ngrok's free tier answers a request carrying a browser User-Agent with
  // an HTML interstitial instead of proxying it -- so every fetch() from
  // this page to a tunnelled robot or brain comes back as a page, and
  // res.json() throws on markup rather than saying what happened. The
  // documented escape is this header, with any value.
  //
  // Added ONLY for ngrok hosts, on purpose. It is a custom header, so it
  // forces a CORS preflight on requests that would otherwise be simple --
  // and one of those is the /health poll behind the watchdog readout,
  // twice a second. Both servers answer the preflight with
  // access-control-max-age: 600, so the cost on a tunnel is one extra
  // round trip per ten minutes; on a LAN or localhost there is no cost at
  // all because the header is never added.
  //
  // This is a workaround for someone else's free tier, not a protocol.
  // A tunnel with its own domain (a paid plan, Cloudflare, Tailscale) or
  // B5's brain-on-the-Pi needs none of it, and nothing breaks if the
  // header goes out to a host that has never heard of it.
  const NGROK_HOST = /(^|\.)ngrok(-free)?\.(app|dev|io)$/i;

  function tunnelHeaders(url, headers) {
    try {
      if (NGROK_HOST.test(new URL(url, location.href).hostname)) {
        headers["ngrok-skip-browser-warning"] = "1";
      }
    } catch (e) { /* a URL we cannot parse is not an ngrok URL */ }
    return headers;
  }

  function authHeaders(extra) {
    const headers = Object.assign({}, extra);
    if (state.serverSecret) headers["x-app-secret"] = state.serverSecret;
    return tunnelHeaders(state.serverUrl, headers);
  }
  // A server that answered is a different problem from a server that
  // could not be reached, and only the caller knows how to say so. The
  // status is carried on the Error because both helpers otherwise reduce
  // every failure to a message string -- which is how a precise 503 ("no
  // new frame -- is the phone still capturing?") ended up presented as
  // "check the server is running, on the same network, and that CORS
  // permits this origin", three things that were all true at the time.
  // FastAPI's `detail` as text: a 422's is a list, which once read
  // "[object Object]" (3.64). Every error path in this page goes through it.
  function errorDetail(data) {
    if (!data || data.detail == null) return "";
    return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
  }

  function apiError(res, detail) {
    const err = new Error(detail || ("HTTP " + res.status));
    err.status = res.status;
    return err;
  }

  // 3.399.AD: every request to the robot server and to the autopilot goes through
  // `net` (js/net.js), so that a Stop never waits in the browser behind this page's own.
  const net = createNet(function (url, opts) { return window.fetch(url, opts); },
                        function () { return location.href; },
                        function (e) { console.error("3.399.AD: the count of open requests", e); });
  // Its count, for a test to ask for. The page never shows it.
  document.addEventListener("picar:open-requests", function (e) { e.detail.open = net.open(); });
  // The person's taps open to each robot: at most TAPS_OPEN. One over that is not sent.
  const taps = createTaps(TAPS_OPEN);
  const FOR_STOP = { room: STOP_ROOM };
  // What a tap, a held look's step or a held press (3.399.AE) sends.
  const FOR_TAP = { room: TAP_ROOM };
  const ROOM_FOR = { "/stop": FOR_STOP, "/action": FOR_TAP, "/world/goal": FOR_TAP, "/wheels": FOR_TAP };

  // 3.399.AB: the requests that a Stop's handler means to send, and those that
  // fetch() has taken. landOn() compares them.
  let stopsMeant = 0, stopsHanded = 0;
  async function apiPost(path, body, extraHeaders, signal) {
    const out = net.send(state.serverUrl + path, {
      method: "POST",
      headers: authHeaders(Object.assign({ "Content-Type": "application/json" },
                                         extraHeaders || {})),
      body: JSON.stringify(body || {}),
      signal: signal,
    }, ROOM_FOR[path]);
    if (path === "/stop") stopsHanded++;
    const res = await out;
    if (!res.ok) throw apiError(res, errorDetail(await res.json().catch(() => ({}))));
    return res.json();
  }

  // ---------- 3.399.R: which Stops a Start has seen ----------
  // The robot server counts each tap on a Stop and names the run it counts in:
  // its Stop mark. A Start carries the mark this page held at the tap, and the
  // IDs of this page's own Stops tapped before it. The robot server refuses it
  // if any other Stop was counted since, so a Stop tapped after a Start holds
  // however late that Start arrives.
  //
  // `since`: requests sent up to there went out before this run's mark was
  // taken, so an answer of theirs from another run may be of an older one.
  let stopMark = { url: null, mark: null, since: 0 };
  let markAsks = 0;
  function askMark() { return { url: state.serverUrl, n: ++markAsks }; }
  // `mark`: what the answer carried; absent from a /health, that robot server
  // keeps none (it is older).
  function hearMark(ask, mark, isHealth) {
    if (ask.url !== state.serverUrl) return;
    const have = stopMark.url === ask.url ? stopMark.mark : null;
    const known = !!mark && typeof mark.run === "string" && typeof mark.count === "number";
    if (!known) {
      if (isHealth && have && ask.n > stopMark.since) stopMark = { url: ask.url, mark: null, since: markAsks };
      return;
    }
    if (have && have.run === mark.run) {
      if (mark.count > have.count) have.count = mark.count;
    } else if (!have || ask.n > stopMark.since) {
      stopMark = { url: ask.url, mark: { run: mark.run, count: mark.count }, since: markAsks };
    }
  }
  function hearHealth(ask, health) {
    hearMark(ask, health.stop_mark, true);
    if (ask.url === state.serverUrl) state.robotLatch = health.autonomy_latch || null;
  }
  function presentMark() { return stopMark.url === state.serverUrl ? stopMark.mark : null; }

  // One entry for each tap on a Stop, newest last. A tap is one Stop, whatever
  // requests it sends: a chasing second stop carries the same ID.
  const OWN_STOPS_KEPT = 32;
  const ownStops = [];
  function stopTap() {
    const bytes = crypto.getRandomValues(new Uint8Array(12));
    const tap = { id: Array.from(bytes, function (b) { return ("0" + b.toString(16)).slice(-2); }).join(""),
                  url: state.serverUrl, out: 0, answered: false, error: null };
    // The robot's answer to the tap, once: {} for a stop, { error } if none of its
    // requests got one. Never, while the last of them hangs.
    tap.over = new Promise(function (resolve) { tap.end = resolve; });
    ownStops.push(tap);
    if (ownStops.length > OWN_STOPS_KEPT) ownStops.shift();
    return tap;
  }
  // `search`: the same tap also stops the search at the autopilot.
  async function sendStop(tap, search) {
    const headers = { "x-driver": DRIVER_DPAD, "x-stop-tap": tap.id };
    if (search) headers["x-stop-ends"] = "search";
    const ask = askMark();
    tap.out++;
    try {
      const reply = await apiPost("/stop", {}, headers);
      hearMark(ask, reply.stop_mark, false);
      tap.answered = true;
      tap.end({});
      return reply;
    } catch (e) { tap.error = e; throw e; }
    finally { stopRequestOver(tap); }
  }
  // Lost only once no other request of the same tap can still get through.
  function stopRequestOver(tap) {
    tap.out--;
    if (!tap.out && tap.error) tap.end({ error: tap.error });
  }
  // A tap on a Stop that ends the search at the autopilot: the robot hears it
  // too, and at once, so a Start still on its way cannot run after it. Neither
  // request waits for the other. Also sent with the link marked down, which one
  // failed connect does (review): the Stop may still get through. sayStop() says
  // how it went. Null with no robot address.
  function stopRobotToo(search) {
    if (!state.serverUrl) return null;
    stopsMeant++;
    const tap = stopTap();
    sendStop(tap, search).catch(function () {});
    return tap;
  }
  // How a tap went, for every Stop control: one message about both servers, within
  // 4 s, whatever the link is marked (M97, M101). `tap`: the robot's part (null: it
  // was not asked). `autopilot`: a promise of the other part (null: not asked), of
  // { spoke: its toasts, why } if it failed and said so, { worked: true } if its
  // success is to be said. "So is the robot" is said only once the robot has
  // answered. The words only report: no request is canceled or sent again, and a
  // late answer of the robot replaces "no answer". An autopilot that is silent over a robot that
  // answered, or was not asked, is said too, and one that is silent over a robot
  // that failed is said in the robot's own message. Its late answer is said after it.
  // An autopilot that failed over such a robot, in that time or while the message
  // shows (3.399.U): its words go into the robot's message, and come back if the
  // robot then takes the Stop (M104). Neither once a later tap asked the autopilot
  // again: then its failure is old, and what counts is whether that tap is answered.
  const STOP_SAY_MS = 3000;
  async function sayStop(tap, autopilot) {
    let part = null;
    const heard = autopilot && autopilot.then(function (p) {
      part = p || {};
      if (tap) tap.search.out = false;
    });
    const late = new Promise(function (resolve) { setTimeout(resolve, STOP_SAY_MS); });
    // A later tap that asked the autopilot too says how that went (review). `out`:
    // the autopilot has not answered this one yet.
    if (tap && autopilot) tap.search = { out: true, heard: heard };
    const how = tap && await Promise.race([tap.over, late]);
    const askedAgain = function () {
      return ownStops.slice(ownStops.indexOf(tap) + 1).filter(function (s) { return s.search; });
    };
    const out = function (s) { return s.search.out; };
    const firstAnswer = function (again) {
      return Promise.race(again.map(function (s) { return s.search.heard; }));
    };
    let told = null, failed = how, asked = false;       // asked: "may still be running" was said
    const sayFailed = function () {
      const again = part && part.spoke ? askedAgain() : [];
      const allOut = again.length > 0 && again.every(out);
      const search = !heard || part && part.spoke && !allOut && (asked || again.length) ? null
        : !part || allOut ? "stop.autopilotToo"
        : part.spoke ? "stop.autopilotFailed" : part.worked || asked ? "mission.searchStopped" : null;
      if (told) told.remove();
      const mine = showToast(stopFailedWords(failed, !!autopilot) + (search ? " " + t(search, part) : ""), "err");
      told = mine;
      if (part && part.spoke) standAgain(part.stands);      // 3.399.AA: as long as it shows
      // A later tap's answer ends "may still be running", and is said by that tap. The
      // words change where they stand: an old alarm is not put up anew (review).
      if (allOut) firstAnswer(again).then(function () {
        mine.lastElementChild.textContent = stopFailedWords(failed, true);
      });
    };
    const takeOwnWords = function () { part.spoke.forEach(function (own) { own.remove(); }); };
    if (tap && !(how && !how.error)) {
      if (heard) await Promise.race([heard, late]);
      if (part && part.spoke) takeOwnWords();
      sayFailed();
      let took = false, joined = false;
      // "May still be running" was said: so is the end of it, in the same message
      // while it shows. Unless the robot's answer came first, which is said below.
      asked = !!heard && !part;
      if (asked) heard.then(function () {
        const shows = told.isConnected;
        // Its own words stand if they may be the only ones about the search (review).
        if (took || part.spoke && (!shows || askedAgain().length)) return;
        if (part.spoke) { takeOwnWords(); joined = true; asked = false; }      // as if it had failed in time
        if (shows) sayFailed();
        else showToast(t("mission.searchStopped"), "ok");
      });
      if (how) return;
      const then = await tap.over;
      took = !then.error;
      // Lost after all: "it may not have arrived", and what to do, stand.
      if (!took && stopLost(then.error)) return;
      if (!took) { failed = then; sayFailed(); return; }
      // Read, and gone: not said again.
      if (!told.isConnected && (joined || askedAgain().length)) asked = true;
      told.remove();
      if (!heard) { showToast(t("stop.answeredLate"), "ok"); return; }
    }
    if (!heard) return;
    await Promise.race([heard, late]);
    const waits = part ? null : showToast(t(tap ? "stop.autopilotSilent" : "stop.autopilotSilentAlone"), "warn");
    await heard;
    if (waits) waits.remove();
    // Words that were taken away are always followed by others.
    if (part.spoke && part.stands && tap && !told) robotOnlyWords(part);      // 3.399.AA
    else if (part.spoke) {
      // Not once a later tap is answered: that tap says how the search is.
      const again = askedAgain();
      if (told && !asked && again.every(out)) part.spoke.forEach(function (own) {
        const said = showToast(own.textContent, "err");
        if (again.length) firstAnswer(again).then(function () { said.remove(); });
        standAgain(part.stands);
      });
      if (told) showToast(t("stop.answeredLate"), "ok");
    } else if (part.worked || told || waits) showToast(t(tap ? "mission.stopped" : "mission.searchStopped"), "ok");
  }

  // ---------- 3.399.AA: a tap meant as a Stop starts nothing ----------
  // A search can end, or the page can learn that it had, while a finger is on its
  // way to a Stop that is a Start when it lands. So a press that began within
  // STOP_MEANT_MS (js/press.js) of the end of a Stop is that Stop. This only ever
  // turns a start into a Stop. It never holds one back.
  //
  // `was`: { stop: what the Stop did, or null for nothing to send, waited: it was
  // the "Waiting..." of a start that has ended }.
  const pageNow = function () { return performance.now(); };
  const presses = createPresses(window, document, pageNow, function (press) {
    if (press.acted === "stop") showToast(t("stop.slid"), "info");
  });
  // 3.399.AB: a Stop goes as the finger lands. `act` does what the control's click
  // would do if it is a Stop now ("stop"), or a wait to cancel ("cancel"); else null,
  // and the click does the rest. The press is marked only once fetch() has every
  // request of its Stop. A fault before that leaves the Stop to `retry`, at the lift
  // or the click, wherever that lands. By then the half that went may have ended the
  // search: then what the Stop was, `was()`, is done again.
  function landOn(id, act, was) {
    const btn = document.getElementById(id);
    const land = function (press) {
      if (!press || press.acted) return;
      if (press.retry) { press.retry(); return; }
      if (btn.disabled) return;
      const go = function (first) {
        stopsMeant = stopsHanded = 0;
        let did = act();
        if (!did && !first) {
          const last = was && was();
          (last && last.stop ? last : driverWas).stop();
          did = "stop";
        }
        if (!did || stopsHanded >= stopsMeant) press.retry = null;
        if (did && !press.retry) press.acted = did;
        return true;
      };
      press.retry = function () { return go(false); };
      const drops = net.drops();
      go(true);
      press.dropped = net.drops() !== drops;
    };
    btn.addEventListener("pointerdown", function (e) { if (e.button === 0) land(presses.landed(e)); });
    // The only word of a finger that lands while another one scrolls the page.
    btn.addEventListener("touchstart", function (e) {
      Array.from(e.changedTouches).forEach(function (t) {
        if (!btn.contains(t.target)) return;
        const press = presses.touched(t);
        land(press);
        // 3.399.AD: Chromium ends no request for up to 100 ms after a touch, while it may
        // still become a scroll. This Stop waits for the places of the reads it dropped, so
        // this finger scrolls nothing. Any other Stop's may (3.399.AB), and one that is to go
        // again after a fault keeps its click.
        if (press && press.acted && press.dropped && e.cancelable) e.preventDefault();
      });
    }, { passive: false });
  }
  // Its click: a keyboard's, a screen reader's, or one whose press has not acted.
  function clickOn(id, act) {
    document.getElementById(id).onclick = function (e) {
      const press = presses.of(e);
      if (!press.again) act(press);          // 3.399.AA: a held key is one tap
    };
  }
  // As any STOP: a start that waits is canceled, at once.
  function personStopped() {
    state.personStops++;
    if (endStartWait) endStartWait();
  }
  // The search's, for all that starts a search or a walk; the STOP bar's, for its place alone.
  const searchClock = createClock(document, pageNow), barClock = createClock(document, pageNow);
  const homeWas = { stop: function () { sayStop(stopRobotToo(true), stopBrainMission()); } };
  const driverWas = { stop: function () {
    personStopped();
    sayStop(stopRobotToo(false), null);
  } };
  function stopGone(was) {
    const last = searchClock.at(pageNow());
    // A camera walk's end does not hide a search's.
    searchClock.start(!was.stop && last && last.stop ? last : was);
  }
  // What Home's button is: "stop" (also "Stopping..."), "waiting", "starting" or "start".
  let homeIs = "start";
  function homeShows(what) {
    const was = homeIs;
    homeIs = what;
    if (what === "stop" || what === "waiting") return;
    if (was === "stop") stopGone(homeWas);
    else if (was === "waiting") stopGone({ stop: null, waited: true });
  }
  // A Stop that the autopilot did not take stands while the page says so: its
  // button stays a Stop, and the STOP bar stays. { where: "home" or "record", was,
  // url: that autopilot, n: which Stop, turn: brainTurn then }.
  let standing = null, standTimer = null, robotOnly = null;
  let stopsSent = 0;
  const stopTaken = {};                  // autopilot's address -> the newest Stop it took
  function stand(it) {
    clearTimeout(standTimer);
    standing = it;
    standTimer = setTimeout(standDown, TOAST_LONG_MS);
    drawStanding();
  }
  function standDown() {
    clearTimeout(standTimer);
    if (!standing) return;
    const gone = standing;
    standing = null;
    // Before the bar goes: it asks which Stop that was.
    if (gone.where === "record" || !state.brainMissionRunning) stopGone(gone.was);
    drawStanding();
  }
  function drawStanding() {
    updateGuidanceButton();              // and the STOP bar
    // A busy button keeps its words. freeHomeButton() draws it afterwards.
    if (!brainStartStopBusy) updateBrainControls();
  }
  function stopStandsAt(where) { return !!standing && standing.where === where; }
  function stopWasTaken(n, url) {
    stopTaken[url] = Math.max(n, stopTaken[url] || 0);
    if (standing && standing.url === url && standing.n <= n) standDown();
  }
  // What failed, for sayStop()'s `stands`; null if that autopilot took a later one.
  function stopNotTaken(it) {
    if (it.n < (stopTaken[it.url] || 0)) return null;
    // A later one stands on, for as long as these words show.
    stand(standing && standing.n > it.n ? standing : it);
    return it;
  }
  // Its words are up anew.
  function standAgain(it) { if (it && it.turn === brainTurn) stopNotTaken(it); }
  function forgetStops() {               // the page turns to another autopilot
    clearTimeout(standTimer);
    standing = robotOnly = null;
    homeIs = "start";
    updateGuidanceButton();
  }
  function forgetClocks() {              // after forgetStops(): a Stop that goes starts them
    searchClock.clear();
    barClock.clear();
  }
  // The robot took the Stop and the autopilot did not: both, in the message that is up.
  function robotOnlyWords(part) {
    part.spoke.slice(1).forEach(function (own) { own.remove(); });
    robotOnly = { el: part.spoke[0], why: part.why, ended: false,
                  home: part.stands.where === "home" };
    drawRobotOnly();
  }
  // Again when a status says that the search is over.
  function drawRobotOnly() {
    if (!robotOnly || robotOnly.ended) return;
    robotOnly.ended = robotOnly.home && !state.brainMissionRunning;
    robotOnly.el.lastElementChild.textContent =
      t(robotOnly.ended ? "stop.robotOnlyEnded" : "stop.robotOnly", { why: robotOnly.why });
  }
  // Every control that starts a search or a walk asks this first. True: the press
  // was meant as a Stop, and has been one.
  function takenAsStop(press) {
    const was = standing ? standing.was : searchClock.at(press.at);
    if (was) takeAsStop(was);
    return !!was;
  }
  function takeAsStop(was) {
    if (was.waited && homeIs === "starting") return;      // it says so itself
    showToast(t(was.waited ? "stop.waitOver" : "stop.wasHere"), "info");
    if (was.stop) was.stop();
  }
  // The place of the STOP bar's button, whatever lies there once the bar has gone.
  // Not the tabs, which start nothing, nor a Stop, nor the controls that drive.
  // `barUp`: since when it is there: a finger already down then was not meant for it.
  // `barWasAt`: its place while the camera view closes, which moves it.
  let barPlace = null, barUp = 0, barWasAt = null;
  function barRect() { return document.getElementById("btn-stop-bar").getBoundingClientRect(); }
  function barGoes() {
    const last = searchClock.at(pageNow());
    barPlace = barWasAt || barRect();
    barClock.start(last && last.stop ? last : driverWas, barUp);
  }
  function meantForBar(e, at, x, y) {
    if (!barPlace || x === null || x < barPlace.left || x > barPlace.right
        || y < barPlace.top || y > barPlace.bottom) return null;
    const el = e.target && e.target.closest ? e.target.closest("button, canvas, div") : null;
    if (el && (el.closest(".tab-btn, #stop-bar, #drive-controls, #btn-guidance-close")
        || el.id === "btn-brain-mission" && homeIs !== "start"
        || el.id === "btn-guidance" && recordIsStop)) return null;
    return barClock.at(at);
  }
  // Some controls act as the finger lands (the look buttons), the others at the click.
  window.addEventListener("pointerdown", function (e) {
    if (meantForBar(e, presses.began(e), e.clientX, e.clientY)) e.stopPropagation();
  }, true);
  window.addEventListener("click", function (e) {
    const press = presses.of(e);
    // 3.399.AB: before all else: its press has acted, or does now, whatever lies
    // under the finger by then.
    const done = press.acted || press.retry && press.retry();
    const was = done ? null : meantForBar(e, press.at, press.x, press.y);
    if (!was && !done) return;
    e.preventDefault();
    e.stopPropagation();
    if (was) takeAsStop(was);
  }, true);

  // Nothing answered. A 502, 503 or 504 is a tunnel's: nothing is behind it (review).
  function stopLost(e) { return !e.status || e.status >= 502 && e.status <= 504; }
  // `how`: what tap.over gave, or nothing for no answer yet.
  function stopFailedWords(how, autopilot) {
    if (!how) return t("stop.noAnswer");
    const e = how.error, lost = stopLost(e);
    if (lost && !autopilot && !state.connected && !state.brainConnected) return t("stop.nothingReached");
    return t(lost ? "drive.stopLost" : "stop.refused", { status: e.status, why: whyOf(e) });
  }
  // A reason for the middle of a sentence that ends in the page's own period.
  function whyOf(e) { return String(e.message || e).replace(/\.$/, ""); }

  // What a Start knows, fixed at its tap: before its first await.
  function startTap() {
    const mark = presentMark(), url = state.serverUrl;
    return { url: url, at: performance.now(), mark: mark && { run: mark.run, count: mark.count },
             stops: ownStops.slice() };
  }
  // The page's own Stops tapped before this Start are answered first: one still
  // on its way would end the search it is meant to come before. False if one is
  // still out OWN_STOP_WAIT_MS after the tap; true at once if `off()`.
  // `waiting()` is called if it has to wait at all.
  const OWN_STOP_WAIT_MS = 4000;
  async function ownStopsAnswered(tap, off, waiting) {
    const out = function () {
      return tap.stops.some(function (s) { return s.out > 0 && s.url === tap.url; });
    };
    if (waiting && out() && !off()) waiting();
    while (out() && !off()) {
      if (performance.now() - tap.at > OWN_STOP_WAIT_MS) return false;
      await new Promise(function (r) { setTimeout(r, 50); });
    }
    return true;
  }
  // A person's Stop holds, the robot server keeps marks, and the autopilot
  // cannot carry one: no Start could go. Asked again first, since it may have
  // been updated under this page.
  const BRAIN_KNOWS_MS = 3000;      // no answer by then: the Start itself will tell
  async function autopilotTooOld(to) {
    const holds = function () {
      return !!presentMark() && !state.brainKnowsMark && !!state.robotLatch && !state.robotLatch.lapsed;
    };
    if (!holds()) return false;
    const ctl = new AbortController();
    const limit = setTimeout(function () { ctl.abort(); }, BRAIN_KNOWS_MS);
    try {
      const health = await brainApi("GET", "/health", undefined, ctl.signal, to);
      if (to.url === state.brainUrl) state.brainKnowsMark = health.stop_mark === true;
    } catch (e) { return false; }          // the Start itself says what is wrong
    finally { clearTimeout(limit); }
    return holds();
  }
  // The autopilot's answer to a refused Start, in this page's words, or null.
  const START_REFUSED = ["stopped_since", "restarted", "no_mark", "no_answer", "waiting"];
  function startRefusedWords(e) {
    if (e && e.words) return e.words;
    // No robot address, so no mark, and no next tap has one either (review).
    if (e && e.refused === "no_mark" && !state.serverUrl) return t("mission.refused.no_robot");
    if (e && START_REFUSED.indexOf(e.refused) >= 0) return t("mission.refused." + e.refused);
    return batteryStartWords(e);
  }

  // `ctl` (an AbortController) lets the caller give it up; `ms` does after that long.
  // `how`: how it waits (js/net.js).
  async function apiGet(path, ms, ctl, how) {
    if (ms && !ctl) ctl = new AbortController();
    let timer = null;
    // Not while it waits in the page for a place (3.399.AE), and anew as it goes.
    const limit = function (waits) {
      clearTimeout(timer);
      if (ms && !waits) timer = setTimeout(function () { ctl.abort(); }, ms);
      if (how && how.waits) how.waits(waits);
    };
    limit(false);
    const ask = path === "/health" ? askMark() : null;
    try {
      const res = await net.send(state.serverUrl + path,
                                 { headers: authHeaders(), signal: ctl ? ctl.signal : undefined },
                                 Object.assign({}, how, { waits: limit }));
      if (!res.ok) throw apiError(res, errorDetail(await res.json().catch(() => ({}))));
      const body = await res.json();
      if (ask) hearHealth(ask, body);
      return body;
    } finally { clearTimeout(timer); }
  }

  // ---------- 3.398.B: the newest reading wins ----------
  // What a reading is of: this connection, in this house. One that comes back
  // after either changed is dropped, and a hung one holds up nothing new.
  function viewSource() { return connectGen + "|" + (state.houseEpoch || 0); }

  // The reads fired beside a frame, which nobody waits for: at most one of
  // each out. One asked for meanwhile runs when it is in, so the last picture
  // is not left with an older map. `mine.current()` is false once another
  // robot's or house's read took over.
  const SIDE_ANSWER_MS = 15000;
  const sideReads = {};
  function readBeside(name, read) {
    const from = viewSource(), was = sideReads[name];
    if (was && was.from === from) { was.again = true; return; }
    if (was) was.ctl.abort();
    const mine = sideReads[name] = {
      from: from, again: false, ctl: new AbortController(),
      current: function () { return sideReads[name] === mine && viewSource() === from; },
      get: function (path) { return apiGet(path, SIDE_ANSWER_MS, mine.ctl); },
    };
    read(mine).catch(function () {}).then(function () {
      if (sideReads[name] !== mine) return;
      sideReads[name] = null;
      if (mine.again && viewSource() === from) readBeside(name, read);
    });
  }

  // ---------- shared vision-service URL helper ----------
  // The "Cloud endpoint settings" field is meant to hold the vision
  // service's BASE URL, but it's reasonable for someone to paste in one of
  // its specific route URLs instead (e.g. copied from a curl example, or
  // left over from testing a different feature). Strip any of the three
  // known route suffixes before appending the one this call actually
  // needs, so all three features tolerate whatever shape was pasted in,
  // not just "bare URL" or "URL ending in /analyze".
  const VISION_SERVICE_ROUTES = ["/analyze", "/describe", "/navigate", "/guidance"];
  // Which host will a vision call actually go to, and is it this page's?
  //
  // A saved endpoint outlives the page that saved it: open a second
  // deployment on a phone that has used the first, and localStorage
  // quietly points the new page at the old service. The only symptom is a
  // 401, which reads as a bad secret rather than a call to the wrong
  // place -- an hour of debugging a credential that was never wrong.
  //
  // Deliberately a *notice*, never an error. A mismatch is legitimate and
  // supported: PLAN-ar-guidance.md's hosting section expects tunnels and
  // path-prefixed proxies, where the vision service properly lives
  // somewhere else. This says what will be called; it does not claim
  // anything is broken.
  function fieldHost(id) {
    const raw = (document.getElementById(id) || {}).value;
    if (!raw || !raw.trim()) return null;
    try { return new URL(raw.trim()).host; } catch (e) { return null; }
  }

  // 3.64 B2: the values init derives FROM this page's own host (the brain
  // on :8001, vision on the bare hostname). They are this deployment by
  // construction, whatever their port; only a value someone saved or
  // typed can point at another one.
  const derivedEndpoints = {};

  function hostDiffersFromPage(id) {
    const el = document.getElementById(id);
    if (el && derivedEndpoints[id] && el.value.trim() === derivedEndpoints[id]) return false;
    const host = fieldHost(id);
    // file:// has no meaningful origin to compare against, and localhost
    // dev routinely splits the twin (:8000) from the service (:8080).
    if (!host || location.protocol === "file:") return false;
    if (location.hostname === "localhost" || location.hostname === "127.0.0.1") return false;
    return host !== location.host;
  }

  function visionHost() { return fieldHost("cfg-url"); }
  function visionHostDiffersFromPage() { return hostDiffersFromPage("cfg-url"); }

  // All three endpoints, not just the vision one. The first version covered
  // vision because that was the 401 in front of me; the brain URL then sent
  // a walk recorded on Lab to production's volume, and the robot URL can do
  // the same for the D-pad. One saved endpoint following someone between
  // deployments is the shape -- which field it happens to be is incidental.
  const ENDPOINT_FIELDS = [
    {id: "cfg-url", note: "cfg-url-mismatch", what: "Vision calls"},
    {id: "cfg-server-url", note: "cfg-server-url-mismatch", what: "Robot commands and frames"},
    {id: "cfg-brain-url", note: "cfg-brain-url-mismatch",
     what: "Missions and recorded walks"},
  ];

  function renderEndpointNote() {
    ENDPOINT_FIELDS.forEach(function (f) {
      const el = document.getElementById(f.note);
      if (!el) return;
      if (!hostDiffersFromPage(f.id)) { el.hidden = true; return; }
      const host = escapeHtml(fieldHost(f.id));
      el.innerHTML =
        escapeHtml(f.what) + " go to <b>" + host + "</b>, not <b>"
        + escapeHtml(location.host) + "</b>, which served this page. That is "
        + "fine for a tunnel or a proxy \u2014 but if these are different "
        + "deployments, this points at the other one, and the secret here has "
        + "to be the one " + host + " expects.";
      el.hidden = false;
    });
  }

  function deriveServiceUrl(rawUrl, targetRoute) {
    let trimmed = rawUrl.trim().replace(/\/$/, "");
    for (const route of VISION_SERVICE_ROUTES) {
      const re = new RegExp(route.replace("/", "\\/") + "$", "i");
      if (re.test(trimmed)) {
        trimmed = trimmed.replace(re, "");
        break;
      }
    }
    return trimmed + targetRoute;
  }

  // Phase M4. Every command names who is issuing it, so the robot server
  // can apply the decided priority order (AGENT-HARNESS.md) instead of
  // letting the last writer win. The page has two drivers and they rank
  // differently: a person tapping the pad outranks the JS loop, and both
  // are only meaningful because the server now knows the difference.
  const DRIVER_DPAD = "twin-dpad";
  const DRIVER_LOCAL_BRAIN = "twin-local-brain";

  // 3.86: how long the Safety line shows VETOED after a safety veto.
  const SAFETY_FLASH_MS = 350;

  // `extra` carries the per-action parameters /action accepts beyond the
  // verb -- today only `angle`, for the D-pad's turn step (R0). Omitted
  // keys take the server's defaults, so a caller that passes nothing sends
  // exactly what this function always sent.
  async function sendAction(action, driver, extra) {
    const headers = { "x-driver": driver || DRIVER_DPAD };
    if (action === "STOP") return sendStop((extra && extra.stopTap) || stopTap());
    return answeredOrGivenUp("/action", Object.assign({ action: action }, extra || {}), headers);
  }
  // 3.399.AD: a tap, or a held look's step, with no answer by then is given up. The
  // request ends, so that its place in the browser is free for a Stop, and a Start waits
  // for it no longer. The robot may have carried it out. Longer than the longest that the
  // robot server should take, 77 s by its code with a verb's corrections estimated: two
  // REVERSEs that line up first, behind one verb of the autopilot's (3.399.AD, "The longest that a person's tap can take").
  // By this page's own timer: a request may never settle, even once ended (3.232.B).
  const TAP_ANSWER_MS = 90000;
  function answeredOrGivenUp(path, body, headers) {
    const ctl = new AbortController();
    const why = new Error("no answer in " + TAP_ANSWER_MS / 1000 + " s");
    why.noAnswer = true;
    let timer = null;
    const late = new Promise(function (_, reject) {
      timer = setTimeout(function () { reject(why); ctl.abort(why); }, TAP_ANSWER_MS);
    });
    return Promise.race([apiPost(path, body, headers, ctl.signal), late])
      .finally(function () { clearTimeout(timer); });
  }
  // `label` as in the log, `action` as the person knows it.
  function sayNoAnswer(label, action, e) {
    logEntry(label, false, e.message, "no_answer");
    showToast(t("tap.noAnswer", {action: action, s: TAP_ANSWER_MS / 1000}), "warn");
  }
  let frameAsked = 0, frameShown = 0;
  async function fetchFrame(ms, how) {
    let raw;
    const n = ++frameAsked, from = viewSource();
    // Late: a newer frame is up, or the connection or the house has changed.
    function late() { return n < frameShown || from !== viewSource(); }
    try {
      raw = await apiGet("/frame", ms, null, how);
    } catch (e) {
      if (late()) throw e;
      // 3.220.B: no frame, no measured pan to vouch for (a robot whose pan
      // is unknown refuses the frame): the badge must not outlive it.
      renderPanBadge(null);
      throw e;
    }
    if (late()) return null;           // nothing new to record; render(null) redraws the newest
    frameShown = n;
    // No facing / free-cells / doorway / position any more: the server
    // stopped sending them with the cell layer (PLAN-ros-alignment.md). The
    // pose is GET /world/pose and clearance is GET /depth, both drawn below
    // from the routes a real robot will serve. `objectsVisible` is the sim's
    // stand-in for a detector, and defaults to empty for a backend with none.
    const frame = {
      room: raw.room,
      objectsVisible: raw.objects_visible || [],
      // Phase S2: the sim renders its own camera now, so a frame arrives
      // with pixels. Carried through rather than dropped here -- this
      // remapping is the only place the server's reply becomes the page's
      // frame object, so a key missed here is a key the whole UI lacks.
      imageBase64: raw.image_base64, mediaType: raw.media_type,
      // 3.220.B: where the camera points off the body, as the robot
      // MEASURED it (null or absent: not reported) -- never a command.
      panDeg: (typeof raw.pan_deg === "number" && isFinite(raw.pan_deg)) ? raw.pan_deg : null,
      tiltDeg: (typeof raw.tilt_deg === "number" && isFinite(raw.tilt_deg)) ? raw.tilt_deg : null,
    };
    state.lastFrame = frame;
    renderPanBadge(frame);
    // Phase M2. Fired alongside the frame rather than awaited with it: the
    // strip is telemetry, and a robot whose depth route is slow or missing
    // must not slow down or break the picture. Its own failure is silent
    // for the same reason -- renderDepth() says "not reported" and the rest
    // of the page carries on.
    readBeside("depth", refreshDepth);
    readBeside("odometry", refreshOdometry);
    readBeside("world", refreshWorld);
    return frame;
  }

  // ---------- 3.220.B: the camera-panned badge ----------
  // Shown while the camera is off centre by at least PAN_BADGE_MIN_DEG (the
  // robot's own "settled" tolerance), from the frame's measured pan only.
  // Nothing here centres the camera: the D-pad drives the body, never the
  // pan, and a person may want to drive while looking aside.
  const PAN_BADGE_MIN_DEG = 3;

  function renderPanBadge(frame) {
    const el = document.getElementById("pan-badge");
    if (!el) return;
    const pan = frame ? frame.panDeg : null;
    const tilt = frame ? frame.tiltDeg : null;
    const parts = [];
    if (typeof pan === "number" && Math.abs(pan) >= PAN_BADGE_MIN_DEG) {
      parts.push(t(pan < 0 ? "camera.pannedLeft" : "camera.pannedRight",
                   {deg: Math.round(Math.abs(pan))}));
    }
    if (typeof tilt === "number" && Math.abs(tilt) >= PAN_BADGE_MIN_DEG) {
      // 3.220.C: the measured tilt, as the pan.
      const key = (parts.length ? "camera.andTilted" : "camera.tilted") + (tilt > 0 ? "Up" : "Down");
      parts.push(t(key, {deg: Math.round(Math.abs(tilt))}));
    }
    el.hidden = parts.length === 0;
    if (parts.length) {
      el.textContent = parts.join(", ");
      if (typeof pan === "number") el.dataset.panDeg = String(pan);
      else delete el.dataset.panDeg;
      if (typeof tilt === "number") el.dataset.tiltDeg = String(tilt);
      else delete el.dataset.tiltDeg;
    }
  }

  // ---------- phase M2: the depth grid ----------
  // A separate route because it is a separate sensor (robot/server.py's
  // /depth). Folding it into /frame would mean a camera that has wedged
  // takes the clearance reading down with it, which is the coupling M9
  // exists to prevent.
  async function refreshDepth(mine) {
    if (state.depthUnsupported) return;
    try {
      const depth = await mine.get("/depth");
      if (!mine.current()) return;
      state.lastDepth = depth;
    } catch (e) {
      if (!mine.current()) return;
      if (e.status === 404) {
        // A server older than M2. A real state, not an error: the stacks
        // are redeployed one at a time.
        state.depthUnsupported = true;
        state.lastDepth = null;
      }
      // Any other failure leaves the previous grid up rather than blanking
      // the strip on one dropped request.
    }
    renderDepth();
  }

  // ---------- phase B: odometry ----------
  // Its own route for the same reason /depth is one: a third sensor, and a
  // wedged camera must not take it down with it. A 404 means the server
  // predates the route, which is a real state while stacks are redeployed
  // one at a time -- and is reported as "no route", never as "no motion".
  async function refreshOdometry(mine) {
    if (state.odometryUnsupported) return;
    const asked = performance.now();         // 3.399.C
    let took = null;                         // 3.399.J: null, this read failed
    try {
      const odometry = await mine.get("/odometry");
      if (!mine.current()) return;
      state.lastOdometry = odometry;
      state.lastOdometryAt = Date.now();     // 3.399.C
      state.lastOdometryAskedAt = asked;
      took = performance.now() - asked;
      trackStill();
      refusalClearedByMotion();
    } catch (e) {
      if (!mine.current()) return;
      if (e.status === 404) {
        state.odometryUnsupported = true;
        state.lastOdometry = null;
      }
    }
    // 3.399.J: the words go with the reading that ends them, not on the timer.
    if (state.stuckSaid && !stuckView()) renderMissionCard();
    renderOdometry();
    renderDriveNote();                       // 3.399.C
    if (took !== null) readWhileStuck(took); // 3.399.J: a failed one waits for the next frame's
  }

  function renderOdometry() {
    var el = document.getElementById("odometry-readout");
    if (!el) return;
    var o = state.lastOdometry;
    if (state.odometryUnsupported) {
      el.textContent = "odometry: not reported by this server";
      return;
    }
    if (!o) { el.textContent = "odometry: not connected"; return; }
    if (!o.usable) {
      // The honest no-op, shown as one. This is what a teleop rig reads,
      // and it is the state Phase C's distance rule falls back from.
      el.innerHTML = "odometry: <span class=\"src\">no encoders on this backend"
        + " \u2014 pacing falls back to frame count</span>";
      return;
    }
    el.innerHTML = "odometry: <strong>" + (Number.isFinite(o.distance_m) ? o.distance_m.toFixed(2) + "m" : "distance not reported")
      + "</strong> travelled \u00b7 heading " + (Number.isFinite(o.heading_deg) ? Math.round(o.heading_deg) + "\u00b0" : "not reported")
      + " <span class=\"src\">(path length, not displacement)</span>";
  }

  // Range zones ramp from alert (close) to safe (far), so the strip reads
  // the same way the map's safety collar does. The scale tops out at
  // DEPTH_FAR_CM rather than at the grid's own maximum: a strip that
  // rescaled itself every frame would make a wall look further away as you
  // drove at it, which is exactly backwards.
  var DEPTH_FAR_CM = 200;

  function depthZoneStyle(zone) {
    if (zone.status === "unusable") return { cls: "depth-zone unusable", css: "" };
    if (zone.status === "no_target") {
      return { cls: "depth-zone", css: "background: var(--accent-safe); opacity: 0.35;" };
    }
    var t = Math.max(0, Math.min(1, (zone.distance_cm || 0) / DEPTH_FAR_CM));
    // Close -> alert, far -> safe. Both are read from CSS so the strip
    // follows the theme, unlike sim/renderer.py's frame colours, which
    // deliberately no longer do (they are the model's input; this is not).
    var color = t < 0.5 ? "var(--accent-alert)" : "var(--accent-safe)";
    return { cls: "depth-zone", css: "background: " + color + "; opacity: " +
             (0.35 + 0.65 * (1 - Math.abs(t - 0.5) * 2)).toFixed(2) + ";" };
  }

  // ---------- phase N1: the world model ----------
  // The map and the pose on it. Separate from everything above because it
  // is a different KIND of state: /distance, /depth and /odometry are all
  // egocentric -- how far from ME, what is ahead of ME, how far have I
  // driven -- and these two are allocentric. `world/interface.py` holds
  // the line; this is the consumer end of it.
  //
  // **Two clocks, on purpose.** The pose is a handful of numbers and is
  // fetched every frame; the map is the whole house and is fetched at most
  // once a second. A truly version-gated FETCH needs a cheap route that
  // returns `map_version` alone -- N4's job, when a real house makes the
  // payload matter. In the sim it is 130 cells, so a timer is honest and
  // enough, and saying so beats pretending the version field is already
  // doing work it is not.
  var MAP_FETCH_INTERVAL_MS = 1000;

  // 3.243 D4: a plain line under the map whenever stairs are marked and the
  // robot server's guard is not holding them as drawn. Hidden when armed or
  // when no stairs are marked anywhere. Fed by the robot server's /health
  // (renderWatchdog's poll: every tab, no brain needed).
  function renderStairsState() {
    var el = document.getElementById("stairs-state");
    if (!el) return;
    var s = state.stairsStatus;
    var key = null;
    if (state.stairsUnreachable && s && s.stored_maps) key = "stairs.state.unknown";
    else if (s && s.damaged) key = "stairs.state.damaged";
    else if (s && ["no_pose", "not_current", "stale", "lost", "unplaced"].indexOf(s.state) >= 0) {
      key = "stairs.state." + s.state;
    }
    el.hidden = !key;
    el.textContent = key ? t(key, {reach: s.reach_m == null ? "-" : s.reach_m,
                                   frame: s.frame_id || "-"}) : "";
  }

  // 3.247 D4: the tilt guard, from the same /health poll. Tripped (backing
  // away, then holding) it is shown on every tab with Clear until a person
  // clears it; a quiet IMU is said; no IMU at all only in Engineer mode.
  // 3.331.G: record mode (an attended edge test) is always said, alone or
  // after any other state's text.
  function renderTiltState() {
    var el = document.getElementById("tilt-alert");
    if (!el) return;
    var s = state.tiltStatus;
    var recording = !!(s && s.record === true);
    var key = null;
    if (s && s.state === "backing") key = "tilt.backing";
    else if (s && s.state === "holding") {
      key = (s.last_trip && s.last_trip.end === "rear") ? "tilt.holding.rear" : "tilt.holding";
    } else if (s && s.unusable) key = "tilt.unusable";
    else if (recording && s.state === "no_imu") key = "tilt.recordingNoImu";   // review: nothing trips
    else if (recording && s.record_active === false) key = "tilt.recordingSuspended";
    else if (recording) key = "tilt.recording";
    else if (s && s.state === "no_imu" && strings.engineer()) key = "tilt.no_imu";
    var trip = (s && s.last_trip) || {};
    var rec = {n: recording && s.would_trips != null ? s.would_trips : "-",
               hard: recording && s.hard_drop_cm != null ? s.hard_drop_cm : "-",
               why: (s && s.record_suspended) || "-",
               trip: s && s.trip_drop_cm != null ? s.trip_drop_cm : "-"};
    var text = key ? t(key, {end: trip.end || "-", drop: trip.drop_cm == null ? "-" : trip.drop_cm,
                             left: s.backoff_left_cm == null ? "-" : s.backoff_left_cm,
                             held: trip.held || "-", n: rec.n, hard: rec.hard, why: rec.why,
                             trip: rec.trip}) : "";
    if (recording && key !== "tilt.recording" && key !== "tilt.recordingNoImu"
        && key !== "tilt.recordingSuspended") {
      text = text + " " + t(s.record_active === false ? "tilt.recordingSuspendedTag"
                                                      : "tilt.recordingTag", rec);
    }
    el.hidden = !text;
    el.dataset.state = (s && s.state) || "";
    el.dataset.record = recording ? "1" : "";
    document.getElementById("tilt-alert-text").textContent = text;
    // Clear only once it holds: while backing, Stop ends the back-off first.
    var clear = document.getElementById("btn-tilt-clear"), asks = !!s && s.state === "holding";
    clear.hidden = !asks;
    // 3.458.B, C: an alert that comes, or says something else, is seen if the alerts' column was scrolled.
    if (key && el.dataset.kind !== key) el.parentNode.scrollTop = 0;
    el.dataset.kind = key || "";
    renderTiltRecord();
  }

  // 3.390: the record state as a line in the header, on every tab while
  // connected and /health carries `tilt`: on, suspended with its reason, or
  // off -- off too, so a record mode a restart dropped (2026-12-10) is seen,
  // and a toast says so the moment it goes. An unanswered poll keeps the
  // last line; an older server with no `tilt` shows none.
  function renderTiltRecord() {
    var el = document.getElementById("tilt-record-line");
    if (!el) return;
    var s = state.connected ? state.tiltStatus : null;
    if (!s || typeof s !== "object") {
      el.hidden = true;
      el.textContent = "";
      el.dataset.record = "";
      // Bug pass: a connected server whose /health stops carrying `tilt`
      // after recording has no record mode we can see: say it ended.
      if (state.connected && state.tiltRecordWas === true) showToast(t("tilt.line.ended"), "warn");
      state.tiltRecordWas = null;
      return;
    }
    var on = s.record === true;
    var mode = !on ? "off" : s.record_active === false ? "suspended" : "on";
    var key = mode === "off" && s.record_refused ? "tilt.line.offRefused" : "tilt.line." + mode;
    var text = t(key, {
      n: s.would_trips != null ? s.would_trips : "-",
      hard: s.hard_drop_cm != null ? s.hard_drop_cm : "-",
      trip: s.trip_drop_cm != null ? s.trip_drop_cm : "-",
      why: s.record_suspended || "-",
      refused: s.record_refused || "-"});
    // A live region: rewritten only when the words change (review).
    if (el.textContent !== text) el.textContent = text;
    el.dataset.record = mode;
    el.hidden = false;
    if (state.tiltRecordWas === true && !on) showToast(t("tilt.line.ended"), "warn");
    state.tiltRecordWas = on;
  }

  async function clearTilt() {
    var btn = document.getElementById("btn-tilt-clear");
    btn.disabled = true;
    try {
      var r = await apiPost("/safety/tilt/clear", {}, {"x-driver": DRIVER_DPAD});
      state.tiltStatus = r.tilt || null;
      renderTiltState();
      if (r.cleared) showToast(t("tilt.cleared"), "ok");
    } catch (e) {
      showToast(e.message || String(e), "err");
    } finally {
      btn.disabled = false;
    }
  }

  async function refreshWorld(mine) {
    if (state.worldUnsupported) return;
    // 3.72: a fetch begun before a house swap must not draw the old house
    // after it -- each result is kept only if no swap happened meanwhile.
    // 3.398.B: nor another robot's.
    function stale() { return !mine.current(); }
    try {
      var pose = await mine.get("/world/pose");
      if (stale()) return;
      state.lastPose = pose;
      // R5: estimate against truth. Sim-only, and a server older than R5
      // has no such route -- that is not an error, just nothing to draw.
      if (!state.worldErrorUnsupported) {
        try {
          var werr = await mine.get("/world/error");
          if (stale()) return;
          state.lastWorldError = werr;
        } catch (err) {
          if (stale()) return;
          if (err.status === 404) state.worldErrorUnsupported = true;
          state.lastWorldError = null;
        }
      }
      // R6: a nav2 goal and its planned route, only where a world can plan
      // (a SLAM map). Anything else answers 501, which just means "no goals
      // here" -- the map is then not tappable.
      if (isSlamMap(state.lastMap) && !state.goalsUnsupported) {
        try {
          var goal = await mine.get("/world/goal");
          if (stale()) return;
          state.lastGoal = goal;
        } catch (err) {
          if (stale()) return;
          if (err.status === 404 || err.status === 501) state.goalsUnsupported = true;
          state.lastGoal = null;
        }
      }
      var now = Date.now();
      if (now - state.lastMapFetchAt >= MAP_FETCH_INTERVAL_MS) {
        state.lastMapFetchAt = now;
        var map = await mine.get("/world/map");
        // Stale: give the fetch slot back, or the fresh refresh right after
        // a swap skips its map fetch and the panel stays blank (review 3).
        if (stale()) { state.lastMapFetchAt = 0; return; }
        state.lastMap = map;
      }
    } catch (e) {
      if (stale()) return;
      if (e.status === 404) {
        // A server older than N1. A real state, not an error.
        state.worldUnsupported = true;
        state.lastPose = null;
        state.lastMap = null;
      }
      // Anything else leaves the previous map up rather than blanking the
      // canvas on one dropped request -- same rule as the depth strip.
    }
    renderMap();
  }

  function isSlamMap(grid) {
    return !!(grid && grid.usable && typeof grid.map_id === "string" &&
              grid.map_id.indexOf("slam-") === 0);
  }

  // R6: nav2's goal and planned route, in the house frame the map is drawn in.
  function drawGoal(ctx, grid, scale) {
    var g = state.lastGoal;
    if (!g || !g.goal) return;
    var css = getComputedStyle(document.documentElement);
    var colour = (css.getPropertyValue("--map-goal") || "#39d98a").trim();
    var toPx = function (x, y) {
      return [((x - grid.origin_x_m) / grid.resolution_m) * scale,
              ((y - grid.origin_y_m) / grid.resolution_m) * scale];
    };
    if (g.plan && g.plan.length > 1 && (g.goal.state === "active" || g.goal.state === "pending")) {
      ctx.beginPath();
      g.plan.forEach(function (p, k) {
        var q = toPx(p[0], p[1]);
        if (k === 0) ctx.moveTo(q[0], q[1]); else ctx.lineTo(q[0], q[1]);
      });
      ctx.strokeStyle = colour;
      ctx.lineWidth = Math.max(2, scale * 0.5);
      ctx.stroke();
    }
    var c = toPx(g.goal.x_m, g.goal.y_m);
    ctx.beginPath();
    ctx.arc(c[0], c[1], Math.max(6, scale * 2), 0, 2 * Math.PI);
    ctx.strokeStyle = colour;
    ctx.lineWidth = Math.max(2, scale * 0.6);
    ctx.stroke();
  }

  function goalText(grid) {
    if (!isSlamMap(grid) || state.goalsUnsupported) return "";
    var g = state.lastGoal && state.lastGoal.goal;
    var words = {pending: "planning", active: "on its way", succeeded: "arrived",
                 aborted: "could not get there", canceled: "cancelled", rejected: "refused"};
    var what = g ? ("goal: " + (words[g.state] || g.state) + " \u00b7 ") : "";
    // SLAM draws only what the lidar has swept, and adds to it as the robot
    // MOVES -- a map that is mostly unknown is not broken, it is unexplored.
    var seen = 0;
    for (var i = 0; i < grid.cells.length; i++) if (grid.cells[i] !== CELL_UNKNOWN) seen++;
    var hint = seen < 0.25 * grid.cells.length
      ? "drive the robot to map more, then tap the map to send the robot there"
      : "tap the map to send the robot there";
    return '<br><span class="goal-line">' + what + hint + "</span>";
  }

  // ---------- 3.88 A: a person picks explore's next goal ----------
  // While the brain's explore asks, its candidates are drawn on the map,
  // numbered (1 is its own pick), and a tap on one is a PICK -- its own
  // message to the brain, `POST /mission/explore/pick`. Never the map goal
  // below (`/world/goal` as `twin-dpad`), which outranks the brain and is a
  // person taking the robot, not teaching explore (the user, 2026-10-20).
  function setBrainAsk(ask) {
    var before = state.brainAskOpen;
    state.brainAskOpen = ask && ask.candidates && ask.candidates.length ? ask : null;
    // The one-pick guard lasts one open choice: a new mission numbers from 1
    // again (review round 3).
    if (!state.brainAskOpen || state.brainAskOpen.choice !== state.askPickChoice) {
      state.askPickChoice = null;
    }
    if ((before && before.choice) !== (state.brainAskOpen && state.brainAskOpen.choice)
        || !!before !== !!state.brainAskOpen) renderMap();
    else if (state.brainAskOpen) {
      var r = document.getElementById("ask-left");
      if (r) r.textContent = Math.round(state.brainAskOpen.remaining_s) + " s";
    }
  }

  // The candidates in the order drawn: the brain's own pick first, so "1"
  // always means "what it would do anyway".
  function askOrder(ask) {
    var first = ask.candidates.filter(function (c) { return c.id === ask.default; });
    return first.concat(ask.candidates.filter(function (c) { return c.id !== ask.default; }));
  }

  function askRadiusPx(scale) { return Math.max(8, Math.min(13, scale * 1.6)); }

  function drawAsk(ctx, grid, scale) {
    var ask = state.brainAskOpen;
    if (!ask) return;
    var css = getComputedStyle(document.documentElement);
    var fill = (css.getPropertyValue("--map-ask") || "#FFC94D").trim();
    var ink = (css.getPropertyValue("--map-ask-ink") || "#1A1300").trim();
    var r = askRadiusPx(scale);
    askOrder(ask).forEach(function (c, k) {
      var x = ((c.x_m - grid.origin_x_m) / grid.resolution_m) * scale;
      var y = ((c.y_m - grid.origin_y_m) / grid.resolution_m) * scale;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 2 * Math.PI);
      ctx.fillStyle = fill;
      ctx.globalAlpha = c.id === ask.picked ? 1 : 0.9;
      ctx.fill();
      ctx.globalAlpha = 1;
      // A frontier (unmapped edge) ringed solid, a view gap (mapped floor the
      // camera has not seen) dashed; the brain's own pick and a sent pick bold.
      ctx.lineWidth = k === 0 || c.id === ask.picked ? Math.max(2.5, scale * 0.45) : 1.5;
      ctx.setLineDash(c.kind === "view" ? [3, 2] : []);
      ctx.strokeStyle = ink;
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = ink;
      ctx.font = "bold " + Math.round(r * 1.1) + "px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(String(k + 1), x, y + 0.5);
    });
  }

  function askText() {
    var ask = state.brainAskOpen;
    var n = ask.candidates.length;
    var head = ask.picked ? "explore: picked, sending it"
      : "explore asks: tap a numbered goal (" + n + " allowed; 1 is its own pick)";
    return '<br><span class="goal-line ask-line">' + head + ' \u00b7 rule pick in <span id="ask-left">'
      + Math.round(ask.remaining_s) + " s</span></span>";
  }

  // The candidate under a tap, within its drawn circle; null when none is.
  function askCandidateAt(grid, px, py, scale) {
    var best = null, bestD = askRadiusPx(scale) * 1.4;
    askOrder(state.brainAskOpen).forEach(function (c) {
      var x = ((c.x_m - grid.origin_x_m) / grid.resolution_m) * scale;
      var y = ((c.y_m - grid.origin_y_m) / grid.resolution_m) * scale;
      var d = Math.hypot(px - x, py - y);
      if (d <= bestD) { best = c; bestD = d; }
    });
    return best;
  }

  async function pickAskCandidate(c) {
    var ask = state.brainAskOpen;
    // One pick a choice: a second tap (or a double tap) would read as
    // "not taken" after the first was (review).
    // Held by choice number, not on the ask object: every poll replaces that
    // with the brain's snapshot (review).
    if (ask.picked || state.askPickChoice === ask.choice) {
      showToast(t("explore.alreadyPicked"), "info");
      return;
    }
    state.askPickChoice = ask.choice;
    try {
      await brainApi("POST", "/mission/explore/pick", { choice: ask.choice, candidate: c.id });
      if (state.brainAskOpen && state.brainAskOpen.choice === ask.choice) {
        state.brainAskOpen.picked = c.id;
      }
      renderMap();
      showToast(t("explore.pickTaken"), "ok");
    } catch (e) {
      // 409: that choice is over (timed out, superseded, mission ended).
      // No answer at all (a dropped tunnel) may still have been taken: the
      // next poll's `picked` says. Only a refusal frees the choice.
      showToast(t(e.status ? "explore.pickRefused" : "explore.pickLost", {why: e.message}),
        e.status === 409 || !e.status ? "warn" : "err");
      if (e.status && state.askPickChoice === ask.choice) state.askPickChoice = null;
    }
  }

  // 3.127: a goal the bridge holds while ROS starts is refused by the hold's
  // name; told as a wait, not as the bridge's 503. (Only POST /world/goal
  // answers these; they never reach /health's last_refusal.)
  // Its words are strings.js's `goal.hold.<reason>`.
  var GOAL_HOLDS = { nav2_starting: true, slam_not_ready: true };

  // Tap the SLAM map: send the robot there (nav2, through the robot server).
  function onMapTap(ev) {
    var grid = state.lastMap;
    var canvas = ev.currentTarget;
    var rect = canvas.getBoundingClientRect();
    var px = (ev.clientX - rect.left) * (canvas.width / rect.width);
    var py = (ev.clientY - rect.top) * (canvas.height / rect.height);
    var scale = grid ? canvas.width / grid.width : 1;
    if (state.roomsOpen) {               // 3.160: while naming rooms a tap is about rooms only
      roomsMapTap(px, py, scale);
      return;
    }
    if (state.nogoOpen) {                // 3.161: while editing zones a tap is about zones only
      nogoMapTap(px, py, scale);
      return;
    }
    if (state.brainAskOpen && grid && grid.usable) {
      // 3.88 A: while explore asks, a tap is a pick or nothing -- never a goal.
      var c = askCandidateAt(grid, px, py, scale);
      if (c) pickAskCandidate(c);
      else showToast(t("explore.tapNumbered"), "info");
      return;
    }
    if (!isSlamMap(grid) || state.goalsUnsupported || !state.connected) return;
    var x = grid.origin_x_m + (px / scale) * grid.resolution_m;
    var y = grid.origin_y_m + (py / scale) * grid.resolution_m;
    var place = taps.take(state.serverUrl);        // 3.399.AD
    if (!place) {
      const said = tapNotSent("GOAL");
      // Drive's line is over the camera view, off the screen from here.
      showToast(said, "info");
      return;
    }
    // A person's tap (handoff 3b): named as the D-pad is, so it outranks a
    // running brain mission the way a D-pad press does.
    answeredOrGivenUp("/world/goal", {x_m: x, y_m: y}, {"x-driver": "twin-dpad"}).finally(place.done).then(function (r) {
      if (r && r.accepted === false
          && Object.prototype.hasOwnProperty.call(GOAL_HOLDS, r.reason)) {
        showToast(t("goal.hold." + r.reason), "info");
      } else if (r && r.accepted === false && r.reason === "nav2_stuck") {
        showToast(t("goal.nav2Stuck"), "warn");     // 3.105.B: no wait mends it
      } else if (r && r.accepted === false && r.reason === "no_go_zone") {
        showToast(t("goal.noGo"), "warn");        // 3.161 D5
      } else if (r && r.accepted === false) {
        var why = r.detail || r.reason || r.error;
        showToast(why ? t("goal.refused", {why: why}) : t("goal.refusedBare"), "err");
      } else {
        showToast(t("goal.sending"), "info");
      }
    }).catch(function (e) {
      if (e.noAnswer) { sayNoAnswer("GOAL", t("action.GOAL"), e); return; }
      showToast(t("goal.failed", {why: e.message || e}), "err");
    });
  }

  // Cell states, matching world/interface.py's CELL_* constants. Named
  // here rather than inlined because -1/0/1 at a call site is exactly the
  // sort of thing that reads as a boolean at a glance.
  var CELL_UNKNOWN = -1, CELL_FREE = 0, CELL_OCCUPIED = 1;

  // 3.50.D4b: "Re-map now" -- a person asks the bridge to map the reloaded
  // map again from where the robot is (3.50.D4's POST /world/remap). The
  // robot server does not pass the bridge's slam.state on, so the button is
  // offered on any SLAM map and the server's answer is what the person reads:
  // 409 is a refusal about now (not on a saved map, already re-mapping), 501
  // or 404 a world with no saved map, and the button goes. A re-map can
  // cancel a live goal (the brain's too), so it takes two taps: the first
  // arms it for REMAP_ARM_MS, and a second sooner than REMAP_MIN_GAP_MS (a
  // double-tap, a bounce) does not count. One request at a time
  // (`state.remapAsk`, compared by identity): the button reads "Asking..."
  // until it settles; past REMAP_SLOW_MS a warning says it may have started,
  // and past REMAP_GIVE_UP_MS the request is aborted and the button freed.
  var REMAP_ARM_MS = 4000;
  var REMAP_MIN_GAP_MS = 400;
  var REMAP_SLOW_MS = 20000;
  var REMAP_GIVE_UP_MS = 60000;

  function updateRemapButton() {
    var row = document.querySelector(".remap-row");
    var btn = document.getElementById("btn-remap");
    if (!row || !btn) return;
    var offered = state.connected && isSlamMap(state.lastMap) && !state.remapUnsupported;
    row.style.display = offered ? "" : "none";
    var busy = !!state.remapAsk;
    var armed = !busy && Date.now() < (state.remapArmedUntil || 0);
    btn.disabled = !offered || busy;
    btn.textContent = busy ? "Asking\u2026" : armed ? "Tap again to re-map" : "Re-map now";
    btn.classList.toggle("armed", armed);
  }

  async function remapNow() {
    if (state.remapAsk) return;
    var now = Date.now();
    if (now >= (state.remapArmedUntil || 0)) {
      state.remapArmedAt = now;
      state.remapArmedUntil = now + REMAP_ARM_MS;
      updateRemapButton();
      setTimeout(updateRemapButton, REMAP_ARM_MS + 50);
      return;
    }
    if (now - state.remapArmedAt < REMAP_MIN_GAP_MS) return;   // a double-tap
    state.remapArmedUntil = 0;
    // This request is current only while state.remapAsk is this one: a
    // reconnect to another URL releases it (connect()), and its answer is
    // then dropped; a reconnect to the same URL keeps it.
    var ctl = new AbortController();
    var ask = {url: state.serverUrl, ctl: ctl};
    var mine = function () { return state.remapAsk === ask; };
    state.remapAsk = ask;
    updateRemapButton();
    var slow = setTimeout(function () {
      if (mine()) showToast(t("remap.slow", {s: REMAP_SLOW_MS / 1000}), "warn");
    }, REMAP_SLOW_MS);
    var giveUp = setTimeout(function () { ctl.abort(); }, REMAP_GIVE_UP_MS);
    try {
      // A person's request, named as the map tap is.
      await apiPost("/world/remap", {}, {"x-driver": DRIVER_DPAD}, ctl.signal);
      if (!mine()) return;
      showToast(t("remap.started"), "ok");
    } catch (e) {
      if (!mine()) return;
      // Aborted with no status: no answer, or a 2xx whose body was cut off
      // (an error answer keeps its status and goes to its own branch). Either
      // way the re-map may have started, which is what this says.
      if (ctl.signal.aborted && !e.status) {
        showToast(t("remap.gaveUp", {s: REMAP_GIVE_UP_MS / 1000}), "warn");
      } else if (e.status === 404 || e.status === 501) {
        state.remapUnsupported = true;
        showToast(e.message ? t("remap.refused", {why: e.message}) : t("remap.noSavedMap"), "err");
      } else if (e.status === 409) {
        showToast(e.message ? t("remap.refused", {why: e.message}) : t("remap.refusedBare"), "warn");
      } else {
        showToast(t("remap.failed", {why: e.message || e}), "err");
      }
    } finally {
      clearTimeout(slow);
      clearTimeout(giveUp);
      if (mine()) state.remapAsk = null;
      updateRemapButton();
    }
  }

  // 3.160: rooms a person names once, kept with the saved map (the brain's
  // GET /rooms and POST /rooms/names). Names are stored by the brain on the
  // robot's own disk, keyed to the saved map; nothing here is uploaded. A row
  // per room under the map: tap its name, type, Enter (2 taps); a
  // suggestion is one tap. Join: the row's Join, then the other room (on
  // the map or its row). Split: the row's Split, then drag a line across it
  // on the map. Every edit names the map version the person saw; a changed
  // map is refused (409) and the rooms reloaded.
  function roomsOffered() {
    return !!(state.connected && state.brainConnected && isSlamMap(state.lastMap));
  }

  function updateRoomsButton() {
    var row = document.querySelector(".rooms-row");
    if (!row) return;
    row.style.display = roomsOffered() || state.roomsOpen ? "" : "none";
  }

  async function openRooms() {
    state.roomsOpen = true;
    state.roomsMode = null;
    state.roomsSel = null;
    document.getElementById("rooms-panel").hidden = false;
    document.getElementById("btn-rooms").style.display = "none";   // button styles beat [hidden]
    await loadRooms();
  }

  function closeRooms() {
    state.roomsOpen = false;
    state.roomsMode = null;
    state.roomsDrag = null;
    document.getElementById("rooms-panel").hidden = true;
    document.getElementById("btn-rooms").style.display = "";
    document.getElementById("world-map").classList.remove("splitting");
    renderMap();
  }

  // The brain sends `cut` and `owner` run-length coded ([value, count, ...]).
  function roomsUnrun(runs) {
    var out = [];
    for (var i = 0; i + 1 < (runs || []).length; i += 2) {
      for (var n = 0; n < runs[i + 1]; n++) out.push(runs[i]);
    }
    return out;
  }

  // Every request is numbered; an answer that is no longer the newest one
  // (a slow reload landing after an edit) is dropped, never shown over it.
  function roomsTake(v, seq) {
    if (seq !== state.roomsSeq) return;
    if (v && v.cut) { v.cut = roomsUnrun(v.cut); v.owner = roomsUnrun(v.owner); }
    state.roomsView = v;
    state.roomsLoadedAt = Date.now();
    var keys = ((v && v.rooms) || []).map(function (r) { return r.key; });
    if (keys.indexOf(state.roomsSel) < 0) state.roomsSel = null;
  }

  async function loadRooms() {
    var seq = state.roomsSeq = (state.roomsSeq || 0) + 1;
    try {
      roomsTake(await brainApi("GET", "/mission/rooms"), seq);
    } catch (e) {
      showToast(t("rooms.loadFailed", {why: e.message || e}), "err");
    }
    renderRooms();
    renderMap();
  }

  async function roomsEdit(body) {
    var v = state.roomsView;
    if (!v || !v.map) return;
    if (state.roomsBusy) { showToast(t("rooms.busy"), "info"); renderRooms(); return; }
    state.roomsBusy = true;
    var seq = state.roomsSeq = (state.roomsSeq || 0) + 1;
    try {
      // The cut and the names' revision the person saw: the map's own
      // version moves while the robot drives, which alone refuses nothing.
      roomsTake(await brainApi("POST", "/mission/rooms/names", Object.assign(
        {frame_id: v.frame_id, cut_hash: v.cut_hash, rev: v.rev}, body)), seq);
    } catch (e) {
      showToast(t(e.status === 409 ? "rooms.refused" : "rooms.failed", {why: e.message || e}),
                e.status === 409 ? "warn" : "err");
      state.roomsMode = null;
      state.roomsBusy = false;
      await loadRooms();
      return;
    }
    state.roomsMode = null;
    state.roomsBusy = false;
    renderRooms();
    renderMap();
  }

  function roomLabel(r, i) {
    return r.name || ("Room " + (i + 1));
  }

  function roomsHint() {
    var v = state.roomsView;
    var rooms = (v && v.rooms) || [];
    var i = rooms.map(function (r) { return r.key; }).indexOf(state.roomsFrom);
    if (state.roomsMode === "merge") {
      return "Tap the room to join with " + (i >= 0 ? roomLabel(rooms[i], i) : "it") + ".";
    }
    if (state.roomsMode === "split") return "Drag a line across the room on the map to split it in two.";
    if (state.roomsMode === "place") return "Tap the map where “" + state.roomsPlaceName + "” is.";
    return "Tap a name to change it. Names are kept on the robot, and in your private backup if it has one.";
  }

  // A mode that asks for the map (join, split, place) brings it into view:
  // the row's button may sit far below it on a phone.
  function roomsMode(mode, from) {
    state.roomsMode = mode;
    state.roomsFrom = from;
    renderRooms();
    var canvas = document.getElementById("world-map");
    if (canvas && canvas.scrollIntoView) canvas.scrollIntoView({block: "center"});
  }

  function roomsButton(text, label, onclick) {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    if (label) b.setAttribute("aria-label", label);
    b.onclick = onclick;
    return b;
  }

  function renderRooms() {
    var v = state.roomsView;
    var list = document.getElementById("rooms-list");
    var lost = document.getElementById("rooms-unplaced");
    var closed = document.getElementById("rooms-closed");
    var hint = document.getElementById("rooms-hint");
    if (!list) return;
    list.textContent = "";
    lost.textContent = "";
    closed.hidden = !(v && v.closed);
    closed.textContent = v && v.closed ? v.closed : "";
    hint.textContent = v && !v.closed ? roomsHint() : "";
    document.getElementById("world-map").classList.toggle("splitting", state.roomsMode === "split");
    if (!v || v.closed) return;
    (v.rooms || []).forEach(function (r, i) {
      var li = document.createElement("li");
      li.dataset.key = r.key;
      li.classList.toggle("selected", state.roomsSel === r.key);
      var input = document.createElement("input");
      input.type = "text";
      input.maxLength = 40;
      input.value = r.name || "";
      input.placeholder = "Room " + (i + 1) + ": name it";
      input.setAttribute("aria-label", "Name for room " + (i + 1));
      input.addEventListener("keydown", function (ev) { if (ev.key === "Enter") input.blur(); });
      input.addEventListener("change", function () {
        if (input.value.trim() !== (r.name || "")) roomsEdit({op: "name", room: r.key, name: input.value});
      });
      input.addEventListener("focus", function () { state.roomsSel = r.key; renderMap(); });
      li.appendChild(input);
      if (!r.name && r.suggestion) {
        var sug = roomsButton("“" + r.suggestion + "” ✓", "Name it " + r.suggestion,
                              function () { roomsEdit({op: "name", room: r.key, name: r.suggestion}); });
        sug.className = "rooms-suggest";
        li.appendChild(sug);
      }
      if (state.roomsMode === "merge" && state.roomsFrom !== r.key) {
        li.appendChild(roomsButton("Join", "Join with " + roomLabel(r, i), function () {
          roomsEdit({op: "merge", room: state.roomsFrom, other: r.key});
        }));
      } else if (!state.roomsMode) {
        li.appendChild(roomsButton("Join…", "Join " + roomLabel(r, i) + " with another room",
                                   function () { roomsMode("merge", r.key); }));
        li.appendChild(roomsButton("Split…", "Split " + roomLabel(r, i) + " in two",
                                   function () { roomsMode("split", r.key); }));
      }
      list.appendChild(li);
    });
    (v.unplaced || []).forEach(function (u) {
      var li = document.createElement("li");
      var txt = document.createElement("span");
      txt.textContent = "“" + u.name + "” wasn’t found after the robot re-mapped.";
      li.appendChild(txt);
      li.appendChild(roomsButton("Place it", "Place " + u.name + " on the map", function () {
        state.roomsPlace = u.index;
        state.roomsPlaceName = u.name;
        roomsMode("place", null);
      }));
      li.appendChild(roomsButton("Forget", "Forget " + u.name, function () {
        roomsEdit({op: "clear", room: u.key});
      }));
      lost.appendChild(li);
    });
    if (state.roomsMode) {
      var li2 = document.createElement("li");
      li2.appendChild(roomsButton("Cancel", null, function () {
        state.roomsMode = null; state.roomsDrag = null; renderRooms(); renderMap();
      }));
      list.appendChild(li2);
    }
  }

  function roomsGeometry(grid) {
    var v = state.roomsView;
    if (!state.roomsOpen || !v || !v.map || !grid) return null;
    var m = v.map;
    if (m.width !== grid.width || m.height !== grid.height
        || m.origin_x_m !== grid.origin_x_m || m.origin_y_m !== grid.origin_y_m) return null;
    return v;
  }

  function roomKeyAt(v, cell) {
    if (cell < 0 || cell >= v.cut.length) return null;
    if (v.owner && v.owner[cell] >= 0) return "s" + v.owner[cell];
    return v.cut[cell] >= 0 ? "c" + v.cut[cell] : null;
  }

  function drawRooms(ctx, grid, scale) {
    var v = roomsGeometry(grid);
    // The map moved on (a new version): fetch the rooms again, at most every
    // 5 s, and never under an edit or a mode the person is in the middle of.
    var cur = state.roomsView;
    var typing = document.activeElement && document.activeElement.closest
      && document.activeElement.closest("#rooms-list");
    if (state.roomsOpen && cur && cur.map && grid && cur.map.map_version !== grid.map_version
        && !state.roomsBusy && !state.roomsMode && !typing
        && Date.now() - (state.roomsLoadedAt || 0) > 5000) {
      state.roomsLoadedAt = Date.now();
      loadRooms();
    }
    if (!v) return;
    var css = getComputedStyle(document.documentElement);
    var edge = (css.getPropertyValue("--accent-primary") || "#5B9DF5").trim();
    var w = grid.width, h = grid.height;
    var keys = new Array(w * h);
    for (var i = 0; i < w * h; i++) keys[i] = roomKeyAt(v, i);
    ctx.save();
    if (state.roomsSel) {
      ctx.globalAlpha = 0.35;
      ctx.fillStyle = edge;
      for (var j = 0; j < w * h; j++) {
        if (keys[j] === state.roomsSel) ctx.fillRect((j % w) * scale, Math.floor(j / w) * scale, scale, scale);
      }
      ctx.globalAlpha = 1;
    }
    ctx.fillStyle = edge;
    for (var y = 0; y < h; y++) {
      for (var x = 0; x < w; x++) {
        var k = keys[y * w + x];
        if (k === null) continue;
        if (x + 1 < w && keys[y * w + x + 1] !== null && keys[y * w + x + 1] !== k) {
          ctx.fillRect((x + 1) * scale - 1, y * scale, 2, scale);
        }
        if (y + 1 < h && keys[(y + 1) * w + x] !== null && keys[(y + 1) * w + x] !== k) {
          ctx.fillRect(x * scale, (y + 1) * scale - 1, scale, 2);
        }
      }
    }
    var ink = (css.getPropertyValue("--text") || "#E8ECEF").trim();
    var halo = (css.getPropertyValue("--bg") || "#12151A").trim();
    // The canvas is drawn at cell size and shown smaller: size the labels
    // for what is on the screen (13 CSS px), not for the canvas.
    var shown = ctx.canvas.getBoundingClientRect().width || ctx.canvas.width;
    ctx.font = Math.round(13 * ctx.canvas.width / shown) + "px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineWidth = Math.max(3, Math.round(3 * ctx.canvas.width / shown));
    (v.rooms || []).forEach(function (r, i) {
      var px = ((r.x_m - grid.origin_x_m) / grid.resolution_m) * scale;
      var py = ((r.y_m - grid.origin_y_m) / grid.resolution_m) * scale;
      var label = roomLabel(r, i);
      ctx.strokeStyle = halo;
      ctx.strokeText(label, px, py);
      ctx.fillStyle = ink;
      ctx.fillText(label, px, py);
    });
    var d = state.roomsDrag;
    if (d && d.x1 !== undefined) {
      ctx.strokeStyle = (css.getPropertyValue("--accent-warn") || "#F2C94C").trim();
      ctx.beginPath();
      ctx.moveTo(d.x0, d.y0);
      ctx.lineTo(d.x1, d.y1);
      ctx.stroke();
    }
    ctx.restore();
  }

  function roomsCanvasPoint(ev) {
    var canvas = document.getElementById("world-map");
    var rect = canvas.getBoundingClientRect();
    return {x: (ev.clientX - rect.left) * (canvas.width / rect.width),
            y: (ev.clientY - rect.top) * (canvas.height / rect.height)};
  }

  function roomsMapTap(px, py, scale) {
    var grid = state.lastMap;
    var v = roomsGeometry(grid);
    if (!v || state.roomsMode === "split") return;
    var cx = Math.floor(px / scale), cy = Math.floor(py / scale);
    if (cx < 0 || cy < 0 || cx >= grid.width || cy >= grid.height) return;
    var key = roomKeyAt(v, cy * grid.width + cx);
    if (!key) return;
    if (state.roomsMode === "merge") {
      if (key !== state.roomsFrom) roomsEdit({op: "merge", room: state.roomsFrom, other: key});
      return;
    }
    if (state.roomsMode === "place") {
      if (key.charAt(0) !== "c") { showToast(t("rooms.placeOnUnnamed"), "info"); return; }
      roomsEdit({op: "place", index: state.roomsPlace, room: key});
      return;
    }
    state.roomsSel = key;
    renderRooms();
    renderMap();
    var row = document.querySelector('#rooms-list li[data-key="' + key + '"] input');
    if (row) row.focus();
  }

  function roomsSplitStart(ev) {
    if (!state.roomsOpen || state.roomsMode !== "split") return;
    var p = roomsCanvasPoint(ev);
    state.roomsDrag = {x0: p.x, y0: p.y};
    // Captured: a mouse drag that strays off the canvas still ends here.
    if (ev.currentTarget && ev.currentTarget.setPointerCapture) {
      try { ev.currentTarget.setPointerCapture(ev.pointerId); } catch (e) { /* not a live pointer */ }
    }
    ev.preventDefault();
  }

  function roomsSplitMove(ev) {
    var d = state.roomsDrag;
    if (!d) return;
    var p = roomsCanvasPoint(ev);
    d.x1 = p.x;
    d.y1 = p.y;
    renderMap();
  }

  function roomsSplitCancel() {
    if (!state.roomsDrag) return;
    state.roomsDrag = null;
    renderMap();
  }

  function roomsSplitEnd(ev) {
    var d = state.roomsDrag;
    if (!d) return;
    state.roomsDrag = null;
    var p = roomsCanvasPoint(ev);
    var grid = state.lastMap;
    var canvas = document.getElementById("world-map");
    var scale = grid ? canvas.width / grid.width : 1;
    if (!grid || Math.hypot(p.x - d.x0, p.y - d.y0) < 2 * scale) {
      showToast(t("rooms.splitShort"), "info");
      renderMap();
      return;
    }
    var m = function (q) {
      return [grid.origin_x_m + (q.x / scale) * grid.resolution_m,
              grid.origin_y_m + (q.y / scale) * grid.resolution_m];
    };
    roomsEdit({op: "split", room: state.roomsFrom, line: [m({x: d.x0, y: d.y0}), m(p)]});
  }

  // 3.161: no-go zones a person draws (the brain's GET/POST /mission/nogo),
  // kept with the saved map on the robot's own disk; nothing here is
  // uploaded. Draw: the panel's Draw, a drag on the map (saved as it ends),
  // Done (3 taps). Wall: the same, a line. Delete: tap the zone, then
  // "Delete zone" (2 taps). Zones show on Drive's map whenever the robot is
  // on a saved map, under the robot's own marks; a zone the robot is inside
  // is paused (the robot server's GET /world/nogo says which) and drawn dashed.
  var NOGO_MIN_M = 0.20, NOGO_RELOAD_MS = 10000;

  function nogoOffered() {
    return !!(state.connected && state.brainConnected && isSlamMap(state.lastMap));
  }

  function updateNogoButton() {
    var row = document.querySelector(".nogo-row");
    if (!row) return;
    row.style.display = nogoOffered() || state.nogoOpen ? "" : "none";
    // Kept fresh while the map shows (a second tab's edit, a new saved map),
    // never under a drag or an edit in flight.
    if (nogoOffered() && !state.nogoBusy && !state.nogoDrag && !state.nogoLoading
        && Date.now() - (state.nogoLoadedAt || 0) > NOGO_RELOAD_MS) {
      loadNogo();
    }
  }

  async function openNogo() {
    state.nogoOpen = true;
    state.nogoMode = null;
    state.nogoSel = null;
    document.getElementById("nogo-panel").hidden = false;
    document.getElementById("btn-nogo").style.display = "none";   // button styles beat [hidden]
    renderNogo();
    await loadNogo();
  }

  function closeNogo() {
    state.nogoOpen = false;
    state.nogoMode = null;
    state.nogoSel = null;
    state.nogoDrag = null;
    document.getElementById("nogo-panel").hidden = true;
    document.getElementById("btn-nogo").style.display = "";
    document.getElementById("world-map").classList.remove("drawing");
    renderMap();
  }

  async function loadNogo() {
    var seq = state.nogoSeq = (state.nogoSeq || 0) + 1;
    var load = state.nogoLoading = {};      // this load's own token (review)
    state.nogoLoadedAt = Date.now();
    try {
      var v = await brainApi("GET", "/mission/nogo");
      var paused = [];
      if (v && v.zones && v.zones.length) {
        try {
          var r = await apiGet("/world/nogo");
          paused = (r && r.bridge && r.bridge.suspended) || [];
        } catch (e) { paused = []; }   // an older robot server: nothing is paused
      }
      if (seq === state.nogoSeq) { state.nogoView = v; state.nogoPaused = paused; }
    } catch (e) {
      if (state.nogoOpen && seq === state.nogoSeq) {
        showToast(t("nogo.loadFailed", {why: e.message || e}), "err");
      }
    } finally {
      if (state.nogoLoading === load) state.nogoLoading = null;
    }
    renderNogo();
    renderMap();
  }

  async function nogoEdit(body, okKey) {
    var v = state.nogoView;
    if (!v || !v.frame_id) return;
    if (state.nogoBusy) { showToast(t("nogo.busy"), "info"); return; }
    state.nogoBusy = true;
    var seq = state.nogoSeq = (state.nogoSeq || 0) + 1;
    try {
      var got = await brainApi("POST", "/mission/nogo",
                               Object.assign({frame_id: v.frame_id, rev: v.rev}, body));
      if (seq === state.nogoSeq) { state.nogoView = got; state.nogoLoadedAt = Date.now(); }
      var sent = got && got.sent;
      if (!sent || sent.accepted === false || sent.sent === false) {
        showToast(t("nogo.notSent", {why: (sent && sent.detail) || "-"}), "warn");
      } else {
        showToast(t(okKey, {control: driveWith()}), "ok");
      }
    } catch (e) {
      showToast(t(e.status === 409 ? "nogo.refused" : "nogo.failed", {why: e.message || e}),
                e.status === 409 ? "warn" : "err");
      state.nogoBusy = false;
      state.nogoMode = null;
      state.nogoSel = null;
      await loadNogo();
      return;
    }
    state.nogoBusy = false;
    state.nogoMode = null;
    state.nogoSel = null;
    renderNogo();
    renderMap();
  }

  function nogoHint() {
    if (state.nogoMode === "area") return "Drag a rectangle on the map over the place to keep out of.";
    if (state.nogoMode === "wall") return "Drag a line on the map where the robot must not cross.";
    if (state.nogoMode === "stairs") return "Drag a rectangle over the stairs. While the robot knows where it is on this map, it won't drive into them, not even with " + driveWith() + ".";
    if (state.nogoSel) return "Delete this zone, or tap another.";
    var n = ((state.nogoView && state.nogoView.zones) || []).length;
    return (n ? n + (n === 1 ? " zone" : " zones") + ". Tap one on the map to delete it. "
              : "No zones yet. ") + "The robot won't plan into a zone; you can still drive it in. "
           + "Stairs are different: the robot never drives into them.";
  }

  function renderNogo() {
    var v = state.nogoView;
    var closed = document.getElementById("nogo-closed");
    if (!closed) return;
    var shut = !!(v && v.closed);
    closed.hidden = !shut;
    closed.textContent = shut ? v.closed : "";
    document.getElementById("nogo-hint").textContent = v && !shut ? nogoHint() : "";
    var paused = nogoPausedIds().length;
    var p = document.getElementById("nogo-paused");
    p.hidden = !paused;
    p.textContent = paused ? "The robot is inside a zone: that zone is paused until it is clear." : "";
    // 3.161.B part 2 (E6): a stored zone over the dock is not in force; say so.
    var dockN = nogoDockIds().length;
    var dk = document.getElementById("nogo-dock");
    dk.hidden = !dockN;
    dk.textContent = !dockN ? "" : (dockN === 1
      ? "A zone covers the robot's dock, so the robot ignores it. Delete it, or draw it clear of the dock."
      : dockN + " zones cover the robot's dock, so the robot ignores them. Delete them, or draw them clear of the dock.");
    var full = v && v.zones && v.max && v.zones.length >= v.max;
    var tools = !shut && !!v;
    var draw = document.getElementById("nogo-draw"), wall = document.getElementById("nogo-wall");
    var stairs = document.getElementById("nogo-stairs");
    // style.display, not [hidden]: the buttons' own display rule beats it.
    var show = function (el, on) { el.hidden = !on; el.style.display = on ? "" : "none"; };
    show(draw, tools && !state.nogoSel);
    show(wall, tools && !state.nogoSel);
    show(stairs, tools && !state.nogoSel);
    draw.disabled = wall.disabled = stairs.disabled = !!full;
    draw.classList.toggle("active", state.nogoMode === "area");
    wall.classList.toggle("active", state.nogoMode === "wall");
    stairs.classList.toggle("active", state.nogoMode === "stairs");
    show(document.getElementById("nogo-delete"), tools && !!state.nogoSel);
    show(document.getElementById("nogo-cancel"), tools && !!(state.nogoSel || state.nogoMode));
    document.getElementById("world-map").classList.toggle("drawing", !!state.nogoMode);
  }

  function nogoSetMode(mode) {
    state.nogoMode = state.nogoMode === mode ? null : mode;
    state.nogoSel = null;
    renderNogo();
    renderMap();
    var canvas = document.getElementById("world-map");
    if (state.nogoMode && canvas && canvas.scrollIntoView) canvas.scrollIntoView({block: "center"});
  }

  function nogoZones(grid) {
    var v = state.nogoView;
    if (!v || !v.zones || !grid || !isSlamMap(grid)) return [];
    // Another saved map's zones are never drawn over this one (review).
    var p = state.lastPose;
    if (p && p.frame_id !== undefined && p.frame_id !== v.frame_id) return [];
    return v.zones;
  }

  function nogoZoneAt(grid, px, py, scale) {
    var x = grid.origin_x_m + (px / scale) * grid.resolution_m;
    var y = grid.origin_y_m + (py / scale) * grid.resolution_m;
    var pad = grid.resolution_m;      // a thin wall is still tappable
    var zs = nogoZones(grid);
    for (var i = zs.length - 1; i >= 0; i--) {
      var z = zs[i];
      if (x >= z.x0 - pad && x <= z.x1 + pad && y >= z.y0 - pad && y <= z.y1 + pad) return z;
    }
    return null;
  }

  // 3.243: the bridge leaves a zone the robot is in out of nav2's mask (D4),
  // but a stairs zone stays a hard stop in the robot server: never shown paused.
  function nogoPausedIds() {
    var v = state.nogoView;
    var stairs = ((v && v.zones) || []).filter(function (z) { return z.kind === "stairs"; })
      .map(function (z) { return z.id; });
    return (state.nogoPaused || []).filter(function (id) { return stairs.indexOf(id) < 0; });
  }

  function nogoDockIds() {
    var v = state.nogoView;
    return ((v && v.dock_conflicts) || []).map(function (d) { return d.id; });
  }

  function drawNogo(ctx, grid, scale) {
    var zs = nogoZones(grid);
    var d = state.nogoDrag;
    if (!zs.length && !(d && d.x1 !== undefined)) return;
    var css = getComputedStyle(document.documentElement);
    var col = (css.getPropertyValue("--map-nogo") || "#FF5C7A").trim();
    var stairsCol = (css.getPropertyValue("--map-stairs") || "#FF9F1C").trim();
    var paused = nogoPausedIds().concat(nogoDockIds());   // both drawn dashed: not in force
    var k = scale / grid.resolution_m;
    ctx.save();
    zs.forEach(function (z) {
      var x = (z.x0 - grid.origin_x_m) * k, y = (z.y0 - grid.origin_y_m) * k;
      var w = (z.x1 - z.x0) * k, h = (z.y1 - z.y0) * k;
      var isStairs = z.kind === "stairs";
      var off = !isStairs && paused.indexOf(z.id) >= 0;
      var c = isStairs ? stairsCol : col;
      ctx.globalAlpha = off ? 0.15 : (isStairs ? 0.35 : 0.5);
      ctx.fillStyle = c;
      ctx.fillRect(x, y, w, h);
      ctx.globalAlpha = 1;
      if (isStairs) {                   // 3.243: hatched, so it reads as a drop
        ctx.save();
        ctx.beginPath();
        ctx.rect(x, y, w, h);
        ctx.clip();
        ctx.strokeStyle = c;
        ctx.lineWidth = Math.max(1.5, scale * 0.2);
        var step = Math.max(6, scale * 1.2);
        for (var s = -h; s < w; s += step) {
          ctx.beginPath(); ctx.moveTo(x + s, y + h); ctx.lineTo(x + s + h, y); ctx.stroke();
        }
        ctx.restore();
      }
      ctx.lineWidth = state.nogoSel === z.id ? Math.max(4, scale * 0.6) : Math.max(2.5, scale * 0.35);
      ctx.setLineDash(off ? [scale, scale * 0.6] : []);
      ctx.strokeStyle = c;
      ctx.strokeRect(x, y, w, h);
      ctx.setLineDash([]);
    });
    if (d && d.x1 !== undefined) {
      ctx.strokeStyle = d.mode === "stairs" ? stairsCol : col;
      ctx.lineWidth = Math.max(2, scale * 0.3);
      ctx.setLineDash([scale * 0.8, scale * 0.5]);
      if (d.mode === "wall") {
        ctx.beginPath(); ctx.moveTo(d.x0, d.y0); ctx.lineTo(d.x1, d.y1); ctx.stroke();
      } else {
        ctx.strokeRect(Math.min(d.x0, d.x1), Math.min(d.y0, d.y1),
                       Math.abs(d.x1 - d.x0), Math.abs(d.y1 - d.y0));
      }
    }
    ctx.restore();
  }

  function nogoMapTap(px, py, scale) {
    var grid = state.lastMap;
    if (!grid || state.nogoMode) return;
    var z = nogoZoneAt(grid, px, py, scale);
    state.nogoSel = z ? z.id : null;
    renderNogo();
    renderMap();
  }

  function nogoDragStart(ev) {
    if (!state.nogoOpen || !state.nogoMode) return;
    var p = roomsCanvasPoint(ev);
    state.nogoDrag = {x0: p.x, y0: p.y, mode: state.nogoMode};
    if (ev.currentTarget && ev.currentTarget.setPointerCapture) {
      try { ev.currentTarget.setPointerCapture(ev.pointerId); } catch (e) { /* not a live pointer */ }
    }
    ev.preventDefault();
  }

  function nogoDragMove(ev) {
    var d = state.nogoDrag;
    if (!d) return;
    var p = roomsCanvasPoint(ev);
    d.x1 = p.x;
    d.y1 = p.y;
    renderMap();
  }

  function nogoDragCancel() {
    if (!state.nogoDrag) return;
    state.nogoDrag = null;
    renderMap();
  }

  function nogoDragEnd(ev) {
    var d = state.nogoDrag;
    if (!d) return;
    state.nogoDrag = null;
    var grid = state.lastMap;
    if (!grid) { renderMap(); return; }
    var p = roomsCanvasPoint(ev);
    var canvas = document.getElementById("world-map");
    var scale = canvas.width / grid.width;
    var m = function (q) {
      return [grid.origin_x_m + (q.x / scale) * grid.resolution_m,
              grid.origin_y_m + (q.y / scale) * grid.resolution_m];
    };
    var a = m({x: d.x0, y: d.y0}), b = m(p);
    var dx = Math.abs(b[0] - a[0]), dy = Math.abs(b[1] - a[1]);
    if (d.mode === "wall" ? Math.max(dx, dy) < NOGO_MIN_M : Math.min(dx, dy) < NOGO_MIN_M) {
      showToast(t("nogo.short"), "info");
      renderMap();
      return;
    }
    if (d.mode === "wall") nogoEdit({op: "add", line: [a, b]}, "nogo.saved");
    else if (d.mode === "stairs") {
      nogoEdit({op: "add", zone: {x0: a[0], y0: a[1], x1: b[0], y1: b[1], kind: "stairs"}},
               "nogo.stairsSaved");
    } else nogoEdit({op: "add", zone: {x0: a[0], y0: a[1], x1: b[0], y1: b[1]}}, "nogo.saved");
  }

  function renderMap() {
    var canvas = document.getElementById("world-map");
    var readout = document.getElementById("map-readout");
    updateRemapButton();
    updateRoomsButton();
    updateNogoButton();
    if (!canvas || !readout) return;

    var ctx = canvas.getContext("2d");
    var grid = state.lastMap;

    drawMapInset(null);
    if (state.worldUnsupported) {
      canvas.width = 0; canvas.height = 0;
      readout.textContent = "map: not reported by this server";
      return;
    }
    if (!grid || !grid.usable) {
      canvas.width = 0; canvas.height = 0;
      // Three different nothings, said as three different things. "No
      // mapper" is a fact a planner works with (1.5's bootstrap rule);
      // "not connected" is not, and neither is an empty canvas.
      readout.textContent = !state.connected ? "map: not connected"
        : (grid ? "map: no mapper on this backend" : "map: not reported yet");
      return;
    }

    // One canvas pixel per cell, scaled up by CSS. `image-rendering:
    // pixelated` keeps a cell a cell -- smoothing would interpolate
    // between "seen floor" and "never seen" and draw a confidence the
    // map does not have.
    var SCALE = Math.max(4, Math.min(16, Math.floor(280 / grid.width)));
    canvas.width = grid.width * SCALE;
    canvas.height = grid.height * SCALE;

    var css = getComputedStyle(document.documentElement);
    var COLOR = {};
    // The map's OWN palette, never --wall/--floor: those are UI chrome,
    // and sim/renderer.py already paid for borrowing them once (every
    // sim frame came back to the model as "very dark and unclear").
    COLOR[CELL_UNKNOWN] = (css.getPropertyValue("--map-unknown") || "#171B22").trim();
    COLOR[CELL_FREE] = (css.getPropertyValue("--map-free") || "#35505F").trim();
    COLOR[CELL_OCCUPIED] = (css.getPropertyValue("--map-wall") || "#8FA0B8").trim();

    for (var y = 0; y < grid.height; y++) {
      for (var x = 0; x < grid.width; x++) {
        var cell = grid.cells[y * grid.width + x];
        ctx.fillStyle = COLOR[cell] || COLOR[CELL_UNKNOWN];
        ctx.fillRect(x * SCALE, y * SCALE, SCALE, SCALE);
      }
    }

    // R5: when the map is SLAM's, draw the TRUTH as an outlined ghost
    // under the estimate. The gap between the two is the error; on a sim
    // map the two are the same number and nothing extra is drawn.
    var werr = state.lastWorldError;
    var slam = typeof grid.map_id === "string" && grid.map_id.indexOf("slam-") === 0;
    if (slam && werr && werr.usable && werr.truth) {
      drawPose(ctx, grid, SCALE, werr.truth, "ghost");
    }
    drawNogo(ctx, grid, SCALE);       // 3.161: under the robot's own marks
    drawGoal(ctx, grid, SCALE);
    drawAsk(ctx, grid, SCALE);
    drawRooms(ctx, grid, SCALE);
    drawMapInset(canvas, grid, SCALE);       // before the robot's mark: it has its own
    drawPose(ctx, grid, SCALE, state.lastPose, "estimate");
    canvas.classList.toggle("tappable", !!state.brainAskOpen
      || (isSlamMap(grid) && !state.goalsUnsupported));

    var seen = 0;
    for (var i = 0; i < grid.cells.length; i++) {
      if (grid.cells[i] !== CELL_UNKNOWN) seen++;
    }
    var pct = Math.round((100 * seen) / grid.cells.length);
    readout.innerHTML = "map: " + seen + "/" + grid.cells.length + " cells seen (" +
      pct + "%) \u00b7 " + Math.round(grid.resolution_m * 100) + "cm cells \u00b7 " +
      // The map's id is an engineer's readout (3.160 found it read as jargon
      // in operator mode on a SLAM map, M5): Engineer mode only.
      '<span class="src eng-only">' + grid.map_id + " v" + grid.map_version + "</span>" +
      slamErrorText(slam ? werr : null) + (state.roomsOpen ? "<br>tap a room to pick it"
        : state.nogoOpen ? "<br>" + (state.nogoMode ? "drag on the map" : "tap a zone to pick it")
        : state.brainAskOpen ? askText() : goalText(grid));
  }

  // 3.398.B: the map around the robot, small, over a corner of the camera
  // view, so a person driving sees both move. INSET_M metres across, north
  // up like the map below. Nothing without a pose on this map.
  const INSET_W = 96, INSET_H = 72, INSET_M = 4;
  function drawMapInset(canvas, grid, scale) {
    const el = document.getElementById("map-inset");
    const pose = state.lastPose;
    if (!state.connected || !canvas || !pose || !pose.usable || pose.map_id !== grid.map_id) {
      el.hidden = true;
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    el.width = INSET_W * dpr;
    el.height = INSET_H * dpr;
    const ctx = el.getContext("2d");
    const css = getComputedStyle(document.documentElement);
    ctx.fillStyle = css.getPropertyValue("--map-unknown").trim();
    ctx.fillRect(0, 0, el.width, el.height);
    const perM = scale / grid.resolution_m;                 // the map canvas's pixels a metre
    const k = el.width / (INSET_M * perM);
    const cx = (pose.x_m - grid.origin_x_m) * perM, cy = (pose.y_m - grid.origin_y_m) * perM;
    ctx.imageSmoothingEnabled = false;
    ctx.setTransform(k, 0, 0, k, el.width / 2 - cx * k, el.height / 2 - cy * k);
    ctx.drawImage(canvas, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, el.width / 2, el.height / 2);
    ctx.beginPath();
    if (Number.isFinite(pose.heading_deg)) {
      ctx.rotate((pose.heading_deg - 90) * Math.PI / 180);    // drawPose()'s compass conversion
      ctx.moveTo(9, 0); ctx.lineTo(-6, 6); ctx.lineTo(-6, -6); ctx.closePath();
    } else ctx.arc(0, 0, 5, 0, 2 * Math.PI);                  // no heading: a dot, no arrow
    ctx.fillStyle = css.getPropertyValue("--accent-primary").trim();
    ctx.strokeStyle = css.getPropertyValue("--map-truth").trim();
    ctx.lineWidth = 1.5;
    ctx.fill(); ctx.stroke();
    el.hidden = false;
  }

  // "SLAM error 4.2 cm / 1.1° · odometry alone 45 cm / 39°" -- the one
  // number PLAN-ros-alignment.md section 2 says the twin can show and a real
  // room cannot. Nothing at all when there is no truth to compare against.
  function slamErrorText(werr) {
    if (!werr || !werr.usable || werr.position_error_m == null) return "";
    var line = '<br><span class="slam-error">SLAM error ' +
      (werr.position_error_m * 100).toFixed(1) + " cm / " +
      Math.abs(werr.heading_error_deg).toFixed(1) + "\u00b0";
    if (werr.odom_position_error_m != null) {
      line += " \u00b7 odometry alone " + (werr.odom_position_error_m * 100).toFixed(0) +
        " cm / " + Math.abs(werr.odom_heading_error_deg).toFixed(0) + "\u00b0";
    }
    return line + " \u00b7 outline = truth</span>";
  }

  function drawPose(ctx, grid, scale, pose, style) {
    // A pose that is not usable draws NOTHING. Not a dot at the origin:
    // (0, 0) is a perfectly valid pose and a map showing the robot
    // confidently in the corner of a house it cannot localise in is worse
    // than a map showing no robot at all.
    if (!pose || !pose.usable) return;
    // Coordinates from another map. The ghost is the TRUTH, which is in the
    // house frame every sim map shares and carries no map_id of its own.
    if (style !== "ghost" && pose.map_id !== grid.map_id) return;

    // Metres -> cells -> canvas pixels, via the map's own origin and
    // resolution. Never assume the grid starts at (0,0) in metres: a
    // mapper extends its grid westward when it finds a room there.
    var cx = ((pose.x_m - grid.origin_x_m) / grid.resolution_m) * scale;
    var cy = ((pose.y_m - grid.origin_y_m) / grid.resolution_m) * scale;

    // heading_deg is a COMPASS bearing -- clockwise, 0 = north = -y here.
    // Converting it wrong looks right at 0 and 180, which is why this
    // conversion is written once and commented rather than inlined twice.
    var rad = (pose.heading_deg - 90) * Math.PI / 180;
    var r = Math.max(3, scale * 0.6);

    ctx.save();
    ctx.translate(cx, cy);
    ctx.beginPath();
    if (Number.isFinite(pose.heading_deg)) {
      ctx.rotate(rad);
      ctx.moveTo(r, 0);
      ctx.lineTo(-r * 0.7, r * 0.6);
      ctx.lineTo(-r * 0.7, -r * 0.6);
      ctx.closePath();
    } else ctx.arc(0, 0, r * 0.7, 0, 2 * Math.PI);      // no heading: a dot, no arrow
    var css = getComputedStyle(document.documentElement);
    if (style === "ghost") {
      ctx.lineWidth = Math.max(1.5, scale * 0.15);
      ctx.strokeStyle = (css.getPropertyValue("--map-truth") || "#f5f7fa").trim();
      ctx.stroke();
    } else {
      ctx.fillStyle = (css.getPropertyValue("--accent") || "#4da3ff").trim();
      ctx.fill();
    }
    ctx.restore();
  }

  function renderDepth() {
    var strip = document.getElementById("depth-strip");
    var readout = document.getElementById("depth-readout");
    if (!strip || !readout) return;

    var grid = state.lastDepth;
    if (!grid || !grid.zones || !grid.zones.length) {
      strip.innerHTML = "";
      readout.textContent = state.depthUnsupported
        ? "depth: not reported by this server"
        : (state.connected ? "depth: no zones reported" : "depth: not connected");
      return;
    }

    // Phase M3: `path` is the safety layer's own reduction, computed
    // server-side and rendered here. A pre-M3 server sends no `path`, in
    // which case no zone is marked and the readout falls back to the
    // nearest zone anywhere -- which is a description, not the veto.
    var path = grid.path || null;
    var isPath = {};
    if (path && path.indices) path.indices.forEach(function (i) { isPath[i] = true; });
    strip.classList.toggle("blocked", !!(path && path.blocked));

    strip.innerHTML = grid.zones.map(function (z, i) {
      var s = depthZoneStyle(z);
      var title = z.status === "range" ? Math.round(z.distance_cm) + "cm" : z.status;
      if (isPath[i]) title += " (path)";
      return '<div class="' + s.cls + (isPath[i] ? " path" : "") +
             '" style="' + s.css + '" title="' + title + '"></div>';
    }).join("");

    var measured = grid.zones.filter(function (z) { return z.status === "range"; });
    var unusable = grid.zones.filter(function (z) { return z.status === "unusable"; }).length;
    var shape = grid.rows + "\u00d7" + grid.cols;

    if (!measured.length && !path) {
      // Says which kind of nothing this is. "No depth sensor" and "the
      // sensor is blind right now" are the distinction M3 is built on, and
      // a strip that showed one grey bar for both would erase it.
      readout.textContent = unusable === grid.zones.length
        ? "depth: no sensor (" + grid.zones.length + " zones unusable)"
        : "depth: nothing within range";
      return;
    }

    if (!path) {
      var nearest = Math.min.apply(null, measured.map(function (z) { return z.distance_cm; }));
      readout.textContent = "depth: " + shape + ", nearest " + Math.round(nearest) + "cm" +
        (unusable ? ", " + unusable + " unusable" : "");
      return;
    }

    // What the veto reads, and where it got it. The source matters as much
    // as the number: "the grid answered" and "every path zone was blind so
    // this is the old single beam" are the same centimetres and very
    // different situations.
    var SOURCE_LABEL = {
      depth_grid: "path zones",
      depth_grid_no_target: "path zones",
      distance_sensor: "fallback: single beam",
    };
    var body;
    if (path.clearance_cm === null || path.clearance_cm === undefined) {
      body = "path clear beyond range";
    } else {
      body = "path " + Math.round(path.clearance_cm) + "cm";
      if (path.blocked) {
        body = '<span class="veto">' + body + " \u2014 FORWARD vetoed</span>";
      }
    }
    readout.innerHTML = "depth: " + shape + ", " + body +
      ' <span class="src">(' + (SOURCE_LABEL[path.source] || path.source) +
      (unusable ? ", " + unusable + " unusable" : "") + ")</span>";
  }



  // ---------- action execution -- talks to robot/server.py for movement,   ----------
  // ---------- sensing, and safety; the twin no longer computes any of this ----------

  function logEntry(action, executed, extra, reason) {
    state.step += 1;
    const room = state.lastFrame ? state.lastFrame.room : "unknown";
    state.log.push({ step: state.step, action: action, executed: executed, room: room,
                     extra: extra || "", reason: reason || "" });
    renderLog();
    // 3.399.C: the server's own detail, from the log's "LABEL, dash, detail".
    const x = String(extra || "");
    const cut = x.indexOf(" \u2014 ");
    const detail = !reason ? x : cut >= 0 ? x.slice(cut + 3)
      : x.replace(/^(?:refused|not delivered): /, "");
    noteRefusal(action, executed, reason, detail);
  }

  function recordObservation(frame) {
    if (!frame) return;                // a late answer (fetchFrame())
    if (frame.room !== "unknown") {
      state.searchedRooms.add(frame.room);
    }
    // The target a local loop was hunting used to be read from this page's
    // own state. The only mission now is the brain service's, so the twin
    // records what it SAW and lets the mission decide what "found" means.
    const activeTarget = state.brainTarget;
    frame.objectsVisible.forEach(function (obj) {
      state.sightings.push({ step: state.step, object: obj, room: frame.room });
      if (activeTarget && !state.found && obj.toLowerCase().indexOf(activeTarget) !== -1) {
        state.found = true;
        state.foundSighting = { object: obj, room: frame.room, step: state.step };
      }
    });
  }

  // Used by both the manual D-pad and the autonomous loop -- sends one
  // action to the server, logs the (server-authoritative) executed/veto
  // result, then refreshes the frame for rendering. Mirrors
  // brain/agent.py's ConstrainedAgent.step(): execute, then observe.
  // `place`: the tap's, among those that may be open (3.399.AD). It is free once the
  // robot has answered, not once the frame is in.
  async function commitAction(action, driver, extra, place) {
    let resp;
    try { resp = await sendAction(action, driver, extra); }
    finally { if (place) place.done(); }
    const executed = resp.executed !== false;
    if (!executed && refusalKind(resp.reason) === "veto") {
      state.safetyFlashUntil = performance.now() + SAFETY_FLASH_MS;   // monotonic, as the timer
      // 3.86: drawn now, not when the next frame lands -- over the tunnel a
      // frame can take longer than the flash, and a veto then never showed --
      // and cleared by one timer when it ends.
      renderTelemetry(state.lastFrame);
      setTimeout(function () { renderTelemetry(state.lastFrame); }, SAFETY_FLASH_MS + 10);
    }
    // Phase M4: the reason is what a person can act on. "SAFETY VETO" was
    // the only thing this ever said, so a move refused because someone
    // else had taken the robot looked identical to one refused for being
    // about to hit a wall -- two situations with opposite responses.
    logEntry(actionLabel(action, extra), executed, executed ? "" : refusalText(resp), resp.reason);

    // The action was delivered; a frame that does not come back is the
    // watchdog readout's to report, not a failed press (3.76).
    let frame = null;
    try {
      frame = await fetchFrame();
      recordObservation(frame);
      render(frame);
    } catch (e) { /* renderWatchdog() says the robot is unreachable */ }
    return { executed: executed, frame: frame };
  }

  // A turn names its angle in the log: once a turn can be 15 degrees, a
  // bare "LEFT" no longer says what happened.
  function actionLabel(action, extra) {
    return extra && extra.angle ? action + " " + extra.angle + "\u00B0" : action;
  }

  // 3.399.AD: a tap over the cap. It is not sent, now or later: a move that goes
  // out long after the finger is worse than none. Said at once, in Drive's line
  // beside the controls, and once in the log. No toast.
  const TAP_NOTE_MS = 3000;
  function tapNotSent(label, words) {
    words = words || t("tap.overCap", {action: label, n: taps.most});
    state.tapNote = { words: words, until: performance.now() + TAP_NOTE_MS };
    logEntry(label, false, words, "over_cap");
    renderDriveNote();
    setTimeout(renderDriveNote, TAP_NOTE_MS + 10);
    return words;
  }

  const REFUSAL_LABEL = {
    safety_distance: "SAFETY VETO",
    preempted: "PREEMPTED",
    unreachable: "NOT SENT",       // 3.76: the press never reached the robot
    rejected: "REJECTED",          // 3.76: the server answered with an error
    over_cap: "NOT SENT",          // 3.399.AD: this page had TAPS_OPEN taps open
    no_answer: "NO ANSWER",        // 3.399.AD: given up; it may have been carried out
    watchdog: "WATCHDOG",
    // 3.82/3.84: a Stop overtook the press after it was sent, so it was not
    // carried out -- a Stop, not a veto.
    stopped: "STOPPED",
    // 3.84: the brain, refused because a person pressed Stop (the brain
    // refusal readout; a person's own press never gets it).
    person_stop: "STOPPED BY A PERSON",
    // 3.34 / 3.24: faults of the robot itself, not vetoes.
    no_feedback: "NO WHEEL FEEDBACK",
    ros_unavailable: "ROS DOWN",
    // 3.137: the battery ladder took autonomy (or everything) away.
    battery_reserve: "BATTERY RESERVE",
    battery_poweroff: "POWERING OFF",
    battery_check: "BATTERY CHECK",
    // 3.170: a person asked for a shutdown.
    shutting_down: "SHUTTING DOWN",
  };

  // 3.86: what a refusal is called. A reason the twin does not know is shown
  // by its own name, in words, never as a veto; only a server too old to
  // send a reason (every refusal then was a veto) reads VETOED.
  function refusalLabel(reason) {
    if (!reason) return "VETOED";
    return Object.prototype.hasOwnProperty.call(REFUSAL_LABEL, reason)
      ? REFUSAL_LABEL[reason] : String(reason).replace(/_/g, " ").toUpperCase();
  }

  // 3.86: what kind a refusal is, which decides its colour and whether the
  // Safety line flashes VETOED. "veto" (the alarm colour, and the flash) for
  // a safety veto, or a server too old to name its refusals; "calm" (no
  // colour) when nothing is wrong -- a Stop, someone else driving; "fault"
  // (the warning colour) for a fault of the robot, a press that never reached
  // it or was answered an error (a lost STOP must stand out, 3.76 D), a reason
  // the twin does not know. "watchdog" keeps the alarm colour every refusal
  // had before 3.86, without the flash, and only a server older than 3.164
  // shows it: that server records it after any silence, so a hang cannot be
  // told from an end. Since 3.164 the watchdog row says which.
  const CALM_REFUSALS = { stopped: true, person_stop: true, preempted: true, over_cap: true };
  // The colour class of each kind, the same name on the readout and the log.
  const REFUSAL_KIND_CLASS = { veto: "alert", watchdog: "alert", fault: "warn", calm: null };
  function refusalKind(reason) {
    if (!reason || reason === "safety_distance") return "veto";
    if (reason === "watchdog") return "watchdog";
    return Object.prototype.hasOwnProperty.call(CALM_REFUSALS, reason) ? "calm" : "fault";
  }

  function refusalText(resp) {
    if (!resp.reason) return resp.detail || "SAFETY VETO";    // an old server
    const label = refusalLabel(resp.reason);
    return resp.detail ? label + " \u2014 " + resp.detail : label;
  }

  function driveStop() {
    if (!state.connected) return null;
    manualAction("STOP");
    return "stop";
  }
  // `tap`: a STOP that is part of a larger one, which says how it went.
  async function manualAction(action, tap) {
    if (!state.connected) return;
    let extra = (action === "LEFT" || action === "RIGHT")
      ? { angle: state.turnStepDeg } : undefined;
    if (action === "TILT_UP" || action === "TILT_DOWN") {
      // 3.220.C: a tap is one tilt step; the robot has no tilt verb but that.
      extra = { angle: CAMERA_HOLD[action].deg };
      action = "TILT_STEP";
    }
    // 3.132 F2: a Start waits out this press's hold on the robot, and a
    // STOP cancels a Start that is waiting.
    // A STOP claims nothing (it ends autonomy), so it is no hold to wait out.
    const holds = action !== "STOP";
    const place = holds ? taps.take(state.serverUrl) : null;
    if (holds && !place) { tapNotSent(actionLabel(action, extra)); return; }
    if (!holds) {                                      // 3.399.R: one tap, whatever it sends
      stopsMeant++;
      extra = { stopTap: tap || stopTap() };
      if (!tap) sayStop(extra.stopTap, null);
    }
    // 3.219: STOP ends a held press first, so no drive post follows it.
    if (!holds) holdEnd("stop", extra.stopTap);
    if (!holds) personStopped();
    if (holds) state.dpadInFlight++;
    try {
      await commitAction(action, DRIVER_DPAD, extra, place);
    } catch (e) {
      // 3.76: a press that failed said nothing at all -- for STOP, a person
      // could not tell a stop from one that was lost. A status means the
      // robot server answered and refused (a wrong secret, a bad request);
      // none means it was never reached.
      if (e.noAnswer) { sayNoAnswer(actionLabel(action, extra), actionWords(action), e); return; }
      const answered = typeof e.status === "number";
      logEntry(action, false, (answered ? "refused: " : "not delivered: ") + (e.message || e),
               answered ? "rejected" : "unreachable");
      if (holds) {                    // a STOP's words are sayStop()'s
        showToast(t(answered ? "drive.refused" : "drive.notSent",
                    {action: actionWords(action), status: e.status, why: e.message || e}), "err");
      }
    } finally {
      if (holds) {
        state.dpadInFlight--;
        state.dpadDoneAt = performance.now();
      }
    }
  }

  // ---------- 3.219: press and hold to drive ----------
  // A press held past HOLD_START_MS drives until it ends; a shorter one is a
  // tap and stays today's one verb (its click). A hold is the robot's
  // standing command, POST /wheels as `twin-dpad`: arbitrated (M4) and vetted
  // like /action, re-vetted by the 20 Hz wheel loop, zeroed by the watchdog
  // when the posts stop. No route of its own (CLAUDE.md rules 4, M4).
  const HOLD_START_MS = 300;
  const HOLD_REFRESH_MS = 250;        // well inside the 1 s watchdog
  const HOLD_STRAIGHT_M_S = 0.30;     // a FORWARD verb's speed (speed 50)
  const HOLD_TURN_RAD_S = 1.2;        // a turn verb's body rate
  const HOLD_SIGNS = { FORWARD: [1, 1], REVERSE: [-1, -1], LEFT: [-1, 1], RIGHT: [1, -1] };
  // 3.220.B: a held look pans in steps, one at a time and at most one per
  // LOOK_HOLD_STEP_MS (~6.7 a second, inside the 20 Hz the board's Wi-Fi
  // route held, 3.217), until release or the limit. A tap stays the verb.
  // 3.220.C: the tilt buttons too, through the same hold (5 deg a step).
  const CAMERA_HOLD = {
    LOOK_LEFT: { verb: "LOOK_STEP", deg: -10, goal: "goal_pan_deg", now: "pan_deg", limit: 90 },
    LOOK_RIGHT: { verb: "LOOK_STEP", deg: 10, goal: "goal_pan_deg", now: "pan_deg", limit: 90 },
    TILT_UP: { verb: "TILT_STEP", deg: 5, goal: "goal_tilt_deg", now: "tilt_deg", limit: 30 },
    TILT_DOWN: { verb: "TILT_STEP", deg: -5, goal: "goal_tilt_deg", now: "tilt_deg", limit: 30 },
  };
  const LOOK_HOLD_STEP_MS = 150;
  const hold = {
    action: null, btn: null, pointerId: null, timer: null, refresh: null, look: false,
    driving: false, gen: 0, chain: Promise.resolve(), inFlight: 0,
    startedAt: 0, geometry: null, geometryFor: null, geometryAnswered: false, pending: 0,
    // The button whose press drove: its trailing click is no tap, however
    // long after the hold ended the finger lifts (review).
    swallowBtn: null,
    rosFor: null,       // a server that refused a hold `not_the_actuator`
  };

  // Under `drive: ros` only ROS's actuator writes /wheels: a person's press
  // stays a tap (its verb goes through the ROS chain).
  function holdRefusedHere() {
    const h = state.lastAuthorityHealth;
    return hold.rosFor === state.serverUrl
      || !!(h && h.drive && h.drive.mode === "ros");
  }

  // The robot's wheel radius and track, from its own GET /wheels: the hold's
  // speeds are the verbs', in wheel rad/s. null for a body with no wheels it
  // can name (a phone, a replay): its presses stay taps.
  const GEOMETRY_ANSWER_MS = 3000;      // no answer by then counts as a failed read
  function holdGeometry() {
    if (hold.geometryFor !== state.serverUrl) {
      hold.geometryFor = state.serverUrl;
      // 3.399.AE: the press posts nothing until it is in, so it waits for no place.
      hold.geometry = apiGet("/wheels", GEOMETRY_ANSWER_MS, null, { beside: true }).then(function (w) {
        hold.geometryAnswered = true;
        const r = w && w.wheel_radius_m, tr = w && w.track_width_m;
        if (w && w.usable && r > 0 && tr > 0) return { r: r, track: tr };
        hold.geometryFor = null;       // asked again next press (a board not yet heard)
        return null;
      }).catch(function () {
        hold.geometryAnswered = false;
        hold.geometryFor = null;
        return null;
      });
    }
    return hold.geometry;
  }

  function holdSpeeds(action, g) {
    const s = HOLD_SIGNS[action];
    const w = (action === "FORWARD" || action === "REVERSE")
      ? HOLD_STRAIGHT_M_S / g.r : HOLD_TURN_RAD_S * g.track / 2 / g.r;
    return { left_rad_s: s[0] * w, right_rad_s: s[1] * w };
  }

  // Every hold post goes through one chain, so a release's zero can never
  // overtake the drive post before it.
  function holdEnqueue(fn) {
    hold.chain = hold.chain.then(fn, fn).catch(function () {});
    return hold.chain;
  }

  function holdPost(gen, body) {
    // At most one post waiting: over a slow tunnel a refresh behind a slow
    // post would only queue a staler copy of the same command (review).
    if (hold.pending > 0) return hold.chain;
    hold.pending++;
    return holdEnqueue(async function () {
      hold.pending--;
      if (gen !== hold.gen || !hold.driving) return;   // ended while queued
      // 3.335.C: the joystick's command changes while held, so its body is
      // read now, when the post goes out, never when it was queued.
      const sent = typeof body === "function" ? body() : body;
      if (!sent) return;
      hold.inFlight++;
      try {
        const r = await apiPost("/wheels", sent, { "x-driver": DRIVER_DPAD });
        if (r.executed === false && gen === hold.gen) {
          logEntry(hold.action + " (held)", false, refusalText(r), r.reason);
          if (r.reason === "not_the_actuator") hold.rosFor = state.serverUrl;
          holdEnd("refused");
          if (r.reason === "not_the_actuator") updateJoystick();   // 3.335.C: off at once
        } else if (r.clamped && gen === hold.gen && !hold.vetoLogged) {
          hold.vetoLogged = true;
          logEntry(hold.action + " (held)", false, "SAFETY VETO — " + r.clamped,
                   "safety_distance");
          state.safetyFlashUntil = performance.now() + SAFETY_FLASH_MS;
          renderTelemetry(state.lastFrame);
          setTimeout(function () { renderTelemetry(state.lastFrame); }, SAFETY_FLASH_MS + 10);
        }
      } catch (e) {
        if (gen === hold.gen) {
          const answered = typeof e.status === "number";
          logEntry(hold.action + " (held)", false,
                   (answered ? "refused: " : "not delivered: ") + (e.message || e),
                   answered ? "rejected" : "unreachable");
          showToast(t(answered ? "drive.refused" : "drive.notSent",
                      {action: actionWords(hold.action), status: e.status, why: e.message || e}),
                    "err");
          // Answered with an error: the robot can still take a zero. Never
          // reached: it cannot, and the watchdog stops it.
          holdEnd(answered ? "rejected" : "failed");
        }
      } finally {
        hold.inFlight--;
      }
    });
  }

  // 3.398.B: the camera view and the map follow a held drive (they stood
  // still until the next verb). Reads only, one at a time, and one more when
  // the drive ends; a held look has its own.
  const DRIVE_VIEW_MS = 400;
  const DRIVE_FRAME_MS = 8000;        // a frame that has not come by then is given up
  let drivingViewFollowed = false;
  async function followDrive() {
    if (drivingViewFollowed) return;
    drivingViewFollowed = true;
    let driving = true;
    // Asked again after the last read: a press during it found this running.
    while (driving || (hold.driving && !hold.look)) {
      driving = hold.driving && !hold.look;
      const t0 = performance.now();
      try { render(await fetchFrame(DRIVE_FRAME_MS)); } catch (e) { /* renderWatchdog() says the robot is unreachable */ }
      const wait = Math.max(50, DRIVE_VIEW_MS - (performance.now() - t0));
      if (driving) await new Promise(function (res) { setTimeout(res, wait); });
    }
    drivingViewFollowed = false;
  }

  function holdPress(e, action, btn) {
    if (!state.connected || btn.disabled) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    // A touch pointer is captured implicitly by the element it landed on --
    // the button's icon, as often as the button. Released, the finger
    // sliding off fires pointerleave and ends the hold.
    const target = e.target;
    if (target && target.hasPointerCapture && target.hasPointerCapture(e.pointerId)) {
      target.releasePointerCapture(e.pointerId);
    }
    holdEnd("replaced");
    hold.swallowBtn = null;
    hold.action = action;
    hold.btn = btn;
    hold.pointerId = e.pointerId;
    if (!(action in CAMERA_HOLD)) holdGeometry();
    hold.timer = setTimeout(holdBegin, HOLD_START_MS);
  }

  async function holdBegin() {
    hold.timer = null;
    const action = hold.action, btn = hold.btn;
    if (action in CAMERA_HOLD) {
      if (!state.connected) { hold.action = null; return; }
      hold.driving = true;
      hold.look = true;
      hold.stepped = false;
      hold.swallowBtn = btn;
      hold.gen++;
      hold.startedAt = performance.now();
      btn.classList.add("holding");
      state.dpadInFlight++;            // 3.132 F2: a Start waits out a hold
      lookHoldLoop(hold.gen, action);
      return;
    }
    const g = await holdGeometry();
    // Released, cancelled or replaced while the geometry was read.
    if (hold.action !== action || hold.btn !== btn || hold.timer || hold.driving) return;
    if (!g || !state.connected || holdRefusedHere()) {
      hold.action = null;              // a tap, on release
      return;
    }
    hold.driving = true;
    hold.swallowBtn = btn;
    hold.vetoLogged = false;
    hold.gen++;
    hold.startedAt = performance.now();
    btn.classList.add("holding");
    state.dpadInFlight++;              // 3.132 F2: a Start waits out a hold
    const gen = hold.gen, body = holdSpeeds(action, g);
    followDrive();
    holdPost(gen, body);
    hold.refresh = setInterval(function () { holdPost(gen, body); }, HOLD_REFRESH_MS);
  }

  // 3.398.B: a phone turned under a press moves the controls and the finger's
  // own place at once, so what is under it is no longer what was pressed. It
  // ends as a release does, and driving needs a new press.
  const UPRIGHT = window.matchMedia("(orientation: portrait)");
  function phoneUpright() { return UPRIGHT.matches; }
  function phoneTurned() {
    if (!hold.action || hold.action in CAMERA_HOLD) return;
    if (hold.action !== JOYSTICK) hold.swallowBtn = hold.btn;     // its click is no tap either
    holdEnd("turned");
  }
  try {
    UPRIGHT.addEventListener("change", phoneTurned);
  } catch (e) { /* an old browser without addEventListener on MediaQueryList */ }

  // Ends a press, held or not. `why`: release, cancel, leave, hidden, blur,
  // pagehide, turned, stop, refused, failed, replaced, disconnected.
  function holdEnd(why, tap) {
    if (hold.timer) { clearTimeout(hold.timer); hold.timer = null; }
    if (hold.action === JOYSTICK) joyReset();          // 3.335.C: the knob springs back
    // 3.399.AB: another finger's STOP: the click that each one still on a control
    // that moves the robot or its camera makes as it lifts moves nothing.
    if (why === "stop") presses.down().forEach(function (p) {
      if (p.el.closest && p.el.closest("[data-hold]")) p.acted = "held";
    });
    if (!hold.driving) {
      // Never drove: a release is a tap (its click follows), anything else
      // is nothing.
      hold.action = null;
      return;
    }
    const action = hold.action, held = performance.now() - hold.startedAt;
    const look = hold.look;
    hold.look = false;
    hold.driving = false;
    hold.gen++;
    clearInterval(hold.refresh);
    hold.refresh = null;
    if (hold.btn) hold.btn.classList.remove("holding");
    hold.action = null;
    state.dpadInFlight--;
    state.dpadDoneAt = performance.now();
    const zero = { left_rad_s: 0.0, right_rad_s: 0.0 };
    if (look) {
      // A held look: no wheels to zero. Ending the generation is the stop --
      // no further step is sent; one already sent finishes its 10 degrees.
      if (!hold.stepped) {
        // 3.399.AD: it ended while the step of the hold before it was still out. Under a
        // Stop the words would read as that Stop's.
        if (why !== "stop") tapNotSent(action, t("tap.lookWaits", {action: action}));
      } else if (why !== "refused" && why !== "failed" && why !== "rejected") {
        logEntry(action + " held " + (held / 1000).toFixed(1) + " s", true, "", null);
      }
      if (hold.inFlight === 0 && why !== "pagehide" && why !== "hidden"
          && why !== "disconnected") {
        // Where the camera ended up. With a step still out, its loop
        // fetches the frame once that step has landed instead (review).
        fetchFrame().then(render).catch(function () { /* the next frame redraws */ });
      }
      return;
    }
    if (why === "stop") {
      // STOP's own /stop goes out at once. A drive post already in flight
      // can land after it: chase it with a second stop.
      if (hold.inFlight > 0) {
        tap.out++;                       // 3.399.R: a Start waits for this one too
        holdEnqueue(function () {
          return sendStop(tap).catch(function () {}).finally(function () { stopRequestOver(tap); });
        });
      }
    } else {
      if (why === "pagehide" || why === "hidden") {
        // The page is going (closed, or a phone locked: `visibilitychange`
        // comes before `pagehide`, so both send it): a queued post may never
        // run, so this zero is not queued, and keepalive lets it outlive the
        // page. Best effort: served cross-origin (the deployed twin to the
        // tunnel) it needs a preflight a browser may drop at unload; then
        // the queued zero below, or the watchdog (1 s), is the stop.
        try {
          net.send(state.serverUrl + "/wheels", {
            method: "POST", keepalive: true, body: JSON.stringify(zero),
            headers: authHeaders({ "Content-Type": "application/json", "x-driver": DRIVER_DPAD }),
          }).catch(function () {});
        } catch (e) { /* the watchdog stops it */ }
      }
      // Zero the wheels after any drive post still queued: a refused or
      // failed hold too (a refusal need not have zeroed the last command; a
      // zero from a driver not holding the robot is ignored, so it is never
      // harmful). Unreachable, the watchdog stops it.
      const zeroed = holdEnqueue(function () {
        return apiPost("/wheels", zero, { "x-driver": DRIVER_DPAD }).catch(function () {});
      });
      // 3.399.AD: made now and not as the zero goes out: that drive post may
      // itself wait in the browser for a place.
      net.makeRoom(state.serverUrl, STOP_ROOM, zeroed);
    }
    if (why !== "refused" && why !== "failed" && why !== "rejected") {
      logEntry(action + " held " + (held / 1000).toFixed(1) + " s", true, "", null);
    }
  }

  // 3.220.B: the held look's steps, strictly one after another.
  // 3.399.AD: also after a step of the hold before it, at the same robot.
  let lookOut = null;                  // { url, over }: the step that is out
  function lookStep(step) {
    const out = sendAction(step.verb, DRIVER_DPAD, { angle: step.deg });
    hold.stepped = true;
    const mine = lookOut = { url: state.serverUrl, over: null };
    const over = function () { if (lookOut === mine) lookOut = null; };
    mine.over = out.then(over, over);
    return out;
  }
  async function lookHoldLoop(gen, action) {
    const step = CAMERA_HOLD[action];
    let lastGoal = null;
    while (gen === hold.gen && hold.driving) {
      if (lookOut && lookOut.url === state.serverUrl) { await lookOut.over; continue; }
      const t0 = performance.now();
      hold.inFlight++;
      try {
        const r = await lookStep(step);
        if (gen !== hold.gen) {
          // Ended while this step was out: show where it left the camera
          // (holdEnd left the frame to us while a step was in flight).
          try { render(await fetchFrame()); } catch (frameErr) { /* the next frame redraws */ }
          return;
        }
        if (r.executed === false) {
          logEntry(action + " (held)", false, refusalText(r), r.reason);
          holdEnd("refused");
          return;
        }
        const res = r.result || {};
        if (res.pan === null || res.pan === undefined) {
          // The body cannot pan by steps, or the step was not sent: say so,
          // and let the release's click send the plain look (review).
          logEntry(action + " (held)", false, res.reason || "the camera step was not sent",
                   "rejected");
          const btn = hold.btn;
          holdEnd("refused");
          // A look's release then sends the plain look (a different verb);
          // a tilt's would only repeat the refused step, so it stays swallowed.
          if (step.verb === "LOOK_STEP" && hold.swallowBtn === btn) hold.swallowBtn = null;
          return;
        }
        const goal = typeof res[step.goal] === "number" ? res[step.goal]
          : typeof res[step.now] === "number" ? res[step.now] : null;
        // The picture and the badge follow each step (nothing else fetches
        // a frame while a person holds a button).
        try { render(await fetchFrame()); } catch (frameErr) { /* the next frame redraws */ }
        if (gen !== hold.gen || !hold.driving) return;     // ended, or replaced, meanwhile
        // At the limit, or a goal that no longer moves (the robot clamped it:
        // its limits are its own, not this table's).
        const stuck = goal !== null && goal === lastGoal;
        lastGoal = goal;
        if (stuck || (goal !== null && Math.abs(goal) >= step.limit - 0.5)) {
          holdEnd("limit");
          return;
        }
      } catch (e) {
        if (e.noAnswer) {
          sayNoAnswer(action + " (held)", actionWords(action), e);
          if (gen === hold.gen) holdEnd("failed");
        } else if (gen === hold.gen) {
          const answered = typeof e.status === "number";
          logEntry(action + " (held)", false,
                   (answered ? "refused: " : "not delivered: ") + (e.message || e),
                   answered ? "rejected" : "unreachable");
          showToast(t(answered ? "drive.refused" : "drive.notSent",
                      {action: actionWords(action), status: e.status, why: e.message || e}),
                    "err");
          holdEnd(answered ? "rejected" : "failed");
        }
        return;
      } finally {
        hold.inFlight--;
      }
      const wait = LOOK_HOLD_STEP_MS - (performance.now() - t0);
      if (wait > 0) await new Promise(function (res) { setTimeout(res, wait); });
    }
  }

  function holdPointerEnd(why) {
    return function (e) {
      if (hold.pointerId === null || e.pointerId !== hold.pointerId) return;
      hold.pointerId = null;
      holdEnd(why);
    };
  }

  // The click that follows every release: a tap's verb, swallowed after a
  // hold. Keyboard activation never holds, so it is always a tap.
  function dpadClick(action) {
    return function (e) {
      // A click while still driving (a pointerup the page never saw) ends it.
      if (hold.driving) { holdEnd("release"); hold.pointerId = null; }
      // Keyboard activation (detail 0) never held, so it is always a tap.
      if (hold.swallowBtn === this && e && e.detail !== 0) {
        hold.swallowBtn = null;
        return;
      }
      manualAction(action);
    };
  }

  function bindHoldButton(id, action) {
    const btn = document.getElementById(id);
    btn.dataset.hold = "";
    btn.onclick = dpadClick(action);
    btn.addEventListener("pointerdown", function (e) { holdPress(e, action, btn); });
    btn.addEventListener("pointerup", holdPointerEnd("release"));
    btn.addEventListener("pointercancel", holdPointerEnd("cancel"));
    btn.addEventListener("pointerleave", holdPointerEnd("leave"));
    btn.addEventListener("contextmenu", function (e) { e.preventDefault(); });
  }

  // ---------- 3.335.C: the joystick ----------
  // 3.219's hold with a command that changes while held: the same post
  // chain, the same ends (holdEnd), the same refusals, the same POST /wheels
  // as `twin-dpad`. Full deflection is the verbs' own speeds; a command
  // that asks for both is scaled so no wheel exceeds the faster verb's
  // wheel rate, so safety's bars are unchanged. The pad captures the
  // pointer: a finger dragged off it keeps the knob on the rim and keeps
  // driving; only an end event stops it.
  const JOYSTICK = "JOYSTICK";
  const JOY_DEADZONE = 0.15;          // of the pad's radius
  const JOY_MOVE_MS = 100;            // a change is posted within this; at most 10 posts a second
  const joy = {
    el: document.getElementById("joystick"),
    knob: document.getElementById("joystick-knob"),
    x: 0, y: 0,                       // right and up, inside the unit circle
    geometry: null,                   // { r, track } from the robot's GET /wheels
    enabled: false, lastPostAt: 0, moveTimer: null,
    idle: true,                       // in the deadzone: posts nothing
    geometryFor: null,                // the robot `geometry` is of
    pin: null,                        // where the pad was pressed, until release (3.398.B)
    standIn: null, standInFor: null,  // 3.398.B: why the buttons stand in, and at which robot
    askedAt: -Infinity,
  };

  function joyInDeadzone() {
    return Math.hypot(joy.x, joy.y) < JOY_DEADZONE;
  }

  // Wheel rad/s for the knob at (x, y). Up is forward; left is a left turn
  // (positive body rate), with 3.219's HOLD_SIGNS. Reversing keeps the
  // turn's sign: a differential drive, not a car.
  function joySpeeds(x, y, g) {
    const v = y * HOLD_STRAIGHT_M_S, w = -x * HOLD_TURN_RAD_S;
    let left = (v - w * g.track / 2) / g.r, right = (v + w * g.track / 2) / g.r;
    const cap = Math.max(HOLD_STRAIGHT_M_S / g.r, HOLD_TURN_RAD_S * g.track / 2 / g.r);
    const m = Math.max(Math.abs(left), Math.abs(right));
    if (m > cap) { left *= cap / m; right *= cap / m; }
    return { left_rad_s: left, right_rad_s: right };
  }

  // The body a joystick post carries, read when the post goes out.
  function joyBody() {
    if (!joy.geometry) return null;
    if (joyInDeadzone()) return { left_rad_s: 0.0, right_rad_s: 0.0 };
    return joySpeeds(joy.x, joy.y, joy.geometry);
  }

  // 3.399.K: the 10-a-second limit counts posts as they go out. A move's
  // timer and the refresh were two clocks: a refresh tick that ran late
  // posted, and the move's timer still armed posted again 7 to 9 ms later
  // (the desktop under load). Now any post takes the timer's place, when it
  // is asked for and again when it is sent, since it carries the newest
  // command; `lastPostAt` is stamped when a post is sent, not when it is
  // queued behind a slow one; and no drive goes out inside JOY_MOVE_MS of
  // the last post. Zeros are stops and are never held back.
  function joyCancelTimer() {
    if (joy.moveTimer) { clearTimeout(joy.moveTimer); joy.moveTimer = null; }
  }

  function joySend() {
    const body = joyBody();
    if (body && (body.left_rad_s || body.right_rad_s)
        && performance.now() - joy.lastPostAt < JOY_MOVE_MS) {
      // Asked for as a stop (the deadzone) but out of it again by the time
      // it goes, inside JOY_MOVE_MS of the last post: this drive waits out
      // the rest on the timer, and the robot keeps the last post's command
      // (a drive, or a stop) until then.
      joyPostSoon(hold.gen);
      return null;
    }
    joyCancelTimer();
    joy.lastPostAt = performance.now();
    return body;
  }

  function joyPost(gen) {
    joyCancelTimer();
    holdPost(gen, joySend);
  }

  // A drive command, posted at once when the last post went out
  // JOY_MOVE_MS ago, else on one timer at that age (a press too: a release
  // and a new press inside 100 ms wait out the rest). Never a zero: those
  // are stops and go at once.
  function joyPostSoon(gen) {
    if (joy.moveTimer) return;        // a post of the newest command is already due
    const wait = Math.ceil(JOY_MOVE_MS - (performance.now() - joy.lastPostAt));
    if (wait <= 0) { joyPost(gen); return; }
    joy.moveTimer = setTimeout(function () {
      joy.moveTimer = null;
      if (gen === hold.gen && hold.driving && !joy.idle) joyPost(gen);
    }, wait);
  }

  function joyDrawKnob() {
    const r = joy.el.clientWidth / 2 - joy.knob.offsetWidth / 2;
    joy.knob.style.transform = "translate(" + (joy.x * r) + "px," + (-joy.y * r) + "px)";
  }

  function joyReset() {
    joy.x = 0; joy.y = 0; joy.idle = true;
    if (joy.moveTimer) { clearTimeout(joy.moveTimer); joy.moveTimer = null; }
    joyDrawKnob();
    if (joy.pin) { joy.pin = null; setTimeout(relayoutCanvases, 0); }     // what waited for the release
  }

  // ---------- 3.398.B: a held pad stays under the finger ----------
  // The command is the finger's place on the pad, so a pad that moved (a
  // banner coming up, the page scrolled) made the next pixel another command:
  // half a turn became full forward. From press to release the view takes up
  // what changes above it (sizeFpvCanvas()), and a transform the rest.
  function pinPad() {
    const pad = joy.el.getBoundingClientRect();
    const top = document.getElementById("drive-controls").getBoundingClientRect().top;
    joy.pin = { left: pad.left, top: pad.top, pageTop: top + window.scrollY, viewW: FPV_W, fills: viewFills, upright: phoneUpright() };
  }
  function padMoved() {
    const pad = joy.el.getBoundingClientRect();
    return { x: joy.pin.left - pad.left, y: joy.pin.top - pad.top };
  }
  function keepPadStill() {
    if (!joy.pin) return;
    const off = padMoved();
    if (Math.abs(off.x) > 0.01 || Math.abs(off.y) > 0.01) relayoutCanvases();
  }
  // The last step of a layout: what the view could not take up.
  function shiftPad() {
    const style = document.getElementById("drive-controls").style;
    style.transform = "";
    if (!joy.pin) return;
    const off = padMoved();
    if (Math.abs(off.x) > 0.01 || Math.abs(off.y) > 0.01) {
      style.transform = "translate(" + off.x + "px," + off.y + "px)";
    }
  }
  window.addEventListener("scroll", keepPadStill, { passive: true });

  function joyBegin() {
    hold.driving = true;
    hold.swallowBtn = null;           // a pad has no click to swallow
    hold.vetoLogged = false;
    hold.gen++;
    hold.startedAt = performance.now();
    joy.el.classList.add("holding");
    state.dpadInFlight++;             // 3.132 F2: a Start waits out a hold
    const gen = hold.gen;
    followDrive();
    joy.idle = false;
    joyPostSoon(gen);
    hold.refresh = setInterval(function () {
      // A move's post within the last JOY_MOVE_MS already refreshed it: at
      // most one post per JOY_MOVE_MS, so 10 a second, however fast the drag.
      if (!joy.idle && performance.now() - joy.lastPostAt >= JOY_MOVE_MS) joyPost(gen);
    }, HOLD_REFRESH_MS);
  }

  function joyMove(e) {
    if (joy.pin && joy.pin.upright !== phoneUpright()) { phoneTurned(); return; }
    keepPadStill();                   // before it is measured: the observer runs once a frame
    const rect = joy.el.getBoundingClientRect();
    const radius = rect.width / 2;
    let x = (e.clientX - (rect.left + radius)) / radius;
    let y = -(e.clientY - (rect.top + radius)) / radius;
    const d = Math.hypot(x, y);
    if (d > 1) { x /= d; y /= d; }    // clipped to the rim
    joy.x = x; joy.y = y;
    joyDrawKnob();
    if (!hold.driving) {
      if (!joyInDeadzone()) joyBegin();
      return;
    }
    const gen = hold.gen;
    if (joyInDeadzone()) {
      // Back in the deadzone while held: one zero, then nothing until the
      // knob leaves it again (a zero holds no authority, so moving out
      // again re-arbitrates).
      if (!joy.idle) {
        joy.idle = true;
        joyPost(gen);
      }
      return;
    }
    joy.idle = false;
    joyPostSoon(gen);
  }

  function joyPress(e) {
    if (!joy.enabled || !state.connected) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;
    e.preventDefault();
    holdEnd("replaced");
    hold.swallowBtn = null;
    // The capture is what ends a drag that leaves the pad (its pointerup
    // comes here): the pad has no slide-off end of its own, so a pointer it
    // cannot capture never drives (review).
    try { joy.el.setPointerCapture(e.pointerId); } catch (err) { return; }
    hold.action = JOYSTICK;
    hold.btn = joy.el;
    hold.pointerId = e.pointerId;
    pinPad();
    joyMove(e);
  }

  function joyPointerMove(e) {
    if (hold.action !== JOYSTICK || e.pointerId !== hold.pointerId) return;
    joyMove(e);
  }

  // Whether the pad can drive here, and why not. Under `drive: ros` only
  // ROS's actuator writes /wheels; a body with no wheel geometry (a phone,
  // a replay) cannot be given wheel rates.
  // 3.398.B: `standIn` is why the buttons stand in for it in operator view.
  // Losing the connection leaves it as it was, so a reconnect never flips
  // the control; another robot starts from the pad again. A robot that
  // answered with no geometry (a board not heard yet), or did not answer, is
  // asked again every GEOMETRY_AGAIN_MS.
  const GEOMETRY_AGAIN_MS = 5000;
  async function updateJoystick() {
    if (!joy.el) return;
    let why = null;
    if (joy.standInFor !== state.serverUrl) { joy.standIn = null; joy.standInFor = state.serverUrl; }
    if (!state.connected) why = "joystick.offline";
    else if (holdRefusedHere()) why = joy.standIn = "joystick.rosDrive";
    else {
      if ((joy.standIn === "joystick.noWheels" || joy.standIn === "joystick.noAnswer")
          && performance.now() - joy.askedAt < GEOMETRY_AGAIN_MS) {
        applyDriveView();
        return;
      }
      joy.askedAt = performance.now();
      const url = state.serverUrl;
      const said = document.getElementById("joystick-reason");
      if (!said.hidden && !joy.standIn) said.textContent = t("joystick.asking");     // not "Connect to the robot" any more
      const g = await holdGeometry();
      if (url !== state.serverUrl || !state.connected) return;     // reconnected while it was read
      // 3.398: read again while the pad is held (a reconnect to the same robot)
      // and not answered: the last good geometry holds until the release.
      if (!g && !hold.geometryAnswered && joy.geometryFor === url && hold.action === JOYSTICK
          && !holdRefusedHere()) return;
      joy.geometry = g;
      joy.geometryFor = g ? url : null;
      if (holdRefusedHere()) why = "joystick.rosDrive";
      else if (!g) why = hold.geometryAnswered ? "joystick.noWheels" : "joystick.noAnswer";
      joy.standIn = why;
    }
    joy.enabled = !why;
    joy.el.classList.toggle("disabled", !joy.enabled);
    joy.el.setAttribute("aria-disabled", joy.enabled ? "false" : "true");
    const reason = document.getElementById("joystick-reason");
    reason.hidden = !why;
    reason.textContent = why ? t(why) : "";
    if (!joy.enabled && hold.action === JOYSTICK) holdEnd("disconnected");
    applyDriveView();
  }

  // ---------- 3.398.B: which control is on screen ----------
  // An operator has the joystick, and the buttons where it cannot drive (the
  // user, 2026-12-21). Engineer mode has the switch: its choice is
  // `state.driveControls`, kept on the device. `state.driveView` is what is
  // on screen.
  function wantedDriveView() {
    if (engineerMode()) return state.driveControls;
    return joy.standIn ? "buttons" : "joystick";
  }
  // The joystick is, or could become, the control: updateJoystick() is worth
  // asking. Engineer mode on the buttons asks nothing, as before.
  function joystickInPlay() {
    return !engineerMode() || state.driveControls === "joystick";
  }
  // Never swapped under a finger: a press on the controls holds the change
  // until it is let go.
  const driveFingers = new Set();
  function applyDriveView() {
    const view = wantedDriveView();
    if (view !== state.driveView && (driveFingers.size || hold.action)) return;   // on release
    const reason = document.getElementById("dpad-reason");
    const why = view === "buttons" && !engineerMode() && joy.standIn;
    reason.hidden = !why;
    reason.textContent = why ? t(why.replace("joystick.", "dpad.")) : "";
    if (view === state.driveView) return;
    state.driveView = view;
    document.body.classList.toggle("drive-joystick", view === "joystick");
    document.getElementById("joystick-wrap").hidden = view !== "joystick";
    if (view === "joystick") joyDrawKnob();
    renderBattery();                 // its words name the control
    relayoutCanvases();
  }
  function driveFingerUp(e) {
    if (!driveFingers.delete(e.pointerId)) return;
    // After the click this release makes.
    setTimeout(applyDriveView, 0);
  }
  document.getElementById("drive-controls").addEventListener("pointerdown", function (e) {
    driveFingers.add(e.pointerId);
  }, true);
  window.addEventListener("pointerup", driveFingerUp, true);
  window.addEventListener("pointercancel", driveFingerUp, true);
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { driveFingers.clear(); applyDriveView(); }
  });
  // What a person drives with, for the messages that name it.
  function driveWith() { return t(state.driveView === "buttons" ? "control.buttons" : "control.joystick"); }

  // Engineer mode's switch.
  function setDriveControls(mode) {
    if (mode !== "joystick") mode = "buttons";
    if (state.driveControls && state.driveControls !== mode) holdEnd("replaced");
    state.driveControls = mode;
    document.querySelectorAll(".drive-mode-btn").forEach(function (btn) {
      const on = btn.dataset.driveMode === mode;
      btn.classList.toggle("active-mode", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
    applyDriveView();
    if (joystickInPlay()) updateJoystick();
  }

  if (joy.el) {
    joy.el.addEventListener("pointerdown", joyPress);
    joy.el.addEventListener("pointermove", joyPointerMove);
    joy.el.addEventListener("pointerup", holdPointerEnd("release"));
    joy.el.addEventListener("pointercancel", holdPointerEnd("cancel"));
    joy.el.addEventListener("lostpointercapture", holdPointerEnd("cancel"));
    joy.el.addEventListener("contextmenu", function (e) { e.preventDefault(); });
  }

  // ---------- R0: the D-pad's turn step ----------
  // The pose has been continuous since R0 (PLAN-ros-alignment.md), and the
  // server has always taken an `angle` -- it just rounded it to a quarter
  // turn until then. This is the control that lets a phone reach a heading
  // that is not a compass point, which is R0's own "done when".
  const TURN_STEPS_DEG = [15, 45, 90];

  function setTurnStep(deg) {
    if (TURN_STEPS_DEG.indexOf(deg) === -1) deg = 90;
    state.turnStepDeg = deg;
    document.querySelectorAll(".turn-step-btn").forEach(function (btn) {
      const on = Number(btn.dataset.turnDeg) === deg;
      btn.classList.toggle("active-mode", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
    prefSet(PREF.turnStepDeg, String(deg));
  }

  // ---------- connection ----------

  function setControlsEnabled(enabled) {
    if (!enabled) holdEnd("disconnected");   // 3.219
    if (!enabled) renderPanBadge(null);      // 3.220.B
    if (!enabled) document.getElementById("map-inset").hidden = true;     // where it was, not where it is
    hold.geometryFor = null;                 // a restarted server may be another body
    hold.rosFor = null;
    ["btn-forward", "btn-reverse", "btn-left", "btn-right", "btn-stop",
     "btn-look-left", "btn-look-right", "btn-look-center", "btn-tilt-up", "btn-tilt-down",
    ].forEach(function (id) {
      document.getElementById(id).disabled = !enabled;
    });
    if (!enabled) state.driveRefusal = null; // 3.399.C: a refusal of the last connection's
    renderDriveNote();
    joy.askedAt = -Infinity;                 // a new connection asks at once
    if (joystickInPlay()) updateJoystick();  // 3.335.C; a switch to it asks too
    updateHouseButton();
    updateRemapButton();
    renderShutdownPanel();
  }

  // 3.72: "Random house" -- the robot server puts the sim robot in one of
  // the 100 ProcTHOR houses, in place. Off while a brain mission runs (the
  // server refuses only while a driver holds the robot, and a mission
  // between moves holds nothing) and while a swap is in flight.
  function updateHouseButton() {
    const btn = document.getElementById("btn-random-house");
    if (btn) btn.disabled = !state.connected || state.brainMissionRunning || !!state.houseBusy;
  }

  function showHouse(name, simulated) {
    const row = document.querySelector(".house-row");
    const el = document.getElementById("house-readout");
    // Only a simulator has a house to change; on a real robot, a phone or a
    // replay the row would only ever earn a refusal (3.72 review).
    if (row) row.style.display = simulated ? "" : "none";
    if (el) el.textContent = name ? "house: " + name : "house: not reported by this server";
  }

  async function loadHouseName() {
    try {
      const h = await apiGet("/health");
      showHouse(h.sim_map, h.mode === "sim" && !!h.sim_map);
    } catch (e) { /* keep the last */ }
  }

  // 3.76: what one mission saw is not the next mission's: the FOUND line
  // was recorded once per page session, and a new house kept the last
  // house's rooms as searched.
  function resetSightings() {
    state.sightings = [];
    state.found = false;
    state.foundSighting = null;
    state.searchedRooms = new Set();
    const log = document.getElementById("log");
    if (log) delete log.dataset.foundLogged;
  }

  // 3.292: a refusal's message is the JSON of its detail, `{reason, detail}`
  // (apiPost stringifies it); the detail may itself be nested. A reason the
  // twin knows gets its own words; else the server's sentence; never JSON.
  function houseRefusedWords(e) {
    var msg = e.message || String(e), reason = "", sentence = msg;
    try {
      var d = JSON.parse(msg);
      if (d && typeof d === "object") {
        reason = typeof d.reason === "string" ? d.reason : "";
        var inner = d.detail;
        while (inner && typeof inner === "object") inner = inner.detail;
        sentence = typeof inner === "string" ? inner : "";
      }
    } catch (_) { /* prose */ }
    var known = reason && ["not_sim", "driving", "mission", "no_other_house"].indexOf(reason) >= 0;
    if (known) return t("house.refused." + reason);
    return sentence || t("house.refused.other");
  }

  async function randomHouse() {
    state.houseBusy = true;
    updateHouseButton();
    try {
      const r = await apiPost("/sim/house/random", {});
      state.houseEpoch = (state.houseEpoch || 0) + 1;
      resetSightings();
      showHouse(r.sim_map, true);
      // A new house is a new map: drop the old one and fetch at once.
      state.lastMap = null;
      state.lastPose = null;
      state.lastMapFetchAt = 0;
      // The map, depth and camera are re-read with a frame, and nothing
      // fetches one while nobody drives -- so fetch it here, or the page
      // keeps drawing the old house.
      // 3.76: the house HAS changed by now; a frame that fails to come
      // back is not "House not changed" (a retry would swap again).
      try { render(await fetchFrame()); } catch (frameErr) { /* the next poll redraws */ }
      showToast(t("house.now", {house: r.sim_map}), "ok");
    } catch (e) {
      var msg = houseRefusedWords(e);
      showToast(t("house.notChanged", {why: msg}), "err");
    } finally {
      state.houseBusy = false;
      updateHouseButton();
    }
  }

  // 3.399.E: the header names one robot status, the same on every tab: what
  // Home and Drive need, the robot. Record's Guide me and Robot view never
  // touch robot/server.py -- they talk to the vision service -- so whether
  // that answered is Record's own line (renderRecordVisionStatus), not the
  // header's.
  function renderHeaderConnStatus() {
    const dot = document.getElementById("header-conn-dot");
    const text = document.getElementById("header-conn-text");
    renderHeaderMode();
    renderRecordVisionStatus();

    const quiet0 = !!(state.connected && state.robotQuiet && !state.connecting);     // 3.232
    const connected = state.connected && !state.robotQuiet;
    const connecting = state.connecting && (!state.connected || state.robotQuiet);
    // 3.137.C: quiet after its own power-off is the expected end, in grey.
    const badge = connecting ? null : shutDownBadge();
    const quiet = badge ? false : quiet0;
    const label = badge ? t("robot." + badge + "Label") : quiet ? t("robot.quietLabel")
      : connected ? "Connected" : connecting ? "Connecting\u2026" : "Not connected";
    const actionable = !connected && !connecting && !badge;
    paintConnDot(dot, text, {label: label, connected: connected, connecting: connecting,
                             needsSetup: false, quiet: quiet, actionable: actionable});

    const hint = document.getElementById("drive-connect-hint");
    if (hint) hint.style.display = state.connected ? "none" : "";
  }

  function paintConnDot(dot, text, s) {
    dot.classList.toggle("connected", s.connected);
    dot.classList.toggle("connecting", s.connecting);
    dot.classList.toggle("needs-setup", s.needsSetup);
    dot.classList.toggle("quiet", s.quiet);
    dot.classList.toggle("actionable", s.actionable);
    text.textContent = s.label;
    dot.setAttribute("aria-label", s.actionable ? s.label + " \u2014 open settings" : s.label);
  }

  // Guide me and Robot view need one thing: somewhere to send the image.
  // "Ready" is what the service last answered, not an address in a box (3.398).
  function renderRecordVisionStatus() {
    const dot = document.getElementById("record-vision-dot");
    const text = document.getElementById("record-vision-text");
    if (!dot || !text) return;
    const visionUrl = addressOf("vision");
    const checked = visionUrl && visionCheck.url === visionUrl ? visionCheck.ok : null;
    let connected = checked === true;
    let connecting = !!visionUrl && checked === null;
    let needsSetup = !connected && !connecting;
    let quiet = false;
    let label = !visionUrl ? "Setup needed" : connecting ? "Checking\u2026"
      : connected ? "Ready" : t("vision.notReadyLabel");
    if (noVisionHere()) {          // 3.398: nothing to set up on this page
      needsSetup = false;
      quiet = true;
      label = t("vision.notHereLabel");
    }
    paintConnDot(dot, text, {label: label, connected: connected, connecting: connecting,
                             needsSetup: needsSetup, quiet: quiet, actionable: needsSetup});
  }

  // 3.132 Stage 3: the header names the robot's real mode, from its /health
  // (renderWatchdog keeps state.robotMode), instead of a fixed "sim mode".
  // 3.399.E: the mode only; with no robot, or none known yet, nothing -- the
  // status beside it already says so.
  const MODE_KEYS = { sim: "mode.sim", teleop: "mode.teleop", hardware: "mode.hardware" };
  function renderHeaderMode() {
    const el = document.getElementById("header-mode");
    if (!el) return;
    const key = state.connected && state.robotMode
      ? MODE_KEYS[state.robotMode] || (engineerMode() ? "mode.other" : null) : null;
    el.textContent = key ? t(key, {mode: state.robotMode}) : "";
    el.hidden = !key;
    el.dataset.mode = key ? state.robotMode : "none";
  }

  // Tapping the status when something is missing goes where it can be fixed.
  document.getElementById("header-conn-dot").onclick = function () {
    if (this.classList.contains("actionable")) switchTab("settings");
  };
  document.getElementById("record-vision-dot").onclick = function () {
    if (this.classList.contains("actionable")) switchTab("settings");
  };

  // `silent` marks the automatic attempt made at page load (see
  // autoConnectOnLoad below) rather than a deliberate tap on Connect. The
  // difference is only in how failure reads: an attempt the user didn't
  // ask for shouldn't greet them with a paragraph of CORS troubleshooting
  // on a tab they aren't looking at.
  // One attempt counts, the newest: a slow answer (or failure) for an
  // address since replaced changes nothing (3.398, review).
  let connectGen = 0;
  let robotTurn = 0;      // 3.399.P: counts the turns to another robot, as `brainTurn` does the autopilot's
  async function connect(opts) {
    const silent = !!(opts && opts.silent);
    // 3.398: a reconnect the page makes itself goes where the last Connect
    // went, never to an address half typed in the field.
    const retry = !!(opts && opts.retry && state.serverUrl);
    // 3.399.B: robotHeard()'s own try for a robot that was off. It never
    // puts vaguer words over what the last Connect said: no "Reconnecting",
    // and a try nothing answered leaves the status as it was. One the robot
    // answered says what it said, as any connect does.
    const auto = !!(opts && opts.auto);
    if (!retry) {
      tidyAddress("robot");
      dropMovedCode("robot");
    }
    const url = retry ? state.serverUrl : addressOf("robot");
    const statusEl = document.getElementById("connection-status");
    const btn = document.getElementById("btn-connect");
    if (!url) {
      if (!silent) setVoicedConnStatus(statusEl, function () {
        setConnStatus(statusEl, "err", t("robot.noAddress"), t("robot.noAddressDetail"));
      });
      return;
    }
    const gen = ++connectGen;
    if (url !== state.serverUrl) { robotTurn++; still.ref = null; }   // 3.399.J: another body
    state.serverUrl = url;
    redrawStartLines();                // 3.399.T
    // 3.132 Stage 3 (review): another server's mode is unknown until its
    // /health answers -- the header must not name the last one's.
    state.robotMode = null;
    state.watchdogTimeoutS = null;     // F2: the new server's lapse, once read
    state.vetoSeen = null;             // 3.399.C (review): another count, its own baseline
    state.refusalTotal = null;         // 3.399.D: the same, for the result line
    if (state.refusalBase) { state.refusalBase.total = null; state.refusalBase.scope = "page"; }
    state.vetoAt = 0;
    state.lastVeto = null;
    state.robotLatch = null;           // 3.399.R: that robot's, unread
    // 3.390 (review): another server's record mode is its own; no "ended"
    // toast for the switch.
    state.tiltStatus = null;
    state.tiltRecordWas = null;
    renderTiltRecord();
    renderHeaderMode();
    // Connecting somewhere else clears the "this server has no /depth"
    // latch -- otherwise one pre-M2 server would silence the strip for
    // every server connected to afterwards in the same session.
    state.depthUnsupported = false;
    state.lastDepth = null;
    // Same latch, same reason (N1): one server with no /world routes must
    // not silence the map for every server connected to afterwards.
    state.worldUnsupported = false;
    state.lastPose = null;
    state.lastMap = null;
    state.lastMapFetchAt = 0;
    // 3.76: and the other three latches, and the readings they guard.
    state.odometryUnsupported = false;
    state.worldErrorUnsupported = false;
    state.goalsUnsupported = false;
    // 3.50.D4b: a re-map asked of another server answers for it alone; one
    // asked of this same server is still the one out.
    state.remapUnsupported = false;
    state.remapArmedUntil = 0;
    if (state.remapAsk && state.remapAsk.url !== url) {
      // Not left open on the old server -- but it may have reached it, and a
      // re-map there can cancel a goal, so the person is told.
      state.remapAsk.ctl.abort();
      state.remapAsk = null;
      showToast(t("remap.lastServer"), "warn");
    }
    state.lastWorldError = null;
    state.lastGoal = null;
    if (!retry) {
      state.serverSecret = codeOf("robot");
      codeHome.robot = url;
    }
    restartBatteryPoll();      // 3.137.B: this server's battery, on every tab
    state.connecting = true;
    state.robotRefused = false;          // 3.399.B: the last code's refusal is not this one's
    setButtonBusy(btn, true, "Connecting\u2026");
    if (!auto) setConnStatus(statusEl, "busy", silent ? "Reconnecting\u2026" : "Connecting\u2026", url);
    renderHeaderConnStatus();
    renderStartState();                  // 3.399.B: "Connecting..." on the card
    try {
      const frame = await fetchFrame();
      if (gen !== connectGen) return;
      state.connected = true;
      state.robotRefused = false;        // 3.399.B
      surveyAsked = null;                // 3.399.B: this robot may survey now
      state.surveyCannot = null;
      state.robotQuiet = false;          // 3.232: it just answered
      state.robotMisses = 0;
      state.robotHeardAt = Date.now();
      setControlsEnabled(true);
      loadHouseName();
      startWatchdogPolling();
      setConnStatus(statusEl, "ok", "Connected", url);
      prefSet(PREF.serverUrl, url);
      if (state.serverSecret) prefSet(PREF.serverSecret, state.serverSecret);
      recordObservation(frame);
      render(frame);
      if (!connectingAll) firstRunDone();      // connectAll() closes it, and says how it went
    } catch (e) {
      if (gen !== connectGen) return;
      state.connected = false;
      state.robotRefused = e.status === 401;    // 3.399.B: the card says which
      setControlsEnabled(false);
      const failure = connectFailure(url, e, silent);
      if (!(auto && !e.status)) setVoicedConnStatus(statusEl, function () {
        const f = connectFailure(url, e, silent);
        setConnStatus(statusEl, f.state, f.label, f.detail);
      });
      // The first-run card says it on its own line; a toast would say it twice.
      const onCard = state.firstRun && document.body.dataset.tab === "home";
      if (!silent && !onCard && failure.toast) showToast(failure.toast, "err");
      firstRunRobotRefused(url, e);
    } finally {
      if (gen === connectGen) {
        state.connecting = false;
        setButtonBusy(btn, false);
        renderHeaderConnStatus();
        renderStartState();              // 3.399.B
      }
    }
  }

  // ---------- 3.398: one address, one code, one Connect ----------
  // The robot's address and code connect the autopilot too. Its address is
  // guessed from the robot's and its code is the robot's, unless the person
  // (or a setup link) gave it its own: those are never overwritten.
  //
  // A code goes only where it was entered for. `codeHome` is the address each
  // code in its field belongs to: null is one typed since, which belongs to
  // whatever Connect is tapped for next; NO_HOME is one saved with no address.
  const SERVICES = {
    robot: { url: "cfg-server-url", code: "cfg-server-secret", saved: PREF.serverSecret },
    brain: { url: "cfg-brain-url", code: "cfg-brain-secret", saved: PREF.brainSecret },
    vision: { url: "cfg-url", code: "cfg-secret", saved: PREF.visionSecret },
  };
  const NO_HOME = "none:";
  const codeHome = { robot: null, brain: null, vision: null };
  let brainAutoUrl = "";          // the autopilot address this page filled in; "" once a person set one
  let brainCodeAuto = true;       // the autopilot's code is the robot's, copied here
  let connectingAll = 0;          // how many connectAll() are under way: one may overtake another
  const BRAIN_ANSWER_MS = 5000;   // how long one tap waits for the autopilot before letting the person in

  function serviceField(name, part) { return document.getElementById(SERVICES[name][part]); }
  function addressOf(name) { return serviceField(name, "url").value.trim().replace(/\/$/, ""); }
  function codeOf(name) { return serviceField(name, "code").value.trim(); }
  function saveCode(name, code) {
    serviceField(name, "code").value = code;
    prefSet(SERVICES[name].saved, code);
  }

  // "192.168.1.20:8000" with no http:// is a path on this page's own server
  // to fetch(), so the code would go there.
  // http:// only for a host nearby: the code must not cross the internet in
  // the clear.
  function tidyAddress(name) {
    const el = serviceField(name, "url"), v = el.value.trim();
    if (!v || /^[a-z][a-z0-9+.-]*:\/\//i.test(v)) return;
    el.value = (isNearbyHost(v) ? "http://" : "https://") + v;
  }
  // Loopback, a private-range or link-local IP, .local, or a name with no dot.
  // Read through URL, which is how fetch() will: "134744072" is 8.8.8.8.
  function isNearbyHost(v) {
    let host;
    const parsed = "http://" + v;      // only read, never fetched
    try { host = new URL(parsed).hostname; } catch (e) { return false; }
    if (host[0] === "[") return /^\[(::1\]|f[cd]|fe[89ab])/.test(host);
    const ip = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(host);
    if (!ip) return host.indexOf(".") < 0 || /\.(local|localhost)$/.test(host);
    const a = +ip[1], b = +ip[2];
    return a === 127 || a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31)
      || (a === 169 && b === 254);
  }

  // The same host, and never from https down to http.
  function mayCarryCode(from, to) {
    try {
      const a = new URL(from), b = new URL(to);
      return !!a.hostname && a.hostname === b.hostname
        && !(a.protocol === "https:" && b.protocol !== "https:");
    } catch (e) { return false; }
  }

  function dropMovedCode(name) {
    const url = addressOf(name);
    if (!url || !codeOf(name) || !codeHome[name] || mayCarryCode(codeHome[name], url)) return;
    saveCode(name, "");
    codeHome[name] = null;
    if (name === "brain" && brainCodeAuto) return;      // the robot's own, copied: nothing was lost
    showToast(t("code.moved", { what: t("svc." + name) }), "warn");
  }

  function setBrainAutoUrl(url) { brainAutoUrl = url; prefSet(PREF.brainAuto, url); }
  function setBrainCodeAuto(on) { brainCodeAuto = on; prefSet(PREF.brainCodeAuto, on ? "1" : "0"); }
  function brainAddressIsAuto() {
    const url = addressOf("brain");
    return !url || (!!brainAutoUrl && url === brainAutoUrl);
  }

  function guessBrainUrl(robotUrl) {
    try {
      const u = new URL(robotUrl);
      // A robot on a port (the LAN, local development) has its autopilot on
      // the same host's :8001; one with none is the tunnel's single domain,
      // which serves it under /brain (service/tunnel/).
      if (u.port) return u.protocol + "//" + u.hostname + ":8001";
      return u.origin + "/brain";
    } catch (e) { return ""; }
  }

  // The autopilot's address and code follow the robot's, where they are not
  // the person's own.
  function followRobot(robotUrl) {
    if (brainAddressIsAuto()) {
      const guess = guessBrainUrl(robotUrl);
      if (!guess) return;
      serviceField("brain", "url").value = guess;
      setBrainAutoUrl(guess);
      dropMovedCode("brain");
      renderEndpointNote();
    }
    if (codeOf("brain") && !brainCodeAuto) return;
    const brainUrl = addressOf("brain");
    const code = mayCarryCode(robotUrl, brainUrl) ? codeOf("robot") : "";
    if (code !== codeOf("brain")) saveCode("brain", code);
    codeHome.brain = brainUrl;
    setBrainCodeAuto(true);
  }

  // One tap, and the load's own connect: both at once, so an autopilot is
  // up even while the robot is not, and its line says so either way.
  async function connectAll(opts) {
    const silent = !!(opts && opts.silent);
    tidyAddress("robot");
    dropMovedCode("robot");
    const robotUrl = addressOf("robot");
    if (!robotUrl) return connect(opts);
    followRobot(robotUrl);
    const brainUrl = addressOf("brain");
    // One already connected there is left alone: a mission may be running.
    const same = state.brainConnected && state.brainUrl === brainUrl
      && state.brainSecret === codeOf("brain");
    connectingAll++;
    try {
      const robot = connect({ silent: silent });
      const gen = connectGen;
      const brain = same || !brainUrl ? null : connectBrain({ silent: silent, quiet: true });
      await robot;
      if (gen !== connectGen) return;            // a newer Connect says how it went
      if (state.connected && brain) {
        await Promise.race([brain, new Promise(function (r) { setTimeout(r, BRAIN_ANSWER_MS); })]);
        if (gen !== connectGen) return;
      }
    } finally { connectingAll--; }
    if (!state.connected) return;
    firstRunDone();
    if (silent) return;
    if (state.brainConnected) showToast(t("connect.both"), "ok");
    else if (state.brainRefused) showToast(t("connect.brainCode"), "warn");
    else noBrainToast = showToast(t("connect.noBrain"), "warn");
  }

  // The "didn't answer" toast, while it shows: an autopilot that answers
  // after the wait replaces it with how it went.
  let noBrainToast = null;
  function correctNoBrainToast() {
    const shown = noBrainToast && noBrainToast.isConnected;
    if (shown) noBrainToast.remove();
    noBrainToast = null;
    if (!shown || !state.connected) return;
    showToast(t(state.brainRefused ? "connect.brainCode" : "connect.both"),
              state.brainRefused ? "warn" : "ok");
  }

  // Codes are masked: a screenshot of this page must not carry them.
  function maskCode(btn, show) {
    document.getElementById(btn.dataset.code).type = show ? "text" : "password";
    btn.textContent = t(show ? "code.hide" : "code.show");
    btn.setAttribute("aria-pressed", String(show));
    btn.setAttribute("aria-label", t(show ? "code.hideLabel" : "code.showLabel"));
  }
  function maskCodes() {
    document.querySelectorAll(".code-show").forEach(function (btn) { maskCode(btn, false); });
  }
  document.querySelectorAll(".code-show").forEach(function (btn) {
    btn.onclick = function () { maskCode(btn, btn.getAttribute("aria-pressed") !== "true"); };
  });
  maskCodes();

  // ---------- 3.132 Stage 3B: the first run ----------
  // A device with no robot saved and no setup link opens on one card in
  // Home's place. It fills the Settings tab's own fields and calls the same
  // connectAll(), so what it saves is what Settings shows and changes later.
  // Only a code typed into the card counts as entered for its address.
  let wizCodeTyped = false;
  document.getElementById("wiz-robot-secret").addEventListener("input", function () { wizCodeTyped = true; });
  function showFirstRun(on) {
    state.firstRun = on;
    document.getElementById("first-run").hidden = !on;
    document.body.classList.toggle("first-run-on", on);
  }
  // The robot connected, from this card, Settings or the load's own connect
  // (a page the robot serves). An autopilot that connects first leaves the
  // card up.
  function firstRunDone() {
    if (state.firstRun) showFirstRun(false);
  }
  // The robot's silent connect at load answered but refused (a robot that
  // needs its access code): the address was right, so the card keeps it and
  // asks for the code. Only a 401 (require_secret's): the static host a
  // deployed page comes from answers 403 for a path it lacks.
  function firstRunRobotRefused(url, e) {
    if (!state.firstRun || e.status !== 401) return;
    const field = document.getElementById("wiz-robot-url");
    if (!field.value.trim()) field.value = url;
    setFirstRunStatus(t(codeOf("robot") ? "wizard.wrongCode" : "wizard.needsCode"));
  }
  function setFirstRunStatus(text) {
    const el = document.getElementById("wiz-robot-status");
    el.textContent = text || "";
    el.classList.toggle("is-err", !!text);
  }
  document.getElementById("btn-wiz-connect").onclick = async function () {
    const url = document.getElementById("wiz-robot-url").value.trim();
    if (!url) { setFirstRunStatus(t("wizard.noUrl")); return; }
    serviceField("robot", "url").value = url;
    const code = document.getElementById("wiz-robot-secret").value.trim();
    if (wizCodeTyped && code) {          // an empty field never wipes a saved code
      serviceField("robot", "code").value = code;
      codeHome.robot = null;
    }
    setFirstRunStatus("");
    this.disabled = true;            // one connect at a time (review)
    setButtonBusy(this, true, t("wizard.connecting"));
    try { await connectAll(); } finally { setButtonBusy(this, false); this.disabled = false; }
    renderEndpointNote();
    if (!state.connected && !document.getElementById("wiz-robot-status").textContent) {
      setFirstRunStatus(t("wizard.robotFailed"));
    }
  };

  // ---------- rendering ----------

  // Both canvases size themselves to the column they're in rather than to
  // fixed pixel constants. The old fixed 26px cell made the map 338 CSS px
  // wide, which does not fit the ~322px column available inside .panel on
  // a 390-393px iPhone (the most common size there is) -- it overflowed and
  // gave the whole page a horizontal scroll. Sizing is driven by a
  // ResizeObserver rather than a one-shot measurement at load because both
  // canvases live inside .tab-page elements that start display:none, where
  // clientWidth is 0; the observer fires with a real width the moment the
  // tab is first shown, and again on rotate.

  const fpvCanvas = document.getElementById("fpv-canvas");
  const fpvCtx = fpvCanvas.getContext("2d");

  let FPV_W = 320, FPV_H = 200, viewFills = false;
  const FPV_ASPECT = 200 / 320;

  // clientWidth includes the element's own padding, so subtract it to get
  // the real content box the canvas has to fit inside.
  function availableWidth(el, padding) {
    return el.clientWidth - padding * 2;
  }

  // Returns true when the size actually changed, so callers know whether a
  // redraw is needed (the observer fires on every layout pass, not just
  // real resizes).
  // 3.398.B: the camera view and the controls share one screen. This is the
  // height left for the picture with the page scrolled to the top: down to the
  // STOP bar's row, which is kept free whether or not the bar is up, less the
  // controls where they sit under the view (on a phone on its side they have
  // their own column, pinned above that row).
  const STOP_BAR_ROW = 68, VIEW_GAP = 26;     // VIEW_GAP: the depth strip and the space around it
  const VIEW_FULL_H = 125, VIEW_MIN_H = 90;   // below MIN the picture folds away
  const STRIP_ROW = 14;                       // the depth strip under the picture
  const STAGE_GAP = 8;                        // .drive-stage's gap, none under a folded view
  const VIEW_SLACK = 100;                     // spare height given to the view, so the controls end at the STOP bar's row
  const CONTROLS_H = 208;                     // the controls at their tallest (twin.css); Engineer's arrows take less where the view fills
  const VIEW_MAX_W = 480;
  // 3.458.B: what the environment banner takes of the page, the one thing that
  // still comes in above the pad.
  function envBannerRoom() {
    const el = document.getElementById("env-banner");
    return el.offsetHeight ? el.getBoundingClientRect().height + parseFloat(getComputedStyle(el).marginBottom) : 0;
  }
  function fpvHeightLeft() {
    const stage = document.getElementById("drive-stage");
    const controls = document.getElementById("drive-controls");
    const tabs = document.querySelector(".tab-bar").getBoundingClientRect().top;
    const beside = getComputedStyle(controls).position === "fixed";
    if (joy.pin && !beside) {          // down to where the pad is held
      return joy.pin.pageTop - (stage.getBoundingClientRect().top + window.scrollY) - STRIP_ROW - STAGE_GAP;
    }
    return tabs - STOP_BAR_ROW - VIEW_GAP - (stage.getBoundingClientRect().top + window.scrollY)
      - (beside ? 0 : controls.offsetHeight);
  }

  // ---------- 3.458.B: the alerts lie over the view on Drive ----------
  // In the page's flow a banner moved the pad by its own height, under a
  // finger. So on Drive the same elements, with their roles, lie in
  // #drive-over, over the camera view; on the other tabs they are back in
  // their places at the top.
  const ALERTS = ["tilt-alert", "battery-banner", "tilt-record-line"].map(function (id) {
    const el = document.getElementById(id), home = document.createComment(id);
    el.before(home);
    return { el: el, home: home };
  });
  // With the phone on its side the control is pinned, so nothing above can move
  // it, and it stays while the view scrolls away. There the tilt alert and the
  // battery banner stand in #drive-top, in the flow, and stick to the top.
  function placeAlerts(tab) {
    const over = document.getElementById("drive-over"), note = document.getElementById("drive-note"), badge = document.getElementById("pan-badge");
    const drive = tab === "drive", beside = drive && getComputedStyle(document.getElementById("drive-controls")).position === "fixed";
    ALERTS.forEach(function (a) {
      const line = a.el.id === "tilt-record-line";
      const at = !drive || beside && line ? a.home.parentNode : beside ? document.getElementById("drive-top") : over;
      if (a.el.parentNode === at) return;
      if (at === a.home.parentNode) a.home.after(a.el);
      else at.insertBefore(a.el, at !== over ? null : a.el.id === "tilt-alert" ? note : badge);   // Clear first: nothing pushes it down
    });
  }

  // STOP and the controls come before the picture, and the picture before the
  // header: short of height, the header goes to one line, then goes, with the
  // banners' padding (twin.css), then the picture folds. Worked out from the
  // roomiest each time, so it depends on what is on screen, never on what was.
  // 3.408.B: the STOP bar sits on the tab bar, whose height follows the
  // system font (62 px in one, 64 in another), so it is measured, not
  // assumed (its bounding height, safe-area padding included); twin.css's
  // `--tab-bar-h` fallback is the 62 px it used to be.
  // Called first in sizeFpvCanvas(), which load, a resize and the
  // ResizeObserver on `.tab-bar` (a late font changes its height) all run.
  function syncTabBarHeight() {
    const bar = document.querySelector(".tab-bar");
    const h = bar ? bar.getBoundingClientRect().height : 0;
    if (h > 0) document.documentElement.style.setProperty("--tab-bar-h", h + "px");
  }

  function sizeFpvCanvas() {
    syncTabBarHeight();
    placeAlerts(document.body.dataset.tab);      // a turned phone
    const view = document.querySelector(".drive-view"), body = document.body.classList;
    view.style.setProperty("--drive-top-h", document.getElementById("drive-top").offsetHeight + "px");
    const avail = availableWidth(view, 0);
    if (avail <= 0) return false;
    const controls = document.getElementById("drive-controls"), upright = getComputedStyle(controls).position !== "fixed";
    const held = !!joy.pin && upright;
    // What a person has scrolled to in the alerts: the measuring below shows the picture for a moment, and that scrolls them back.
    const over = document.getElementById("drive-over"), read = [over].concat(Array.from(over.children)).filter(function (e) { return e.scrollTop; })
      .map(function (e) { return [e, e.scrollTop]; });
    body.remove("drive-tight", "drive-tighter");
    // Engineer's arrows are at their lowest in a view that shows the picture and fills (twin.css): measured so
    // each time, and again below if it is not so, for one answer whatever was on screen before.
    const stage = document.getElementById("drive-stage");
    view.classList.remove("folded");
    stage.classList.add("fills");
    let room = fpvHeightLeft();
    if (room < VIEW_FULL_H) { body.add("drive-tight"); room = fpvHeightLeft(); }
    if (room < VIEW_MIN_H) { body.add("drive-tighter"); room = fpvHeightLeft(); }
    const folded = room < VIEW_MIN_H;
    if (folded) { view.classList.add("folded"); room = fpvHeightLeft(); }
    // 3.458.B: the whole picture, if there is room. With more than VIEW_SLACK
    // over, the controls follow it; else the view fills. Judged without the
    // environment banner, whose height the view gives up in either case, so the
    // controls stand where they would without it. Judged with the taller
    // control (3.458.C): the answer, and so STOP's place, is the same with either.
    const lower = upright ? CONTROLS_H - controls.offsetHeight : 0;
    const env = envBannerRoom(), whole = Math.min(VIEW_MAX_W, Math.floor(avail)) * FPV_ASPECT;
    viewFills = held ? joy.pin.fills : folded || room - lower + env - whole <= VIEW_SLACK;
    // Where it fills, the next thing down is the look buttons, and a held one brings the
    // STOP bar up: over them, it would end the hold. Its row stays empty (.fills).
    if (!viewFills) { stage.classList.remove("fills"); room = fpvHeightLeft(); }
    const next = folded ? FPV_W : Math.min(VIEW_MAX_W, Math.floor(avail), Math.floor(room / FPV_ASPECT),
                                               held ? joy.pin.viewW : Infinity,
                                               viewFills ? Infinity : Math.floor((whole - env) / FPV_ASPECT));
    // Exactly the height left, so the controls end at the STOP bar's row
    // whatever is above: a banner that comes up mid-hold does not move them.
    const all = room + (held ? STRIP_ROW + STAGE_GAP : VIEW_GAP) - (folded ? 0 : STAGE_GAP);
    // Folded, it keeps the room the tilt alert's Clear needs (48 px): the alerts lie in this box.
    const tall = folded ? Math.max(all, 48) : viewFills || held ? all : Math.round(whole) + STRIP_ROW - env;
    view.style.minHeight = tall > 0 ? tall + "px" : "";
    read.forEach(function (r) { r[0].scrollTop = r[1]; });
    if (next === FPV_W && fpvCanvas.width) { shiftPad(); return false; }
    FPV_W = next;
    FPV_H = Math.round(FPV_W * FPV_ASPECT);
    const dpr = window.devicePixelRatio || 1;
    fpvCanvas.width = FPV_W * dpr;
    fpvCanvas.height = FPV_H * dpr;
    fpvCanvas.style.width = FPV_W + "px";
    fpvCanvas.style.height = FPV_H + "px";
    // The strip's zones line up with the view's columns.
    document.getElementById("depth-strip").style.width = FPV_W + "px";
    shiftPad();                       // 3.458.B: after the picture has its size, which the view's box cannot go under
    fpvCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return true;
  }

  function getCss(varName) {
    return getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
  }
  function normalizeAngle(a) {
    while (a > Math.PI) a -= 2 * Math.PI;
    while (a < -Math.PI) a += 2 * Math.PI;
    return a;
  }

  // ---------- phase S2: the camera moved into Python ----------
  // sim/renderer.py renders the grid world, so a frame from a connected
  // server arrives with its own pixels and this page has nothing left to
  // simulate. S2 said the JS raycaster could be deleted "when it reads
  // server everywhere"; the ROS alignment did that, and R0 made keeping it
  // unsafe rather than merely redundant -- it could only ever draw a
  // cardinal heading from a cell centre. The readout is still here, and
  // still earns its place: it now distinguishes real pixels from NO pixels,
  // which is a state a real camera can also be in.

  function setFrameSource(kind) {
    const el = document.getElementById("fpv-source");
    if (!el) return;
    const label = kind === "server"
      ? '<span class="server">server (sim/renderer.py)</span>'
      : '<span class="local">none</span>';
    el.innerHTML = "frame source: " + label;
  }

  let fpvImage = null;
  function drawFPV(frame) {
    frame = frame || state.lastFrame;
    if (!frame) return;
    if (!frame.imageBase64) {
      // There used to be a JS raycaster here for a server predating S2.
      // It read a CELL and a CARDINAL heading off the frame, so after R0's
      // continuous pose it drew a view the robot was not facing -- and at
      // one call site it fed that picture to the model as if it were the
      // camera. Say "no pixels" instead: a wrong picture is worse than none.
      fpvImage = null;
      renderFpvPlaceholder("This server sends no camera frames");
      setFrameSource("none");
      return;
    }
    const img = fpvImage = new Image();
    img.onload = function () {
      if (img !== fpvImage) return;      // a newer frame was drawn while this one decoded
      // The render is a fixed 320x200 (sim/renderer.py's default, which is
      // what makes the golden test reproducible) and the canvas is
      // whatever the viewport allows, so this is usually an upscale.
      // Smoothing off keeps the hard raycaster edges the local renderer
      // draws -- the phase's proof is that the picture does not change.
      fpvCtx.imageSmoothingEnabled = false;
      fpvCtx.drawImage(img, 0, 0, FPV_W, FPV_H);
      fpvShowingPlaceholder = false;
      fpvCtx.imageSmoothingEnabled = true;
    };
    // Decode failure would otherwise leave the last frame on screen and
    // silently look like nothing had gone wrong.
    img.onerror = function () {
      renderFpvPlaceholder("Camera frame would not decode");
      setFrameSource("none");
    };
    img.src = "data:" + (frame.mediaType || "image/jpeg") + ";base64," + frame.imageBase64;
    setFrameSource("server");
  }

  // ---------- environment banner ----------
  // Which deployment is this? The page asks the server that served it,
  // rather than pattern-matching its own hostname -- a CloudFront domain
  // can change, and the twin is also opened straight off an NLB, off
  // localhost, and (in tests) off a file server. The one thing that is
  // always true is that robot/server.py served this HTML, so a relative
  // /health is the same deployment by construction.
  //
  // Fails silent and shows nothing. A page that cannot reach its own
  // origin has bigger problems than a missing badge, and production
  // reports no label at all -- so "no banner" is both the healthy
  // production state and the safe failure state.
  async function renderEnvBanner() {
    const el = document.getElementById("env-banner");
    if (!el) return;
    try {
      const base = window.location.pathname.replace(/\/[^/]*$/, "");
      const resp = await net.send(base + "/health", { cache: "no-store" });
      if (!resp.ok) return;
      const label = (await resp.json()).env_label;
      if (!label) return;
      el.innerHTML = '<span class="dot"></span>' + escapeHtml(label) + " environment";
      el.classList.add("visible");
      document.body.classList.add("env-flagged");
      // 3.137.B: the sticky battery banner sits below this one, however
      // many lines the label wraps to.
      document.documentElement.style.setProperty("--env-banner-h", el.offsetHeight + "px");
      document.title = label.toUpperCase() + " \u00b7 " + document.title;
    } catch (e) {
      /* no banner -- see above */
    }
  }

  // ---------- 3.137.B: the battery ladder, shown ----------
  // The robot server owns the pack's reading and its ladder
  // (robot/battery_ladder.py): Low (no new mission), Reserve (autonomy
  // refused, a countdown to the power-off), Power-off (the robot shuts
  // itself down). This page only shows `GET /battery`'s `level`, on every
  // tab: a person at home must see the robot is about to stop before it
  // does, and why it stopped after.
  //
  // Its own timer chain, one request at a time: 5 s while the pack is fine
  // or Low (a level change shows within 6 s, B1), 1 s at Reserve and
  // Power-off (the countdown, and the last word before the robot goes
  // quiet), 15 s while nothing answers and nothing is shown.
  //
  // What outlives the robot's silence (B2): a level is kept through missed
  // reads (a slow tunnel must not flicker it, nor re-announce it); a Low
  // nobody has confirmed for BATTERY_STALE_MS is no longer claimed; a
  // Reserve whose countdown has run out IS a Power-off -- the ladder latches
  // Reserve and powers off at the end of it whatever happens -- so a page
  // that was hidden, or lost the robot, through the end still says "unplug
  // the battery". Power-off is remembered per robot server
  // (PREF.batteryPoweroff), across reloads, and is cleared only when the
  // same server answers another level with a settled reading (two samples:
  // a robot just booted on a spent pack reads `ok` until it has them).
  const BATTERY_POLL_OK_MS = 5000;
  const BATTERY_POLL_NEAR_MS = 1000;
  const BATTERY_POLL_UNANSWERED_MS = 15000;
  const BATTERY_FETCH_TIMEOUT_MS = 3000;
  // 3.232.B: after the stub's shutdown the person is at the power button,
  // waiting for the card to turn; two misses at 3 s took up to 8 s (2 s,
  // not 1.5: a phone on a slow tunnel, review). Only the stub: its "stopped
  // answering" is hedged and an answer turns it back, while quiet after
  // `powering_off` starts the count to "safe".
  const BATTERY_FETCH_TIMEOUT_STUB_MS = 2000;
  const BATTERY_STALE_MS = 15000;
  const BATTERY_LEVELS = { ok: true, low: true, reserve: true, poweroff: true };
  let batteryGen = 0, batteryInFlight = false, batteryAnnounced = "ok";

  function batteryInterval() {
    if (shutdownCurrent()) return BATTERY_POLL_NEAR_MS;
    if (state.robotMisses === 1) return BATTERY_POLL_NEAR_MS;   // 3.232: ask again soon
    if (state.robotQuiet) return BATTERY_POLL_OK_MS;            // and see it come back
    const b = state.battery;
    if (!b) return BATTERY_POLL_UNANSWERED_MS;
    return b.level === "reserve" || b.level === "poweroff" ? BATTERY_POLL_NEAR_MS
      : BATTERY_POLL_OK_MS;
  }

  function scheduleBatteryPoll(ms) {
    clearTimeout(state.batteryTimerId);
    state.batteryTimerId = setTimeout(pollBattery, ms);
  }

  // A new robot server (connect()), or the page shown again: read now. A
  // read still in flight sees the generation move and reads again for the
  // new server as it lands, so there is only ever one chain.
  function restartBatteryPoll() {
    batteryGen++;
    if (batteryCancel) batteryCancel();    // 3.232.B: do not wait out a hung read
    clearTimeout(state.batteryTimerId);
    state.batteryTimerId = null;
    const url = state.serverUrl;
    if (!state.shutdown || state.shutdown.url !== url) state.shutdown = shutdownLoad(url);
    if (state.robotHeardUrl !== url) {     // 3.232: another robot's silence is not this one's
      state.robotHeardUrl = url;
      state.robotMisses = 0;
      state.robotHeardAt = null;
      state.robotQuiet = false;
    }
    // What is known before the first answer: this server's remembered
    // Power-off, or nothing (another server's level is not this one's).
    if (!state.battery || state.battery.url !== url) {
      state.battery = url && prefGet(PREF.batteryPoweroff) === url ? remembered(url) : null;
    }
    renderBattery();
    pollBattery();
  }

  function remembered(url) {
    return { url: url, level: "poweroff", v: null, ladder: {}, readAt: 0, answeredAt: 0 };
  }

  async function pollBattery() {
    if (batteryInFlight) return;           // the read in flight reschedules
    clearTimeout(state.batteryTimerId);
    state.batteryTimerId = null;
    const url = state.serverUrl;
    if (!url) return;                      // connect() starts it again
    if (document.hidden) { scheduleBatteryPoll(batteryInterval()); return; }
    const gen = batteryGen;
    batteryInFlight = true;
    try {
      const s = shutdownCurrent();
      const read = await readBattery(url, s && s.phase === "stub"
        ? BATTERY_FETCH_TIMEOUT_STUB_MS : BATTERY_FETCH_TIMEOUT_MS);
      if (gen !== batteryGen || url !== state.serverUrl) return;
      robotHeard(read.answered);
      const body = read.body;
      // A reading names one of the ladder's levels; anything else (a server
      // before 3.137, a level this page does not know) is no reading.
      if (body && typeof body === "object"
          && Object.prototype.hasOwnProperty.call(BATTERY_LEVELS, body.level)) {
        applyBattery(url, body);
      } else {
        batteryUnanswered(url, read.answered);
      }
    } finally {
      batteryInFlight = false;
      if (gen !== batteryGen) pollBattery();
      else if (state.serverUrl) scheduleBatteryPoll(batteryInterval());
    }
  }

  // One read of `GET /battery`: `{answered, body}`, never a rejection, and
  // always within `ms` by the page's own timer, not the request's (3.232.B):
  // a request to a host that went away mid-request may never settle, even
  // once aborted (seen live on an iPhone), and waiting on it froze the chain
  // -- no miss counted, no read again, the card and the header stuck for
  // good. Whatever it does later is dropped. Requests left unsettled are
  // counted per server, and past BATTERY_ABANDONED_MAX a read is a miss
  // without asking, so a dead host cannot take every connection the page has
  // to it (review). One is forgotten after BATTERY_ABANDONED_FORGET_MS
  // whether or not it settles, so a robot that comes back is asked again
  // (Thermos). `restartBatteryPoll()` cancels the read in flight.
  const BATTERY_ABANDONED_MAX = 2;
  const BATTERY_ABANDONED_FORGET_MS = 20000;
  const batteryAbandoned = {};      // server URL -> requests left unsettled
  let batteryCancel = null;

  async function readBattery(url, ms) {
    const miss = { answered: false, body: null };
    if ((batteryAbandoned[url] || 0) >= BATTERY_ABANDONED_MAX) return miss;
    const ctl = new AbortController();
    let timer = null, cancel = null, limit = null, reqSettled = false, abandoned = false;
    const late = new Promise(function (resolve, reject) {
      cancel = function () { ctl.abort(); reject(new Error("cancelled")); };
      limit = function (waits) {       // not while it waits here after a Stop (3.399.AD): no miss of the robot's
        clearTimeout(timer);
        if (!waits) timer = setTimeout(function () {
          ctl.abort();
          reject(new Error("no reply within " + ms + " ms"));
        }, ms);
      };
      limit();
    });
    late.catch(function () {});
    batteryCancel = cancel;
    const req = net.send(url + "/battery",
      { headers: authHeaders(), signal: ctl.signal, cache: "no-store" }, { early: true, waits: limit });
    const settle = function () {
      reqSettled = true;
      if (abandoned) { abandoned = false; batteryAbandoned[url]--; }
    };
    req.then(settle, settle);
    try {
      const res = await Promise.race([req, late]);
      // 3.232: any reply from the robot server itself is an answer,
      // whatever its status (a wrong code's 401, an unhandled error's
      // plain-text 500), decided when its headers arrive: a slow body is
      // still an answer (review). Not: a gateway's 502-504, or a tunnel's
      // HTML 404 for a robot that is gone (ngrok's offline page; the robot
      // server's own 404 is JSON). ngrok's error header is not readable
      // cross-origin.
      const html = /html/i.test(res.headers.get("content-type") || "");
      const answered = res.status !== 502 && res.status !== 503 && res.status !== 504
        && !(res.status === 404 && html);
      let body = null;     // not JSON, or not in time: an answer with no reading
      if (res.ok) { try { body = await Promise.race([res.json(), late]); } catch (e) { body = null; } }
      return { answered: answered, body: body };
    } catch (e) {
      if (!reqSettled && !abandoned) {
        abandoned = true;
        batteryAbandoned[url] = (batteryAbandoned[url] || 0) + 1;
        setTimeout(function () {
          if (abandoned) { abandoned = false; batteryAbandoned[url]--; }
        }, BATTERY_ABANDONED_FORGET_MS);
      }
      return miss;
    } finally {
      clearTimeout(timer);
      if (batteryCancel === cancel) batteryCancel = null;
    }
  }

  function applyBattery(url, body) {
    const ladder = body.ladder && typeof body.ladder === "object" ? body.ladder : {};
    const prev = state.battery && state.battery.url === url ? state.battery : null;
    const wasOff = (prev && prev.level === "poweroff") || prefGet(PREF.batteryPoweroff) === url;
    // Two distinct samples (robot/battery_ladder.py READINGS); a server
    // that does not say is read as settled.
    const settled = typeof ladder.samples !== "number" || ladder.samples >= 2;
    let level = body.level;
    if (level !== "poweroff" && wasOff && !settled) level = "poweroff";   // not yet known
    const now = performance.now();
    state.battery = { url: url, level: level, readAt: now, answeredAt: now,
                      ladder: level === body.level ? ladder : (prev ? prev.ladder : {}),
                      v: typeof body.v === "number" && body.usable !== false ? body.v : null };
    if (level === "poweroff") prefSet(PREF.batteryPoweroff, url);
    else if (prefGet(PREF.batteryPoweroff) === url) prefSet(PREF.batteryPoweroff, "");
    shutdownAnswered(url, ladder);
    renderBattery();
  }

  // ---------- 3.170: Shut down, before the Rover's power button ----------
  //
  // The robot server runs the sequence; `GET /battery`'s `ladder.request`
  // says how far it got. The phone cannot see the power: a robot that goes
  // quiet may be off or may be out of reach, so even the best case names the
  // light. `quietAt` is the wall clock, so a reload keeps counting.
  const SHUTDOWN_POST_TIMEOUT_MS = 10000;
  let shutdownSending = false;

  function shutdownLoad(url) {
    try {
      const s = JSON.parse(prefGet(PREF.shutdown) || "null");
      // A request in flight did not survive the reload that brought us here.
      return s && s.url === url ? Object.assign(s, { sending: false }) : null;
    } catch (e) { return null; }
  }

  function shutdownSave(s) {
    state.shutdown = s;
    prefSet(PREF.shutdown, s ? JSON.stringify(s) : "");
    renderStartState();                  // 3.399.B: a shut-down robot takes no Start
  }

  function shutdownCurrent() {
    const s = state.shutdown;
    return s && s.url === state.serverUrl ? s : null;
  }

  function shutdownAnswered(url, ladder) {
    // A server before 3.170 says nothing about it.
    if (!Object.prototype.hasOwnProperty.call(ladder, "request")) return;
    const s = state.shutdown && state.shutdown.url === url ? state.shutdown : null;
    const r = ladder.request;
    if (r) {
      shutdownSave({ url: url, phase: r.phase, settleS: r.settle_s, quietAt: null, confirmed: true,
                     sending: !!(s && s.sending), steps: ladder.shutdown || [] });
    } else if (s && !s.sending) {
      // Never heard of it: the request was lost. Heard, and now no record of
      // it: this is a fresh boot.
      if (!s.confirmed) document.getElementById("shutdown-error").textContent = t("shutdown.notReceived");
      shutdownSave(null);
    }
  }

  function shutdownQuiet(url) {
    const s = state.shutdown && state.shutdown.url === url ? state.shutdown : null;
    if (s && s.quietAt == null) shutdownSave(Object.assign({}, s, { quietAt: Date.now() }));
  }

  // Which of the banner's states this is, and the seconds left to wait.
  function shutdownView(s) {
    // 3.232: the stub's robot is still on, by its own word, until it stops
    // answering (the power button, most likely; the phone cannot tell off
    // from out of reach). Two misses, as the header counts them: one dropped
    // request must not flip the card and back. A failed power-off keeps its
    // "still on, a hard cut" warning: a quiet robot there may be only a lost
    // connection to one that is running (review).
    if (s.phase === "stub") return { view: state.robotQuiet ? "gone" : "stub" };
    if (s.phase === "failed") return { view: "failed" };
    if (s.quietAt == null) return { view: s.phase === "powering_off" ? "powering" : "stopping" };
    if (s.phase !== "powering_off") return { view: "unknown" };
    const left = Math.ceil(s.settleS - (Date.now() - s.quietAt) / 1000);
    return left > 0 ? { view: "settling", left: left } : { view: "safe" };
  }

  function renderShutdown(el, s) {
    const v = shutdownView(s);
    if (shutDownBadge() !== paintedBadge) paintRobotStatus();     // 3.137.C
    el.hidden = false;
    el.dataset.level = v.view === "failed" ? "poweroff" : "reserve";
    el.dataset.shutdown = v.view;
    const title = t("shutdown." + v.view + "Title", {s: v.left});
    document.getElementById("battery-title").textContent = title;
    document.getElementById("battery-body").textContent = t("shutdown." + v.view + "Body");
    document.getElementById("battery-detail").textContent = t("shutdown.detail", {
      phase: s.phase, steps: (s.steps || []).map(batteryStep).join(", ") || "none yet"});
    if (v.view === "settling") state.batteryTickId = setTimeout(renderBattery, 1000);
    // Announced once a state, never each second of the wait.
    if (batteryAnnounced !== "shutdown:" + v.view) {
      batteryAnnounced = "shutdown:" + v.view;
      document.getElementById("battery-announce").textContent = v.view === "settling"
        ? t("shutdown.settlingBody") : title;
    }
  }

  function renderShutdownPanel() {
    const btn = document.getElementById("btn-shutdown");
    if (!btn) return;
    document.getElementById("shutdown-label").textContent = t("shutdown.label");
    document.getElementById("shutdown-lede").textContent = t("shutdown.lede");
    btn.textContent = t("shutdown.button");
    document.getElementById("btn-shutdown-yes").textContent = t("shutdown.yes");
    document.getElementById("btn-shutdown-cancel").textContent = t("shutdown.cancel");
    const busy = !!shutdownCurrent() || shutdownSending;
    btn.disabled = !state.connected || busy;
    if (btn.disabled) document.getElementById("shutdown-confirm").hidden = true;
  }

  function shutdownConfirmWords() {
    if (state.brainMissionRunning && state.brainTarget) {
      return t("shutdown.confirmTarget", {target: state.brainTarget});
    }
    return state.brainMissionRunning || state.robotMissionLive
      ? t("shutdown.confirmMission") : t("shutdown.confirm");
  }

  function shutdownRefusedWords(e) {
    if (e.status === 401) return t("shutdown.badCode");
    if (e.status === 403 && /shutdown_no_secret/.test(e.message || "")) return t("shutdown.noSecret");
    if (e.status === 404) return t("shutdown.unsupported");
    if (e.status === 409 && /server_restarting/.test(e.message || "")) return t("shutdown.restarting");
    return t("shutdown.refused", {status: e.status});
  }

  async function shutdownSend() {
    const url = state.serverUrl;
    if (!url || shutdownSending || shutdownCurrent()) return;
    shutdownSending = true;
    document.getElementById("shutdown-error").textContent = "";
    // Best effort, not waited on: the robot's own Stop ends the mission too,
    // and a brain that is down must not hold this up.
    if (state.brainConnected && state.brainMissionRunning) {
      stopBrainMission().then(function (p) {      // no tap on a Stop: the robot is not asked here
        if (p.worked) showToast(t("mission.searchStopped"), "ok");
      });
    }
    if (driveViaBrainMoving()) stopGuidance();
    shutdownSave({ url: url, phase: "stopping", settleS: null, quietAt: null, confirmed: false,
                   sending: true, steps: [] });
    renderBattery();
    const ctl = new AbortController();
    const timer = setTimeout(function () { ctl.abort(); }, SHUTDOWN_POST_TIMEOUT_MS);
    try {
      const reply = await apiPost("/power/shutdown", {}, {"x-driver": DRIVER_DPAD}, ctl.signal);
      const r = reply.request;
      if (state.shutdown && state.shutdown.url === url) {
        shutdownSave(Object.assign({}, state.shutdown, { sending: false, confirmed: true },
                                   r ? { phase: r.phase, settleS: r.settle_s } : {}));
      }
    } catch (e) {
      if (e.status >= 400 && e.status < 500) {
        shutdownSave(null);
        document.getElementById("shutdown-error").textContent = shutdownRefusedWords(e);
      } else if (state.shutdown && state.shutdown.url === url) {
        // No answer, or a tunnel's 5xx: it may or may not have landed. The
        // next reading says which.
        shutdownSave(Object.assign({}, state.shutdown, { sending: false }));
      }
    } finally {
      clearTimeout(timer);
      shutdownSending = false;
      renderBattery();
      // Drops a read begun before the request, which would say "none".
      if (state.serverUrl === url) restartBatteryPoll();
    }
  }

  // ---------- 3.163.B: schedules (the autopilot keeps them) ----------

  const SCHED_RELOAD_MS = 20000;
  const SCHED_ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];
  const SCHED_DAY_KEYS = ["sched.day0", "sched.day1", "sched.day2", "sched.day3",
                          "sched.day4", "sched.day5", "sched.day6"];
  // The view is the brain's at `schedViewUrl`: one from another brain is never
  // shown or written back (review round 1). `schedSeq` counts saves, so a load
  // begun before one is dropped rather than undo it.
  let schedView = null, schedViewUrl = null, schedLoadedAt = 0, schedLoading = false;
  let schedSaving = false, schedSeq = 0;
  const schedForm = { job: "find", days: SCHED_ALL_DAYS.slice() };

  function schedWhy(reason) {
    return strings.has("sched.why." + reason) ? t("sched.why." + reason) : reason;
  }

  function schedClock(at) {        // "09:00" -> "9:00"
    const parts = String(at || "").split(":");
    return parts.length === 2 ? String(Number(parts[0])) + ":" + parts[1] : at;
  }

  function schedDays(days) {
    if (days.length === 7) return t("sched.daysAll");
    return days.map(function (d) { return t(SCHED_DAY_KEYS[d]); }).join(", ");
  }

  // When a due time is, in words. From the autopilot's own count of seconds,
  // so a phone in another time zone (or the clock of a test) still agrees.
  function schedWhen(inS, at) {
    const due = new Date(Date.now() + inS * 1000);
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const day = new Date(due); day.setHours(0, 0, 0, 0);
    const diff = Math.round((day - today) / 86400000);
    const clock = schedClock(at);
    if (diff <= 0) return t("sched.today", { at: clock });
    if (diff === 1) return t("sched.tomorrow", { at: clock });
    return t("sched.onDay", { day: t(SCHED_DAY_KEYS[(due.getDay() + 6) % 7]), at: clock });
  }

  function schedAgo(line) {
    return schedClock(String(line.due || "").slice(11, 16));
  }

  // 3.314: only a view the renders can read is kept. Any other 200 (a brain
  // or proxy that answers the path with something else) was stored, and the
  // next render threw on `schedules.length` -- inside renderMissionCard, so
  // on every brain poll: the panel stopped watching and Close stopped nothing.
  // Checked: what renderSchedules and renderMissionSchedule read unguarded.
  function schedShaped(view) {
    const obj = function (x) { return !!x && typeof x === "object"; };
    const listOrNone = function (x) { return x == null || Array.isArray(x); };
    if (!obj(view) || !Array.isArray(view.schedules)) return null;
    const rowsOk = view.schedules.every(function (s) {
      return obj(s) && Array.isArray(s.days) && typeof s.at === "string";
    });
    const nextOk = view.next == null
      || (obj(view.next) && typeof view.next.at === "string" && typeof view.next.in_s === "number");
    const linesOk = listOrNone(view.runs) && listOrNone(view.waiting)
      && (view.runs || []).every(obj) && (view.waiting || []).every(obj);
    return rowsOk && nextOk && linesOk ? view : null;
  }

  async function loadSchedules(force) {
    if (!state.brainConnected) return;
    if (schedViewUrl !== state.brainUrl) { schedView = null; schedLoadedAt = 0; force = true; }
    if (schedLoading || schedSaving) return;
    if (!force && Date.now() - schedLoadedAt < SCHED_RELOAD_MS) return;
    schedLoading = true;
    const url = state.brainUrl, seq = schedSeq;
    try {
      const view = await brainApi("GET", "/schedules");
      if (url !== state.brainUrl || seq !== schedSeq) return;   // another brain, or a save since
      const shaped = schedShaped(view);
      if (!shaped && schedView) {
        // A malformed reload keeps this brain's last list and says so, as
        // any other failed load does (below); with no list yet, the panel
        // stays hidden, as for a 404.
        throw new Error("not a schedules answer");
      }
      schedView = shaped;
      schedViewUrl = url;
      schedLoadedAt = Date.now();
      document.getElementById("sched-error").textContent = "";
    } catch (e) {
      if (url !== state.brainUrl) return;
      // An older autopilot has no schedules: the panel stays hidden. Any
      // other failure keeps this brain's last list, so the panel (and the
      // error in it) stays in view.
      if (e.status === 404) schedView = null;
      schedLoadedAt = Date.now();
      if (e.status !== 404) {
        document.getElementById("sched-error").textContent = t("sched.loadFailed", { why: e.message });
      }
    } finally {
      schedLoading = false;
      renderSchedules();
    }
  }

  async function saveSchedules(body) {
    if (schedSaving || schedViewUrl !== state.brainUrl) return false;
    schedSaving = true;
    schedSeq += 1;
    const url = state.brainUrl;
    renderSchedules();
    try {
      const view = await brainApi("PUT", "/schedules", body);
      if (url !== state.brainUrl) return false;
      if (!schedShaped(view)) throw new Error("not a schedules answer");   // keeps the last list
      schedView = view;
      schedLoadedAt = Date.now();
      document.getElementById("sched-error").textContent = "";
      return true;
    } catch (e) {
      if (url !== state.brainUrl) return false;     // another brain since: not its failure
      document.getElementById("sched-error").textContent = t("sched.failed", { why: e.message });
      return false;
    } finally {
      schedSaving = false;
      renderSchedules();
    }
  }

  function schedBody(changes) {
    return Object.assign({
      enabled: !!schedView.enabled,
      schedules: schedView.schedules.map(function (s) {
        return { id: s.id, job: s.job, target: s.target, days: s.days, at: s.at, enabled: s.enabled };
      }),
    }, changes);
  }

  function schedLastLine(id) {
    return (schedView.runs || []).find(function (r) { return r.id === id; }) || null;
  }

  function schedRowWords(s) {
    const words = { days: schedDays(s.days), at: schedClock(s.at), target: s.target };
    return s.job === "find" ? t("sched.rowFind", words) : t("sched.rowSurvey", words);
  }

  function schedResultWords(s) {
    const waiting = (schedView.waiting || []).find(function (w) { return w.id === s.id; });
    if (waiting) return t("sched.waiting", { why: schedWhy(waiting.reason) });
    const line = schedLastLine(s.id);
    if (!line) return "";
    if (line.outcome === "fired") return t("sched.ran", { when: schedAgo(line) });
    return t("sched.skipped", { when: schedAgo(line),
      why: schedWhy(line.outcome === "missed_down" ? "missed_down" : line.reason) });
  }

  function renderSchedules() {
    const panel = document.getElementById("schedules-panel");
    if (schedViewUrl !== state.brainUrl) schedView = null;
    panel.hidden = !state.brainConnected || !schedView;
    renderMissionSchedule();
    if (panel.hidden) return;
    document.getElementById("sched-label").textContent = t("sched.label");
    document.getElementById("sched-lede").textContent = t("sched.lede");
    const notHere = document.getElementById("sched-not-here");
    notHere.hidden = schedView.allowed !== false;
    notHere.textContent = t("sched.notHere");
    const master = document.getElementById("sched-master");
    master.textContent = schedView.enabled ? t("sched.on") : t("sched.off");
    master.setAttribute("aria-pressed", schedView.enabled ? "true" : "false");
    master.classList.toggle("active-mode", !!schedView.enabled);
    master.disabled = schedSaving || !schedView.schedules.length;
    const list = document.getElementById("sched-list");
    list.textContent = "";
    if (!schedView.schedules.length) {
      const empty = document.createElement("li");
      empty.className = "sched-empty";
      empty.textContent = t("sched.empty");
      list.appendChild(empty);
    }
    schedView.schedules.forEach(function (s) {
      const li = document.createElement("li");
      li.className = "sched-row";
      const what = document.createElement("div");
      what.className = "sched-what";
      what.textContent = schedRowWords(s);
      const result = document.createElement("div");
      result.className = "sched-result";
      result.textContent = schedResultWords(s);
      const remove = document.createElement("button");
      remove.className = "ghost sched-remove";
      remove.type = "button";
      remove.textContent = t("sched.remove");
      remove.setAttribute("aria-label", t("sched.removeOne", { what: schedRowWords(s) }));
      remove.disabled = schedSaving;
      remove.onclick = function () {
        const rest = schedBody({}).schedules.filter(function (x) { return x.id !== s.id; });
        saveSchedules(schedBody({ schedules: rest, enabled: rest.length ? !!schedView.enabled : false }));
      };
      li.appendChild(what);
      li.appendChild(result);
      li.appendChild(remove);
      list.appendChild(li);
    });
    const add = document.getElementById("sched-add");
    add.textContent = t("sched.add");
    add.disabled = schedSaving;
    document.getElementById("sched-job-find").textContent = t("sched.find");
    document.getElementById("sched-job-survey").textContent = t("sched.survey");
    document.querySelectorAll(".sched-job").forEach(function (b) {
      const on = b.dataset.job === schedForm.job;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("active-mode", on);
    });
    document.getElementById("sched-target-label").textContent = t("sched.target");
    document.getElementById("sched-target-label").hidden = schedForm.job !== "find";
    document.getElementById("sched-target").hidden = schedForm.job !== "find";
    document.getElementById("sched-at-label").textContent = t("sched.at");
    document.getElementById("sched-days-label").textContent = t("sched.days");
    renderSchedDays();
    document.getElementById("sched-cancel").textContent = t("sched.cancel");
    const save = document.getElementById("sched-save");
    save.textContent = t("sched.save");
    save.disabled = schedSaving;
  }

  function renderSchedDays() {
    const box = document.getElementById("sched-days");
    if (!box.children.length) {
      const every = document.createElement("button");
      every.type = "button";
      every.className = "ghost sched-day sched-every";
      every.dataset.day = "all";
      box.appendChild(every);
      SCHED_ALL_DAYS.forEach(function (d) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "ghost sched-day";
        b.dataset.day = String(d);
        box.appendChild(b);
      });
      box.onclick = function (ev) {
        const b = ev.target.closest(".sched-day");
        if (!b) return;
        if (b.dataset.day === "all") {
          schedForm.days = schedForm.days.length === 7 ? [] : SCHED_ALL_DAYS.slice();
        } else {
          const d = Number(b.dataset.day);
          schedForm.days = schedForm.days.indexOf(d) >= 0
            ? schedForm.days.filter(function (x) { return x !== d; })
            : schedForm.days.concat([d]).sort();
        }
        renderSchedDays();
      };
    }
    Array.prototype.forEach.call(box.children, function (b) {
      const all = b.dataset.day === "all";
      const on = all ? schedForm.days.length === 7 : schedForm.days.indexOf(Number(b.dataset.day)) >= 0;
      b.textContent = all ? t("sched.everyDay") : t(SCHED_DAY_KEYS[Number(b.dataset.day)]);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("active-mode", on);
    });
  }

  // Home's one line: the next run, schedules off, or why the last was skipped.
  function renderMissionSchedule() {
    const el = document.getElementById("mission-schedule");
    if (!el) return;
    const v = state.brainConnected && schedViewUrl === state.brainUrl ? schedView : null;
    let words = "";
    if (v && v.schedules && v.schedules.length) {
      const last = (v.runs || [])[0];
      if (!v.enabled) {
        words = t("sched.homeOff");
      } else if (last && last.outcome !== "fired") {
        words = t("sched.homeSkipped",
          { why: schedWhy(last.outcome === "missed_down" ? "missed_down" : last.reason) });
      } else if (v.next) {
        const when = schedWhen(v.next.in_s, v.next.at.slice(11, 16));
        words = v.next.job === "find" ? t("sched.nextFind", { target: v.next.target, when: when })
          : t("sched.nextSurvey", { when: when });
      }
    }
    el.hidden = !words;
    if (el.textContent !== words) el.textContent = words;
  }

  document.getElementById("sched-master").onclick = function () {
    if (!schedView) return;
    saveSchedules(schedBody({ enabled: !schedView.enabled }));
  };
  document.getElementById("sched-add").onclick = function () {
    document.getElementById("sched-form").hidden = false;
    document.getElementById("sched-add").hidden = true;
    renderSchedules();
  };
  document.getElementById("sched-job-group").onclick = function (ev) {
    const b = ev.target.closest(".sched-job");
    if (!b) return;
    schedForm.job = b.dataset.job;
    renderSchedules();
  };
  function schedCloseForm() {
    document.getElementById("sched-form").hidden = true;
    document.getElementById("sched-add").hidden = false;
  }
  document.getElementById("sched-cancel").onclick = schedCloseForm;
  document.getElementById("sched-save").onclick = async function () {
    if (!schedView) return;
    const err = document.getElementById("sched-error");
    const target = document.getElementById("sched-target").value.trim();
    if (schedForm.job === "find" && !target) { err.textContent = t("sched.needTarget"); return; }
    if (!schedForm.days.length) { err.textContent = t("sched.needDay"); return; }
    if (schedView.schedules.length >= 10) { err.textContent = t("sched.full"); return; }
    const row = { id: "s" + Date.now().toString(36), job: schedForm.job,
                  target: schedForm.job === "find" ? target : null,
                  days: schedForm.days.slice(), at: document.getElementById("sched-at").value || "09:00",
                  enabled: true };
    const first = !schedView.schedules.length;
    // The first schedule turns schedules on: a person who adds one wants it to run.
    const ok = await saveSchedules(schedBody({
      schedules: schedBody({}).schedules.concat([row]),
      enabled: first ? true : !!schedView.enabled }));
    if (ok) {
      schedCloseForm();
      document.getElementById("sched-target").value = "";
    }
  };

  // 3.399.O: the scroll below can put Yes or Cancel where Shut down was, so a
  // double tap's second tap would answer a question nobody has read. A tap that soon,
  // on the same spot, is that second tap; a key (detail 0) never is.
  var shutdownOpened = null;
  function shutdownSecondTap(e) {
    const o = shutdownOpened;
    return !!(o && e.detail && e.timeStamp - o.at < 600
      && Math.hypot(e.clientX - o.x, e.clientY - o.y) < 40);
  }
  document.getElementById("btn-shutdown").onclick = function (e) {
    shutdownOpened = { at: e.timeStamp, x: e.clientX, y: e.clientY };
    document.getElementById("shutdown-confirm-text").textContent = shutdownConfirmWords();
    document.getElementById("shutdown-error").textContent = "";
    const box = document.getElementById("shutdown-confirm");
    box.hidden = false;
    // 3.399.O: below the button it can open under the bars, so Yes is not
    // seen and a tap there hits a tab. "nearest" leaves a question already
    // in view where it is; twin.css's scroll margin is the bars' room.
    box.scrollIntoView({ block: "nearest" });
  };
  document.getElementById("btn-shutdown-cancel").onclick = function (e) {
    if (shutdownSecondTap(e)) return;
    document.getElementById("shutdown-confirm").hidden = true;
  };
  document.getElementById("btn-shutdown-yes").onclick = function (e) {
    if (shutdownSecondTap(e)) return;
    document.getElementById("shutdown-confirm").hidden = true;
    shutdownSend();
  };

  // ---------- 3.232: a connected robot that stops answering ----------
  //
  // "Connected" used to be set once, at Connect, and never taken back: a
  // robot switched off still read Connected. The battery poll reads the
  // robot every 1-15 s on every tab, so it is the liveness check too. One
  // miss asks again within a second (a dropped request over a tunnel is not
  // a dead robot); the second reads "Not answering" in the header and in
  // Settings, until the robot answers again.
  const ROBOT_QUIET_MISSES = 2;

  var ROBOT_RETRY_MS = 5000, robotRetryAt = 0;      // 3.399.B
  function robotHeard(answered) {
    if (answered) {
      state.robotMisses = 0;
      state.robotHeardAt = Date.now();
      if (state.robotQuiet) {
        state.robotQuiet = false;
        renderRobotQuiet();
      }
      // 3.137.C: back after a shutdown and a reload (connect() failed
      // then): reconnect, as the "Shut down" badge promises. 3.399.B: also a
      // robot that was off when the page loaded, at the battery poll's own
      // pace (one answer, one connect). Never over a Connect in flight, nor
      // for a code it refused: a person's Connect changes that.
      // At most one every ROBOT_RETRY_MS: a robot that answers here and
      // fails connect() (a frame it cannot give) must not loop the two.
      if (!state.connected && !state.connecting && !state.robotRefused
          && Date.now() - robotRetryAt >= ROBOT_RETRY_MS) {
        robotRetryAt = Date.now();
        connect({ silent: true, retry: true, auto: true });
      }
      return;
    }
    state.robotMisses = (state.robotMisses || 0) + 1;
    // A shutdown under way counts too: after a reload with the robot off,
    // connect() fails and the stub card must still see it go quiet (review).
    if (state.robotMisses >= ROBOT_QUIET_MISSES && (state.connected || shutdownCurrent())
        && !state.connecting && !state.robotQuiet) {
      state.robotQuiet = true;
      renderRobotQuiet();
    }
  }

  function robotHeardWhen() {
    if (!state.robotHeardAt) return null;
    const d = new Date(state.robotHeardAt);
    const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString() ? time
      : d.toLocaleDateString([], { month: "short", day: "numeric" }) + ", " + time;
  }

  // 3.137.C: quiet after this page's own power-off request is the expected
  // end, drawn in grey: "Powering off" through the settle, "Shut down" once
  // the banner says safe. Null otherwise (3.232's "Not answering" stands).
  // Not tied to state.connected: after a reload with the board off,
  // connect() has failed and the banner still says to switch off.
  function shutDownBadge() {
    const off = shutdownCurrent();
    if (!state.robotQuiet || !off || off.phase !== "powering_off" || off.quietAt == null) return null;
    return shutdownView(off).view === "safe" ? "shutDown" : "poweringOff";
  }

  function renderRobotQuiet() {
    paintRobotStatus();
    renderBattery();         // the stub card's "gone" follows robotQuiet
    renderDriveNote();       // 3.399.C
    renderStartState();
  }

  // Settings' robot badge and the header, from robotQuiet and the shutdown.
  // renderShutdown() calls it too, when the badge's state changes (the
  // settle running out turns "Powering off" into "Shut down").
  var paintedBadge = null;      // `var`: renderShutdown() may run before this line does
  function paintRobotStatus() {
    const el = document.getElementById("connection-status");
    // Settings' badge says "Not answering" only of a connected robot: when
    // connect() failed (a reload with the robot off), its own failure stays,
    // and nothing would put it back (Thermos). The stub card still counts.
    const badge = shutDownBadge();
    paintedBadge = badge;
    if (badge) {
      setVoicedConnStatus(el, function () {
        setConnStatus(el, "idle", t("robot." + badge + "Label"),
                      badge === "shutDown" ? t("robot.shutDownDetail") : "");
      });
    } else if (state.robotQuiet && state.connected) {
      const when = robotHeardWhen();
      setVoicedConnStatus(el, function () {
        setConnStatus(el, "err", t("robot.quietLabel"),
                      when ? t("robot.quietDetail", {when: when}) : t("robot.quietDetailNever"));
      });
    } else if (state.connected && !state.connecting) {   // connect() owns it while it runs
      setConnStatus(el, "ok", "Connected", state.serverUrl);
    }
    renderHeaderConnStatus();
    renderStartState();                  // 3.399.B: quiet, or shut down
  }

  // No reading: the robot is off, out of reach, or answered something else
  // (a wrong secret, an error). See the rules above.
  function batteryUnanswered(url, answered) {
    if (!answered) shutdownQuiet(url);     // 3.232: an answer, even a refusal, is not quiet
    const b = state.battery && state.battery.url === url ? state.battery : null;
    if (prefGet(PREF.batteryPoweroff) === url && (!b || b.level !== "poweroff")) {
      state.battery = remembered(url);
    } else if (b && b.level === "reserve" && batteryCountdown(b) === 0) {
      state.battery = Object.assign({}, b, { level: "poweroff", ladder: {} });
      prefSet(PREF.batteryPoweroff, url);
    } else if (b && (b.level === "low" || (b.level === "reserve" && batteryCountdown(b) == null))
               && performance.now() - b.answeredAt > BATTERY_STALE_MS) {
      state.battery = null;
    } else if (!b || b.level === "ok") {
      state.battery = null;
    }
    renderBattery();
  }

  // Seconds to the power-off: the server's countdown, less the time since
  // it was read, so it falls between reads.
  function batteryCountdown(b) {
    const s = b.ladder.poweroff_in_s;
    if (typeof s !== "number") return null;
    return Math.max(0, Math.ceil(s - (performance.now() - b.readAt) / 1000));
  }

  function batteryVolts(x) {
    return typeof x === "number" ? x.toFixed(2) : "?";
  }

  function batteryDetail(b) {
    const lv = b.ladder.levels_v || {};
    return t("battery.detail", {
      v: b.v == null ? t("battery.noReading") : b.v.toFixed(2),
      low: batteryVolts(lv.low), reserve: batteryVolts(lv.reserve),
      poweroff: batteryVolts(lv.poweroff),
      checking: b.ladder.checking ? t("battery.checking", {level: b.ladder.checking}) : "",
    });
  }

  // A power-off step as Engineer mode reads it: rc None is a step that
  // timed out or could not run (robot/server.py run_step()).
  function batteryStep(st) {
    if (st.stub) return st.step + " stub";
    return st.step + (st.rc == null ? " failed" : " rc " + st.rc);
  }

  function renderBattery() {
    const el = document.getElementById("battery-banner");
    if (!el) return;
    const b = state.battery;
    const level = b ? b.level : "ok";
    clearTimeout(state.batteryTickId);
    state.batteryTickId = null;
    renderShutdownPanel();
    // 3.170: a shutdown under way is the banner's whole message.
    const shutdown = shutdownCurrent();
    if (shutdown) { renderShutdown(el, shutdown); return; }
    delete el.dataset.shutdown;
    if (batteryAnnounced.indexOf("shutdown:") === 0) batteryAnnounced = "ok";
    el.dataset.level = level;
    el.hidden = level === "ok";
    let title = "", body = "", say = "";
    if (level === "low") {
      title = t("battery.lowTitle");
      body = t("battery.lowBody");
      say = t("battery.announceLow");
    } else if (level === "reserve") {
      const s = batteryCountdown(b);
      title = s == null ? t("battery.reserveBare")
        : s <= 0 ? t("battery.reserveNow") : t("battery.reserveTitle", {s: s});
      body = t("battery.reserveBody", {speed: b.ladder.reserve_speed, control: driveWith()});
      say = s == null ? t("battery.reserveBare") : t("battery.announceReserve", {s: s});
      // The countdown falls each second between reads.
      if (s != null && s > 0) state.batteryTickId = setTimeout(renderBattery, 1000);
    } else if (level === "poweroff") {
      title = t("battery.poweroffTitle");
      const steps = (b.ladder.shutdown || []).map(batteryStep).join(", ");
      body = t("battery.poweroffBody", {why: b.ladder.poweroff_why || "?", steps: steps || "none yet"});
      say = t("battery.announcePoweroff");
    }
    document.getElementById("battery-title").textContent = title;
    document.getElementById("battery-body").textContent = body;
    document.getElementById("battery-detail").textContent =
      level === "ok" || !engineerMode() ? "" : batteryDetail(b);
    // Announced once a level, never each second of the countdown.
    if (level !== batteryAnnounced) {
      batteryAnnounced = level;
      document.getElementById("battery-announce").textContent = say;
    }
  }

  // A start refused at the battery (the brain's 409 `battery_low: ...`),
  // said for a person: a low pack, or a low reading being read again at rest
  // (control/brain_server.py; that one passes in a moment). Engineer mode
  // keeps the brain's reason.
  function batteryStartWords(e) {
    const msg = (e && e.message) || "";
    if (!/^battery_low:/.test(msg)) return null;
    return t(/again at rest/.test(msg) ? "mission.batteryCheck" : "mission.batteryLow", {why: msg});
  }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && state.serverUrl) restartBatteryPoll();
    // 3.132 Stage 3 (review): the STOP bar follows /health, which is not
    // read while hidden -- read it at once rather than up to 2 s later.
    if (!document.hidden && state.connected) renderWatchdog();
  });

  // The twin used to paint its own top-down view of the house here, from a
  // hardcoded copy of `sim/maps/starter_house.py`'s layout. **Deleted with
  // the ROS alignment** (`PLAN-ros-alignment.md`), for the reason N1 gave
  // when it built the other map: a page that draws a finished floor plan is
  // showing you the answer, not the robot's belief. `renderMap()` above
  // draws `GET /world/map` instead -- discovered, tri-state, and the same
  // route `slam_toolbox` will serve at R5. There is no layout to copy for a
  // real room, which is why this could never have survived the swap anyway.
  function render(frame) {
    frame = frame || state.lastFrame;
    if (!frame) return; // not connected yet -- nothing to draw
    drawFPV(frame);
    renderTelemetry(frame);
  }

  // Room / facing / free-cells / doorway used to be reported here. They were
  // `frame_description()`'s grid facts -- cells and cardinals -- and
  // `robot/interface.py` is explicit that no policy on the hardware path may
  // read them. A readout is a consumer too, so they went with the rest of
  // the cell layer. What is left is what survives a real robot: whether the
  // collar vetoed, and what the mission has searched.
  function renderTelemetry(frame) {
    // The Safety line: renderDriveNote() (3.399.C), which never says OK
    // without a robot that answers or after a refused move. The flash is
    // cleared by the timer commitAction sets when it begins (3.86).
    renderDriveNote();

    // 3.399.E: the header's rooms line is gone (it showed before any search).
  }

  function renderLog() {
    const el = document.getElementById("log");
    clearEmptyState(el);
    const entry = state.log[state.log.length - 1];
    const div = document.createElement("div");
    // 3.86: the same colour class the readout gives the same kind.
    const cls = REFUSAL_KIND_CLASS[entry.executed === false ? refusalKind(entry.reason) : "calm"];
    div.className = cls ? "entry " + cls : "entry";
    // Phase M4: name the refusal rather than stamping every one of them
    // VETOED. The reason was already being carried here and thrown away,
    // so a preemption and a wall produced identical lines -- which is the
    // surface version of the bug the whole phase is about. VETOED stays as
    // the fallback for a server that sends no reason.
    var tag = "";
    if (entry.executed === false) {
      tag = " [" + refusalLabel(entry.reason) + "]";
      if (entry.extra) div.title = entry.extra;
    }
    div.textContent = "#" + entry.step + " " + entry.room + " \u2192 " + entry.action + tag;
    el.appendChild(div);
    el.scrollTop = el.scrollHeight;

    if (state.found && !el.dataset.foundLogged) {
      const foundDiv = document.createElement("div");
      foundDiv.className = "entry found";
      foundDiv.textContent = "\u2605 FOUND " + state.foundSighting.object + " in " + state.foundSighting.room + " at step " + state.foundSighting.step;
      el.appendChild(foundDiv);
      el.dataset.foundLogged = "1";
    }
  }

  // ---------- controls ----------

  document.getElementById("btn-connect").onclick = function () { connectAll(); };
  document.getElementById("btn-health-check").onclick = function () { runHealthCheck(); };

  bindHoldButton("btn-forward", "FORWARD");
  // R6: tap the SLAM map to send the robot there.
  (function () {
    var mapCanvas = document.getElementById("world-map");
    if (mapCanvas) {
      mapCanvas.dataset.hold = "";         // 3.399.AB: its tap can drive
      mapCanvas.addEventListener("click", onMapTap);
      // 3.160: a split is drawn as a drag across the room.
      mapCanvas.addEventListener("pointerdown", roomsSplitStart);
      mapCanvas.addEventListener("pointermove", roomsSplitMove);
      mapCanvas.addEventListener("pointerup", roomsSplitEnd);
      mapCanvas.addEventListener("pointercancel", roomsSplitCancel);
      mapCanvas.addEventListener("pointerleave", roomsSplitCancel);
      // 3.161: a no-go zone or wall is drawn as a drag.
      mapCanvas.addEventListener("pointerdown", nogoDragStart);
      mapCanvas.addEventListener("pointermove", nogoDragMove);
      mapCanvas.addEventListener("pointerup", nogoDragEnd);
      mapCanvas.addEventListener("pointercancel", nogoDragCancel);
    }
  })();
  bindHoldButton("btn-reverse", "REVERSE");
  bindHoldButton("btn-left", "LEFT");
  bindHoldButton("btn-right", "RIGHT");
  // 3.219: a hold ends with the page: hidden (a phone locked, an app
  // switched), the window losing focus, the tab closed, any pointer up.
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") holdEnd("hidden");
  });
  window.addEventListener("blur", function () { holdEnd("blur"); });
  window.addEventListener("pagehide", function () { holdEnd("pagehide"); });
  landOn("btn-stop", driveStop);
  clickOn("btn-stop", driveStop);
  bindHoldButton("btn-look-left", "LOOK_LEFT");     // 3.220.B: hold to keep panning
  bindHoldButton("btn-look-right", "LOOK_RIGHT");
  bindHoldButton("btn-tilt-up", "TILT_UP");         // 3.220.C: tap a step, hold to keep tilting
  bindHoldButton("btn-tilt-down", "TILT_DOWN");
  document.getElementById("btn-look-center").dataset.hold = "";
  document.getElementById("btn-look-center").onclick = function () { manualAction("LOOK_CENTER"); };
  document.getElementById("btn-random-house").onclick = randomHouse;
  document.getElementById("btn-remap").onclick = remapNow;
  document.getElementById("btn-rooms").onclick = openRooms;
  document.getElementById("saw-found").onclick = showSawFound;
  document.getElementById("saw-open").onclick = openSawList;
  document.getElementById("debrief-toggle").onclick = function () { setDebriefOpen(!state.debriefOpen); };   // 3.359
  document.getElementById("saw-delete").onclick = deleteSaw;
  document.getElementById("saw-close").onclick = closeSaw;
  document.addEventListener("keydown", function (ev) {
    var v = document.getElementById("saw-viewer");
    if (ev.key !== "Escape" || !v || v.hidden) return;   // only while the viewer is open
    ev.stopPropagation();
    closeSaw();
  });
  document.getElementById("rooms-done").onclick = closeRooms;
  document.getElementById("btn-nogo").onclick = openNogo;
  document.getElementById("nogo-done").onclick = closeNogo;
  document.getElementById("nogo-draw").onclick = function () { nogoSetMode("area"); };
  document.getElementById("nogo-wall").onclick = function () { nogoSetMode("wall"); };
  document.getElementById("nogo-stairs").onclick = function () { nogoSetMode("stairs"); };
  document.getElementById("nogo-delete").onclick = function () {
    if (state.nogoSel) nogoEdit({op: "delete", zone_id: state.nogoSel}, "nogo.deleted");
  };
  document.getElementById("nogo-cancel").onclick = function () {
    state.nogoMode = null; state.nogoSel = null; state.nogoDrag = null; renderNogo(); renderMap();
  };
  document.querySelectorAll(".turn-step-btn").forEach(function (btn) {
    btn.onclick = function () { setTurnStep(Number(btn.dataset.turnDeg)); };
  });
  setTurnStep(Number(prefGet(PREF.turnStepDeg)) || 90);
  document.querySelectorAll(".drive-mode-btn").forEach(function (btn) {     // 3.335.C
    btn.onclick = function () {
      setDriveControls(btn.dataset.driveMode);
      prefSet(PREF.driveControls, state.driveControls);
    };
  });
  // Engineer mode is known before the first look at the control on screen.
  document.body.classList.toggle("debug-readouts", prefGet(PREF.debugReadouts) === "1");
  setDriveControls(prefGet(PREF.driveControls));

  // ---------- remote brain: this page as an observer (phase B4) ----------
  //
  // Everything above this line is a brain that lives in this tab: it
  // decides, it drives robot/server.py, and it dies with the page. This
  // section is the other arrangement -- control/brain_server.py owns the
  // loop, and the page only starts it, watches it, and stops it.
  //
  // The observable difference, and the whole reason the phase exists: this
  // polling loop is deliberately NOT paused on visibilitychange the way
  // Vision Autopilot's is. Backgrounding the tab pauses the *observer* (the
  // browser throttles its timers, and that is fine -- polling costs
  // nothing) and does not touch the mission. Come back, or open the page on
  // a second phone, and the robot has kept going. That is the proof the
  // brain actually moved off this device.
  //
  // Manual control stays pointed straight at robot/server.py and never goes
  // through here: the D-pad must keep working with the brain service down.

  const BRAIN_POLL_MS = 700;
  const BRAIN_EMPTY = ["bot", "No mission yet \u2014 Start hands the loop to the robot."];

  // Distinct from authHeaders() (robot/server.py's secret) -- the brain is
  // an independently deployable service with its own APP_SHARED_SECRET
  // (cloudformation/brain.yaml / teleop-brain.yaml each generate their own),
  // not necessarily the robot's. Conflating the two meant every brain call
  // silently sent the *robot's* secret, which 401s the moment the two
  // differ -- as they always do once each is its own ECS service.
  function brainAuthHeaders(extra, to) {
    const at = to || brainNow();
    const headers = Object.assign({}, extra);
    // 3.399.Q: `to` holds the code of a start's tap. A code changed since for
    // that same address is the present one; another address keeps the tap's.
    // 3.399.T: `tapCode` asks for the tap's (stopStartsSearch()).
    const secret = at.url === state.brainUrl && !at.tapCode ? state.brainSecret : at.secret;
    if (secret) headers["x-app-secret"] = secret;
    return tunnelHeaders(at.url, headers);
  }
  // The autopilot of this moment. 3.399.Q: a start's own stop goes to the one
  // that took the start (`to`), wherever the page has turned since.
  function brainNow() { return { url: state.brainUrl, secret: state.brainSecret }; }
  // `how`: how a read waits (js/net.js). `keep`: no Stop may drop it.
  async function brainApi(method, path, body, signal, to, how) {
    const out = net.send((to || brainNow()).url + path, {
      method: method,
      signal: signal,
      headers: brainAuthHeaders(body ? { "content-type": "application/json" } : {}, to),
      body: body ? JSON.stringify(body) : undefined,
    }, path === "/mission/stop" ? FOR_STOP : how);
    if (path === "/mission/stop") stopsHanded++;
    const res = await out;
    // 3.399.V: a read whose answer broke off (the brain died sending it) got no
    // answer. As {} it said that no search runs. 3.399.X: a proxy can end that
    // answer cleanly, so an empty body, or JSON cut off, is none either. A body
    // that is not JSON at all is an answer.
    const read = method === "GET" && res.ok;
    const text = await res.text().catch(function (e) { if (read) throw e; return ""; });
    let data = {};
    try { data = JSON.parse(text); } catch (e) {
      if (read && /^\s*([{[]|$)/.test(text)) throw e;
    }
    if (!res.ok) {
      const detail = errorDetail(data);
      const err = new Error(detail || ("HTTP " + res.status));
      // Kept so a caller can tell "the brain answered with an error" from
      // "nothing answered" -- see brainGone().
      err.status = res.status;
      err.refused = data.refused;        // 3.399.R: a Start's refusal, and the robot's mark with it
      err.stopMark = data.stop_mark;
      throw err;
    }
    return data;
  }

  // Did this failure mean the brain is GONE, rather than that it answered
  // badly? A fetch that never got a response has no status; a 502/503/504 is
  // the tunnel's proxy saying nothing is behind it. A 404, 401 or 500 means
  // a brain answered -- reachable, and disconnecting from it would hide the
  // real error behind "retrying". The first cut treated every failure as
  // lost, and a test whose stub brain 404s on /mission/status caught it.
  function brainGone(e) {
    return !e.status || e.status === 502 || e.status === 503 || e.status === 504;
  }

  // 3.176.C: the Find box reads a sentence through the brain's parse route
  // (rules, nothing moves) and Start sends what the line under it showed.
  // `var`: updateBrainControls may run before this line does at start-up.
  // `findStarting`: a Start in progress keeps its button (a second tap cancels
  // the wait for a person's hold), whatever the box does meanwhile.
  var findStarting = false;
  var findReader = createFindReader(function (text) {
    return brainApi("POST", "/mission/request/parse", { text: text });
  }, function () { renderFindBox(); });
  function findJob() { return state.brainJob !== "survey"; }
  // Whether the chosen policy can use a room hint: only a search that
  // explores reads one (control/mission_runner.py `explores`). `tiered`
  // explores when the brain's `tier_search` is `explore`, which the page
  // cannot see: the hint is sent, and the brain's status says if it acted.
  function findRoomUsed() { return state.brainPolicy === "explore" || state.brainPolicy === "tiered"; }
  // Start's fields for a find now, or null while Start must stay off.
  function findFields() {
    return findReader ? findReader.startFields(document.getElementById("brain-target").value,
                                               findRoomUsed()) : null;
  }
  function renderFindBox() {
    const el = document.getElementById("find-reading");
    const drop = document.getElementById("btn-find-drop-room");
    const btn = document.getElementById("btn-brain-mission");
    if (!el || !drop || !btn || !findReader) return;
    const shown = state.brainConnected && findJob() && !state.brainMissionRunning;
    // style.display, not `hidden`: ui.css's `button` display beats the attribute.
    el.style.display = shown ? "" : "none";
    let showDrop = false;
    if (shown) {
      drop.textContent = t("find.dropRoom");
      showDrop = renderFindReading(el, findReader.reading, t, escapeHtml, engineerMode(), findRoomUsed());
    }
    drop.style.display = showDrop ? "" : "none";
    // 3.399.B: a block turns Start off, but never a Start waiting out a
    // person's hold: its tap is the cancel.
    // 3.399.AA: nor a Stop that stands.
    btn.disabled = !stopStandsAt("home") && (!state.brainConnected || (startBlocked() && !startWaiting)
      || (shown && !findStarting && !findFields()));
    renderLastSeen();
  }

  // ---------- 3.175.C: "Where did you last see it?" ----------
  // Asks the brain's read-only GET /mission/last-seen for the box's target
  // (the reading's, else the words as typed); "Go check" is an ordinary find
  // for the answered name, through Start's own path. `var`: renderFindBox may
  // run before this line does at start-up.
  var lastSeen = createLastSeen(function (name) {
    return brainApi("GET", "/mission/last-seen?name=" + encodeURIComponent(name));
  }, function () { renderLastSeen(); });
  var lastSeenThumb = { key: null, url: null, seq: 0 };
  var lastSeenDrawn = { html: null, brain: null };
  // The name to ask for, or "" while it cannot be known: the reading's target
  // once it is of the words in the box (both reviews: a tap before the read
  // asked for the whole sentence); the words as typed only from a brain that
  // reads no sentences ("old") or when the read failed ("error").
  function lastSeenName() {
    const typed = document.getElementById("brain-target").value.trim();
    const r = findReader ? findReader.reading : null;
    if (!typed || !r || r.text !== typed) return "";
    // A brain that reads no sentences, or a read that failed: the words as
    // typed (review: a failing parse must not take the ask away with it).
    if (r.status === "old" || r.status === "error") return typed;
    return r.status === "ok" && r.parsed && r.parsed.target ? r.parsed.target : "";
  }
  function setLastSeenThumb(thumb) {
    const img = document.getElementById("last-seen-img");
    const key = thumb ? thumb.mission_id + "/" + thumb.thumb : null;
    if (!img || key === lastSeenThumb.key) return;
    const mine = ++lastSeenThumb.seq;
    if (lastSeenThumb.url) URL.revokeObjectURL(lastSeenThumb.url);
    lastSeenThumb.key = key;
    lastSeenThumb.url = null;
    img.hidden = true;
    img.removeAttribute("src");
    if (!thumb) return;
    const path = String(thumb.thumb).split("/").map(encodeURIComponent).join("/");
    net.send(state.brainUrl + "/mission/reports/" + encodeURIComponent(thumb.mission_id) + "/" + path,
          { headers: brainAuthHeaders({}) })
      .then(function (res) { if (!res.ok) throw new Error("HTTP " + res.status); return res.blob(); })
      .then(function (blob) {
        if (mine !== lastSeenThumb.seq) return;
        lastSeenThumb.url = URL.createObjectURL(blob);
        img.src = lastSeenThumb.url;
        img.hidden = false;
      })
      .catch(function () { /* no picture: the words still stand */ });
  }
  // ---------- 3.275: what the robot read (Drive) ----------
  const READING_POLL_MS = 2000;
  const readingPoller = createReading(function (have, signal) {
    return brainApi("GET", "/mission/reading" + (have ? "?have=" + encodeURIComponent(have) : ""),
                    undefined, signal);
  }, function () { renderReading(); });
  let readingTimer = null, readingDrawn = null;
  function setReadingImage(src) {
    const img = document.getElementById("reading-img");
    if (!img || img.getAttribute("src") === src) return;
    if (src) img.src = src; else img.removeAttribute("src");
    img.hidden = !src;
  }
  function renderReading() {
    const box = document.getElementById("reading");
    const text = document.getElementById("reading-text");
    const title = document.getElementById("reading-title");
    if (!box || !text || !title) return;
    const v = readingView(readingPoller.reading, !!(state.brainConnected && state.brainUrl),
                          t, escapeHtml, engineerMode());
    title.textContent = t("reading.title");
    if (readingDrawn !== v.text) { text.innerHTML = v.text; readingDrawn = v.text; }
    box.classList.toggle("stale", !!v.stale);
    setReadingImage(v.src);
  }
  function readingTick() {
    if (document.hidden || document.body.dataset.tab !== "drive") return;
    if (!(state.brainConnected && state.brainUrl)) { renderReading(); return; }
    readingPoller.poll();
  }
  readingTimer = setInterval(readingTick, READING_POLL_MS);
  document.addEventListener("visibilitychange", readingTick);   // an unlocked phone does not wait a tick
  renderReading();

  function renderLastSeen() {
    const ask = document.getElementById("btn-last-seen");
    const row = document.getElementById("last-seen");
    const text = document.getElementById("last-seen-text");
    const go = document.getElementById("btn-last-seen-go");
    if (!ask || !row || !text || !go || !lastSeen) return;
    // An answer is of one brain, before one mission: a mission (it changes
    // what the robot remembers) or another brain forgets it (both reviews).
    if (lastSeen.reading.status !== "idle"
        && (state.brainMissionRunning || lastSeenDrawn.brain !== state.brainUrl)) {
      lastSeen.clear();                     // redraws through here, idle
      return;
    }
    lastSeenDrawn.brain = state.brainUrl;
    const shown = state.brainConnected && findJob() && !state.brainMissionRunning;
    ask.textContent = t("lastSeen.ask");
    // style.display, not `hidden`: ui.css's `button` display beats the attribute.
    ask.style.display = shown ? "" : "none";
    ask.disabled = !lastSeenName() || lastSeen.reading.status === "asking";
    const view = shown ? lastSeenView(lastSeen.reading, t, escapeHtml, Date.now(), engineerMode())
      : { text: "", go: false, thumb: null };
    row.hidden = !view.text;
    // Compared with what was last drawn, not innerHTML (re-serialised by
    // the browser): a live region is rewritten only when it changes.
    if (lastSeenDrawn.html !== view.text) { text.innerHTML = view.text; lastSeenDrawn.html = view.text; }
    go.textContent = t("lastSeen.go");
    go.hidden = !view.go;
    go.disabled = findStarting || startBlocked();   // 3.399.B: as Start
    setLastSeenThumb(view.thumb);
  }
  async function goCheck(e) {
    const a = lastSeen.reading.answer, press = presses.of(e);
    if (!a || !a.name || state.brainMissionRunning || findStarting || startBlocked()) return;   // 3.399.B
    if (press.again || takenAsStop(press)) return;      // 3.399.AA
    // An ordinary find for the answered name: Start's path and body.
    findStarting = true;
    const turn = brainTurn;      // 3.399.P: a later autopilot's Start is not this one's to end
    try { await startBrainMissionWith(false, a.name, { target_object: a.name }); } finally {
      if (turn === brainTurn) findStarting = false;
      renderFindBox();
    }
  }

  function setBrainText(id, value, cls) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = value == null || value === "" ? "\u2013" : String(value);
    el.className = "val" + (cls ? " " + cls : "");
  }

  // 3.70 E6: each ending's style. The four end states: Found ok; Exhausted
  // and Out of budget warn (3.53's style -- it looked and did not find);
  // Cancelled neutral (a person ended it; nothing is wrong). Beside them:
  // room_reached ok, blocked and arrived_unconfirmed warn, failed alert. No
  // end state is ever drawn as an error.
  const BRAIN_OUTCOME_CLASS = {
    found: "safe", exhausted: "warn", out_of_budget: "warn", cancelled: null,
    room_reached: "safe", failed: "alert", blocked: "warn",
    // 3.53: neither -- the robot reached what it took for the target and
    // the cloud that must confirm identity could not be asked.
    arrived_unconfirmed: "warn",
  };

  // 3.70 E1: the names a brain from before 3.70 still writes, read as
  // today's (control/mission_runner.py read_outcome()), never shown raw.
  const LEGACY_OUTCOME = {
    searched: ["exhausted", null], max_steps: ["out_of_budget", null],
    stopped: ["cancelled", "stop"], preempted: ["cancelled", "dpad"],
  };
  function readOutcome(status) {
    const raw = (status && status.outcome) || "idle";
    const legacy = LEGACY_OUTCOME[raw];
    return legacy
      ? { outcome: legacy[0], cancelledBy: (status && status.cancelled_by) || legacy[1] }
      : { outcome: raw, cancelledBy: (status && status.cancelled_by) || null };
  }

  // 3.399.V: an autopilot shutting down ends its search as a Stop would
  // (`cancelled_by: "stop"`, no return to the dock); `end_via` says that no
  // person asked for it. 3.399.X: so does a robot server shutting down, whose
  // name is in the refusal the autopilot quotes, an older autopilot too.
  // "on the search" is a person's tap that the shutdown wrote its name over.
  // Which one shut down ("shutdown", "robotShutdown": `return.why.*`), or null.
  function shutdownOf(via, words) {
    if (via === "loop_cancelled") return "shutdown";
    return /\bserver-shutdown pressed Stop\b(?! on the search)/.test(words || "") ? "robotShutdown" : null;
  }
  function endedByShutdown(status) { return shutdownOf(status.end_via, status.end_reason); }
  const SHUTDOWN_KEYS = { shutdown: "state.cancelledShutdown", robotShutdown: "state.cancelledRobotShutdown" };

  const CANCELLED_BY_KEYS = { stop: "state.cancelledStop", dpad: "state.cancelledDpad" };
  // 3.70 E6: the end states in words (3.132: strings.js, in either voice).
  // Other outcomes have no end-state sentence (outcomeWords()).
  function endStateText(status) {
    const r = readOutcome(status);
    if (r.outcome === "found") return t("state.found");
    if (r.outcome === "exhausted") return t("state.exhausted");
    if (r.outcome === "out_of_budget") {
      return status.end_reason ? t("state.outOfBudgetWhy", {why: status.end_reason}) : t("state.outOfBudget");
    }
    if (r.outcome === "cancelled") {
      const shut = endedByShutdown(status);
      if (shut) return t(SHUTDOWN_KEYS[shut]);
      if (CANCELLED_BY_KEYS[r.cancelledBy]) return t(CANCELLED_BY_KEYS[r.cancelledBy]);
      return t("state.cancelled") + (r.cancelledBy && engineerMode() ? " \u2014 " + r.cancelledBy : "");
    }
    return null;
  }

  // 3.70 S5: a survey has no target, so running and Exhausted -- no
  // reachable frontier left, its success -- are worded as its own. Every
  // other ending (Out of budget, Cancelled, a fault) keeps the find's words.
  function surveyDone(status) {
    return status.job === "survey" && !status.running
      && readOutcome(status).outcome === "exhausted";
  }

  // 3.288.B: a running mission a person's D-pad is holding (it resumes when
  // they let go; only Stop ends it), or null.
  function pausedText(status) {
    const p = status && status.running ? status.paused : null;
    if (!p) return null;
    return t("state.paused", {by: p.by || "a person", s: Math.round(p.for_s || 0)});
  }

  function surveyStateText(status) {
    if (status.job !== "survey") return null;
    if (status.running) return "Surveying the house";
    if (readOutcome(status).outcome === "exhausted") {
      return "Survey done \u2014 every reachable part mapped";
    }
    return null;
  }

  // 3.127: how much of a label source's refusal the survey row shows (the
  // brain keeps up to 200 characters).
  const SOURCE_ERROR_CHARS = 100;

  // 3.70 S5: the rooms a survey has named, against its call cap. Hidden for
  // a find, and for a brain too old to report a survey.
  function renderSurveyRow(survey) {
    const row = document.getElementById("brain-survey-row");
    if (!row) return;
    row.style.display = survey ? "" : "none";
    if (!survey) return;
    const named = (survey.rooms_named || []).length
      ? survey.rooms_named.join(", ") : "none yet";
    const calls = survey.label_calls + (survey.label_call_limit
      ? " of " + survey.label_call_limit : "") + " room-name calls";
    // 3.127: a source that refused for good (a wrong secret, /room not
    // deployed) says why; `no_source` alone is a brain with no source at all.
    // By character, not UTF-16 unit: a cut never splits a surrogate pair.
    const why = survey.source_error ? Array.from(String(survey.source_error)) : [];
    const note = why.length ? " \u2014 room naming stopped: "
        + (why.length > SOURCE_ERROR_CHARS ? why.slice(0, SOURCE_ERROR_CHARS).join("") + "\u2026"
           : why.join(""))
      : survey.no_source ? " \u2014 nothing can name rooms here"
      : survey.capped ? " \u2014 cap reached, the rest stay unnamed" : "";
    setBrainText("brain-tel-survey", named + " \u00B7 " + calls + note,
      survey.no_source || why.length ? "alert" : survey.capped ? "warn" : null);
  }

  // 3.70 E4/E5: "where it looked", from the brain's report. "" without one.
  // The floor is said as AREA MAPPED, never the report's `coverage` share:
  // that estimate cannot count floor the map has not reached, and read
  // 97% on a live run whose truth was 28% (3.70 E4's records).
  function reportText(report) {
    if (!report) return "";
    const rooms = (report.rooms_entered || []).length
      ? "Looked in " + report.rooms_entered.join(", ") : "Entered no room";
    const area = report.mapped_free_m2 == null ? ""
      : "; " + Math.round(report.mapped_free_m2) + " m\u00B2 of floor mapped";
    return rooms + area + ".";
  }

  // 3.53: what the late identity check (asked once the cloud is back) has
  // said so far, in words. "" when there is none.
  // The late check's state in words (strings.js `late.<state>`).
  function lateWords(status) {
    const late = status && status.late_confirmation;
    if (!late) return "";
    return strings.has("late." + late.state)
      ? t("late." + late.state, {target: status.target_object || t("word.target")})
      : (engineerMode() ? late.state : t("late.unknown"));
  }

  // The sentence for an `arrived_unconfirmed` ending: what was checked
  // (the lidar arrival) and what was not (identity), then the late check.
  function unconfirmedText(status) {
    const late = lateWords(status);
    return "Stopped at what looks like " + (status.target_object || "the target")
      + " (lidar " + ((status.arrival && status.arrival.range_m) != null
        ? status.arrival.range_m + " m" : "range unknown")
      + "), but its identity is unconfirmed: the cloud could not be reached."
      + (late ? " " + late.charAt(0).toUpperCase() + late.slice(1) + "." : "");
  }

  // 3.56: the brain's `status.cloud` in words. Null when the brain has no
  // vision service configured, or predates 3.56 -- shown as a dash, never
  // as "reachable".
  // An answer older than two probe intervals (plus slack) is not current:
  // nothing probes between cloud missions. Shown as when it was last seen,
  // uncoloured, never as a live "reachable". `age_s` is the brain's own
  // measure, so the phone's clock never enters it.
  function cloudWords(cloud) {
    if (!cloud || !cloud.state) return { text: null, cls: null };
    if (cloud.state === "unknown") return { text: "unknown (not checked yet)", cls: null };
    const at = (t) => (t ? new Date(t * 1000).toLocaleString([], {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");
    const stale = cloud.age_s != null && cloud.age_s > 2 * (cloud.probe_s || 15) + 5;
    if (stale) return { text: "last seen " + cloud.state + " at " + at(cloud.checked_at), cls: null };
    if (cloud.state === "reachable") return { text: "reachable", cls: "safe" };
    return { text: "unreachable" + (cloud.since ? " since " + at(cloud.since) : ""), cls: "warn" };
  }

  // The Cloud row alone, from any status (the panel poll, the late-check
  // watcher, a Stop's answer -- the brain sends `cloud` on all three). A
  // status without the field is a brain that predates 3.56: a dash, never
  // "reachable".
  function renderCloudRow(status) {
    if (!status) return;
    const cloud = cloudWords(status.cloud);
    setBrainText("brain-tel-cloud", cloud.text, cloud.cls);
  }

  // 3.152: the tiered mission's local VLM (`tier.stats.local_vlm`): up, held
  // down after it was found absent (its /health probed until ready), or off.
  // A status without it (no tiered mission, or a brain before 3.152) is a dash.
  function localVlmOf(status) {
    const s = status && status.tier && status.tier.stats;
    return (s && s.local_vlm && s.local_vlm.state) ? s.local_vlm : null;
  }
  function renderLocalVlm(status) {
    // Only while a mission runs (review): an ended one's state is its last,
    // and nothing probes after it.
    const lv = status && status.running ? localVlmOf(status) : null;
    let text = null, cls = null;
    if (lv) {
      const since = lv.since ? new Date(lv.since * 1000).toLocaleTimeString([], {
        hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
      const key = ["down", "up", "unwatched"].includes(lv.state) ? lv.state : "off";
      text = t("localvlm." + key,
               {since: since, probes: lv.probes || 0});
      cls = lv.state === "down" ? "warn" : lv.state === "up" ? "safe" : null;
    }
    setBrainText("brain-tel-localvlm", text, cls);
    const note = document.getElementById("mission-local-down");
    if (note) {
      const show = !!(state.brainConnected && status && status.running && lv && lv.state === "down");
      note.hidden = !show;
      if (show && note.textContent !== t("card.localDown")) note.textContent = t("card.localDown");
    }
  }

  // ---------- 3.156.E (D6): the trip home ----------
  // status.return ({state: returning | docked | failed | cancelled | skipped,
  // reason}) after the mission's end decision, and status.charge while it
  // charges on the dock (the return is cleared when the mission resumes).
  // Operator mode: one plain line under the card; Engineer mode: the Return
  // row with the raw reason and the dock's source (saved_map / start).
  // Hidden with the brain unreachable: a stale "going back" is worse than
  // none (review).
  var RETURN_STATES = ["returning", "docked", "failed", "cancelled", "skipped"];
  function returnWhyKey(reason) {
    var head = String(reason || "").split(":")[0].trim();
    if (head.indexOf("nav2_") === 0) return "nav2";
    // The words are the table's: a reason with no `return.why.*` is "other" (review).
    return head && strings.has("return.why." + head) ? head : "other";
  }
  // 3.399.X: a trip home that a Stop ended. The autopilot's own shutdown gives
  // the same "stop" as a person's, told apart by `via`; an autopilot before it
  // sends none. With none, or one this page does not know, nobody is named.
  function returnWhy(ret, status) {
    if (ret.reason === "person") return endedByShutdown(status) || "person";
    if (ret.state !== "cancelled") return returnWhyKey(ret.reason);
    return shutdownOf(ret.via, ret.reason)
      || (ret.reason === "stop" && ret.via !== "brain_stop" ? "stopped" : returnWhyKey(ret.reason));
  }
  function returnView(status) {
    if (!status) return null;
    var charge = status.charge;
    var ret = status.return;
    var source = (status.dock && status.dock.source) || "none";
    if (status.running && charge && charge.state === "charging") {
      var v = typeof charge.v === "number" ? charge.v.toFixed(2) : null;
      var to = typeof charge.resume_v === "number" ? charge.resume_v.toFixed(1) : null;
      return {
        kind: "charging",
        op: v && to ? t("return.charging", {v: v, to: to}) : t("return.chargingNoV"),
        eng: t("return.engCharging", {v: v || "?", to: to || "?", n: charge.cycles || 1,
                                      source: source}),
        cls: null};
    }
    if (!ret || RETURN_STATES.indexOf(ret.state) < 0) return null;
    var op = ret.state === "returning" || ret.state === "docked"
      ? t("return." + ret.state)
      : t("return." + ret.state, {why: t("return.why." + returnWhy(ret, status))});
    var why = ret.reason && ret.state !== "returning" ? ": " + ret.reason : "";
    return {
      kind: ret.state, op: op,
      eng: t("return.eng", {state: ret.state, why: why, source: source}),
      cls: ret.state === "docked" ? "safe" : ret.state === "failed" ? "warn" : null};
  }
  function renderReturn(status) {
    var view = state.brainConnected ? returnView(status) : null;
    setBrainText("brain-tel-return", view ? view.eng : null, view ? view.cls : null);
    var line = document.getElementById("mission-return");
    if (!line) return;
    line.hidden = !view;
    if (!view) return;
    if (line.textContent !== view.op) line.textContent = view.op;
    line.dataset.state = view.kind;
  }

  // ---------- 3.190.D: the likeliest room for a find's target ----------
  // `status.room_prior` (present only with find_prior_source on): the
  // likeliest room types for the target -- the shipped table, a cloud
  // answer or its cache -- or why there is no guess. One line under the
  // card; hidden for a survey, a search that cannot use room types, or a
  // prior that does not reach the goal choice (`acts` false).
  var PRIOR_TYPES = ["kitchen", "living room", "bedroom", "bathroom"];
  var PRIOR_SOURCES = ["cloud", "cache", "shipped"];
  // Causes the person can do nothing about on this mission: no line.
  var PRIOR_QUIET = ["not a find", "no explore search", "explore_goal_policy is not 'rooms'",
                     "no target object"];
  function priorWhyKey(why) {
    var w = String(why || "");
    // A cooled target says what cooled it: read that cause (review).
    var cooled = /^failed recently \((.*)\): not asked again yet$/.exec(w);
    if (cooled) return cooled[1] === "cache not written" ? "other" : priorWhyKey(cooled[1]);
    if (w === "no room-label layer") return "layer";
    if (w === "reply is not a prior" || w === "cached reply is not a prior"
        || w.indexOf("reply cut") === 0) return "reply";
    if (w === "no vision service" || w === "unreachable" || w === "timeout"
        || /^http \d/.test(w) || w.indexOf("error:") === 0) return "offline";
    return "other";
  }
  function roomPriorView(status) {
    var p = status && status.room_prior;
    if (!p || status.job !== "find") return null;
    var target = status.target_object || t("word.target");
    // An ended find keeps its line, as the card keeps its outcome. `done`
    // is for the flat and none sentences only, which say how it searched;
    // the likelihood's words stay the same (there is no prior.<source>Done).
    var done = status.running ? "" : "Done";
    if (PRIOR_SOURCES.indexOf(p.source) >= 0) {
      var rates = p.rates || {};
      // Highest first; a tie keeps the types' own order (a stable sort).
      var order = PRIOR_TYPES.filter(function (k) { return typeof rates[k] === "number"; })
        .sort(function (a, b) { return rates[b] - rates[a]; });
      if (!p.acts || !order.length) return null;
      var vals = order.map(function (k) { return rates[k]; });
      var top = vals[0], low = vals[vals.length - 1];
      // brain/goal_policy.py prior_is_informative: a flat prior orders nothing.
      if (top < 2.0 * Math.max(low, 0.01)) return {source: "flat", text: t("prior.flat" + done, {target: target})};
      // Only the top type is named, and a second only on a true tie: the
      // goal choice weighs the rates with distance, so no other order is
      // promised (Thermos).
      var rooms = order.length > 1 && vals[1] === top
        ? t("prior.both", {first: order[0], second: order[1]}) : order[0];
      // A likelihood, never a promised order: the goal choice weighs it with
      // distance (3.190.D live: the kitchen top, the first goal a dining-room frontier).
      return {source: p.source, text: t("prior." + p.source, {rooms: rooms, target: target})};
    }
    if (p.source !== "none" || PRIOR_QUIET.indexOf(p.why) >= 0) return null;
    return {source: "none",
            text: t("prior.none" + done, {target: target, why: t("prior.why." + priorWhyKey(p.why))})};
  }
  function renderRoomPrior(status) {
    var line = document.getElementById("mission-prior");
    if (!line) return;
    var view = state.brainConnected ? roomPriorView(status) : null;
    line.hidden = !view;
    if (!view) return;
    if (line.textContent !== view.text) line.textContent = view.text;
    line.dataset.source = view.source;
  }

  // ---------- 3.132 Stage 3: the mission card ----------
  // The mission in one sentence, for a person at home: what it is doing,
  // for what, and how far it has got. Operator mode's (.op-only); Engineer
  // mode keeps the telemetry rows below it. Hidden with no autopilot,
  // where the connect hint says what to do.
  // 3.105.B: a mission held on nav2's start (the robot server refused its
  // last goal `nav2_starting`), and one that ended because nav2 never came up
  // (`end_code` `nav2_stuck`): each its own words, never ROS DOWN.
  function navHeld(status) {
    return !!(status && status.running && status.explore
              && status.explore.goal_refused === "nav2_starting");
  }
  function navStuck(status) {
    return !!(status && !status.running && status.end_code === "nav2_stuck");
  }
  function navText(status) {
    if (navHeld(status)) return t("state.navStarting");
    if (navStuck(status)) return t("state.nav2Stuck");
    return null;
  }

  function missionCardText(status) {
    if (!status) return { text: t("card.ready"), kind: "idle" };
    const r = readOutcome(status);
    const target = status.target_object || t("word.target");
    if (status.running) {
      // 3.288.B: a person's D-pad holds the robot; the mission waits for them.
      if (status.paused) return { text: t("card.paused"), kind: "warn" };
      if (navHeld(status)) return { text: t("card.navStarting"), kind: "warn" };   // 3.105.B
      if (status.job === "survey") return { text: t("card.surveying"), kind: "running" };
      const n = (status.rooms_searched || []).length;
      const key = n === 0 ? "card.searching" : n === 1 ? "card.searchingRoom" : "card.searchingRooms";
      return { text: t(key, {target: target, n: n}), kind: "running" };
    }
    if (r.outcome === "idle") return { text: t("card.ready"), kind: "idle" };
    if (navStuck(status)) return { text: t("state.nav2Stuck") + ".", kind: "warn" };   // 3.105.B
    if (surveyDone(status)) return { text: surveyStateText(status) + ".", kind: "found" };
    if (r.outcome === "found") return { text: t("card.found", {target: target}), kind: "found" };
    const late = r.outcome === "arrived_unconfirmed" ? lateWords(status) : "";
    const words = (surveyStateText(status) || endStateText(status) || outcomeWords(r.outcome))
      + (late ? " \u2014 " + late.charAt(0).toLowerCase() + late.slice(1) : "");
    const cls = BRAIN_OUTCOME_CLASS[r.outcome];
    return { text: words + ".", kind: cls === "safe" ? "found" : cls ? "warn" : "idle" };
  }
  // ---------- 3.359: the end-of-mission debrief ----------
  // Shown once a mission has ended and its status carries `debrief`. The
  // saved copy (GET /mission/reports/{id}'s `debrief`) is for reading a past
  // mission back; a brain restarted since reads idle, and shows none. Redrawn
  // only when the debrief or the voice changes: it is read on every poll.
  var DEBRIEF_COLOURS = {
    driving: "var(--accent-safe)", turning: "var(--accent-primary)", navigating: "var(--accent-safe)",
    waiting: "var(--text-dim)", blocked: "var(--accent-alert)", held_by_person: "var(--accent-warn)",
    cooldown: "var(--accent-warn)", returning: "var(--accent-primary)", charging: "var(--accent-warn)",
    other: "var(--border-strong)"
  };

  function debriefOf(status) {
    return status && !status.running && status.debrief ? status.debrief : null;
  }

  function renderDebrief(status) {
    var el = document.getElementById("debrief");
    if (!el) return;
    var d = debriefOf(status);
    var key = d ? JSON.stringify([d.mission_id, d.headline, engineerMode()]) : null;
    if (key === state.debriefKey) return;
    state.debriefKey = key;
    var view = d ? debriefView(d, t, escapeHtml, engineerMode()) : null;
    el.hidden = !view;
    if (!view) { state.debriefOpen = false; return; }
    state.debriefFor = d;
    document.getElementById("debrief-title").textContent = view.title;
    var tiles = document.getElementById("debrief-tiles");
    tiles.innerHTML = view.tiles.map(function (x) {
      return '<div class="debrief-tile"><span class="k">' + escapeHtml(x.label) + '</span><span class="v">'
        + escapeHtml(x.value) + "</span></div>";
    }).join("");
    document.getElementById("debrief-lines").innerHTML =
      view.lines.map(function (l) { return "<li>" + l + "</li>"; }).join("");
    var more = document.getElementById("debrief-more");
    var parts = [];
    if (view.misses.length) {
      parts.push("<div><h4>" + escapeHtml(t("debrief.missesTitle")) + "</h4>" + view.misses.map(function (m, i) {
        return '<p class="debrief-miss"><img hidden alt="" data-frame="' + escapeHtml(m.frame || "") + '">'
          + "<span>" + m.text + "</span></p>";
      }).join("") + "</div>");
    }
    if (view.calls.length) {
      parts.push("<div><h4>" + escapeHtml(t("debrief.callsTitle")) + '</h4><table class="debrief-calls"><thead><tr>'
        + ["headStep", "headWhy", "headLocal", "headCloud", "headFollowed"].map(function (k) {
          return "<th>" + escapeHtml(t("debrief." + k)) + "</th>"; }).join("") + "</tr></thead><tbody>"
        + view.calls.map(function (c) {
          return "<tr><td>" + escapeHtml(c.step) + "</td><td>" + c.why + "</td><td>" + c.local + "</td><td>"
            + c.cloud + "</td><td>" + escapeHtml(c.followed) + "</td></tr>"
            + (c.reason ? '<tr><td></td><td class="reason" colspan="4">' + c.reason + "</td></tr>" : "");
        }).join("") + "</tbody></table></div>");
    }
    if (view.time.length) {
      parts.push("<div><h4>" + escapeHtml(t("debrief.timeTitle")) + '</h4><div class="debrief-bar">'
        + view.time.map(function (b) {
          return '<span style="width:' + (b.share * 100).toFixed(1) + "%;background:" + DEBRIEF_COLOURS[b.key]
            + '"></span>'; }).join("") + '</div><ul class="debrief-legend">'
        + view.time.map(function (b) {
          return '<li><i style="background:' + DEBRIEF_COLOURS[b.key] + '"></i>' + escapeHtml(b.label) + " "
            + escapeHtml(Math.round(b.s) + " s") + "</li>"; }).join("") + "</ul></div>");
    }
    if (view.curve) {
      parts.push("<div><h4>" + escapeHtml(t("debrief.curveTitle")) + "</h4>" + curveSvg(view.curve, 300, 48) + "</div>");
    }
    if (view.notes.length) {
      parts.push('<ul class="debrief-notes">' + view.notes.map(function (n) { return "<li>" + n + "</li>"; }).join("")
        + "</ul>");
    }
    more.innerHTML = parts.join("");
    setDebriefOpen(!!state.debriefOpen);
  }

  function setDebriefOpen(open) {
    state.debriefOpen = open;
    // 3.399.E: closed, the card is its title and this button; the tiles and
    // lines open with the rest.
    document.getElementById("debrief").toggleAttribute("data-open", !!open);
    var more = document.getElementById("debrief-more");
    var btn = document.getElementById("debrief-toggle");
    more.hidden = !open;
    btn.textContent = t(open ? "debrief.hide" : "debrief.details");
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) loadDebriefFrames();
  }

  // The pictures the debrief cites, from the brain's report store; one that
  // is not there (yet) stays hidden and is asked again on the next open.
  function loadDebriefFrames() {
    var d = state.debriefFor;
    if (!d || !d.mission_id) return;
    document.querySelectorAll("#debrief-more img[data-frame]").forEach(function (img) {
      var name = img.getAttribute("data-frame");
      if (!name || !img.hidden) return;
      sawImage(d.mission_id, name).then(function (url) {
        if (state.debriefFor !== d) return;
        img.src = url;
        img.hidden = false;
      }, function () {});
    });
  }

  // ---------- 3.162: what the last mission saw ----------
  // After a mission ends, the brain's newest report (GET /mission/reports):
  // the frame its identity check judged, shown on the card (1 tap opens it,
  // its box drawn), and "What it saw": each thing it placed, with a
  // thumbnail and its room (a second tap opens the picture). Images come
  // through the brain's secret-guarded routes as blobs; this page uploads
  // none of them (a board's own backup copies them, 3.380).
  // A brain without the routes (404) leaves the section hidden.
  var SAW_DELETE_ARM_MS = 4000;

  function sawKey(status) {
    if (!status || status.running) return null;
    var r = readOutcome(status).outcome;
    if (!r || r === "idle") return null;
    return [status.mission_id || "", r, status.end_reason || "", status.step || 0,
            status.target_object || ""].join("|");
  }

  // Is this report the mission that just ended? By its id when the status
  // names one; else by its end (outcome, target, step). The writer saves on
  // its own thread, so right after an end the newest report may still be
  // the last mission's: never shown as this one's.
  function sawMatches(row, status) {
    if (!row || !status) return false;
    if (status.mission_id) return row.mission_id === status.mission_id;
    return row.outcome === readOutcome(status).outcome
      && (row.target || "") === (status.target_object || "")
      && (row.step == null || status.step == null || row.step === status.step);
  }

  async function sawImage(id, name) {
    var key = id + "/" + name;
    state.sawCache = state.sawCache || {};
    if (state.sawCache[key]) return state.sawCache[key];
    var res = await net.send(state.brainUrl + "/mission/reports/" + encodeURIComponent(id) + "/" + name,
                          {headers: brainAuthHeaders({})});
    if (!res.ok) throw new Error("HTTP " + res.status);
    var url = URL.createObjectURL(await res.blob());
    state.sawCache[key] = url;
    return url;
  }

  function sawClear() {
    closeSaw();                                   // never a dead picture left on screen
    state.sawDeleteArmed = 0;                     // an armed Delete never carries to the next report
    state.sawSeq = (state.sawSeq || 0) + 1;       // any load in flight is stale now
    var cache = state.sawCache || {};
    Object.keys(cache).forEach(function (k) { URL.revokeObjectURL(cache[k]); });
    state.sawCache = {};
    // 3.359: the debrief's pictures used those URLs; hidden, they load again.
    document.querySelectorAll("#debrief-more img[data-frame]").forEach(function (img) {
      img.hidden = true;
      img.removeAttribute("src");
    });
    if (state.debriefOpen) loadDebriefFrames();
    state.sawReport = null;
    state.sawListing = false;
    var el = document.getElementById("saw");
    if (el) el.hidden = true;
    var items = document.getElementById("saw-items");
    if (items) { items.textContent = ""; items.hidden = true; }
  }

  async function loadSaw(status) {
    var key = sawKey(status);
    if (!state.brainConnected || !key) {
      if (state.sawFor) { state.sawFor = null; sawClear(); }   // a new mission: the old pictures go
      return;
    }
    if (key !== state.sawFor) {
      state.sawFor = key;
      state.sawDone = false;
      state.sawSince = Date.now();
      state.sawTried = 0;
      sawClear();
    }
    // Asked again (at most every 3 s, for 2 min) until this mission's report is there.
    if (state.sawDone || Date.now() - state.sawTried < 3000 || Date.now() - state.sawSince > 120000) return;
    state.sawTried = Date.now();
    var seq = state.sawSeq;
    try {
      var list = await brainApi("GET", "/mission/reports");
      var rows = (list && list.reports) || [];
      if (seq !== state.sawSeq || !sawMatches(rows[0], status)) return;
      var rep = await brainApi("GET", "/mission/reports/" + encodeURIComponent(rows[0].mission_id));
      if (seq !== state.sawSeq) return;
      state.sawDone = true;
      state.sawReport = rep;
      await renderSaw(rep, seq);
    } catch (e) {
      // No routes on this brain (404), or none answered: show nothing; asked again.
    }
  }

  async function renderSaw(rep, seq) {
    var el = document.getElementById("saw");
    var found = document.getElementById("saw-found");
    var items = document.getElementById("saw-items");
    if (!el || !rep) return;
    items.textContent = "";
    items.hidden = true;
    found.hidden = true;
    if (rep.found) {
      var url = await sawImage(rep.mission_id, "found.jpg");
      if (seq !== state.sawSeq) return;
      document.getElementById("saw-found-img").src = url;
      found.setAttribute("aria-label", rep.found.confirmed
        ? "See the picture it judged to be the " + (rep.target || "target")
        : "See the picture it stopped at (not confirmed)");
      found.hidden = false;
    }
    var marks = rep.landmarks || [];
    var open = document.getElementById("saw-open");
    open.textContent = marks.length ? "What it saw (" + marks.length + ")" : "What it saw";
    open.hidden = !marks.length;
    el.hidden = !rep.found && !marks.length;
  }

  async function openSawList() {
    var rep = state.sawReport;
    var items = document.getElementById("saw-items");
    if (!rep || !items || state.sawListing) return;         // one load at a time
    if (!items.hidden) { items.hidden = true; return; }
    if (items.childElementCount) { items.hidden = false; return; }   // already built
    state.sawListing = true;
    var seq = state.sawSeq;
    for (var i = 0; i < (rep.landmarks || []).length; i++) {
      var m = rep.landmarks[i];
      var li = document.createElement("li");
      var b = document.createElement("button");
      b.type = "button";
      b.className = "saw-item";
      var where = m.room ? " · " + m.room : "";
      b.setAttribute("aria-label", "See " + m.label + where);
      if (m.thumb) {
        var img = document.createElement("img");
        img.alt = "";
        try { img.src = await sawImage(rep.mission_id, m.thumb); } catch (e) { img.hidden = true; }
        if (seq !== state.sawSeq) return;
        b.appendChild(img);
      }
      var txt = document.createElement("span");
      txt.textContent = m.label + where;
      b.appendChild(txt);
      (function (mark, im) {
        b.onclick = function () { showSaw(im ? im.src : null, null, mark.label + (mark.room ? " · " + mark.room : "")); };
      })(m, b.querySelector("img"));
      li.appendChild(b);
      items.appendChild(li);
    }
    state.sawListing = false;
    items.hidden = false;
  }

  function showSaw(src, box, caption) {
    var v = document.getElementById("saw-viewer");
    if (!v || !src) return;
    document.getElementById("saw-viewer-img").src = src;
    var bx = document.getElementById("saw-box");
    bx.hidden = !box;
    if (box) {
      bx.style.left = (100 * box[0]) + "%";
      bx.style.top = (100 * box[1]) + "%";
      bx.style.width = (100 * (box[2] - box[0])) + "%";
      bx.style.height = (100 * (box[3] - box[1])) + "%";
    }
    document.getElementById("saw-caption").textContent = caption || "";
    state.sawOpener = document.activeElement;
    v.hidden = false;
    document.getElementById("saw-close").focus();
  }

  function closeSaw() {
    var v = document.getElementById("saw-viewer");
    if (!v || v.hidden) return;
    v.hidden = true;
    document.getElementById("saw-viewer-img").removeAttribute("src");
    var back = state.sawOpener && state.sawOpener.isConnected ? state.sawOpener
      : document.getElementById("saw-open");
    if (back && back.focus) back.focus();
    state.sawOpener = null;
  }

  function showSawFound() {
    var rep = state.sawReport;
    if (!rep || !rep.found) return;
    showSaw(document.getElementById("saw-found-img").src, rep.found.box,
            rep.found.confirmed ? "It judged this to be the " + (rep.target || "target") + "."
                                : "It stopped here, but couldn't confirm it was the " + (rep.target || "target") + ".");
  }

  async function deleteSaw() {
    var rep = state.sawReport;
    var btn = document.getElementById("saw-delete");
    if (!rep || !btn) return;
    var now = Date.now();
    if (now >= (state.sawDeleteArmed || 0)) {
      state.sawDeleteArmedAt = now;
      state.sawDeleteArmed = now + SAW_DELETE_ARM_MS;
      btn.textContent = "Tap again to delete";
      setTimeout(function () {
        if (Date.now() >= (state.sawDeleteArmed || 0)) btn.textContent = "Delete these pictures";
      }, SAW_DELETE_ARM_MS + 50);
      return;
    }
    if (now - (state.sawDeleteArmedAt || 0) < 400) return;   // a double-tap is one tap
    state.sawDeleteArmed = 0;
    btn.textContent = "Delete these pictures";
    try {
      await brainApi("DELETE", "/mission/reports/" + encodeURIComponent(rep.mission_id));
      sawClear();
      showToast(t("saw.deleted"), "ok");
    } catch (e) {
      if (e.status === 404) { sawClear(); return; }   // already gone
      showToast(t("saw.deleteFailed", {why: e.message || e}), "err");
    }
  }

  // ---------- 3.399.C: stuck, refused and out of contact, in words ----------
  // Only what the servers already say: the robot's own odometry and /health,
  // the autopilot's status, and when each last answered. Nothing here sends a
  // request, and STOP, the safety checks and the watchdogs are untouched.

  // Stuck: a running search whose robot has not moved (odometry: path and
  // heading) for STUCK_AFTER_MS, outside the times it stands still on purpose.
  var STUCK_AFTER_MS = 20000;
  var STILL_M = 0.02, STILL_DEG = 2;
  var ODOMETRY_FRESH_MS = 3000;     // an older reading says nothing about now
  var still = { ref: null, since: 0, mission: null, episodes: 0, readAt: 0 };
  function stillExcused(status) {
    if (!status || !status.running) return true;
    if (status.paused || navHeld(status)) return true;                 // a person drives; nav2 starts
    if (status.charge && status.charge.state === "charging") return true;
    if (status.return && (status.return.state === "returning" || status.return.state === "docked")) return true;
    if (status.explore && status.explore.ask) return true;             // it asks a person
    if (status.route_hold) return true;     // it waits for the motor board's route
    // Not a cooldown: that is the mission's own retry after refused moves (3.31), stuck.
    if (status.tier && status.tier.in_flight) return true;             // a check in flight
    return false;
  }
  function headingApart(a, b) {
    const d = Math.abs(a - b) % 360;
    return d > 180 ? 360 - d : d;
  }
  // Called when an odometry reading lands and on every status.
  function trackStill() {
    const s = state.lastBrainStatus, o = state.lastOdometry;
    const ok = o && o.usable && Number.isFinite(o.distance_m) && Number.isFinite(o.heading_deg);
    if (!state.brainMissionRunning || stillExcused(s)) { still.ref = null; return; }
    const id = s.mission_id || s.target_object || s.job;
    // 3.399.J: a short gap in the wheels' feedback is no move, in one search.
    // The quick reads meet gaps the frame's own reads mostly missed.
    if (!ok) {
      if (still.mission !== id || Date.now() - still.readAt > ODOMETRY_FRESH_MS) still.ref = null;
      return;
    }
    still.readAt = state.lastOdometryAt || 0;       // the reading's own time: a status calls this too
    const moved = still.ref && (Math.abs(o.distance_m - still.ref.d) >= STILL_M
                                || headingApart(o.heading_deg, still.ref.h) >= STILL_DEG);
    if (!still.ref || still.mission !== id || moved) {
      still.ref = { d: o.distance_m, h: o.heading_deg };
      still.since = Date.now();
      still.mission = id;
      still.episodes = s.stuck_episodes || 0;
    }
  }
  // When the robot's count of safety vetoes (/health's refusal_counts) was
  // last seen to rise. The count, not `last_refusal` alone: the watchdog's
  // record replaces that one about a second after the moves stop (a mission's
  // cooldown, 3.164), often before this page's next read.
  function noteVetoes(health) {
    const c = health && health.refusal_counts;
    const n = !c ? null : typeof c.safety_distance === "number" ? c.safety_distance : 0;   // none yet
    if (n != null && state.vetoSeen != null && n > state.vetoSeen) state.vetoAt = Date.now();
    state.vetoSeen = n;
    const lr = health && health.last_refusal;
    if (lr && lr.reason && refusalKind(lr.reason) === "veto") state.lastVeto = { reason: lr.reason, detail: lr.detail };
    state.refusalTotal = refusalTotal(c);    // 3.399.D: the result line's count
    trackRefusals();
    renderResultLine();
  }

  // ---------- 3.399.D: Engineer mode's result line ----------
  // The robot's refusals of every kind but a Stop's or someone else's turn
  // (calm) and the watchdog's: the vetoes and the faults. Null when the
  // server keeps no counts.
  function refusalTotal(counts) {
    if (!counts || typeof counts !== "object") return null;
    let n = 0;
    Object.keys(counts).forEach(function (reason) {
      const k = refusalKind(reason);
      if ((k === "veto" || k === "fault") && typeof counts[reason] === "number") n += counts[reason];
    });
    return n;
  }
  // This mission's baseline, taken once per mission id: the total just
  // before this page's own Start, or at the first running status. A page
  // that never saw the autopilot idle joined the mission running, so its
  // count is "since this page opened".
  function trackRefusals() {
    const s = state.lastBrainStatus, total = state.refusalTotal;
    if (!s || total == null) return;
    const id = s.mission_id || null;
    // The Start's baseline is spent once a mission other than the one before
    // it is seen not running (it ended, or was never seen run): a mission
    // joined later must not count from that Start (review).
    // An `after` that is undefined is unknown (no status seen before the
    // Start, as after a reconnect): never a reason to drop it (second review).
    if (state.preStartRefusals && state.preStartRefusals.after !== undefined && !s.running
        && id !== state.preStartRefusals.after) state.preStartRefusals = null;
    let base = state.refusalBase;
    if (base && base.mission === id) {
      if (base.total == null) base.total = total;                          // another robot's count
      if (total < base.total) { base.total = total; base.scope = "page"; }   // the robot restarted
      if (!s.running && base.final == null) base.final = total - base.total;
      return;
    }
    if (!s.running) return;          // an ended mission this page never saw run: no count
    const pre = state.preStartRefusals;
    state.preStartRefusals = null;
    state.refusalBase = { mission: id, total: pre != null && pre.total <= total ? pre.total : total,
                          scope: pre != null || state.brainSawIdle ? "mission" : "page", final: null };
  }
  function refusalsWords(status) {
    const base = state.refusalBase;
    if (!base || base.mission !== (status.mission_id || null) || state.refusalTotal == null) return null;
    const n = base.final != null ? base.final : Math.max(0, state.refusalTotal - base.total);
    return n + " refused " + (base.scope === "mission" ? "this mission" : "while this page watched");
  }
  // The outcome and why, then policy, step, mission id and refusals, all as
  // the brain's status says them. The policy is the brain's, so a page that
  // fell back (3.364) or a mission started elsewhere shows what ran; the
  // picker's choice is named beside it when it differs.
  function resultLine(status) {
    const r = readOutcome(status);
    const outcome = status.running
      ? (status.paused ? "running, held by " + (status.paused.by || "a person") : "running")
      : r.outcome + (r.cancelledBy ? " (" + r.cancelledBy + ")" : "");
    const why = status.running ? status.last_reasoning
      : status.error || (r.outcome === "arrived_unconfirmed" ? unconfirmedText(status) : status.end_reason);
    const policy = status.policy || "unknown policy";
    const picked = status.job !== "survey" && status.policy && state.brainPolicy
      && status.policy !== state.brainPolicy ? " (picker: " + state.brainPolicy + ")" : "";
    const meta = [policy + picked];
    if (status.step != null) meta.push("step " + status.step + (status.max_steps ? "/" + status.max_steps : ""));
    meta.push("mission " + (status.mission_id || "\u2013"));
    const refused = refusalsWords(status);
    if (refused) meta.push(refused);
    const kind = status.running ? "running" : status.error ? "alert" : BRAIN_OUTCOME_CLASS[r.outcome] || null;
    return { head: outcome + (why ? " \u2014 " + why : ""), meta: meta.join(" \u00b7 "), kind: kind };
  }
  function renderResultLine() {
    const el = document.getElementById("eng-result");
    if (!el) return;
    const s = state.brainConnected && !state.brainLost ? state.lastBrainStatus : null;
    const shown = !!s && (s.running || readOutcome(s).outcome !== "idle");
    el.hidden = !shown;
    if (!shown) return;
    const line = resultLine(s);
    const head = document.getElementById("eng-result-head"), meta = document.getElementById("eng-result-meta");
    if (head.textContent !== line.head) { head.textContent = line.head; head.title = line.head; }
    if (meta.textContent !== line.meta) meta.textContent = line.meta;
    if (line.kind) el.dataset.kind = line.kind; else delete el.dataset.kind;
  }
  // The brain's log tail is its last 20 lines; this page keeps up to 50 of
  // one mission, joining each tail onto the last where they overlap. Another
  // mission starts it afresh: another id (a known one gone null included), or,
  // with no id to tell them apart, running again after it was not (review).
  var LOG_KEPT = 50;
  function keepBrainLog(status) {
    const tail = status.log_tail || [];
    const kept = state.brainLogKept, id = status.mission_id || null;
    if (kept.mission !== id || (id == null && status.running && kept.running === false)) {
      kept.mission = id; kept.lines = [];
    }
    kept.running = !!status.running;
    const k = kept.lines;
    let overlap = Math.min(k.length, tail.length);
    for (; overlap > 0; overlap--) {
      let same = true;
      for (let i = 0; i < overlap && same; i++) same = k[k.length - overlap + i] === tail[i];
      if (same) break;
    }
    kept.lines = k.concat(tail.slice(overlap)).slice(-LOG_KEPT);
  }
  // A veto up to this long before its last move counts: a refused FORWARD's
  // back-off REVERSE (3.31) is the last move of a robot that is stuck.
  var VETO_SLACK_MS = 10000;
  // Null, or how long it has stood still and, when safety refused its last
  // moves meanwhile, why.
  function stuckView() {
    if (!still.ref || !state.brainMissionRunning || stillExcused(state.lastBrainStatus)) return null;
    if (Date.now() - (state.lastOdometryAt || 0) > ODOMETRY_FRESH_MS) return null;   // contact's to say
    // 3.399.J: nor over an old status. The frames stop with it, but
    // readWhileStuck()'s own reads would keep the odometry young.
    if (Date.now() - (state.brainHeardAt || 0) > ODOMETRY_FRESH_MS) return null;
    const ms = Date.now() - still.since;
    if (ms < STUCK_AFTER_MS) return null;
    // Refused meanwhile: the robot's veto count rose (a person's or nav2's
    // moves, vetted there), or the autopilot is in its back-off after
    // FORWARD was refused in a row (3.31: its own safety check refuses most
    // of its moves before they reach the robot). Why: the last veto seen.
    const s = state.lastBrainStatus;
    const seen = !!state.vetoAt && state.vetoAt >= still.since - VETO_SLACK_MS;
    const backing = !!(s && (s.cooling_down_s > 0 || (s.stuck_episodes || 0) > still.episodes));
    return { s: Math.round(ms / 1000), seen: seen ? state.lastVeto : null, backing: backing };
  }

  // 3.399.J: while Home's card says stuck the odometry is read again soon
  // after each answer, so the words go when the robot moves and not up to
  // 1.4 s later. One read out at a time (readBeside()), and never sooner than
  // the last answer took, so a slow robot is not asked without a pause but for
  // the frame's own read, which may follow at once as it always did.
  // Quick only for STUCK_QUICK_FOR_MS: from when the autopilot's cooldown is
  // about to end, or from the words where there is none. In a cooldown it
  // moves nothing, and a robot still stuck after that may stay so for long.
  var STUCK_READ_MS = 10, STUCK_READ_SLOW_MS = 250;
  var STUCK_QUICK_FOR_MS = 5000, STUCK_RETRY_SOON_MS = 500;
  var stuckReadTimer = null, stuckQuickFrom = null;
  function stuckReadWanted() {
    return !!state.stuckSaid && state.connected && state.brainMissionRunning
      && !document.hidden && document.body.dataset.tab === "home" && !engineerMode();   // the card is seen
  }
  function readWhileStuck(tookMs) {
    clearTimeout(stuckReadTimer);          // the wait counts from the last answer
    if (!stuckReadWanted()) { stuckQuickFrom = null; return; }
    const s = state.lastBrainStatus, now = performance.now();
    const cooling = !!s && s.cooling_down_s > 0
      && s.cooling_down_s * 1000 - (Date.now() - (state.brainHeardAt || 0)) > STUCK_RETRY_SOON_MS;
    if (cooling) stuckQuickFrom = null;
    else if (stuckQuickFrom === null) stuckQuickFrom = now;
    const quick = !cooling && now - stuckQuickFrom < STUCK_QUICK_FOR_MS;
    stuckReadTimer = setTimeout(function () {
      // A read already out (a frame's) brings the next one when it lands.
      if (stuckReadWanted() && !sideReads.odometry) readBeside("odometry", refreshOdometry);
    }, Math.max(tookMs, quick ? STUCK_READ_MS : STUCK_READ_SLOW_MS));
  }

  // Why a move was refused, for a person; the server's own text in Engineer mode.
  var WHY_KEYS = {
    preempted: "why.preempted", person_stop: "why.stopped",
    no_feedback: "why.noFeedback", ros_unavailable: "why.rosDown", watchdog: "why.watchdog",
    battery_reserve: "why.battery", battery_poweroff: "why.battery", battery_check: "why.battery",
    shutting_down: "plain.shuttingDown", unreachable: "why.noAnswer",
  };
  // 3.462: `stopped` is any stop's: the robot server's sentence begins with who
  // made it, when it knows (`SAID` in tests/test_stopped_says_who.py).
  function stoppedKey(detail) {
    if (/^the watchdog stopped /.test(detail || "")) return "why.watchdog";
    return /^a (?:stop was pressed|person's stop) /.test(detail || "") ? "why.stopped" : "why.stoppedFirst";
  }
  function refusalWhy(reason, detail) {
    if (engineerMode()) return detail || reason || "refused";
    if (refusalKind(reason) === "veto") {
      const said = detail ? plain(detail) : null;
      return said && said !== detail && said !== t("plain.other") ? said : t("why.safety");
    }
    if (reason === "stopped") return t(stoppedKey(detail));
    if (WHY_KEYS[reason]) return t(WHY_KEYS[reason]);
    if (reason === "rejected" && detail) {
      const said = plain(detail);
      return said !== t("plain.other") ? said : t("why.other");
    }
    return t("why.other");
  }

  // Contact lost while a search runs: who stopped answering, when, and what
  // it was doing. The card keeps it until both answer again.
  function agoWords(at) {
    const s = Math.max(0, Math.round((Date.now() - at) / 1000));
    return s < 120 ? t("ago.s", {n: s}) : t("ago.min", {n: Math.round(s / 60)});
  }
  function doingWords(status) {
    if (!status) return t("doing.find", {target: state.brainTarget || t("word.target")});
    if (status.paused) return t("doing.paused");
    if (status.job === "survey") return t("doing.survey");
    return t("doing.find", {target: status.target_object || t("word.target")});
  }
  function lostView() {
    if (!state.brainMissionRunning) return null;
    const brainGone = !state.brainConnected;
    // A robot this page never reached counts as gone only with the autopilot:
    // then a STOP here reaches nothing.
    const robotGone = state.connected ? !!state.robotQuiet : brainGone;
    if (!brainGone && !robotGone) return null;
    const run = state.lastRunStatus;
    if (brainGone && robotGone) {
      const at = Math.max(state.robotHeardAt || 0, state.brainHeardAt || 0);
      return { key: "card.lostBoth", ago: agoWords(at), doing: doingWords(run) };
    }
    if (brainGone) return { key: "card.lostBrain", ago: agoWords(state.brainHeardAt || Date.now()),
                            doing: doingWords(run) };
    return { key: "card.lostRobot", ago: agoWords(state.robotHeardAt || Date.now()),
             doing: doingWords(state.lastBrainStatus || run) };
  }

  // Drive: the one line beside the controls. Contact lost first, then the
  // last refused move, which clears when the robot moves (a move carried
  // out, or its odometry changing).
  function noteRefusal(label, executed, reason, detail) {
    // 3.399.AD: neither is a refusal. tapNotSent() and sayNoAnswer() say them.
    if (reason === "over_cap" || reason === "no_answer") return;
    const verb = String(label || "").split(" ")[0];
    const moves = verb === "FORWARD" || verb === "REVERSE" || verb === "LEFT" || verb === "RIGHT"
      || verb === "JOYSTICK";
    const camera = /^(LOOK_|TILT_)/.test(verb);
    if (executed) {
      // A held press's summary ("FORWARD held 1.2 s") is logged carried out
      // even when safety clamped it: it clears only a refusal from before it began.
      const held = /^\S+ held ([\d.]+) s$/.exec(String(label));
      const began = held ? performance.now() - Number(held[1]) * 1000 : Infinity;
      const r = state.driveRefusal;
      if (moves && r && r.at < began) state.driveRefusal = null;
      // A camera refusal clears on the camera's next success: no odometry
      // ever says a parked robot's camera moved (3.399.C review).
      if (camera && r && /^(LOOK_|TILT_)/.test(r.verb) && r.at < began) state.driveRefusal = null;
    } else if (verb !== "STOP") {
      state.tapNote = null;            // 3.399.AD: a refusal takes the line at once
      // `odo`: the first reading after it, not the last before (that one can
      // predate a held press's creep up to the line).
      state.driveRefusal = { verb: verb, reason: reason || "", detail: detail || "", at: performance.now(),
                             odo: null };
    }
    renderDriveNote();
  }
  function refusalClearedByMotion() {
    const r = state.driveRefusal, o = state.lastOdometry;
    if (!r || !o || !o.usable) return;
    if (!r.odo) {
      if (state.lastOdometryAskedAt > r.at) r.odo = { d: o.distance_m, h: o.heading_deg };
      return;
    }
    if (Math.abs(o.distance_m - r.odo.d) >= STILL_M || headingApart(o.heading_deg, r.odo.h) >= STILL_DEG) {
      state.driveRefusal = null;
    }
  }
  function renderDriveNote() {
    const el = document.getElementById("drive-note");
    const line = document.getElementById("tel-safety");
    // A robot this page switched off is quiet on purpose (3.170's card says so).
    const off = state.connected && !!shutdownCurrent();
    const quiet = state.connected && state.robotQuiet && !off;
    let text = null, kind = null;
    if (quiet) {
      // A self-stop is promised only when this page knows of nothing that can
      // still command it: a search the autopilot runs keeps sending moves.
      const ago = agoWords(state.robotHeardAt || Date.now());
      const driven = state.brainMissionRunning && state.brainConnected;
      text = driven ? t("drive.lostDriven", {ago: ago})
        : state.watchdogTimeoutS ? t("drive.lost", {ago: ago, n: state.watchdogTimeoutS})
        : t("drive.lostNoLapse", {ago: ago});
      kind = "lost";
    } else if (state.connected && state.tapNote && performance.now() < state.tapNote.until) {
      text = state.tapNote.words;              // 3.399.AD
      kind = "calm";
    } else if (state.connected && state.driveRefusal) {
      const r = state.driveRefusal;
      text = t("drive.cant", {action: t(strings.has("refused." + r.verb) ? "refused." + r.verb : "refused.other"),
                              why: refusalWhy(r.reason, r.detail)});
      kind = refusalKind(r.reason) === "calm" ? "calm" : "refused";
    }
    if (el) {
      el.hidden = !text;
      if (el.textContent !== (text || "")) el.textContent = text || "";
      el.dataset.kind = kind || "";
    }
    // Engineer mode's Safety line: green OK only with a robot that answers
    // and whose last move was carried out (a veto's flash still shows).
    if (line) {
      const r = state.driveRefusal;
      const html = !state.connected ? t("safety.offline")
        : off ? t("safety.off")
        : quiet ? t("safety.quiet")
        : performance.now() < state.safetyFlashUntil ? t("safety.vetoed")
        : !r ? t("safety.ok")
        : refusalKind(r.reason) === "veto" ? t("safety.vetoed")
        : refusalKind(r.reason) === "calm" ? t("safety.calm") : t("safety.refused");
      if (line.innerHTML !== html) line.innerHTML = html;
    }
  }

  // Once a second while any of these can change by the clock alone.
  setInterval(function () {
    if (document.hidden) return;
    if (state.brainMissionRunning) renderMissionCard();
    if (state.robotQuiet || state.driveRefusal) renderDriveNote();
  }, 1000);

  // ---------- 3.399.B: why Start is off, in one place ----------
  // The card and Start both read this, so the card never says Ready while
  // Start is off. Null: nothing stops a start. `fix`: Settings can mend it.
  // A running mission is never blocked here: its button is Stop. An
  // unreachable robot blocks too: this phone's STOP could not reach it.
  function startBlock() {
    if (shutdownCurrent()) return { key: "card.shutDown" };
    if (state.serverUrl) {
      if (state.robotRefused) return { key: "card.robotCode", fix: true };
      const heard = state.connected && !state.robotQuiet;
      if (!heard && state.connecting) return { key: "card.connecting" };
      if (!heard) return { key: "card.robotUnreachable", fix: true };
    }
    if (state.brainRefused) return { key: "card.brainCode", fix: true };
    if (!state.brainConnected) {
      if (state.brainConnecting) return { key: "card.connecting" };
      return { key: state.brainUrl ? "card.brainUnreachable" : "card.brainNone", fix: true };
    }
    if (state.brainJob === "survey" && state.surveyCannot) return { key: "card.noSurvey" };
    return null;
  }
  function startBlocked() { return !state.brainMissionRunning && !!startBlock(); }

  // The line under Start: Engineer mode's (3.399.B), where the card is
  // standard mode's. Say WHY Start is greyed. A configured brain that stopped
  // answering is a different state from no brain at all, and the page retries
  // the first on its own -- see startBrainLiveness().
  function renderConnectHint() {
    const hint = document.getElementById("brain-connect-hint");
    if (!hint) return;
    const block = !state.brainConnected || state.brainMissionRunning ? null : startBlock();
    hint.style.display = engineerMode() && (!state.brainConnected || block) ? "" : "none";
    hint.textContent = block ? t(block.key)
      : state.brainRefused ? t("hint.brainCode")
      : state.brainUrl ? t("hint.brainUnreachable", {host: fieldHost("cfg-brain-url")})
      : t("hint.brainNone");
  }

  // The card and Start, after anything startBlock() reads changed. Not before
  // the page's first updateBrainControls(): the functions it calls are not all
  // set up until then.
  var startStateReady = false;
  function renderStartState() {
    if (!startStateReady) return;
    renderMissionCard();
    renderConnectHint();
    renderFindBox();
    renderBrainJob();
  }

  // 3.399.B: whether this robot can survey, asked as findPolicy() asks: only
  // a 501 on GET /world/goal (its "this world takes no goals") says no. Once
  // per robot connection; a failed ask is asked again on the next look.
  var surveyAsked = null;
  async function probeSurvey() {
    const url = state.serverUrl;
    if (!url || !state.connected || surveyAsked === url) return;
    surveyAsked = url;
    const ctl = new AbortController();
    const timer = setTimeout(function () { ctl.abort(); }, 2000);   // FIND_PROBE_MS's wait
    let cannot = null;
    try {
      const res = await net.send(url + "/world/goal", { headers: authHeaders(), signal: ctl.signal });
      cannot = res.status === 501;
    } catch (e) {
      if (surveyAsked === url) surveyAsked = null;
    } finally {
      clearTimeout(timer);
    }
    if (state.serverUrl !== url || cannot === null) return;
    state.surveyCannot = cannot;
    renderStartState();
  }

  function renderMissionCard() {
    const el = document.getElementById("mission-card");
    if (!el) return;
    const block = state.brainMissionRunning ? null : startBlock();
    const lost = block ? null : lostView();                 // 3.399.C: the card stays
    el.hidden = !state.brainConnected && !block && !lost;
    renderSchedules();
    if (!state.brainConnected) {
      const note = document.getElementById("mission-local-down");   // 3.152
      if (note) note.hidden = true;
      renderReturn(null);              // 3.156.E: no stale trip home
      renderRoomPrior(null);           // 3.190.D
    } else {
      renderDebrief(state.lastBrainStatus);   // 3.359
      loadSaw(state.lastBrainStatus);      // 3.162: once per ended mission
      loadSchedules(false);                // 3.163.B: at most every 20 s
    }
    const stuck = el.hidden || block || lost ? null : stuckView();
    state.stuckSaid = !!stuck;           // 3.399.J: readWhileStuck()
    if (el.hidden) return;
    const card = block ? { text: t(block.key), kind: "blocked" }
      : lost ? { text: t(lost.key, lost), kind: "blocked" }
      : stuck ? { text: stuck.seen || stuck.backing
                  ? t("card.stuckRefused", {s: stuck.s, why: stuck.seen && stuck.seen.detail
                      ? refusalWhy(stuck.seen.reason, stuck.seen.detail) : t("why.ahead")})
                  : t("card.stuck", {s: stuck.s}), kind: "warn" }
      : missionCardText(state.lastBrainStatus);
    // Only on a change: the card is read on every poll.
    const words = document.getElementById("mission-card-text");
    if (words.textContent !== card.text) words.textContent = card.text;
    el.dataset.state = card.kind;
    const fix = document.getElementById("btn-card-fix");
    fix.hidden = !(block && block.fix);
    fix.textContent = fix.hidden ? "" : t("card.fix");
  }

  // 3.399.E: after a search has ended, Home leads with its result and the
  // next search's box; the standing paragraph steps aside.
  function setSearchEnded(on) {
    document.getElementById("home-mission-panel").classList.toggle("search-ended", on);
  }

  function renderBrainStatus(status) {
    state.lastBrainStatus = status;      // 3.132: redrawn in the other voice
    state.brainHeardAt = Date.now();     // 3.399.C: what the card says after a loss
    if (status && status.running) state.lastRunStatus = status;
    trackStill();
    const outcome = readOutcome(status).outcome;
    setSearchEnded(!status.running && outcome !== "idle");
    const late = outcome === "arrived_unconfirmed" ? lateWords(status) : "";
    const survey = status.job === "survey";
    // 3.70 S5: a running mission's job is the picker's, whoever started it;
    // once nothing runs, the picker is this phone's own choice again.
    const job = status.running && (status.job === "survey" || status.job === "find")
      ? status.job : state.brainJobChosen;
    state.brainJob = job;
    document.getElementById("brain-job").value = job;
    renderBrainJob();   // every caller, not only those that also update controls
    setBrainText("brain-tel-outcome",
      (pausedText(status) || navText(status) || surveyStateText(status) || endStateText(status)
       || outcomeWords(outcome))
        + (status.fault && status.fault !== "none" && engineerMode() ? " (" + status.fault + " drill)" : "")
        + (late ? " — " + late.charAt(0).toLowerCase() + late.slice(1) : ""),
      (pausedText(status) || navText(status)) ? "warn"
        : surveyDone(status) ? "safe" : BRAIN_OUTCOME_CLASS[outcome]);
    // 3.70 E6: where an Out of budget or Cancelled mission looked.
    const report = (outcome === "out_of_budget" || outcome === "cancelled" || outcome === "exhausted")
      ? reportText(status.report) : null;
    setBrainText("brain-tel-report", report);
    // 3.132 Stage 3: the results line shows only once there is one.
    document.getElementById("brain-report-row").hidden = !report;
    setBrainText("brain-tel-step",
      status.step == null ? null : status.step + (status.max_steps ? " / " + status.max_steps : ""));
    // R1: a turn names its size. "LEFT 23°" is a bearing-sized correction;
    // a bare "LEFT" is the executor's default quarter turn (a scan, or a
    // cloud answer with nothing local to size it by).
    const turns = status.turns || null;   // not `t`: that is the page's words (strings.js)
    const sized = turns && turns.last_turn_deg && (status.last_action === "LEFT" || status.last_action === "RIGHT");
    setBrainText("brain-tel-action", sized
      ? status.last_action + " " + turns.last_turn_deg + "\u00B0" : status.last_action);
    // Reversals alone reward a spin (the first watched run: 98 turns in 120
    // steps, all one way, "0 reversed"), so the share of steps spent
    // turning rides beside it and the runner's own spin verdict is shown.
    setBrainText("brain-tel-turns", turns
      ? turns.count + " of " + status.step + " steps, " + turns.reversals
        + " reversed the one before" + (turns.spinning ? " \u2014 SPINNING IN PLACE" : "")
      : null, turns && turns.spinning ? "alert" : null);
    setBrainText("brain-tel-vision", status.vision_failures || 0,
      status.vision_failures ? "alert" : null);
    setBrainText("brain-tel-rooms",
      (status.rooms_searched && status.rooms_searched.length) ? status.rooms_searched.join(", ") : null);
    renderSurveyRow(survey ? status.survey : null);
    const unconfirmed = status.outcome === "arrived_unconfirmed";
    // 3.70: an ended mission's Why is why it ENDED, not its last decision.
    const ending = !status.running && endStateText(status) ? status.end_reason : null;
    setBrainText("brain-tel-why",
      status.error || (unconfirmed ? unconfirmedText(status) : ending || status.last_reasoning),
      status.error ? "alert" : unconfirmed ? "warn" : null);
    renderCloudRow(status);
    renderTierReadouts(status);
    renderLocalVlm(status);
    renderReturn(status);              // 3.156.E
    renderRoomPrior(status);           // 3.190.D
    renderMissionCard();
    // 3.399.D: the result line, its refusal count and the kept log.
    trackRefusals();
    if (!status.running) state.brainSawIdle = true;
    keepBrainLog(status);
    renderResultLine();

    // The mission log comes from the brain, so it is rewritten wholesale
    // each poll rather than appended to -- there is no local copy to keep
    // in step, and a reconnecting observer gets the same tail as everyone
    // else. Skipped when unchanged so it does not fight the scroll.
    const tail = status.log_tail || [];
    const signature = tail.join("\n");
    if (signature !== state.brainLogSignature) {
      state.brainLogSignature = signature;
      const el = document.getElementById("brain-log");
      if (tail.length === 0) {
        setEmptyState(el, BRAIN_EMPTY[0], BRAIN_EMPTY[1]);
      } else {
        el.dataset.empty = "";
        el.innerHTML = tail.map(function (line) {
          const cls = /failure|failed|WARNING/.test(line) ? " veto"
            : /found\)/.test(line) ? " found" : "";
          return '<div class="entry' + cls + '">' + escapeHtml(line) + "</div>";
        }).join("");
        el.scrollTop = el.scrollHeight;
      }
    }
  }

  // ---------- phase P2: the three tiers, made watchable ----------
  //
  // PLAN-onboard-perception.md 6.3 asks for four things here, and each one
  // answers a question the panel could not answer before:
  //
  //   * the tri-state, so a wedged capture never reads as a missing target
  //     (1.12 -- the same distinction the depth grid's ZONE_UNUSABLE makes
  //     one sensor over, and for the same reason);
  //   * the CLIP margin, NOT the bare similarity: CLIP returns a similarity
  //     rather than a probability, so the margin over the distractors is
  //     the only number that means anything;
  //   * the detector's own name, because swapping it is the experiment loop
  //     (4.7's promotion rule) and a swap you cannot see is not one;
  //   * the deliberation-call counter -- "that single number makes the whole
  //     architecture watchable" -- shown as calls AND frames, since a count
  //     climbing by one is indistinguishable from a call every step.
  //
  // The whole group hides under a policy with no perception tier. Drawing
  // zeroes there would say the architecture had stopped deliberating, which
  // is a different and much more alarming claim than "not running".

  const PERCEPTION_CLASS = {
    detected: "safe",
    // Neither safe nor alert: the frame was good and the thing is not in
    // it, which is information and often the correct state for most of a
    // mission.
    absent: null,
    // The absence of information, which is a fault -- and the one state
    // that must never look like `absent`.
    unavailable: "alert",
  };

  function renderTierReadouts(status) {
    const rows = document.getElementById("brain-tier-rows");
    if (!rows) return;
    const tier = status.tier;
    const perception = status.perception;
    if (!tier && !perception) {
      rows.style.display = "none";
      return;
    }
    rows.style.display = "";

    const p = perception || {};
    const bits = [p.status || "\u2013"];
    if (p.label) bits.push(p.label);
    if (typeof p.bearing_deg === "number") {
      bits.push((p.bearing_deg >= 0 ? "+" : "") + p.bearing_deg.toFixed(0) + "\u00b0");
    }
    if (p.status === "unavailable" && p.reason) bits.push(p.reason);
    if (p.status === "absent" && p.candidates) bits.push(p.candidates + " candidate(s)");
    setBrainText("brain-tel-perception", bits.join(" \u00b7 "),
      PERCEPTION_CLASS[p.status]);

    setBrainText("brain-tel-margin", typeof p.match_margin === "number"
      ? p.match_margin.toFixed(2) + " over the best distractor"
        + (typeof p.similarity === "number"
          ? " (similarity " + p.similarity.toFixed(2) + ")" : "")
      : "no candidate scored");

    const models = (tier && tier.models) || {};
    setBrainText("brain-tel-detector",
      models.detector
        // No scorer is a real configuration -- the simulator's synthetic
        // detections have none -- so say nothing rather than print "?".
        ? models.detector + (models.scorer ? " + " + models.scorer : "")
          // Named only when it is actually running. Which crop sources were
          // on is the first thing you need to know reading a walk back --
          // the detector alone measured 86% recall on the corpus and the
          // detector plus the mask 94%, so a walk that cannot say which it
          // used cannot be compared with one that can.
          + (models.proposer ? " + " + models.proposer.split("/").pop() : "")
        : null);

    // 1.11a, reported only. Two things have to be on screen together or the
    // row is unreadable: this frame's verdict, and the running
    // corroborated-of-claimed tally -- which is 1.11a's own list of what it
    // still needs ("the counter in 6.3 should show corroborated-versus-
    // claimed, or the twin cannot show this working").
    //
    // "not enforced" is printed every time, deliberately. The whole point of
    // the reporting-only variant is that a person watching this panel can
    // see the amendment being measured and cannot mistake it for the
    // amendment being applied -- the mission still believes the cloud.
    const corroboration = tier && tier.corroboration;
    const cstats = (tier && tier.stats) || {};
    if (!tier || cstats.claims == null) {
      setBrainText("brain-tel-corroboration", null);
    } else {
      let text;
      if (!corroboration) {
        // A free frame made no cloud call, so there is no claim to
        // corroborate. Said rather than left blank: a stale verdict held
        // over from the last paid call would read as this frame's.
        text = "no claim this step";
      } else if (corroboration.verdict === "no_claim") {
        text = "cloud says not visible";
      } else if (corroboration.verdict === "unavailable") {
        text = "local tier could not tell";
      } else {
        const local = typeof corroboration.local_probability === "number"
          ? corroboration.local_probability.toFixed(2) : "\u2013";
        text = corroboration.verdict + " (local P " + local
          + " vs bar " + corroboration.bar + ")";
      }
      // Phase A. An async verdict is computed against the perception the
      // call was MADE on and lands a frame or more later, so it must say
      // so -- otherwise it reads as a verdict about the picture on screen
      // now, which is the stale-readout failure this row already guards
      // against from the other direction.
      if (corroboration && corroboration.landed_late) {
        text = "\u21b5 landed from the " + (corroboration.for_trigger || "earlier")
          + " call \u00b7 " + text;
      }
      text += " \u00b7 " + cstats.corroborated + "/" + cstats.claims
        + " claims corroborated \u00b7 not enforced";
      setBrainText("brain-tel-corroboration", text,
        // `unclear` is the state 1.11a exists to name, so it is worth
        // seeing -- but it is not an error and must not be dressed as one:
        // under the shipped rule the robot believes the claim anyway.
        corroboration && corroboration.verdict === "unclear" ? "alert" : null);
    }

    // Spec review 3, fix 9: arrival, from status.arrival. The lidar judges
    // distance and the cloud confirms identity; a refusal is the state an
    // operator most needs, because without it the mission's end reads as
    // an obstacle.
    const arrival = status.arrival;
    if (!arrival) {
      setBrainText("brain-tel-arrival", null);
    } else {
      const range = typeof arrival.range_m === "number"
        ? arrival.range_m.toFixed(2) + " m" : null;
      const identity = arrival.identity || {};
      let text, cls = null;
      if (arrival.state === "arrived") {
        text = "arrived" + (range ? " at " + range : "")
          + (identity.confirmed ? " \u00b7 identity confirmed by "
             + (identity.tier === "local" ? "the local model" : "the cloud") : "");
        cls = "safe";
      } else if (arrival.state === "refused") {
        text = "refused" + (range ? " at " + range : "") + " \u00b7 "
          + (identity.reason || arrival.reason || "identity not confirmed");
        cls = "alert";
      } else {
        text = arrival.state.replace("_", " ") + (range ? " (" + range + ")" : "")
          + (arrival.reason ? " \u00b7 " + arrival.reason : "");
      }
      setBrainText("brain-tel-arrival", text, cls);
    }

    // Phase C. The pacing rule, and the distance to the next look. Reads
    // "frames" on every teleop walk, because a phone on a wheeled rig has
    // no encoders -- and that has to be legible rather than inferred from
    // a distance readout that never moves.
    const pacing = tier && tier.pacing;
    if (!pacing) {
      setBrainText("brain-tel-pacing", null);
    } else if (pacing.rule === "distance") {
      const left = Math.max(0, pacing.cm_bar - (pacing.cm_since_call || 0));
      setBrainText("brain-tel-pacing",
        "by distance \u00b7 " + (pacing.cm_since_call || 0).toFixed(0) + "/"
        + pacing.cm_bar + "cm \u00b7 next look in " + left.toFixed(0) + "cm");
    } else {
      setBrainText("brain-tel-pacing",
        "by frame count \u00b7 " + pacing.frames_absent + "/" + pacing.frames_bar
        + (pacing.reason ? " \u00b7 " + pacing.reason : ""));
    }

    // Phase A. Three states, and they must not look alike: waiting on an
    // answer while driving on the last goal, waiting with no goal to hold,
    // and not waiting at all.
    if (!tier) {
      setBrainText("brain-tel-inflight", null);
    } else if (tier.in_flight) {
      setBrainText("brain-tel-inflight",
        tier.in_flight + " call in flight \u00b7 "
        + (tier.holding ? "holding goal " + tier.holding : "scanning, no goal yet"),
        "alert");
    } else {
      setBrainText("brain-tel-inflight", "idle \u00b7 no call outstanding");
    }

    const stats = (tier && tier.stats) || {};
    if (stats.frames == null) {
      setBrainText("brain-tel-calls", null);
    } else {
      // "1 per N frames" rather than "Nx", because the panel is read while a
      // mission is running and the raw pair is what makes the ratio
      // checkable by eye. 6.1 measured 4-6x on recorded walks; this is the
      // same quantity, live.
      const per = stats.frames_per_call;
      setBrainText("brain-tel-calls",
        stats.cloud_calls + (stats.cloud_calls === 1 ? " cloud call / " : " cloud calls / ")
        + stats.frames + (stats.frames === 1 ? " frame" : " frames")
        + (per ? " \u00b7 1 per " + per.toFixed(1) : ""),
        stats.cloud_calls && stats.cloud_calls >= stats.frames ? "alert" : "safe");
    }
  }

  // The robot server's watchdog (failsafe B3.1) has no UI of its own: it
  // fires inside the robot process and stops the motors. /health reports
  // the silence it measures, which is the closest thing to watching it
  // work.
  //
  // It polls on its own timer rather than off the back of the brain poll,
  // because the moment you most want to read it is the moment the brain
  // has just died -- kill the brain service mid-mission and this is what
  // tells you the robot went quiet and its motors were stopped. Hanging it
  // off the brain poll would freeze it exactly then. /health does not
  // update `last_command_at` (only /action and /stop do), so watching the
  // watchdog cannot hold the watchdog off.
  const WATCHDOG_POLL_MS = 500;

  function startWatchdogPolling() {
    stopWatchdogPolling();
    state.watchdogTimerId = setInterval(function () {
      // 3.132 Stage 3: on every tab, because the STOP bar shows whenever
      // someone holds the robot, wherever the person is. Every tick in
      // Engineer mode on Home, where the watchdog and driver rows are, and
      // on Drive, beside the D-pad they answer for; every
      // WATCHDOG_SLOW_TICKS-th elsewhere, enough for the bar. Not while the
      // page is hidden: nobody is there to see it.
      if (document.hidden) return;
      const tab = document.body.dataset.tab || "home";
      const readouts = (tab === "home" || tab === "drive") && engineerMode();
      watchdogTick += 1;
      if (!readouts && watchdogTick % WATCHDOG_SLOW_TICKS !== 0) return;
      renderWatchdog();
    }, WATCHDOG_POLL_MS);
    renderWatchdog();
  }
  function stopWatchdogPolling() {
    if (state.watchdogTimerId) clearInterval(state.watchdogTimerId);
    state.watchdogTimerId = null;
  }

  // Without the readouts, /health is read every 4th tick (2 s): enough for
  // the STOP bar, and quiet enough for the page to go idle.
  const WATCHDOG_SLOW_TICKS = 4;
  let watchdogTick = 0;
  let watchdogInFlight = false;
  const WATCHDOG_FETCH_TIMEOUT_MS = 3000;
  async function renderWatchdog() {
    if (!state.connected) {
      setBrainText("brain-tel-watchdog", null);
      state.lastAuthorityHealth = null;
      renderTiltRecord();                          // 3.390: no line without a robot
      updateStopBar();
      return;
    }
    // 3.76: one at a time -- on a slow tunnel the 500 ms interval stacked
    // requests whose answers could land out of order.
    if (watchdogInFlight) return;
    watchdogInFlight = true;
    try {
      // Bounded, so one hung request cannot hold the guard for good.
      const ctl = new AbortController();
      let timer = null;
      const limit = function (waits) { // not while it waits here after a Stop (3.399.AD): no silence of the robot's
        clearTimeout(timer);
        if (!waits) timer = setTimeout(function () { ctl.abort(); }, WATCHDOG_FETCH_TIMEOUT_MS);
      };
      limit();
      const ask = askMark();
      let health;
      try {
        const res = await net.send(state.serverUrl + "/health",
          { headers: tunnelHeaders(state.serverUrl, {}), signal: ctl.signal }, { early: true, waits: limit });
        if (!res.ok) throw new Error("HTTP " + res.status);
        health = await res.json();     // 3.399.AD: a Stop may drop it here, so the limit holds here too
      } finally {
        clearTimeout(timer);
      }
      hearHealth(ask, health);                    // 3.399.R
      state.stairsUnreachable = false;
      // 3.243 D4: the stairs guard's state rides on this poll.
      state.stairsStatus = health.stairs || null;
      renderStairsState();
      state.tiltStatus = health.tilt || null;     // 3.247 D4
      renderTiltState();
      const age = health.seconds_since_last_command;
      const timeout = health.watchdog_timeout_s;
      if (typeof timeout === "number" && timeout > 0) state.watchdogTimeoutS = timeout;
      const fired = age > timeout;
      // Keep the local-brain's own clearance checks and the map's safety
      // collar (below) in sync with whatever this server actually
      // enforces -- see MIN_DISTANCE_CM_FALLBACK's own comment (js/state.js). Guarded
      // so an older deployment with no min_distance_cm field just keeps
      // the fallback rather than setting state.minDistanceCm to
      // undefined.
      if (typeof health.min_distance_cm === "number") {
        state.minDistanceCm = health.min_distance_cm;
      }
      // Which body is on the other end. The tiered hint has to know: since
      // R1 a simulated robot gets synthetic detections and NO model runs,
      // so naming the brain's detector there would describe a different
      // mission from the one Start is about to launch.
      // 3.170: a mission the robot knows of, for the Shut down confirmation
      // when the brain is out of this page's reach.
      state.robotMissionLive = !!(health.watchdog && health.watchdog.mission_live);
      const mode = health.mode || null;
      if (mode !== state.robotMode) {
        state.robotMode = mode;
        renderBrainPolicyHint();
        renderHeaderMode();
      }
      // 3.132 Stage 3: a fired watchdog with nothing running is the robot at
      // rest, drawn neutral. During a mission it is a fault, amber -- only a
      // safety veto takes the alarm colour (3.86). 3.164: the robot server
      // says whether a mission is live, which holds with the brain dead; a
      // server older than that leaves it to this page's own view. Drive via
      // brain's guided walk is this page's own: no server knows of it.
      const wd = health.watchdog;
      const live = (wd ? wd.mission_live : state.brainMissionRunning) || driveViaBrainMoving();
      const resting = fired && !live;
      const trip = wd && wd.trip;
      setBrainText("brain-tel-watchdog",
        "quiet " + age.toFixed(1) + "s / " + timeout + "s " +
          (resting ? "\u2014 motors stopped (at rest)" : fired ? "\u2014 motors stopped" : "\u2014 armed") +
          (trip ? " \u00b7 " + t("watchdog.trip", {driver: driverWords(trip.driver), ago: trip.seconds_ago.toFixed(0)}) : ""),
        trip ? "warn" : resting ? null : fired ? "warn" : "safe");
      renderAuthority(health);
    } catch (e) {
      setBrainText("brain-tel-watchdog", /^HTTP \d/.test(e.message || "") ? e.message : "unreachable", "warn");
      setBrainText("brain-tel-driver", null);
      setBrainText("brain-tel-refusal", null);
      state.lastAuthorityHealth = null;   // 3.132: revoice() must not redraw a robot gone quiet
      updateStopBar();
      // 3.243 review: an unanswered poll is not "the stairs are fine".
      state.stairsUnreachable = true;
      renderStairsState();
    } finally {
      watchdogInFlight = false;
    }
  }

  // ---------- phase M5: one health answer ----------
  // The same verdict `python -m control.health` prints, from the page.
  //
  // The page asks both services directly rather than asking one of them to
  // report on the other: a brain that cannot reach the robot is exactly
  // the case this has to catch, and it would report itself fine.
  //
  // **The rule about what may reach a verdict lives in control/health.py,
  // not here.** The servers publish fields, not a verdict, so
  // robotProblem() and brainProblem() below repeat that file's rules --
  // and must repeat them exactly: if the page and the command that gates
  // M11's rollback disagree about the same robot, the page is the one
  // people would believe. They drifted once (3.215.B), so tests hold them
  // together: tests/test_ui.py puts one table of /health bodies
  // (tests/health_cases.py) through both, and tests/test_twin_health.py
  // pins these two numbers to control/health.py's. Change a rule there,
  // change it here in the same commit.
  const WATCHDOG_POLL_SLACK = 10;   // control/health.py WATCHDOG_POLL_SLACK
  const TICK_SLACK_S = 1.0;         // control/health.py TICK_SLACK_S

  async function probeHealth(url, secret, signal) {
    if (!url) return { status: "not configured" };
    try {
      const headers = tunnelHeaders(url, secret ? { "x-app-secret": secret } : {});
      const res = await net.send(url.replace(/\/$/, "") + "/health", { headers: headers, signal: signal });
      if (!res.ok) return { status: "unreachable", problem: "HTTP " + res.status };
      return { status: "ok", body: await res.json() };
    } catch (e) {
      return { status: "unreachable", problem: e.message };
    }
  }

  function robotProblem(body) {
    const problems = [];
    // Verdict input: the watchdog loop's own liveness. Absent on a server
    // older than M5, which cannot be judged on a field it does not
    // publish -- absent is not stale.
    const age = body.seconds_since_watchdog_poll;
    const interval = body.watchdog_poll_interval_s;
    if (typeof age === "number" && interval && age > interval * WATCHDOG_POLL_SLACK) {
      problems.push(t("health.watchdog", { age: age.toFixed(1), interval: interval }));
    }
    // Verdict input (handoff 4e): under drive: ros the ROS container is
    // part of what was deployed, and with it down no mission can run. Said
    // by half, because the remedy differs: a dead bridge may answer again
    // by itself; a wheel plugin whose posts stopped needs the container
    // restarted. `=== false` as the command's `is False`: a server that
    // does not publish ros_up is not judged on it.
    const drive = body.drive || {};
    if (drive.mode === "ros" && drive.ros_up === false) {
      if (drive.bridge_up === false) {
        problems.push(t("health.rosBridge"));
      } else {
        const last = drive.ros_post_age_s;
        problems.push(typeof last === "number"
          ? t("health.rosPosts", { age: last.toFixed(1) })
          : t("health.rosPostsNoAge"));
      }
    }
    return problems.length ? problems.join("; ") : null;
  }

  function brainProblem(body) {
    // Verdict input: a mission is running and no tick has completed within
    // B3.3's deadline plus the loop's own sleep between ticks (3.76 N1):
    // without the slack, a tick just inside the deadline read as a loop
    // not turning before B3.3 itself fired.
    const since = body.seconds_since_last_tick;
    const deadline = body.tick_timeout_s;
    if (body.mission_running && typeof since === "number" && deadline
        && since > deadline + TICK_SLACK_S) {
      return t("health.tick", { since: since.toFixed(1), deadline: deadline });
    }
    return null;
  }

  async function runHealthCheck() {
    const verdictEl = document.getElementById("system-health-verdict");
    const detailEl = document.getElementById("system-health-detail");
    if (!verdictEl) return;
    verdictEl.className = "health-verdict";
    verdictEl.textContent = "checking\u2026";
    detailEl.textContent = "";

    const robotUrl = document.getElementById("cfg-server-url").value.trim();
    const brainUrl = document.getElementById("cfg-brain-url").value.trim();
    const [robot, brain] = await Promise.all([
      probeHealth(robotUrl, document.getElementById("cfg-server-secret").value.trim()),
      probeHealth(brainUrl, document.getElementById("cfg-brain-secret").value.trim()),
    ]);
    lastHealthProbe = [robot, brain];
    renderHealthLine(robot, brain);
  }

  // The last finished check's two answers, so a change of voice (Engineer
  // mode) re-words the line from the same answers instead of leaving the
  // other voice's words on screen (3.215.B). Null until a check finishes.
  let lastHealthProbe = null;

  function renderHealthLine(robot, brain) {
    const verdictEl = document.getElementById("system-health-verdict");
    const detailEl = document.getElementById("system-health-detail");
    if (!verdictEl) return;
    const parts = [];
    const failed = [];
    [["robot", robot, robotProblem], ["brain", brain, brainProblem]].forEach(function (row) {
      const name = row[0], result = row[1], check = row[2];
      if (result.status === "not configured") { parts.push(name + ": not configured"); return; }
      if (result.status !== "ok") {
        failed.push(name);
        parts.push(name + ": unreachable (" + (result.problem || "no answer") + ")");
        return;
      }
      const problem = check(result.body);
      if (problem) { failed.push(name); parts.push(name + ": " + problem); return; }
      const ident = result.body.identity;
      parts.push(name + ": ok" + (ident && ident.git_revision ? " (" + ident.git_revision + ")" : ""));
    });

    verdictEl.textContent = failed.length ? "UNHEALTHY \u2014 " + failed.join(", ") : "OK";
    verdictEl.className = "health-verdict " + (failed.length ? "bad" : "ok");
    detailEl.textContent = parts.join(" \u00b7 ");
  }

  // Phase M4. Two readouts, both off /health, both answering "the robot is
  // not moving -- what stopped it?".
  //
  // `authority_holder` is deliberately separate from `driver`: the first is
  // who holds the robot *now*, the second is who last had it. Authority
  // lapses on silence, so "brain (lapsed)" is a real and different state
  // from "brain is driving" -- it is what you see a second after a mission
  // ends, and it is when a new driver may take over cleanly.
  //
  // Pre-M4 servers report neither field; both readouts then stay blank
  // rather than inventing a driver, which is the same choice the depth
  // strip makes about a server with no /depth.
  function renderAuthority(health) {
    // Key presence, not value: a pre-M4 server sends no `driver` at all,
    // while an M4 server sends null for "nobody has driven yet". Reading
    // null as "no such server field" would blank the readout on exactly
    // the server that supports it.
    if (!health || !("driver" in health)) {
      state.lastAuthorityHealth = null;
      setBrainText("brain-tel-driver", null);
      setBrainText("brain-tel-refusal", null);
      updateStopBar();
      return;
    }
    state.lastAuthorityHealth = health;   // 3.132: redrawn in the other voice
    noteVetoes(health);                   // 3.399.C: for the stuck card
    if (joystickInPlay()) updateJoystick();   // 3.335.C: drive mode can change
    updateStopBar();
    const holder = health.authority_holder;
    setBrainText("brain-tel-driver",
      holder ? driverWords(holder)
        : (health.driver ? t("driver.lapsed", {driver: driverWords(health.driver)}) : t("driver.nobody")),
      holder ? "safe" : null);

    // 3.164: the last Stop, veto or fault, which the watchdog's record no
    // longer hides (the watchdog has its own row). An older server has only
    // `last_refusal`.
    const refusal = health.watchdog ? health.last_stop_reason : health.last_refusal;
    if (!refusal) { setBrainText("brain-tel-refusal", "none"); return; }
    const label = refusalLabel(refusal.reason);
    // A watchdog stop can happen before anyone has driven, so there may be
    // no driver to name -- it used to print the word "null".
    setBrainText("brain-tel-refusal",
      label + " \u00b7 " + (refusal.driver || "no driver") + " \u00b7 " +
      refusal.seconds_ago.toFixed(1) + "s ago",
      REFUSAL_KIND_CLASS[refusalKind(refusal.reason)]);   // 3.86
  }

  // ---------- brain liveness: reconnect on its own ----------
  // A restarted brain used to leave this page disconnected for good: the
  // connection was attempted once at load and after that only by pressing
  // Connect in Settings, so Start simply sat greyed with no reason given.
  // Found the day R1 shipped, when the brain was restarted twice in a few
  // minutes under a phone that had it open.
  const BRAIN_LIVENESS_MS = 5000;

  function markBrainLost(e) {
    if (!state.brainConnected) return;
    state.brainConnected = false;
    state.brainLost = true;
    readingPoller.clear();
    state.lastBrainStatus = null;     // 3.132: revoice() must not redraw it
    stopBrainPolling();
    setBrainText("brain-tel-outcome", t("state.brainLost"), "alert");
    renderResultLine();               // 3.399.D: no last status shown as current
    renderSchedules();
    setSearchEnded(false);            // 3.399.E (review): no ended search shown as current
    const lostEl = document.getElementById("brain-connection-status"), lostUrl = state.brainUrl;
    setVoicedConnStatus(lostEl, function () {
      setConnStatus(lostEl, "err", "Not connected", t("brain.lostDetail", {url: lostUrl, why: e.message}));
    });
    updateBrainControls();
    showToast(t("brain.lost"), "err");
  }

  // 3.366.D: the Board health card. Engineer mode only (the user,
  // 2026-12-09), and only while a brain is connected: every 2 s while a
  // mission or survey runs, every 10 s otherwise. One request at a time; a
  // brain without the route (404) is not asked again for a minute.
  const BOARD_MISSION_MS = 2000, BOARD_IDLE_MS = 10000, BOARD_MISSING_MS = 60000;
  let boardNextAt = 0, boardInFlight = false;
  function boardHealthCard() { return document.getElementById("board-health"); }
  function hideBoardHealth() {
    const card = boardHealthCard();
    if (card) card.hidden = true;
  }
  function renderBoardHealth(m) {
    const card = boardHealthCard();
    if (!card) return;
    const view = boardHealthView(m, t, escapeHtml);
    if (!view) { card.hidden = true; return; }
    card.hidden = false;
    card.dataset.state = view.state;
    document.getElementById("board-health-title").textContent = t("board.title");
    document.getElementById("board-health-line").innerHTML = view.summary;
    const head = "<tr><th></th><th>" + escapeHtml(t("board.colNow")) + "</th>"
      + (view.inMission ? "<th>" + view.missionLabel + "</th>" : "")
      + "<th>" + escapeHtml(t("board.colDay")) + "</th></tr>";
    document.getElementById("board-health-body").innerHTML = view.groups.map(function (g) {
      const rows = g.rows.map(function (r) {
        return "<tr data-metric=\"" + r.name + "\"><td>" + r.label + "</td><td>" + r.now + "</td>"
          + (view.inMission ? "<td>" + r.mission + "</td>" : "") + "<td>" + r.day + "</td></tr>";
      }).join("");
      return "<div class=\"board-health-group\" data-group=\"" + g.key + "\"><h4>"
        + escapeHtml(t("board.group." + g.key)) + "</h4><table class=\"board-health-table\"><thead>"
        + head + "</thead><tbody>" + rows + "</tbody></table></div>";
    }).join("");
  }
  async function pollBoardHealth() {
    if (!engineerMode() || !state.brainConnected || document.hidden) {
      if (!state.brainConnected || !engineerMode()) hideBoardHealth();
      return;
    }
    const now = Date.now();
    if (boardInFlight || now < boardNextAt) return;
    boardInFlight = true;
    boardNextAt = now + (state.brainMissionRunning ? BOARD_MISSION_MS : BOARD_IDLE_MS);
    const asked = state.brainUrl;
    // Thermos: an answer that lands after a disconnect, a new brain or
    // operator mode is dropped, never drawn.
    const current = () => state.brainConnected && state.brainUrl === asked && engineerMode();
    try {
      const m = await brainApi("GET", "/metrics");
      if (current()) renderBoardHealth(m); else hideBoardHealth();
    } catch (e) {
      if (!current()) hideBoardHealth();
      else if (e.status === 404) { hideBoardHealth(); boardNextAt = Date.now() + BOARD_MISSING_MS; }
      else if (!brainGone(e)) renderBoardHealth({ configured: true, stale: true, error: e.message });
    } finally {
      boardInFlight = false;
    }
  }
  function startBoardHealth() {
    if (state.boardHealthTimerId) return;
    state.boardHealthTimerId = setInterval(pollBoardHealth, 500);
  }
  // A mission's start asks at once, not at the idle period's end.
  function boardHealthSoon() { boardNextAt = 0; }

  function startBrainLiveness() {
    if (state.brainLivenessTimerId) return;
    state.brainLivenessTimerId = setInterval(async function () {
      if (document.hidden || !state.brainUrl || state.brainConnecting) return;
      if (!state.brainConnected) {
        if (!state.brainRefused) await connectBrain({ silent: true, retry: true });
        return;
      }
      // Connected and idle: a mission's own status poll covers the running
      // case, so only ping when nothing else is asking. 3.132 F1: the ping
      // is the mission's status, so a mission started from another phone or
      // the API is picked up within one period (it used to show "idle" over
      // a moving robot until a reload). Not while this page starts or stops
      // one: its own Start and Stop own the poll then.
      // Nor while Record's Drive via brain runs: that walk is a mission
      // too, and its own loop reads and ends it (both reviewers).
      if (state.brainPollTimerId || brainStartStopBusy || driveViaBrainWalking()) return;
      const asked = state.brainUrl;      // 3.399.L: another autopilot's answer says nothing of this one
      let status;
      try { status = await brainApi("GET", "/mission/status"); }
      catch (e) { if (asked === state.brainUrl && brainGone(e)) markBrainLost(e); return; }
      if (asked === state.brainUrl && status && status.running && state.brainConnected && !state.brainPollTimerId
          && !brainStartStopBusy && !driveViaBrainWalking()) startBrainPolling();
    }, BRAIN_LIVENESS_MS);
  }

  // `brainPollInFlight`: the one poll out, or null (3.399.L: letGoOfBrain()).
  let brainPollGen = 0, brainPollInFlight = null, brainStartStopBusy = false;
  // 3.399.M: an ending is told once the robot's frame is in, and a search may
  // have started elsewhere by then. So the poll goes on until a status asked
  // for after the telling says that nothing runs.
  let brainLastLook = false;
  let brainStartOut = null;          // this page's Start, posted and not yet answered
  // 3.399.AE: a watched search has one frame out at a time. A poll that finds one out
  // wants another, which goes when that one is in. A poll each 700 ms over reads of
  // 3 s once had 20 out.
  let watchFrame = null;
  async function showWatchFrame(mine) {
    try {
      const frame = await fetchFrame(DRIVE_FRAME_MS, { waits: function () { if (mine) mine.at = Date.now(); } });
      recordObservation(frame);
      render(frame);
    } catch (e) { /* robot unreachable -- renderWatchdog() reports it */ }
  }
  function watchFrameOnce() {
    const from = viewSource(), was = watchFrame;
    // An iPhone's may never settle, even given up (3.232.B): it holds up none after its limit.
    if (was && was.from === from && Date.now() - was.at < DRIVE_FRAME_MS + 500) {
      was.again = true;
      return was.out;
    }
    const mine = watchFrame = { from: from, at: Date.now(), again: false, out: null };
    mine.out = showWatchFrame(mine).then(function () {
      if (watchFrame !== mine) return;
      watchFrame = null;
      if (mine.again && state.brainPollTimerId && viewSource() === from) watchFrameOnce();
    });
    return mine.out;
  }
  // 3.399.AE: a status tells the ending, so it goes though slow reads have their places.
  // While a press is held it waits for one, before all others: the free one is the press's.
  function statusPlace() {
    const held = hold.driving && !hold.look;
    return { beside: !held, first: held };
  }
  async function pollBrainOnce() {
    // 3.76: one at a time (a slow brain error stacked requests), and an
    // answer from before a Stop or a stop of polling is dropped -- it used
    // to toast the ending a second time, or set "running" back over a
    // stopped mission with no poll left to correct it.
    if (brainPollInFlight) return;
    const mine = brainPollInFlight = {};
    const gen = brainPollGen, last = brainLastLook;
    let status;
    try {
      status = await brainApi("GET", "/mission/status", undefined, undefined, undefined, statusPlace());
    } catch (e) {
      if (brainPollInFlight === mine) brainPollInFlight = null;
      if (gen !== brainPollGen) return;
      if (brainGone(e)) { markBrainLost(e); return; }
      // 3.399.M (review): the ending is told; an error in the look after it
      // is no news of a search. The liveness ping sees a later one.
      if (brainLastLook && !state.brainMissionRunning) { stopBrainPolling(); return; }
      setBrainText("brain-tel-outcome", t("state.brainError", {why: e.message}), "alert");
      // 3.76: keep polling. Stopping here froze the panel for good over a
      // mission that kept running -- nothing restarts the poll, and the
      // liveness ping only runs while no poll does. Said once per run of
      // errors, not every 700 ms.
      if (!state.brainPollErrored) {
        state.brainPollErrored = true;
        showToast(t("brain.errorWatching", {why: e.message}), "err");
      }
      return;
    }
    if (brainPollInFlight === mine) brainPollInFlight = null;
    if (gen !== brainPollGen) return;
    state.brainPollErrored = false;
    if (status.running) brainLastLook = false;
    else if (last) stopBrainPolling();

    const wasRunning = state.brainMissionRunning;
    state.brainMissionRunning = !!status.running;
    if (state.brainMissionRunning && !wasRunning) boardHealthSoon();
    drawRobotOnly();                 // 3.399.AA
    setBrainAsk(status.running && status.explore ? status.explore.ask : null);
    showRunningTarget(status);
    renderBrainStatus(status);
    updateBrainControls();

    // Observer, not driver: the map and first-person view follow the
    // robot's own reported frame, exactly as they do when this page is the
    // one driving. Caught separately from the status call above -- a dead
    // *robot* is a different failure from a dead *brain*, and reporting one
    // as the other would send you debugging the wrong process. The
    // watchdog readout is the one that names this case.
    if (state.connected) {
      const newest = reportToken;
      // 3.399.AE: a running search waits for no frame. Its ending has a frame of its
      // own: the one that is out may be from before it.
      const frame = wasRunning && !status.running ? showWatchFrame() : watchFrameOnce();
      if (status.running) return;
      await frame;
      // 3.399.M (review): whether this page's own Start, still out, is taken
      // says which search is the newest. startBrainMissionWith() reads the
      // answer first, so `reportToken` is right below.
      // 3.399.T: it reads it a few promise turns after `brainStartOut` settles
      // (answeredInTime()), and a timer runs after all of those.
      if (brainStartOut) {
        await brainStartOut.catch(function () {});
        await new Promise(function (r) { setTimeout(r, 0); });
      }
      // 3.399.L: the frame can take seconds. Once this page has turned to
      // another autopilot or started another search, this ending is an old
      // one, as its report is. Contact lost meanwhile is no reason to leave
      // it unsaid (review).
      if (newest !== reportToken) return;
    }

    if (wasRunning && !status.running) {
      const outcome = readOutcome(status).outcome;
      // 3.70 S5: a survey's Exhausted is its success, said in its own words.
      const done = surveyDone(status);
      const ok = outcome === "found" || outcome === "room_reached" || done;
      const ended = endStateText(status);
      if (outcome === "idle") {
        // 3.76: "idle" after a running mission is a brain that restarted
        // (or another brain) -- the mission was lost with it, not ended.
        showToast(t("brain.missionLost"), "warn");
      } else if (outcome === "arrived_unconfirmed") {
        const late = lateWords(status);
        const what = status.target_object || t("word.target");
        showToast(t("end.unconfirmed", {detail: unconfirmedText(status), target: what,
                                        late: late ? " " + late + "." : ""}), "warn");
      } else if (done) {
        showToast(t("end.surveyDone"), "ok");
      } else if (ended) {
        // 3.70 E6: an end state is never an error toast.
        showToast(t("end.toast", {text: ended}), ok ? "ok" : BRAIN_OUTCOME_CLASS[outcome] === "warn" ? "warn" : "info");
      } else {
        // 3.132: a person is not shown the brain's error text (it is often
        // a plan code); Engineer mode is.
        const vars = {outcome: outcome, error: status.error ? ": " + status.error : "",
                      state: outcomeWords(outcome)};
        const key = outcome === "failed" ? "end.failed" : "end.other";
        showToast(t(key, vars),
          ok ? "ok" : BRAIN_OUTCOME_CLASS[outcome] === "warn" ? "warn" : "err");
      }
      brainLastLook = true;
      watchLateConfirmation(status);
      fetchReportOnce(status);
    } else if (!status.running && !state.lateWatchTimerId) {
      // A page that connects (or reconnects) after the ending never saw
      // the transition; a late check still waiting is watched all the same.
      watchLateConfirmation(status);
    }
  }

  // 3.70 E4/E5: the brain writes the report just after the robot stops (it
  // reads the map, which can take seconds), so the first status that says
  // "ended" can predate it. Read again every REPORT_POLL_MS, at most
  // REPORT_POLLS times, and draw it on the panel -- and on the Guide HUD when
  // Drive via brain is showing that ending. Nothing else is redrawn. A newer
  // mission start bumps `reportToken`, so an old read draws nothing.
  const REPORT_POLL_MS = 1500;
  const REPORT_POLLS = 6;
  let reportToken = 0;
  function fetchReportOnce(status) {
    const outcome = readOutcome(status).outcome;
    const token = ++reportToken;
    if (status.report || !(outcome === "out_of_budget" || outcome === "cancelled"
        || outcome === "exhausted")) return;
    let left = REPORT_POLLS;
    const poll = async function () {
      if (token !== reportToken) return;
      try {
        const s = await brainApi("GET", "/mission/status");
        if (token !== reportToken || !s || s.running || readOutcome(s).outcome !== outcome) return;
        if (s.report) {
          setBrainText("brain-tel-report", reportText(s.report));
          document.getElementById("brain-report-row").hidden = false;
          if (state.guideEndShown) {
            const r = missionStatusToRobotResult(s);
            renderRobotTelemetry(r);
            renderRobotStatus(r);
          }
          return;
        }
      } catch (e) { /* the panel already shows the ending; the report is extra */ }
      if (--left > 0) setTimeout(poll, REPORT_POLL_MS);
    };
    setTimeout(poll, REPORT_POLL_MS);
  }

  // 3.53: after an `arrived_unconfirmed` ending the brain asks again once
  // the cloud is back (control/reconfirm.py). The mission poll has stopped,
  // so this watches only `late_confirmation`, slowly, until it is final,
  // then shows the verdict on the panel and, if it is the one driving, the
  // Guide tab. One watcher at a time; a new mission ends it.
  const LATE_POLL_MS = 3000;
  // A watch is identified by its token, not its timer: an answer that lands
  // after the watch was stopped -- or replaced by a new mission's -- must
  // draw nothing (3.53, review).
  let lateWatchToken = 0;
  const LATE_MAX_ERRORS = 5;
  function stopLateWatch() {
    lateWatchToken++;
    // Whatever bumps the token also ends any pending resume's claim; a
    // Guide start reads the flag before calling this, and re-sets it if
    // its own resume takes over (tenth review).
    state.lateResumePending = false;
    if (state.lateWatchTimerId) clearInterval(state.lateWatchTimerId);
    state.lateWatchTimerId = null;
  }
  function watchLateConfirmation(status) {
    stopLateWatch();
    const late = status && status.late_confirmation;
    if (status.outcome !== "arrived_unconfirmed" || (late && late.state !== "waiting")) return;
    const token = lateWatchToken;
    // `late_confirmation` is null for a moment at the ending (the brain
    // starts its check just after), and for good when the check is off.
    // One poll of grace, then a null means off and the watch ends.
    let nullPolls = 0;
    let errors = 0;  // a dead brain is not polled forever
    let inFlight = false;  // a slow tunnel must not double the toast
    state.lateWatchTimerId = setInterval(async function () {
      if (inFlight) return;
      inFlight = true;
      let s;
      try { s = await brainApi("GET", "/mission/status"); }
      catch (e) {
        if (token === lateWatchToken && ++errors >= LATE_MAX_ERRORS) stopLateWatch();
        return;
      }
      finally { inFlight = false; }
      if (token !== lateWatchToken) return;  // stopped or replaced while in flight
      errors = 0;
      // 3.56 follow-up: the panel poll has stopped with the mission, and this
      // is the only status the page still reads -- keep the Cloud row honest
      // ("reachable" when /health returns, "last seen ..." as it ages).
      renderCloudRow(s);
      if (s.running || s.outcome !== "arrived_unconfirmed") { stopLateWatch(); return; }
      const l = s.late_confirmation;
      if (!l) { if (++nullPolls > 1) stopLateWatch(); return; }
      if (l.state === "waiting") return;
      stopLateWatch();
      showLateVerdict(s);
    }, LATE_POLL_MS);
  }

  // A final late verdict, drawn once: the panel, the Guide HUD when it is
  // the one driving, and a toast.
  let lateShownAt = null;
  function showLateVerdict(s) {
    // The verdict's own time is its identity: one already shown (by the
    // watch, before a refused start) is not toasted again.
    if (s.late_confirmation.at != null && s.late_confirmation.at === lateShownAt) return;
    lateShownAt = s.late_confirmation.at;
    renderBrainStatus(s);
    if (driveViaBrainActive()) {
      const result = missionStatusToRobotResult(s);
      renderRobotStatus(result, false);
      renderRobotTelemetry(result);
      announceRobot(result);
    }
    showToast(t("late.toast", {words: lateWords(s)}),
      s.late_confirmation.state === "confirmed" ? "ok" : "warn");
  }

  // After a refused Drive-via-brain start: the brain kept the last
  // mission's check, and it may have finished while the start was out --
  // shown now if so, watched again if not.
  function resumeLateConfirmation(s) {
    const l = s && s.late_confirmation;
    if (!s || s.running || s.outcome !== "arrived_unconfirmed" || !l) return;
    if (l.state === "waiting") watchLateConfirmation(s);
    else showLateVerdict(s);
  }

  function startBrainPolling() {
    stopBrainPolling();
    stopLateWatch();
    state.brainPollTimerId = setInterval(pollBrainOnce, BRAIN_POLL_MS);
    pollBrainOnce();
  }
  function stopBrainPolling() {
    if (state.brainPollTimerId) clearInterval(state.brainPollTimerId);
    state.brainPollTimerId = null;
    brainPollGen++;                  // 3.76: a poll in flight is now stale
    brainLastLook = false;
    state.brainPollErrored = false;
    setBrainAsk(null);               // 3.88 A: an unwatched choice is not drawn
  }
  // 3.399.L: the page turns to another autopilot, and an answer the last one
  // still owes (its status, an ended search's report, the late check) must
  // draw nothing. A poll it never answers must not hold up the next one's.
  // `brainTurn` counts the turns: a Start still waiting is not the next one's
  // to take, even when the page has turned back since (3.399.M).
  let brainTurn = 0;
  function letGoOfBrain() {
    brainTurn++;
    forgetStops();                   // 3.399.AA
    stopBrainPolling();
    stopLateWatch();
    reportToken++;
    brainPollInFlight = null;
    if (brainStartOut) {             // 3.399.P: a Start still out is the last one's
      brainRunIsOurs = false;
      state.preStartRefusals = null;
    }
    brainStartOut = null;
    // 3.399.P: a Start or Stop the last one never answers must not hold Home's
    // button on the next. Its own end leaves the button be (freeHomeButton()).
    // connectBrain() redraws it.
    brainStartStopBusy = startWaiting = findStarting = false;
    homeStopOut = false;
    const btn = document.getElementById("btn-brain-mission");
    btn.classList.remove("is-waiting");
    setButtonBusy(btn, false);
  }
  // A Start or Stop is over: its button is free again, unless the page has
  // turned to another autopilot since, whose button it then is.
  // 3.399.AC: nor while a Stop is out, whose "Stopping..." it is: that Stop frees it.
  // One answered Stop is enough: another may hang.
  let homeStopOut = false;
  function freeHomeButton(turn) {
    if (turn !== brainTurn || homeStopOut) return;
    brainStartStopBusy = false;
    setButtonBusy(document.getElementById("btn-brain-mission"), false);
    updateBrainControls();
  }

  // ---------- 3.399.Q: a start answered late ----------
  // Home's Start and Drive via brain's both post here. The start belongs to the
  // autopilot it was posted to. A STOP tapped while it is out reaches only the
  // robot, and the autopilot's own resume lifts it, so the page stops the
  // search again once it hears that the start was taken.
  const LATE_STOP_WAIT_MS = 8000;
  // The status read before a late stop: short, so the stop still leaves within 1 s.
  const LATE_STATUS_WAIT_MS = 500;
  let startSeq = 0;
  const lastTaken = {};              // address -> the newest start it took from this page
  // `tap` (3.399.R): startTap()'s, sent only where both servers know the mark.
  function postStart(body, tap) {
    const seq = ++startSeq, to = brainNow(), stops = state.personStops, robot = state.serverUrl;
    if (tap.mark && tap.url === robot && state.brainKnowsMark) {
      body = Object.assign({}, body, { stop_mark: tap.mark,
        own_stops: tap.stops.map(function (s) { return s.id; }) });
    }
    const ask = askMark();
    const out = brainStartOut = brainApi("POST", "/mission/start", body);
    out.then(function () { lastTaken[to.url] = Math.max(seq, lastTaken[to.url] || 0); }, function (e) {
      // An autopilot put back to an older version under this page refuses the
      // mark's fields. Asked again, so the next tap goes without them (review).
      if (e.status === 422 && body.stop_mark) {
        brainApi("GET", "/health", undefined, undefined, to).then(function (h) {
          if (to.url === state.brainUrl) state.brainKnowsMark = h.stop_mark === true;
        }, function () { /* the next connect asks */ });
      }
      if (!e.refused || robot !== state.serverUrl) return;
      // 3.399.R: the next tap goes with the mark as it is now.
      hearMark(ask, e.stopMark, false);
      apiGet("/health").catch(function () { /* the 2 s read has it */ });
    });
    return {
      out: out, to: to,
      here: function () { return to.url === state.brainUrl; },
      // 3.399.T: only the robot's address is another one than at the tap.
      robotMoved: function () { return to.url === state.brainUrl && robot !== state.serverUrl; },
      stopped: function () { return state.personStops !== stops; },
      // Did that robot answer a Stop tapped after this start?
      robotStopped: function () {
        return ownStops.some(function (s) {
          return s.answered && s.url === robot && tap.stops.indexOf(s) < 0;
        });
      },
      // What STOP does for this start: nothing, if the page is on another robot now.
      stopWords: function () {
        return t(robot === state.serverUrl ? "mission.stopHere" : "mission.stopThere");
      },
      // It took a later start since. Either search may be the one that runs.
      passed: function () { return lastTaken[to.url] > seq; },
    };
  }
  // 3.399.T: the stop for a start, to the autopilot that took it. Refused for its
  // code, it goes there once more with the tap's: the present one may be mistyped.
  function stopStartsSearch(to) {
    return brainApi("POST", "/mission/stop", undefined, undefined, to).catch(function (e) {
      if (e.status !== 401) throw e;
      return brainApi("POST", "/mission/stop", undefined, undefined, Object.assign({ tapCode: true }, to));
    });
  }
  // 3.399.T: did this start end with no word from the autopilot? It may have
  // taken it then. A 503 with a reason is its own refusal (it is shutting down).
  function startLost(e) {
    return brainGone(e) && !(e.status === 503 && e.message !== "HTTP 503");
  }
  // Resolves once the stop is answered (true: it was taken), or after
  // LATE_STOP_WAIT_MS. `moved` (3.399.T): no STOP was tapped; the page turned to
  // another robot, and the words say that.
  async function stopLateStart(start, moved) {
    if (start.passed()) {
      // Review: a stop ends whatever runs there. If that is the later start's
      // search, this one is over. Not known: the stop goes out.
      const answer = await start.out;
      const id = ((answer && answer.status) || {}).mission_id;
      const ctl = new AbortController();
      const limit = setTimeout(function () { ctl.abort(); }, LATE_STATUS_WAIT_MS);
      const now = await brainApi("GET", "/mission/status", undefined, ctl.signal, start.to, { keep: true })
        .catch(function () { return null; });
      clearTimeout(limit);
      if (id && now && now.mission_id && now.mission_id !== id) return true;
    }
    let told = false;                // once: the limit, then the stop's own failure
    const failed = function (why) {
      if (told) return;
      told = true;
      showToast(t(moved ? "mission.robotMovedStopFailed" : "mission.lateStopFailed",
                  {why: why, stop: start.stopWords()}), "err");
    };
    let timer = null;
    const waited = new Promise(function (resolve) {
      timer = setTimeout(function () { failed("no answer"); resolve(false); }, LATE_STOP_WAIT_MS);
    });
    const sent = stopStartsSearch(start.to).then(
      function () {
        showToast(t(moved ? "mission.robotMoved" : start.robotStopped() ? "mission.stopped"
                    : "mission.searchStopped"), moved ? "warn" : "ok");
        return true;
      },
      function (e) { failed(e.message); return false; }
    ).finally(function () { clearTimeout(timer); });
    return Promise.race([sent, waited]);
  }

  // How long a Start waits for the autopilot's answer. Twice the longest model
  // load on record (31.1 s, 3.33), rounded up. The request is not ended: the
  // autopilot may still take it, and then the page must know.
  const START_ANSWER_MS = 65000;
  // True once `out` is answered as taken, false at the limit; a refusal throws.
  function answeredInTime(out) {
    let timer = null;
    const late = new Promise(function (resolve) {
      timer = setTimeout(function () { resolve(false); }, START_ANSWER_MS);
    });
    return Promise.race([out.then(function () { return true; }), late])
      .finally(function () { clearTimeout(timer); });
  }
  // The line under each Start (3.399.T: Home's too), the start it speaks of, and
  // its words as a function: they name what STOP reaches, so they are read again
  // when an address changes. `busy`: a start, or a walk, is under way there.
  const startLines = {
    record: { id: "guide-start-error", start: null,
              busy: function () { return state.guidanceStarting || state.guidanceRunning; } },
    home: { id: "brain-start-error", start: null, busy: function () { return brainStartStopBusy; } },
  };
  function writeStartLine(line, words, start) {
    document.getElementById(line.id).style.display = words ? "" : "none";
    line.start = start || null;
    line.words = words;
    drawStartLine(line, true);
  }
  // The one place a start's words go on their line, and where it is worked out
  // whether they tell the person that STOP on this page stops the robot: the
  // words for a search that may be running, on the robot of the tap. If so,
  // the STOP bar shows with them.
  function drawStartLine(line, written) {
    const was = line.text;
    line.text = line.words ? line.words() : "";
    document.getElementById(line.id).textContent = line.text;
    line.saysStop = !!line.start && line.text.indexOf(t("mission.stopHere")) >= 0;
    updateStopBar();
    // The bar takes the foot of the screen: the line is not left under it.
    const el = document.getElementById(line.id);
    // Not on a redraw in the same words (each connect attempt redraws): the
    // person may have scrolled away.
    if (line.saysStop && el.offsetParent && (written || line.text !== was)) {
      el.scrollIntoView({ block: "nearest" });
    }
  }
  // Does the line still say what `start` wrote there?
  function lineIsOf(line, start) {
    return !!start && line.start === start && document.getElementById(line.id).textContent === line.text;
  }
  function redrawStartLines() {
    [startLines.record, startLines.home].forEach(function (line) {
      if (lineIsOf(line, line.start)) drawStartLine(line);
    });
  }
  // 3.399.T: no answer, or none that is the autopilot's own. It may have taken
  // the start, so nothing here says that nothing started. A toast as well where
  // the line is not in sight, or alone where it is the next autopilot's.
  function sayStartLost(start, line) {
    const words = function () {
      return t(start.here() ? "mission.startNoAnswer" : "mission.startNoAnswerElsewhere",
               {stop: start.stopWords()});
    };
    // Record has one start at a time, so its line is always this one's.
    const free = start.here() || line !== startLines.home || !line.busy();
    if (free) writeStartLine(line, words, start);
    if (!free || !document.getElementById(line.id).offsetParent) showToast(words(), "err");
  }
  // The limit has passed: Start is given back. The late answer changes only the
  // line, unless a STOP or Close was tapped, or Drive via brain's robot is
  // another one by now (`walk`): then the search is stopped.
  function startNotAnswered(start, line, walk) {
    sayStartLost(start, line);
    const say = function (words) {
      // Another start's words, or a walk under way, are not this one's to change.
      if (!lineIsOf(line, start) || line.busy()) return;
      writeStartLine(line, words, start);          // a change of mode had hidden it (review)
    };
    start.out.then(async function () {
      const stop = (walk && walk.shut) || start.stopped();
      if (stop || (walk && start.robotMoved())) { if (await stopLateStart(start, !stop)) say(null); }
      else say(function () {
        return t(start.here() ? "mission.startTakenLate" : "mission.startedElsewhere", {stop: start.stopWords()});
      });
    }, function (e) {
      // Only an autopilot that answered can say that nothing started.
      if (!startLost(e)) {
        say(function () { return startRefusedWords(e) || t("mission.startFailed", {why: e.message}); });
      }
      if (walk) walk.onFailed();
    });
  }

  // 3.201: a find started elsewhere (the API) shows its target in the Home
  // field. Never over a person's words: not while the field has focus or was
  // edited since this page last started a mission, and not for a mission this
  // page started (the field may hold the sentence the target was read from).
  var brainTargetTyped = false, brainRunIsOurs = false;
  function showRunningTarget(status) {
    if (!status || !status.running) { brainRunIsOurs = false; return; }   // a later run is a new one
    if (status.job === "survey") return;
    const target = (status.target_object || "").trim();
    const box = document.getElementById("brain-target");
    if (!target || !box || brainTargetTyped || document.activeElement === box) return;
    if (brainRunIsOurs) return;
    if (box.value !== target) {
      box.value = target;
      box.dispatchEvent(new Event("input"));   // the readings follow the words
    }
  }

  function updateBrainControls() {
    // 3.399.T: the page shows that autopilot's search and its Stop, so the line is done.
    if (state.brainMissionRunning && startLines.home.start && startLines.home.start.here()) {
      writeStartLine(startLines.home, null);
    }
    // Record's too, but not under its own start or walk, nor over another error.
    const record = startLines.record;
    if (state.brainMissionRunning && lineIsOf(record, record.start) && record.start.here() && !record.busy()) {
      writeStartLine(record, null);
    }
    const btn = document.getElementById("btn-brain-mission");
    btn.disabled = !state.brainConnected && !stopStandsAt("home");   // and a find's reading: renderFindBox()
    const isStop = state.brainMissionRunning || stopStandsAt("home");      // 3.399.AA
    if (startWaiting && startWaitSays && !homeStopOut) drawStartWait(isStop);
    if (!brainStartStopBusy) homeShows(isStop ? "stop" : "start");
    if (btn.classList.contains("is-busy")) btn.dataset.idleHtml = isStop ? "Stop" : "Start";      // 3.399.AA: it keeps its words
    else btn.textContent = isStop ? "Stop" : "Start";
    // Start is the panel's primary action; Stop is a stop. The default grey
    // style made Start read as a label -- see index.html.
    btn.classList.toggle("primary", !isStop);
    btn.classList.toggle("danger", isStop);
    document.getElementById("brain-fault").disabled = state.brainMissionRunning;
    document.getElementById("brain-target").disabled = state.brainMissionRunning;
    document.getElementById("brain-policy").disabled = state.brainMissionRunning;
    document.getElementById("brain-job").disabled = state.brainMissionRunning;
    document.getElementById("brain-ask").disabled = state.brainMissionRunning;
    renderBrainJob();
    updateHouseButton();
    renderConnectHint();
    renderBrainPolicyHint();
    updateBrainPickersRow();
    renderMissionCard();
    updateStopBar();
    renderFindBox();
  }

  // ---------- 3.132 Stage 3: the STOP bar ----------
  // One tap stops everything from any tab, shown only while something
  // moves: a mission, Drive via brain, or anyone holding the robot by the
  // robot server's own /health (renderAuthority). It calls only the routes
  // a person's STOP already calls -- the robot's /stop first, as the
  // D-pad's STOP does (3.84's latch, arbitration and safety unchanged),
  // then the mission's own stop if one runs.
  function driveViaBrainMoving() {
    return !!(state.guidanceRunning && !state.guidancePaused && driveViaBrainActive());
  }
  function somethingMoves() {
    const held = !!(state.connected && state.lastAuthorityHealth
      && state.lastAuthorityHealth.authority_holder);
    return !!(state.brainMissionRunning || held || driveViaBrainMoving());
  }
  // A start's line that is up, still as its start wrote it, and says to tap STOP.
  function aLineSaysStop() {
    return [startLines.record, startLines.home].some(function (line) {
      return line.saysStop && lineIsOf(line, line.start)
        && document.getElementById(line.id).style.display !== "none";
    });
  }
  function updateStopBar() {
    const bar = document.getElementById("stop-bar");
    if (!bar) return;
    const on = somethingMoves() || aLineSaysStop() || !!standing;
    if (on && bar.hidden && !barClock.at(pageNow())) barUp = pageNow();      // 3.399.AA: not one that comes back
    if (!on && !bar.hidden) barGoes();
    bar.hidden = !on;
    document.body.classList.toggle("stop-bar-on", on);
  }
  // Both stops go out at once (review): the mission's must not wait behind
  // the robot's, whose reply is followed by a frame read, on a slow tunnel.
  // The button is given back after STOP_BAR_HOLD_MS whatever is still out,
  // so a hung request never leaves the person without it.
  const STOP_BAR_HOLD_MS = 4000;
  function stopEverything() {
    const unsent = stopsMeant - stopsHanded;
    const stops = [], autopilot = [];
    // 3.399.AA: "Tap STOP again" was said, so it is asked also once contact is lost.
    const mission = state.brainConnected && state.brainMissionRunning || stopStandsAt("home");
    const walk = driveViaBrainMoving(), last = !walk && stopStandsAt("record") ? standing.was : null;
    const search = mission || !!last || walk && state.guidanceViaBrain;    // the autopilot is asked too
    let tap = null;
    if (state.connected) {
      tap = stopTap();
      stops.push(manualAction("STOP", tap));
    } else {
      personStopped();          // F2: still cancels a Start that waits
      // 3.399.R (M97): the link marked down, which one failed connect does: the
      // Stop may still get through, and then it counts.
      tap = stopRobotToo(search);
      if (tap) stops.push(tap.over);
    }
    if (mission) {
      const told = stopBrainMission();
      stops.push(told);
      autopilot.push(told);
    }
    // Drive via brain's own loop: the same Stop as Record's button.
    if (walk) {
      const told = stopGuidance();
      if (told) autopilot.push(told);
    }
    else if (last) stops.push(autopilot[autopilot.push(last.ask()) - 1]);      // 3.399.AA: the last walk's Stop stands
    // 3.399.C: nothing this phone can ask.
    else if (!stops.length) showToast(t("stop.nothingReached"), "err");
    sayStop(tap, !autopilot.length ? null : Promise.all(autopilot).then(function (parts) {
      const failed = parts.filter(function (p) { return p.spoke; });
      return { spoke: failed.length ? failed.flatMap(function (p) { return p.spoke; }) : null,
               why: failed.length ? failed[0].why : "", stands: failed.length ? failed[0].stands : null,
               worked: parts.some(function (p) { return p.worked; }) };
    }));
    // 3.399.AB: off only once the Stops have gone: a fault before that leaves it on.
    if (stopsMeant - stopsHanded <= unsent) holdStopBar(stops);
    return "stop";
  }
  async function holdStopBar(stops) {
    const btn = document.getElementById("btn-stop-bar");
    btn.disabled = true;
    try {
      await Promise.race([
        Promise.allSettled(stops),
        new Promise(function (resolve) { setTimeout(resolve, STOP_BAR_HOLD_MS); }),
      ]);
    } finally {
      btn.disabled = false;
      updateStopBar();
    }
  }
  landOn("btn-stop-bar", stopEverything);
  clickOn("btn-stop-bar", stopEverything);
  document.getElementById("btn-tilt-clear").onclick = clearTilt;      // 3.247

  // The two policies that reach the cloud vision service. They differ in
  // how OFTEN they call it, not in whether they can -- so everything that
  // exists because a mission spends money (the pickers, the hint, the
  // model and wording sent at start) applies to both.
  function isCloudPolicy(policy) {
    return policy === "vision" || policy === "tiered";
  }

  // The vision policy spends money and its result is only interpretable if
  // you know which model and which wording produced it -- so say both, in
  // words, before the mission starts rather than leaving them to be inferred
  // from a log afterwards.
  //
  // The tiered policy needs the same sentence and one more: the local half
  // is where its cost story lives, and it is invisible from everything else
  // on this panel. Naming the detector here is also what makes swapping one
  // watchable (PLAN-onboard-perception.md 6.3) -- change the weights the
  // brain loads and this line changes with it.
  function renderBrainPolicyHint() {
    // 3.132: operator mode hides the picker, so a saved paid policy says so
    // beside Start (both reviewers: it ran with nothing on screen).
    const cost = document.getElementById("brain-cost-hint");
    if (cost) {
      const paid = state.brainJob !== "survey" && isCloudPolicy(state.brainPolicy);
      cost.style.display = paid ? "" : "none";
      if (paid) cost.textContent = t(state.brainPolicy === "vision" ? "cost.vision" : "cost.tiered");
    }
    const hint = document.getElementById("brain-policy-hint");
    if (!hint) return;
    if (state.brainJob === "survey" || !isCloudPolicy(state.brainPolicy)) {
      hint.style.display = "none";
      return;
    }
    hint.style.display = "";
    const asked = "Model: <b>" + escapeHtml(brainModelLabel()) + "</b>. "
      + "Wording: <b>" + escapeHtml(brainPromptLabel()) + "</b>.";
    if (state.brainPolicy === "vision") {
      hint.innerHTML = "Every step is a paid <code>/navigate</code> call. " + asked;
      return;
    }
    hint.innerHTML = tieredCostSentence() + " " + asked + tieredWarning();
  }

  function tieredCostSentence() {
    const tail = " A paid <code>/navigate</code> call goes out only on a "
      + "trigger (mission start, a candidate sighting, a cold search, or "
      + "staleness) and once at arrival to confirm the target.";
    // R1 / 1.12: against the simulator nothing runs a detector on a
    // raycaster render -- the simulator reports what its own geometry shows,
    // and the mission's Models line will read "sim ground truth". Saying
    // "yoloe + RN50" here would describe a mission this button does not
    // start.
    if (state.robotMode === "sim") {
      return "Against the simulator no model runs: the simulator reports what "
        + "its own geometry shows (<b>sim ground truth</b>), because a detector "
        + "on a rendered wall measures nothing." + tail;
    }
    const p = state.brainPerception;
    // Not connected yet: the brain is the only thing that knows which
    // models it would load, and guessing them here would be the
    // NavigateModelId trap in a new place -- a name on screen that no
    // process ever agreed to.
    const models = p
      ? "<b>" + escapeHtml(p.detector) + "</b> + <b>" + escapeHtml(p.clip) + "</b>"
      : "its detector and CLIP encoder (connect the brain to see which)";
    return "Perception runs in the brain process on every frame, free \u2014 "
      + models + "." + tail;
  }

  // `ultralytics` and `torch` are a deliberately optional install, so a
  // brain without them is a normal state rather than a broken one. The
  // mission does refuse with a usable message -- but reading it costs a
  // press of Start, and the panel already knows.
  function tieredWarning() {
    const p = state.brainPerception;
    if (!p || p.available !== false) return "";
    return " <span class=\"alert\">This brain has no perception models "
      + "installed, so a tiered mission will refuse to start. Run "
      + "<code>pip install -r requirements-perception.txt</code> where the "
      + "brain runs.</span>";
  }

  function updateBrainPickersRow() {
    const row = document.getElementById("brain-policy-pickers-row");
    if (row) row.style.display = state.brainJob !== "survey"
      && isCloudPolicy(state.brainPolicy) ? "" : "none";
  }

  // 3.70 S5: a survey has no target and runs explore only (MissionRunner
  // refuses anything else), so the find's target box, policy and drills
  // hide, and the hint says what a survey does and what it may spend.
  function renderBrainJob() {
    const survey = state.brainJob === "survey";
    document.getElementById("brain-target").style.display = survey ? "none" : "";
    document.getElementById("brain-policy-row").style.display = survey ? "none" : "";
    document.getElementById("brain-fault-row").style.display = survey ? "none" : "";
    renderBrainPolicyHint();   // both read the job: one redraw for all its controls
    updateBrainPickersRow();
    updateBrainAskRow();
    const hint = document.getElementById("brain-job-hint");
    hint.style.display = survey ? "" : "none";
    if (!survey) return;
    probeSurvey();                     // 3.399.B
    if (state.surveyCannot) {
      // Standard mode's card says it; Engineer mode reads why here.
      hint.style.display = engineerMode() ? "" : "none";
      hint.innerHTML = t("hint.noSurvey");
      return;
    }
    const cap = state.brainLabelCap ? "at most <b>" + state.brainLabelCap + "</b> a survey"
      : state.brainLabelCap === null ? "with no cap set on this brain"
      : "up to the brain's own cap";
    // innerHTML: Engineer mode's wording carries <code> and the cap's <b>;
    // every part is this page's own text or a number.
    hint.innerHTML = t("hint.survey", {cap: cap});
  }

  document.getElementById("brain-target").addEventListener("input", function (ev) {
    if (ev.isTrusted !== false) brainTargetTyped = true;   // 3.201: a person's words
    // Read only with a brain to ask; connecting reads the box (review).
    if (state.brainConnected && findJob()) findReader.edit(this.value);
  });
  document.getElementById("btn-find-drop-room").onclick = function () {
    findReader.dropRoom();
  };
  document.getElementById("brain-target").addEventListener("input", function () {
    if (lastSeen.reading.status !== "idle") lastSeen.clear();   // an answer was for other words
    else renderLastSeen();
  });
  document.getElementById("btn-last-seen").onclick = function () {
    const name = lastSeenName();
    if (name && state.brainConnected && findJob()) {
      lastSeenDrawn.brain = state.brainUrl;
      lastSeen.ask(name);
    }
  };
  document.getElementById("btn-last-seen-go").onclick = goCheck;

  document.getElementById("brain-job").addEventListener("change", function () {
    state.brainJob = state.brainJobChosen = this.value;
    // Read again: the saved map's names may have changed meanwhile (Thermos).
    if (findJob() && state.brainConnected) findReader.refresh(document.getElementById("brain-target").value);
    updateBrainControls();
  });

  // The two pickers live on the Record tab, next to Robot view -- the flow
  // they were built for. The vision policy is their second consumer, and a
  // control the operator cannot find is the same as no control, so this jumps
  // there rather than duplicating the selects in a second tab where the two
  // copies could disagree about what is selected.
  // 3.399.B: the card's one fix, where Settings can mend what stops Start.
  document.getElementById("btn-card-fix").onclick = function () { switchTab("settings"); };

  document.getElementById("btn-brain-pickers").onclick = function () {
    switchTab("record");
    const row = document.getElementById("navigate-model-row");
    if (row && row.scrollIntoView) row.scrollIntoView({ block: "center" });
  };

  async function startBrainMission() {
    // One brain at a time. Two loops driving one robot is the exact
    // failure the brain service exists to prevent, and the twin should not
    // be the thing that creates it.
    // There used to be two local loops to stop here -- a JS frontier
    // explorer and a JS vision autopilot, both driving the robot from this
    // tab. Both are gone (`PLAN-ros-alignment.md`): R4 puts `twist_mux`
    // between any driver and the wheels and allows exactly one writer, and
    // a brain that dies with a browser tab was never going to be it. The
    // server's own 409 and M4's authority order are what enforce it now.
    const typed = document.getElementById("brain-target").value.trim();
    const survey = state.brainJob === "survey";
    // 3.176.C: exactly what the line under the box showed at this tap; none
    // (an edit not yet read, no target) and Start was off: a race, start nothing.
    const fields = survey ? null : findFields();
    if (!survey && !fields) { updateBrainControls(); return; }
    findStarting = true;
    const turn = brainTurn;      // 3.399.P
    try { await startBrainMissionWith(survey, typed, fields); } finally {
      if (turn === brainTurn) findStarting = false;
      renderFindBox();
    }
  }

  // 3.364: the policy a Find starts under. The default is explore; a phone
  // that never picked one falls back to the rule-based search only when the
  // robot server itself answers 501 on GET /world/goal (its "this world
  // takes no goals"). Anything else -- a 404 from a tunnel or a prefix, a
  // ROS hiccup's 503, no answer within FIND_PROBE_MS, no robot connected --
  // sends explore and leaves the decision to the brain.
  const FIND_PROBE_MS = 2000;
  async function findPolicy() {
    if (state.brainPolicy !== "explore" || state.brainPolicyChosen || !state.serverUrl) {
      return state.brainPolicy;
    }
    const ctl = new AbortController();
    const timer = setTimeout(function () { ctl.abort(); }, FIND_PROBE_MS);
    try {
      // 3.399.AE: its 2 s are not for waiting behind this page's slow reads.
      const res = await net.send(state.serverUrl + "/world/goal",
                              { headers: authHeaders(), signal: ctl.signal }, { beside: true });
      return res.status === 501 ? "frontier" : "explore";     // said at the start's toast
    } catch (e) {
      return "explore";
    } finally {
      clearTimeout(timer);
    }
  }

  // Start's, and "Where did you last see it?"'s Go check. No await may come
  // before startTap(): it holds what this tap knew (3.399.R).
  async function startBrainMissionWith(survey, typed, fields) {
    const tap = startTap();
    const target = survey ? null : fields.target_object;
    // A survey sends no drill: its picker is hidden, and may still hold one.
    // 3.132: drills are Engineer mode's; a person's Start is never one (review).
    const fault = survey || !engineerMode() ? "none" : document.getElementById("brain-fault").value;
    const btn = document.getElementById("btn-brain-mission");
    const turn = brainTurn;      // 3.399.M: the autopilot this tap was for
    writeStartLine(startLines.home, null);
    brainStartStopBusy = true;
    let waited;
    try {
      // 3.132 F2: a person's claim on the robot (this page's D-pad press,
      // or a map goal still driving) outranks the brain (M4), so a Start
      // right after driving into place used to end at once, "D-pad took
      // over". Wait the claim out, saying so; a STOP or a second tap
      // meanwhile cancels the Start, and a claim that outlasts the wait
      // starts nothing.
      waited = await waitForPersonHold(btn, tap);
    } finally {
      if (turn === brainTurn && !homeStopOut) brainStartStopBusy = false;
    }
    if (waited !== "free") {
      freeHomeButton(turn);
      const why = waited === "held" ? "mission.stillHeld"
        : waited === "unheard" ? "mission.stopNotHeard" : "mission.startCancelled";
      showToast(t(why), waited === "unheard" ? "err" : "info");
      return;
    }
    // The thing, not the sentence: the Guide's boxes share this history and
    // do not read sentences (review).
    if (!survey) saveTargetToHistory(target);
    homeShows("starting");
    setButtonBusy(btn, true, "Starting\u2026");
    brainStartStopBusy = true;
    const stops = state.personStops;
    const policy = survey ? "explore" : await findPolicy();
    const off = function () { return state.personStops !== stops || turn !== brainTurn; };
    if (!off() && await autopilotTooOld(brainNow()) && !off()) {       // 3.399.R
      freeHomeButton(turn);
      showToast(t("mission.autopilotOld"), "err");
      return;
    }
    if (off()) {
      // A STOP while the robot was asked: the start is canceled (F2's rule).
      // 3.399.M: so is one whose autopilot this page has turned from since the
      // tap. No await may come between this check and the POST.
      freeHomeButton(turn);
      showToast(t("mission.startCancelled"), "info");
      return;
    }
    const body = survey ? { job: "survey", policy: "explore" }
      : Object.assign({}, fields, { fault: fault, policy: policy });
    if (policy !== state.brainPolicy) delete body.room_hint;   // the rule-based search reads none
    // 3.88 A: sent only when switched on, and only for explore's search.
    if (state.brainAsk && engineerMode() && (survey || policy === "explore")) body.explore_ask = true;
    // Sent only on the policy that reads them, and only when actually
    // picked: an absent field means "whatever the brain, and then the vision
    // service, defaults to". Sending null instead would be the same value
    // with a worse story about where it came from.
    if (!survey && isCloudPolicy(policy)) {
      if (state.navigateModelId) body.model_id = state.navigateModelId;
      if (state.navigatePromptVariant) body.prompt_variant = state.navigatePromptVariant;
    }
    let start = null;
    try {
      brainRunIsOurs = true;       // 3.201: before the POST, so a poll in flight cannot rewrite the field
      // 3.399.D: this mission's refusals count from here; `after` is the mission
      // before it (null: one with no id), undefined when no status was seen.
      state.preStartRefusals = state.refusalTotal == null ? null : { total: state.refusalTotal,
        after: state.lastBrainStatus ? state.lastBrainStatus.mission_id || null : undefined };
      start = postStart(body, tap);
      if (!await answeredInTime(start.out)) {      // 3.399.T: Start is given back below
        if (turn === brainTurn) {        // as after a refusal: a search shown from here on is any phone's
          brainRunIsOurs = false;
          state.preStartRefusals = null;
        }
        startNotAnswered(start, startLines.home);
        return;
      }
      if (start.stopped()) {
        // 3.399.Q: a STOP since the POST. The search is not shown as running.
        if (turn === brainTurn) {
          brainRunIsOurs = false;
          state.preStartRefusals = null;
          homeShows("stop");
          setButtonBusy(btn, true, "Stopping\u2026");
        }
        await stopLateStart(start);
        return;
      }
      if (turn !== brainTurn) {
        // 3.399.L: the page has turned to another autopilot since. This search
        // is the last one's, as one already running at the change is; said,
        // because the robot may now move with this page watching elsewhere.
        // 3.399.P (review): turned back since, its status says what runs.
        const back = start.here();
        showToast(t(back ? "mission.started" : "mission.startedElsewhere", {stop: start.stopWords()}), back ? "ok" : "warn");
        if (back && state.brainConnected) {
          startBrainPolling();
          brainLastLook = true;          // it may be over already: then the poll ends (Thermos)
        }
        return;
      }
      reportToken++;      // 3.70: an older ending's report draws nothing. 3.399.M: a refused start leaves it
      resetSightings();   // 3.76: only once the brain took it; a refused start leaves the watched one's
      state.lastRunStatus = null;      // 3.399.C (review): the last search's words are not this one's
      setSearchEnded(false);           // 3.399.E (review 3): not the old result until the first status
      state.brainMissionRunning = true;
      state.brainTarget = survey ? null : target.toLowerCase();
      brainTargetTyped = false;        // 3.201: the next API find may show itself
      brainRunIsOurs = true;
      state.brainLogSignature = "";
      const drill = fault !== "none";
      const fellBack = !survey && policy !== state.brainPolicy;      // 3.364
      const key = survey ? "mission.surveyStarted" : drill ? "mission.drillStarted"
        : fellBack ? "mission.noGoalsFallback" : "mission.started";
      showToast(t(key, {fault: fault}), drill || fellBack ? "info" : "ok");
      startBrainPolling();
    } catch (e) {
      if (turn === brainTurn) {          // 3.399.P: else letGoOfBrain() has, and a later Start may own both
        brainRunIsOurs = false;          // 3.201: nothing of ours is running
        state.preStartRefusals = null;   // 3.399.D
      }
      if (start && startLost(e)) sayStartLost(start, startLines.home);
      else showToast(startRefusedWords(e) || t("mission.startFailed", {why: e.message}), "err");
    } finally {
      if (start && brainStartOut === start.out) brainStartOut = null;
      freeHomeButton(turn);
    }
  }

  // 3.132 F2: how long this page's D-pad keeps the robot after its last
  // press -- the robot server's watchdog lapse (`/health`
  // watchdog_timeout_s), plus 0.5 s for the clocks and the poll.
  const DPAD_LAPSE_SLACK_MS = 500;
  function dpadLapseLeftMs() {
    if (state.dpadInFlight > 0) return Infinity;
    if (!state.dpadDoneAt) return 0;
    const lapse = (state.watchdogTimeoutS || 1) * 1000 + DPAD_LAPSE_SLACK_MS;
    return Math.max(0, lapse - (performance.now() - state.dpadDoneAt));
  }
  // The robot server's own word on who holds it, read fresh: a person's map
  // goal holds it for as long as it drives, which no press here counts.
  // Null when it cannot say (no robot, an old server, no answer).
  const AUTONOMY_HOLDERS = ["brain", "ros", DRIVER_LOCAL_BRAIN];
  async function personHolder() {
    if (!state.connected) return null;
    try {
      const health = await apiGet("/health");
      if (typeof health.watchdog_timeout_s === "number" && health.watchdog_timeout_s > 0) {
        state.watchdogTimeoutS = health.watchdog_timeout_s;
      }
      const holder = health.authority_holder;
      return holder && AUTONOMY_HOLDERS.indexOf(holder) === -1 ? holder : null;
    } catch (e) { return null; }
  }
  // A press whose reply never comes (the robot calls have no timeout), or a
  // map goal that drives on, must not hold Start for ever: past this the
  // Start is given up, and the person told why.
  const HOLD_WAIT_MAX_MS = 10000;
  const HOLD_POLL_MS = 300;
  // A tap on the button while it waits cancels, as STOP does.
  // `var`: renderFindBox() reads startWaiting and may run before this line.
  // `startWaitSays`: the key of its words, once it has any. `endStartWait`: ends it.
  var startWaiting = false, startWaitCancelled = false, startWaitSays = null, endStartWait = null;
  // 3.399.AC: a status can bring another phone's search under "Waiting...". The
  // button is a Stop then, and says so; "Waiting..." again if that search ends first.
  function drawStartWait(isStop, anew) {
    const btn = document.getElementById("btn-brain-mission");
    if (!anew && btn.classList.contains("is-waiting") === !isStop) return;
    homeShows(isStop ? "stop" : "waiting");
    setButtonBusy(btn, !isStop, t(startWaitSays));
    btn.classList.toggle("is-waiting", !isStop);       // 3.399.B: busy, but its tap cancels
  }
  // "free" once no person holds the robot (at once if none does),
  // "cancelled" on a STOP, a second tap or another autopilot's address
  // (3.399.M), "held" if the claim outlasts the wait. 3.399.R: "unheard" if a
  // Stop this page sent before `tap` has no answer in time. Asked first, for a
  // robot that hangs answers /health no sooner.
  async function waitForPersonHold(btn, tap) {
    // A tap on the button cancels, so it says what it waits for (review).
    const waits = function (key) {
      startWaitSays = key;
      drawStartWait(state.brainMissionRunning || stopStandsAt("home"), true);
    };
    const stops = state.personStops, turn = brainTurn, until = performance.now() + HOLD_WAIT_MAX_MS;
    const off = function () { return state.personStops !== stops || startWaitCancelled || turn !== brainTurn; };
    startWaiting = true;
    startWaitCancelled = false;
    startWaitSays = null;
    // 3.399.AC: a cancel ends it at once, not when the robot answers.
    let mine;
    const ended = new Promise(function (resolve) { endStartWait = mine = resolve; });
    let said = false;
    try {
      const heard = await ownStopsAnswered(tap, off, function () { waits("mission.waitStop"); });
      if (off()) return "cancelled";
      if (!heard) return "unheard";
      for (;;) {
        const held = dpadLapseLeftMs() > 0 || (await Promise.race([personHolder(), ended])) !== null;
        if (off()) return "cancelled";
        if (!held) return "free";
        if (performance.now() >= until) return "held";
        if (!said) {
          waits("mission.waitDpad");
          said = true;
        }
        await Promise.race([new Promise(function (r) { setTimeout(r, HOLD_POLL_MS); }), ended]);
        if (off()) return "cancelled";
      }
    } finally {
      if (endStartWait === mine) endStartWait = null;
      if (turn === brainTurn) {        // 3.399.P: else letGoOfBrain() has
        startWaiting = false;
        btn.classList.remove("is-waiting");
      }
    }
  }

  // 3.399.AA: a Stop that stands, tapped again with contact lost. Only asked: the
  // page goes on trying to reconnect, and the next status says how the search is. One
  // that arrives late may end a search started since: a Stop is never dropped.
  function stopLostSearch(it) {
    return stopStartsSearch(brainNow()).then(function () {
      if (it.turn === brainTurn) stopWasTaken(it.n, it.url);
      return { worked: true };
    }, function (e) {
      return { spoke: [showToast(t("mission.stopFailed", {why: whyOf(e)}), "err")], why: whyOf(e),
               stands: it.turn === brainTurn ? stopNotTaken(it) : null };
    });
  }
  // Resolves as sayStop()'s `autopilot`.
  async function stopBrainMission() {
    const btn = document.getElementById("btn-brain-mission");
    stopsMeant++;
    personStopped();                 // 3.399.Q: a start still out is stopped too
    const it = { where: "home", was: homeWas, url: state.brainUrl, n: ++stopsSent, turn: brainTurn };      // 3.399.AA
    if (!state.brainConnected) return stopLostSearch(it);
    homeShows("stop");
    setButtonBusy(btn, true, "Stopping\u2026");
    // 3.76: the poll is paused while the Stop is in flight (one that landed
    // during the brain's report wait toasted the same ending a second time)
    // and resumed if the Stop fails: the mission is still running, and a
    // failed Stop used to stop the page watching it.
    stopBrainPolling();
    brainStartStopBusy = true;       // F1: the liveness ping keeps off
    // 3.399.L: its answer is said, and changes nothing once the page has turned
    // to another autopilot, also when it has turned back (3.399.P, review).
    const turn = brainTurn;
    homeStopOut = true;
    try {
      const res = await brainApi("POST", "/mission/stop");
      if (turn === brainTurn) {
        state.brainMissionRunning = false;
        stopWasTaken(it.n, it.url);
      }
      if (turn === brainTurn && res.status) {
        renderBrainStatus(res.status);
        fetchReportOnce(res.status);   // 3.76: a report later than the Stop's 2 s wait
      }
      return { worked: true };
    } catch (e) {
      const own = showToast(t("mission.stopFailed", {why: whyOf(e)}), "err");
      if (turn === brainTurn && state.brainConnected) {
        startBrainPolling();
        brainLastLook = !state.brainMissionRunning;      // 3.399.AA: over already, then the poll ends
      }
      return { spoke: [own], why: whyOf(e), stands: turn === brainTurn ? stopNotTaken(it) : null };
    } finally {
      if (turn === brainTurn) homeStopOut = false;
      freeHomeButton(turn);
    }
  }

  // Home's button as a Stop, or as the cancel of a start that waits. A search that
  // runs comes first (3.399.AC): its Stop cancels that start too.
  function homeStop() {
    // homeIs: also "Stopping...", for a key: no finger reaches a busy button.
    if (state.brainMissionRunning || stopStandsAt("home") || homeIs === "stop") {
      homeWas.stop();                          // 3.399.R
      return "stop";
    }
    if (!startWaiting) return null;
    startWaitCancelled = true;
    if (endStartWait) endStartWait();
    return "cancel";
  }
  landOn("btn-brain-mission", homeStop, function () { return homeWas; });
  clickOn("btn-brain-mission", function (press) {
    if (!homeStop() && !takenAsStop(press)) startBrainMission();
  });

  document.getElementById("brain-policy").addEventListener("change", function () {
    state.brainPolicy = this.value;
    state.brainPolicyChosen = true;
    prefSet(PREF.brainPolicy, this.value);
    renderFindBox();   // 3.176.C: whether the room is sent depends on it
    // The model and wording pickers live on the Guide tab and were
    // previously shown only for Robot view. This is their second consumer.
    updateModelPickerRow();
    renderBrainPolicyHint();
    updateBrainPickersRow();
    updateBrainAskRow();
  });

  document.getElementById("brain-ask").addEventListener("change", function () {
    state.brainAsk = this.checked;
  });

  // 3.88 A: the switch shows for the missions whose search is explore's.
  function updateBrainAskRow() {
    const row = document.getElementById("brain-ask-row");
    if (row) row.style.display = state.brainJob === "survey"
      || state.brainPolicy === "explore" ? "" : "none";
  }

  // `silent`: the page's own attempt (no toast, quieter words). `quiet`:
  // connectAll()'s, which says how both went in one toast. `retry`: the
  // liveness loop's, to where the last attempt went. A later attempt takes
  // over from one still waiting (3.398).
  let brainConnectGen = 0;
  async function connectBrain(opts) {
    const silent = !!(opts && opts.silent);
    const toasts = !silent && !(opts && opts.quiet);
    const retry = !!(opts && opts.retry);
    if (!retry) {
      tidyAddress("brain");
      dropMovedCode("brain");
    }
    const url = retry ? state.brainUrl : addressOf("brain");
    const statusEl = document.getElementById("brain-connection-status");
    const btn = document.getElementById("btn-brain-connect");
    if (!url) {
      if (!silent) setVoicedConnStatus(statusEl, function () {
        setConnStatus(statusEl, "err", t("robot.noAddress"), t("brain.noAddressDetail"));
      });
      return;
    }
    const gen = ++brainConnectGen;
    let wasPolling = false;
    if (url !== state.brainUrl) {
      wasPolling = !!state.brainPollTimerId;
      letGoOfBrain();                  // 3.399.L
      // 3.399.C (review): another autopilot's search is not the last one's;
      // its status says whether it runs one.
      state.brainMissionRunning = false;
      state.lastRunStatus = null;
      setSearchEnded(false);           // 3.399.E (review)
      updateBrainControls();           // 3.399.P: the button is live, so it says what its tap does
      forgetClocks();                  // 3.399.AA: the last one's STOP bar has just gone
    }
    if (url !== state.brainUrl) state.brainKnowsMark = false;      // 3.399.R: until it says so
    state.brainUrl = url;
    redrawStartLines();                // 3.399.T
    if (!retry) {
      state.brainSecret = codeOf("brain");
      codeHome.brain = url;
    }
    state.brainRefused = false;
    readingPoller.clear();      // 3.275: nothing of the last brain's is shown
    state.brainConnecting = true;
    setButtonBusy(btn, true, "Connecting\u2026");
    if (!silent) setConnStatus(statusEl, "busy", "Connecting\u2026", url);
    try {
      const health = await brainApi("GET", "/health");
      if (gen !== brainConnectGen) return;
      // /health is open, so it answers a wrong code too, and every mission
      // call would then fail quietly. This route needs the code (3.398).
      try { await brainApi("GET", "/mission/status"); }
      catch (e) { if (e.status === 401) throw e; }
      if (gen !== brainConnectGen) return;
      state.brainConnected = true;
      state.brainSawIdle = false;       // 3.399.D: its first status says whether it idles
      if (findJob()) findReader.refresh(document.getElementById("brain-target").value);
      loadSchedules(true);      // 3.163.B
      // null means "this brain pins nothing, so the vision service's own
      // default applies" -- resolved for display in brainModelLabel().
      state.brainNavigateModelId = health.navigate_model_id || null;
      state.brainKnowsMark = health.stop_mark === true;      // 3.399.R
      state.brainNavigatePromptVariant = health.navigate_prompt_variant || null;
      // 3.70 S5: null is "no cap"; undefined, a brain too old to say.
      // Only a positive number is a cap: it is drawn into the hint's markup.
      const cap = health.room_label_max_calls;
      state.brainLabelCap = cap === null ? null
        : (typeof cap === "number" && cap > 0) ? Math.floor(cap) : undefined;
      // Phase P2. A brain older than this simply omits the field, and the
      // absence has to stay "not known" rather than becoming "not
      // available" -- the stacks are redeployed one at a time, and greying
      // out a policy that would actually have worked is the same class of
      // wrong as offering one that will 400.
      state.brainPerception = ("perception_available" in health) ? {
        available: !!health.perception_available,
        detector: health.perception_detector || "unnamed detector",
        clip: health.perception_clip_model || "unnamed encoder",
      } : null;
      prefSet(PREF.brainUrl, url);
      setVoicedConnStatus(statusEl, function () {
        setConnStatus(statusEl, "ok", t(health.drills_allowed ? "brain.connectedLabel" : "brain.connectedNoDrills"),
          t("brain.connectedDetail", {url: url, robot: health.robot_url}));
      });
      if (toasts) showToast(t("brain.connected"), "ok");
      correctNoBrainToast();
      if (state.brainLost) {
        state.brainLost = false;
        showToast(t("brain.back"), "ok");
      }
      updateBrainControls();
      renderRecordStatus();
      renderDriveViaBrainStatus();
      // A mission may already be running -- started from another device, or
      // before this page was even opened. Pick it up rather than showing
      // "idle" over a robot that is moving.
      await pollBrainOnce();
      if (state.brainMissionRunning) startBrainPolling();
    } catch (e) {
      if (gen !== brainConnectGen) return;
      // 3.76: the poll stops with the connection, and the liveness loop's
      // reconnect should say it is back.
      if (wasPolling || state.brainPollTimerId) { stopBrainPolling(); state.brainLost = true; }
      state.brainConnected = false;
      state.brainPerception = null;
      renderResultLine();               // 3.399.D
      const said = e.message && e.message !== "HTTP " + e.status ? " (" + e.message + ")" : "";
      if (e.status === 401) {
        state.brainRefused = true;       // no use asking again until a person changes it
        correctNoBrainToast();
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", t(state.brainSecret ? "code.wrongLabel" : "code.neededLabel"),
            t("brain.codeDetail", {url: url}));
        });
        if (toasts) showToast(t("brain.codeRefused"), "err");
      } else if (e.status === 404 || e.status === 405) {
        // 3.64 D7r: no /health here -- most often a wrong tunnel prefix or
        // path in the URL -- so "is it running?" points the wrong way.
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", "Not connected",
            t("brain.notThereDetail", {url: url, status: e.status, said: said}));
        });
        if (toasts) showToast(t("brain.notThere"), "err");
      } else if (!brainGone(e)) {
        // Something answered, and which thing cannot be told from here: the
        // brain itself, or a proxy or tunnel in front of it (two review
        // rounds tried to guess). Say what came back and where to look.
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", "Not connected",
            t("brain.errorDetail", {url: url, status: e.status, said: said}));
        });
        if (toasts) showToast(t("brain.addressError"), "err");
      } else {
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", "Not connected", silent
            ? t("brain.unreachableQuiet", {url: url})
            : t("brain.unreachableDetail", {url: url, why: e.message}));
        });
        if (toasts) showToast(t("brain.unreachable"), "err");
      }
    } finally {
      if (gen === brainConnectGen) {
        state.brainConnecting = false;
        setButtonBusy(btn, false);
        updateBrainControls();
      }
    }
  }

  document.getElementById("btn-brain-connect").onclick = function () {
    tidyAddress("brain");
    dropMovedCode("brain");
    if (addressOf("robot")) followRobot(addressOf("robot"));
    connectBrain();
  };

  // ---------- the cloud endpoint's own connection check ----------
  //
  // The brain has had one of these since B4 and the vision service never
  // did, which meant the single most common misconfiguration in this
  // project produced no diagnosis at all: **the vision service publishes no
  // CORS headers.** It has never needed them -- the deployed twin is served
  // from the same CloudFront distribution it calls, so every vision request
  // is same-origin. Serve the page from anywhere else (an ngrok tunnel, a
  // local uvicorn, a second deployment) and the browser preflights, the
  // service answers OPTIONS with a 404, and the only thing the operator
  // sees is "Load failed" on the Robot view camera -- with five URL fields
  // on this page and no indication which one is wrong.
  //
  // So this check does two things in order, and the second is the one worth
  // having: reach /health, and separately compare origins. A cross-origin
  // vision URL is reported as the fault it is even when the service itself
  // is perfectly healthy, because it IS healthy -- curl proves it, and the
  // browser still cannot use it.
  function sameOrigin(url) {
    try {
      return new URL(url, window.location.href).origin === window.location.origin;
    } catch (e) {
      return false;
    }
  }

  // 3.398: on a page the robot serves, no vision address is this page's own,
  // and the deployed service answers a browser only from its own origin. So
  // nothing is guessed or asked for there; a saved address (the tunnel's
  // /vision) still works.
  function robotServesThisPage() {
    return !!document.querySelector('meta[name="picar-robot-origin"]');
  }
  function noVisionHere() { return robotServesThisPage() && !addressOf("vision"); }
  function renderVisionNote() {
    const el = document.getElementById("vision-cloud-note");
    el.hidden = !noVisionHere();
    el.textContent = t("vision.cloudOnly");
  }

  // Any server here answers /health with a 200. The vision service's carries
  // `env_label` and nothing of the others' (3.398): the robot's has it beside
  // `mode`, the walks service's beside `recording_dir`, and the brain has none.
  function isVisionHealth(body) {
    return !!body && typeof body.env_label === "string"
      && !["mode", "robot_url", "recording_dir", "identity"].some(function (k) { return k in body; });
  }

  // What the vision service last answered, and at which address (`ok`: null
  // while asking). Record's header reads it; opening the tab asks again.
  const visionCheck = { url: "", ok: null, gen: 0 };
  const VISION_ANSWER_MS = 8000;       // a hung request must not read "Checking" for ever
  async function checkVision(opts) {
    const silent = !!(opts && opts.silent);
    tidyAddress("vision");
    dropMovedCode("vision");
    const url = addressOf("vision");
    const statusEl = document.getElementById("vision-connection-status");
    const btn = document.getElementById("btn-vision-connect");
    if (!url) {
      if (!silent) setVoicedConnStatus(statusEl, function () {
        if (noVisionHere()) setConnStatus(statusEl, "idle", t("vision.notHereLabel"), t("vision.cloudOnly"));
        else setConnStatus(statusEl, "err", t("robot.noAddress"), t("vision.noAddressDetail"));
      });
      return;
    }
    const cross = !sameOrigin(url);
    const gen = ++visionCheck.gen;
    if (visionCheck.url !== url) { visionCheck.url = url; visionCheck.ok = null; }
    let ok = false;
    setButtonBusy(btn, true, "Checking\u2026");
    const ctl = new AbortController();
    let late = false;
    const timer = setTimeout(function () { late = true; ctl.abort(); }, VISION_ANSWER_MS);
    try {
      // /health is deliberately unauthenticated on this service (the ALB
      // health check cannot send custom headers), so it needs no secret and
      // triggers no preflight -- which is exactly why it can still answer
      // when the calls that DO carry x-app-secret are being blocked.
      // tunnelHeaders only adds a header for ngrok hostnames, so a normal
      // vision URL still sends none -- which keeps /health free of the
      // preflight that a custom header would otherwise force, and is the
      // whole reason this probe can answer when the real calls cannot.
      const res = await fetch(url + "/health", { headers: tunnelHeaders(url, {}), signal: ctl.signal });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const body = await res.json().catch(function (e) {
        if (late) throw e;
        return {};
      });
      if (gen !== visionCheck.gen) return;         // another address was asked since
      ok = isVisionHealth(body) && !cross;
      if (!isVisionHealth(body)) {
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", t("vision.notItLabel"), t("vision.notItDetail", {url: url}));
        });
        if (!silent) showToast(t("vision.notIt"), "err");
      } else if (cross) {
        // Healthy and unusable. The distinction matters: retrying, changing
        // the secret, or restarting the service all do nothing here.
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "err", "Reachable, but blocked by the browser",
            t("vision.blockedDetail", {url: url, status: body.status || "ok", origin: window.location.origin}));
        });
        if (!silent) showToast(t("vision.mustServe"), "err");
      } else {
        setVoicedConnStatus(statusEl, function () {
          setConnStatus(statusEl, "ok", "Connected", t("vision.okDetail", {url: url}));
        });
        if (!silent) showToast(t("vision.ok"), "ok");
      }
    } catch (e) {
      if (gen !== visionCheck.gen) return;
      setVoicedConnStatus(statusEl, function () {
        setConnStatus(statusEl, "err", "Not reachable",
          t("vision.unreachableDetail", {url: url, why: late ? t("vision.noAnswer", {s: VISION_ANSWER_MS / 1000}) : e.message,
                                         cross: cross ? t("vision.crossNote") : ""}));
      });
      if (!silent) showToast(t("vision.unreachable"), "err");
    } finally {
      clearTimeout(timer);
      if (gen === visionCheck.gen) {
        visionCheck.ok = ok;
        setButtonBusy(btn, false);
        renderHeaderConnStatus();
      }
    }
  }

  document.getElementById("btn-vision-connect").onclick = function () { checkVision(); };

  // ---------- recording a Robot-view walk, for replay (phase S2b) ----------
  //
  // Robot view discards every frame the moment its /navigate answer is
  // rendered. That throws away the only real-pixel material this project
  // has: a walk through an actual house, in order, with the service's live
  // answer for each frame. Kept, the same walk can be replayed through the
  // Python agent (sim/replay_robot.py) as often as you like -- which is how
  // a prompt gets iterated on without re-walking the house for every change.
  //
  // Frames go to the brain service rather than downloading: 60 download
  // prompts on a phone is not a workflow, and the brain is the process that
  // wants the material. Recording is off unless the brain is connected and
  // has it enabled (brain.allow_recording).

  const WALK_NAME_MAX = 64;
  function newWalkName() {
    const d = new Date();
    const pad = function (n) { return String(n).padStart(2, "0"); };
    let target = (state.guidanceTarget || "walk").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24) || "walk";
    // 3.76 F6: "metrics-" names a day of mission metrics in the same store,
    // and the brain refuses a walk named like one.
    if (/^metrics/.test(target)) target = "walk-" + target;
    // The model rides along inside walk.jsonl's own entries regardless (see
    // vision_core.describe_image_bytes_navigate's model_id field), but
    // putting a short tag in the name too means the admin viewer's plain
    // walk list -- names only, no entries loaded -- is enough to tell which
    // walks used which model without opening each one.
    const modelTag = state.navigateModelId
      ? "-" + state.navigateModelId
          .replace(/^(us|global)\./, "")   // region prefix
          .split(".").pop()                // provider prefix (e.g. "amazon.", "anthropic.")
          .replace(/^claude-/, "")
          .replace(/-\d{8}.*$/, "")         // trailing release date + version suffix
          .replace(/-v\d.*$/, "")           // bare version suffix (no date), e.g. nova-lite-v1:0
          .slice(0, 20)
      : "";
    // The prompt too. It rides along inside walk.jsonl the same way the model
    // does, but telling five walks apart in the console meant opening each
    // one to read prompt_variant out of its frames -- which is exactly the
    // job the model tag was added to avoid. "default" is left off, so a name
    // only grows when there is something to distinguish.
    const promptTag = (state.navigatePromptVariant && state.navigatePromptVariant !== "default")
      ? "-" + state.navigatePromptVariant.replace(/[^a-z0-9]+/gi, "-").slice(0, 20)
      : "";
    const stamp = "-" + d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) +
      "-" + pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds());
    // 3.76: the brain takes at most 64 characters (WALK_NAME in
    // control/recording_routes.py) and refuses every frame of a longer
    // name; the parts above can add to 82. The timestamp is kept whole.
    const head = (target + modelTag + promptTag).slice(0, WALK_NAME_MAX - stamp.length)
      .replace(/-+$/, "");
    return head + stamp;
  }

  function recordingActive() {
    return state.recordWalk && state.brainConnected && state.guidanceMode === "robot";
  }

  // Phase T3 of PLAN-teleop-robot.md: Robot view pushes frames into a real
  // MissionRunner mission instead of calling /navigate itself. Same gating
  // shape as recordingActive() -- both need a brain and Robot view.
  //
  // **They used to be mutually exclusive, and that was removed 2026-09-08.**
  // The reason given was "recording saves a /navigate reply per frame, which
  // driving via brain never produces", which was true when T3 shipped and
  // stopped being true at T4: missionStatusToRobotResult() returns the whole
  // mission status under `_missionStatus`, carrying the action, the model's
  // reasoning, the perception tri-state, the tier counters and (since P2)
  // 1.11a's corroboration verdict. That is strictly MORE than a /navigate
  // reply, not less.
  //
  // Left alone, the exclusion had become exactly backwards: the tiered walk
  // is the only path where YOLO and CLIP ever see real pixels (4.10 -- the
  // sim cannot test the detector by 1.12's design), so it is the one walk
  // most worth keeping, and it was the one walk the twin refused to record.
  // It cost a rig session before anyone noticed.
  // A Drive via brain walk under way from this page, paused or not.
  function driveViaBrainWalking() {
    return !!(state.guidanceRunning && driveViaBrainActive());
  }
  function driveViaBrainActive() {
    return state.driveViaBrain && state.brainConnected && state.guidanceMode === "robot";
  }

  function beginWalkRecording() {
    // Any change of walk invalidates every frame still in flight under the
    // previous one, whether or not a new walk starts. Bumped here and in
    // endWalkRecording(), and captured at dispatch by guidanceStep().
    state.recordEpoch++;
    if (!recordingActive()) {
      state.recordWalkName = null;
      state.streamWalkName = null;   // 3.90 E: never inherited by a later walk (review)
      // Silence here costs a whole walk. The toggle stays on, every frame
      // is dropped by recordWalkFrame's own early return, and the first
      // sign of trouble is an empty admin console afterwards -- by which
      // point the walk is gone. The Settings row explains the requirement,
      // but nobody is looking at Settings at the moment they press Start.
      if (state.recordWalk && state.guidanceMode === "robot" && !state.brainConnected) {
        showToast(t("record.noBrain"), "err");
      }
      return;
    }
    // 3.90 E: a Drive-via-brain walk is recorded by the brain from the
    // stream, under the name sent with /mission/start.
    state.recordByBrain = !!state.streamWalkName;
    state.recordWalkName = state.streamWalkName || newWalkName();
    state.streamWalkName = null;
    state.recordPending = [];       // this walk's frame saves (3.76)
    state.recordSaved = 0;
    state.recordFailed = 0;
    state.recordLost = 0;
    state.recordOrphaned = 0;
    state.recordSeq = 0;
    showToast(t(state.recordByBrain ? "record.startedByBrain" : "record.started",
      {name: state.recordWalkName}), "info");
    renderRecordStatus();
  }

  // Fire-and-forget: a failed save must never interrupt a walk, and must
  // never delay the next /navigate call. The count is the feedback.
  // `seq` is allocated by the caller at dispatch, NOT derived here from
  // recordSaved/recordFailed. Those increment when this POST resolves, so
  // once vision calls overlap two frames can both read the same value
  // before either save returns -- and control/brain_server.py writes
  // frame-{seq:04d}.jpg with write_bytes(), which overwrites in silence
  // while walk.jsonl still gains two rows for the one seq. The walk then
  // replays a frame short, with a manifest that disagrees with the
  // directory. Dispatch order is also capture order, which is the order
  // sim/replay_robot.py plays a walk back in.
  function recordWalkFrame(base64, navigateResult, seq, epoch, teleopSeq) {
    // Checked before anything else, so an orphan is counted rather than
    // falling out of one of the looser guards below unnoticed.
    // The walk this frame was dispatched under has ended, or been replaced.
    // Writing it now would file it under whatever walk is current, carrying
    // the OLD walk's seq and the old walk's prompt wording -- which is
    // exactly what happened to
    // bottle-opus-4-5-center-third-path-20260902-163923 (16
    // center-third-path frames and one bearing-only at seq 37), and it makes
    // any walk recorded straight after another unattributable.
    //
    // guidanceEpoch cannot cover this: it tracks a Guide RUN, and a walk is
    // a different lifetime -- beginWalkRecording() can rename the walk with
    // the run's epoch unchanged. Same fix one layer down, its own counter.
    //
    // Dropped rather than filed under the old name: endWalkRecording() has
    // already posted /recording/finish for it, so a late frame would leave
    // walk.jsonl disagreeing with a walk the admin console has scored.
    // Counted, because a silently thinned recording is what this whole
    // class of bug looks like from the outside.
    if (epoch !== undefined && epoch !== state.recordEpoch) {
      state.recordOrphaned += 1;
      renderRecordStatus();
      return;
    }
    if (!recordingActive() || !state.recordWalkName) return;
    // Captured before recording began: there is no slot reserved for it.
    if (seq === null || seq === undefined) return;
    // 3.76: counted for THIS walk only -- a save landing after its walk
    // ended used to count toward the next one -- and kept, so the walk's
    // end can wait for it before declaring the walk finished.
    const walkEpoch = state.recordEpoch, pending = state.recordPending;
    const save = brainApi("POST", "/recording/frame", {
      walk: state.recordWalkName,
      seq: seq,
      image_base64: base64,
      media_type: "image/jpeg",
      navigate: navigateResult || null,
      // The robot's id for THIS frame. Pairs with the mission status's
      // last_frame_seq to say which decision actually saw these pixels.
      // Null outside teleop, where there is nothing to align.
      teleop_seq: teleopSeq,
    }).then(function () {
      if (walkEpoch === state.recordEpoch) { state.recordSaved += 1; renderRecordStatus(); }
      return true;
    }).catch(function (e) {
      if (walkEpoch === state.recordEpoch) {
        state.recordFailed += 1;
        if (state.recordFailed === 1) showToast(t("record.frameFailed", {why: e.message}), "err");
        renderRecordStatus();
      }
      return false;
    });
    if (pending) pending.push(save);
  }

  function endWalkRecording() {
    if (!state.recordWalkName) return;
    if (state.recordByBrain) {
      // 3.90 E: the brain drains the stream and finishes the walk itself
      // when the mission ends; this page only says what it last heard.
      const name = state.recordWalkName, saved = state.recordSaved;
      state.recordWalkName = null;
      state.recordByBrain = false;
      state.recordEpoch++;
      renderRecordStatus();
      showToast(t("record.savedByBrain", {n: saved, name: name}), "ok");
      return;
    }
    const name = state.recordWalkName, pending = state.recordPending || [];
    // Read now: the canvas is the next walk's by the time the saves land.
    const captureWidth = guidanceCaptureCanvas.width || null;
    const captureHeight = guidanceCaptureCanvas.height || null;
    const modelId = state.navigateModelId || null, target = state.guidanceTarget || null;
    state.recordWalkName = null;
    state.recordPending = [];
    // A frame whose /navigate answer lands after this must not be written
    // into whatever walk is current by then -- see recordWalkFrame().
    state.recordEpoch++;
    renderRecordStatus();
    // 3.76: finished once every save already sent has landed. Decided on the
    // count at Stop, a walk whose saves were all still in flight was never
    // finished, and a finish could land before the walk's last frames.
    Promise.all(pending).then(function (results) {
      const saved = results.filter(Boolean).length;
      if (saved > 0) finishWalk(name, saved, modelId, target, captureWidth, captureHeight);
    });
  }

  function finishWalk(name, saved, modelId, target, captureWidth, captureHeight) {
    // Tell the brain this walk is complete, and hand over the two facts
    // the frames can't carry on their own: which model answered, and what
    // was being searched for. Without this a walk is only "finished" in
    // the sense that no more frames arrived, and the admin console can't
    // tell a completed walk from one still in progress. Fire-and-forget
    // and best-effort, exactly like recordWalkFrame() -- a closed tab
    // never sends it, which is why admin also scores lazily on first read.
    brainApi("POST", "/recording/finish", {
      walk: name,
      model_id: modelId,
      target_object: target,
      // What the frames were actually captured at. Read off the canvas
      // that encoded them rather than off the constraint we asked for --
      // getUserMedia's `ideal` is a request, not a promise, and a phone
      // that could only manage 640 must say so in the walk rather than
      // leave the next reader to infer it from the plan.
      capture_width: captureWidth,
      capture_height: captureHeight,
    }).catch(function () { /* admin's lazy path covers this */ });

    showToast(t("record.saved", {n: saved, name: name}), "ok");
  }

  function renderRecordStatus() {
    const sub = document.getElementById("record-walk-sub");
    if (!sub) return;
    if (!state.brainConnected) {
      sub.textContent = t("rec.needsBrain");
      return;
    }
    if (state.recordWalkName) {
      sub.textContent = t("rec.recording", {
        name: state.recordWalkName, n: state.recordSaved,
        by: state.recordByBrain ? t("rec.by") : "",
        failed: state.recordFailed ? t("rec.failed", {n: state.recordFailed}) : "",
        lost: state.recordLost ? t("rec.lost", {n: state.recordLost}) : "",
        orphaned: state.recordOrphaned ? t("rec.orphaned", {n: state.recordOrphaned}) : ""});
      return;
    }
    sub.textContent = t("rec.idle");
  }

  function updateRecordRow() {
    const row = document.getElementById("record-walk-row");
    if (row) row.style.display = state.guidanceMode === "robot" ? "" : "none";
    renderRecordStatus();
  }

  // ---------- /navigate model picker (price/performance A/B) ----------
  // Robot view is the flow that already produces something comparable
  // (a recorded walk, judged the way Stage 0's go/no-go gate judges any
  // walk) -- picking a model here rather than in Settings ties the choice
  // to the specific walk it will be recorded under, not a standing
  // override that's easy to forget is set. The allow-list itself lives on
  // the server (vision_core.NAVIGATE_MODEL_CHOICES) so this page never
  // hardcodes ids that would drift as that list changes.
  function navigatePickersWanted() {
    // Two consumers now: Robot view's own /navigate calls, and the Sim tab's
    // remote brain when it is set to the vision policy. Both send the same
    // two fields to the same allow-list, so they share one pair of pickers
    // rather than growing a second, driftable copy in the Sim tab.
    // The tiered policy is the third consumer. It calls /navigate far less
    // often -- that is its whole point -- but "less often" is not "never",
    // and a walk nobody can attribute to a model and a wording is not a
    // measurement whether it cost one call or forty.
    return state.guidanceMode === "robot" || isCloudPolicy(state.brainPolicy);
  }

  function updateModelPickerRow() {
    const wanted = navigatePickersWanted();
    const row = document.getElementById("navigate-model-row");
    if (row) row.style.display = wanted ? "" : "none";
    const promptRow = document.getElementById("navigate-prompt-row");
    // Only shown once the service offers more than one wording -- a single
    // variant is not a choice.
    if (promptRow) {
      promptRow.style.display =
        (wanted && promptRow.dataset.hasChoices === "1") ? "" : "none";
    }
    if (wanted && !state.navigateModelsLoaded) fetchNavigateModels();
  }

  // Drops every option but "Service default", which is index 0 and is the
  // page's own (it means "send no model_id at all"), never the service's.
  function resetNavigateModelOptions() {
    const select = document.getElementById("cfg-navigate-model");
    if (!select) return;
    while (select.options.length > 1) select.remove(1);
  }

  function populatePromptOptions(prompts, servicedefault) {
    const select = document.getElementById("cfg-navigate-prompt");
    const row = document.getElementById("navigate-prompt-row");
    if (!select || !row) return;
    while (select.options.length > 1) select.remove(1);
    // Same trap as the model picker: "Service default" and the named variant
    // it resolves to are the same prompt, and a walk recorded under each is
    // identical apart from what the log says produced it.
    if (select.options[0] && servicedefault) {
      select.options[0].textContent = "Service default \u2014 " + servicedefault;
    }
    row.dataset.hasChoices = prompts.length > 1 ? "1" : "0";
    for (const name of prompts) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      select.appendChild(opt);
    }
    const saved = prefGet(PREF.navigatePromptVariant);
    if (saved && prompts.indexOf(saved) !== -1) {
      select.value = saved;
      state.navigatePromptVariant = saved;
    }
    updateModelPickerRow();
  }

  let navigateModelsToken = 0;
  function fetchNavigateModels() {
    const url = document.getElementById("cfg-url").value.trim();
    if (!url) return;
    if (state.navigateModelsLoaded) return;
    // 3.76: an answer for a URL changed since is dropped.
    const token = ++navigateModelsToken;
    fetch(deriveServiceUrl(url, "/navigate/models"))
      .then(function (resp) {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        return resp.json();
      })
      .then(function (data) {
        if (token !== navigateModelsToken) return;
        const select = document.getElementById("cfg-navigate-model");
        if (!select || !Array.isArray(data.models)) return;
        // Only latch on success. Setting this before the request meant a
        // fetch that bailed (an empty URL during init, an offline service)
        // permanently left the picker with nothing in it, since the only
        // other caller is a mode switch the user has no reason to make.
        state.navigateModelsLoaded = true;
        state.navigateServiceDefault = data.default || "";
        populatePromptOptions(data.prompts || [], data.default_prompt || "");
        resetNavigateModelOptions();
        for (const m of data.models) {
          const opt = document.createElement("option");
          opt.value = m.id;
          opt.textContent = m.label || m.id;
          select.appendChild(opt);
        }
        // "Service default" and an explicit pick of the SAME model are not
        // distinguishable in the UI otherwise -- they produce identical
        // walks, and the only difference is whether model_id is sent and
        // recorded. Naming what it resolves to makes the choice honest.
        const placeholder = select.options[0];
        if (placeholder && data.default) {
          placeholder.textContent = "Service default \u2014 " + shortModelName(data.default);
        }
        const saved = prefGet(PREF.navigateModelId);
        if (saved && data.models.some(function (m) { return m.id === saved; })) {
          select.value = saved;
          state.navigateModelId = saved;
        }
        // Both readouts name the service's own defaults when nothing is
        // picked, and until this reply lands there is no name to give. They
        // are rendered synchronously by whatever revealed them, so they have
        // to be redrawn once the answer arrives -- otherwise the panel says
        // "the service default" forever.
        renderDriveViaBrainStatus();
        renderBrainPolicyHint();
      })
      .catch(function () { /* leave "Service default" as the only option; a later call retries */ });
  }

  document.getElementById("cfg-navigate-prompt").addEventListener("change", function () {
    state.navigatePromptVariant = this.value;
    prefSet(PREF.navigatePromptVariant, this.value);
    renderBrainPolicyHint();
  });

  document.getElementById("cfg-navigate-model").addEventListener("change", function () {
    state.navigateModelId = this.value;
    prefSet(PREF.navigateModelId, this.value);
    renderDriveViaBrainStatus();
    renderBrainPolicyHint();
  });

  document.getElementById("cfg-record-walk").addEventListener("change", function () {
    state.recordWalk = this.checked;
    prefSet(PREF.recordWalk, this.checked ? "1" : "0");
    renderRecordStatus();
  });

  // Which model a brain-driven mission would actually run, in words.
  // Precedence mirrors the server's: the picker's choice (sent as model_id
  // on /mission/start) beats the brain's pinned config, which beats the
  // vision service default. Shown rather than inferred on purpose -- the
  // one real failure this project hit was a week of recorded walks
  // attributed to a model that was never running.
  // A model id trimmed to something readable in a dropdown.
  function shortModelName(id) {
    return String(id || "")
      .replace(/^(us|global)\./, "")
      .replace(/^anthropic\.claude-/, "")
      .replace(/-\d{8}-v\d+:\d+$/, "")
      .replace(/^(amazon|openai|qwen)\./, "")
      .replace(/-v\d+:\d+$/, "");
  }

  function brainModelLabel() {
    const labelFor = function (id) {
      const select = document.getElementById("cfg-navigate-model");
      if (select) {
        for (const opt of select.options) {
          if (opt.value === id) return opt.textContent;
        }
      }
      return id;
    };
    if (state.navigateModelId) return labelFor(state.navigateModelId) + " (your pick)";
    if (state.brainNavigateModelId) return labelFor(state.brainNavigateModelId) + " (pinned on the brain)";
    if (state.navigateServiceDefault) return labelFor(state.navigateServiceDefault) + " (service default)";
    return "the service default";
  }

  // The wording axis, resolved the same way and for the same reason. The
  // failure this guards against is not hypothetical: a week of walks were
  // attributed to a model that was never running, because a value was passed
  // and something else was served.
  function brainPromptLabel() {
    if (state.navigatePromptVariant) return state.navigatePromptVariant + " (your pick)";
    if (state.brainNavigatePromptVariant) {
      return state.brainNavigatePromptVariant + " (pinned on the brain)";
    }
    const select = document.getElementById("cfg-navigate-prompt");
    const placeholder = select && select.options[0];
    // "Service default -- <name>", set by populatePromptOptions() once the
    // service has told us what that name is.
    if (placeholder && placeholder.textContent.indexOf("\u2014") !== -1) {
      return placeholder.textContent.split("\u2014")[1].trim() + " (service default)";
    }
    return "the service default";
  }

  function renderDriveViaBrainStatus() {
    const sub = document.getElementById("drive-via-brain-sub");
    if (!sub) return;
    if (!state.brainConnected) {
      sub.textContent = t("drive.needsBrain");
      return;
    }
    let text = t("drive.sub", {model: brainModelLabel()})
      + t(state.drivePolicy === "tiered" ? "drive.costTiered" : "drive.costVision");
    if (state.drivePolicy === "tiered") {
      const p = state.brainPerception;
      text += p ? t("drive.perception", {detector: p.detector, clip: p.clip})
        : t("drive.perceptionBare");
      if (p && p.available === false) text += t("drive.noModels");
    }
    sub.textContent = text;
  }

  function updateDriveViaBrainRow() {
    const wanted = state.guidanceMode === "robot";
    const row = document.getElementById("drive-via-brain-row");
    if (row) row.style.display = wanted ? "" : "none";
    // The policy only means anything once the walk is actually being driven
    // by a mission -- a one-off /navigate call has no policy at all.
    const policyRow = document.getElementById("drive-policy-row");
    if (policyRow) {
      policyRow.style.display = (wanted && state.driveViaBrain) ? "" : "none";
    }
    const streamRow = document.getElementById("drive-stream-row");
    if (streamRow) {
      streamRow.style.display = (wanted && state.driveViaBrain) ? "" : "none";
    }
    // Combining frames is the tiered policy's candidate rule: the vision
    // policy has none, and the brain refuses one for it.
    const voteEl = document.getElementById("cfg-frame-vote");
    if (voteEl) voteEl.disabled = state.drivePolicy !== "tiered";
    renderDriveViaBrainStatus();
  }

  document.getElementById("cfg-drive-via-brain").addEventListener("change", function () {
    state.driveViaBrain = this.checked;
    prefSet(PREF.driveViaBrain, this.checked ? "1" : "0");
    updateDriveViaBrainRow();
    // Recording stays on if it was on: a tiered walk is the most worth
    // keeping, not the least. See driveViaBrainActive().
    renderRecordStatus();
  });

  document.getElementById("cfg-stream-fps").addEventListener("change", function () {
    state.streamFps = Number(this.value) || 4;
    prefSet(PREF.streamFps, this.value);
  });

  document.getElementById("cfg-frame-vote").addEventListener("change", function () {
    state.frameVote = this.value;
    prefSet(PREF.frameVote, this.value);
  });

  document.getElementById("cfg-drive-policy").addEventListener("change", function () {
    state.drivePolicy = this.value;
    prefSet(PREF.drivePolicy, this.value);
    updateDriveViaBrainRow();
    // The tiered policy has a second pair of models to name, and the row
    // above is where the walk's operator reads what they are about to run.
    renderDriveViaBrainStatus();
  });

  // ---------- AR camera guidance: real phone camera, human is the actuator ----------
  // The inverse of Vision Autopilot -- here the *person* holding the phone
  // walks around, and Claude Vision (via the vision service's /guidance
  // route, a sibling of /navigate with a 5-zone position + proximity +
  // human-readable instruction + an optional bounding box instead of a
  // discrete robot action) tells them which way to turn. Never touches
  // robot/server.py -- there's nothing to drive, just a live camera feed
  // and an overlay. Requires a secure context (https:// or localhost) for
  // getUserMedia -- see web-twin/README.md.
  //
  // Full-screen is CSS-simulated (#guide-fullscreen, position:fixed over
  // everything) rather than the real Fullscreen API -- see
  // PLAN-ar-guidance.md for why (iOS Safari support for arbitrary-element
  // requestFullscreen() is unreliable). The overlay itself (chevron /
  // reticle / found-outline) is DOM+SVG with CSS transitions, not
  // canvas-drawn, specifically so state changes glide instead of
  // snapping -- canvas would need a hand-rolled animation loop to get the
  // same smoothness.

  // 500ms since /guidance moved to Nova Lite (~1.0-1.6s/call, measured
  // against a real photo) -- at Sonnet's ~2.5-3.4s/call this throttle was
  // noise next to the call itself; at Nova Lite's latency it's now a real
  // fraction of the cycle, so halving it actually tightens the loop
  // (~2.2s -> ~1.7s/cycle at the measured mean). /navigate moved to the
  // same model on 2026-08-28 (see vision_core.py's "Per-route models"
  // note -- a discussed trade-off, not an independently re-measured one),
  // so Robot view shares this throttle now too instead of pacing itself
  // to Sonnet's slower round trip.
  const GUIDANCE_THROTTLE_MS = 500;
  const ROBOT_THROTTLE_MS = 500;
  // How many vision calls may be in flight at once. The throttle above is
  // the gap between *dispatches*; the round trip is added on top, so with
  // a strictly serial loop the real cadence was throttle + latency --
  // ~3s once /navigate moved to Opus 4.5, not the 500ms the constant
  // suggests. Overlapping calls decouples the two: a decision arrives
  // every ~500ms, each still describing a frame from one round trip ago.
  //
  // **Pipelining raises throughput, not freshness.** No answer here is
  // any newer than it was before; there are simply more of them, which is
  // what a person walking can actually use -- they integrate across
  // several. A robot executing each one would be worse off, which is why
  // drive-via-brain is pinned to 1 below.
  //
  // 2, not more, and the number is measured rather than guessed:
  // control/walk_replay.py records that at 8 concurrent workers "Bedrock
  // throttled 10 of 22 frames" against a single vision task. Bedrock
  // quota is account-and-region scoped, so this contends with whatever
  // else is running in the account -- including production.
  const GUIDANCE_MAX_IN_FLIGHT = 2;
  // Anthropic downscales images server-side above ~1568px on the long
  // ONE size for every consumer -- the cloud call, the perception tier and
  // the recorded walk all get the same pixels.
  //
  // **The entire Stage 0 corpus was captured at 640x480 and nobody noticed
  // until 2026-09-08**, because getUserMedia below was called with no
  // resolution constraint and the browser handed back its default. The 960
  // ceiling never even engaged -- min(1, 960/640) is 1 -- so it was capping
  // nothing, and the walk recorder saves the same base64 the cloud call
  // gets, so no larger copy ever existed. Every finding about small distant
  // targets in PLAN-onboard-perception.md 4.10/4.11 rests on VGA frames,
  // including the search walk where the local tier scores 2 of 10.
  //
  // 1280, for three reasons that agree:
  //
  //   * it is the largest input YOLO11s clears camera rate at on a Hailo-8L
  //     (4.3.1's 92 FPS at 640, and compute scales with pixel count), so a
  //     corpus above it would describe a robot this one is not;
  //   * it is under Anthropic's ~1568 downscale threshold, so the cloud
  //     actually uses every pixel rather than resizing them away;
  //   * and it keeps the corpus IDENTICAL to what the cloud was asked, which
  //     is what makes control/walk_replay.py a reproduction rather than a
  //     different experiment. A twin that recorded 1280 while asking the
  //     cloud at 960 would put every replayed walk quietly out of step with
  //     the live one it claims to re-run -- the same class of mismatch that
  //     produced a week of walks attributed to a model that was never
  //     running.
  //
  // The cost of carrying the cloud at 1280 rather than 960 is about +540
  // input tokens per call (images tokenize near w*h/750), or ~19k tokens
  // across a 209-frame search walk's paid calls. That is the price of the
  // corpus and the replay agreeing, and it is worth paying.
  const CAPTURE_MAX_DIM = 1280;
  const guidanceVideo = document.getElementById("guidance-video");
  const guidanceFullscreen = document.getElementById("guide-fullscreen");
  const guidanceChevron = document.getElementById("guide-chevron");
  const guidanceOutline = document.getElementById("guide-outline");
  const guidanceFoundBadge = document.getElementById("guide-found-badge");
  const guidanceEdgeGlowLeft = document.getElementById("guide-edge-glow-left");
  const guidanceEdgeGlowRight = document.getElementById("guide-edge-glow-right");
  const guidanceCaptureCanvas = document.createElement("canvas");

  // Downscales to CAPTURE_MAX_DIM on the long edge before encoding. One
  // frame, one size, every consumer -- see CAPTURE_MAX_DIM above for why the
  // cloud is no longer given a smaller copy than the corpus keeps.
  function captureGuidanceFrame() {
    const nativeW = guidanceVideo.videoWidth, nativeH = guidanceVideo.videoHeight;
    const scale = Math.min(1, CAPTURE_MAX_DIM / Math.max(nativeW, nativeH));
    guidanceCaptureCanvas.width = Math.round(nativeW * scale);
    guidanceCaptureCanvas.height = Math.round(nativeH * scale);
    guidanceCaptureCanvas.getContext("2d").drawImage(
      guidanceVideo, 0, 0,
      guidanceCaptureCanvas.width, guidanceCaptureCanvas.height);
    return guidanceCaptureCanvas.toDataURL("image/jpeg", 0.8).split(",")[1];
  }



  function callGuidanceEndpoint(base64, targetObject) {
    const url = document.getElementById("cfg-url").value.trim();
    const secret = document.getElementById("cfg-secret").value.trim();
    if (!url) throw new Error(t(noVisionHere() ? "vision.cloudOnly" : "vision.noAddress"));
    codeHome.vision = url;
    const headers = { "Content-Type": "application/json" };
    if (secret) headers["x-app-secret"] = secret;
    // Both routes take the identical request body (same _decode_image() on
    // the server) -- only the prompt, the response schema and the renderer
    // differ. That is what makes robot view a mode here rather than a
    // second camera implementation.
    const route = state.guidanceMode === "robot" ? "/navigate" : "/guidance";
    const payload = { image_base64: base64, media_type: "image/jpeg", target_object: targetObject };
    // Model A/B only applies to /navigate (Robot view) -- /guidance is a
    // person-facing feature, not the evaluation flow this picker is for.
    if (route === "/navigate" && state.navigateModelId) payload.model_id = state.navigateModelId;
    if (route === "/navigate" && state.navigatePromptVariant) {
      payload.prompt_variant = state.navigatePromptVariant;
    }
    return fetch(deriveServiceUrl(url, route), {
      method: "POST",
      headers: headers,
      body: JSON.stringify(payload),
    }).then(function (resp) {
      // 3.76: a proxy's HTML error page is "HTTP 504", not a JSON parse error.
      return resp.json().catch(function () {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        throw new Error("the vision service sent an answer that is not JSON");
      }).then(function (data) {
        if (!resp.ok) {
          let message = errorDetail(data) || ("HTTP " + resp.status);
          // The one failure that is routinely misdiagnosed. A rejected
          // secret says nothing about *which* service rejected it, and
          // when the page and the service are different deployments the
          // secret is usually right and pointed at the wrong one.
          if (resp.status === 401 && visionHostDiffersFromPage()) {
            message += " (sent to " + visionHost() + ", but this page came from "
              + location.host + " -- if those are different deployments, "
              + "this is their secret, not a wrong one)";
          }
          throw new Error(message);
        }
        return data;
      });
    });
  }

  // ---- drive via brain (Phase T3, PLAN-teleop-robot.md) ----
  // The alternative to callGuidanceEndpoint() above when
  // driveViaBrainActive(): instead of a one-off /navigate call, each frame
  // is pushed into sim/teleop_robot.py's TeleopRobot (via robot/server.py,
  // the same server the D-pad and Sim tab already use) and the decision is
  // read back from control/brain_server.py's real MissionRunner -- the
  // exact loop a PiCar will run, not a simulation of it.

  // Returns the robot's own sequence number for this frame. sim/teleop_robot.py
  // stamps one and echoes it back, and MissionRunner now reports which id its
  // last decision was made on -- so a recorded walk can align decisions to
  // pixels exactly. Without both halves the pairing is wall-clock coincidence:
  // the mission ticks once per ~2.5 pushed frames (range 1-10), so the status
  // saved beside a frame usually describes an earlier one.
  function pushTeleopFrame(base64) {
    return apiPost("/teleop/frame", { image_base64: base64, media_type: "image/jpeg" })
      .then(function (res) {
        state.lastTeleopSeq = (res && typeof res.seq === "number") ? res.seq : null;
        return res;
      });
  }

  // 3.90 E: the camera as a stream. Under Drive via brain, frames leave on
  // their own timer at state.streamFps, apart from the status poll (which
  // keeps guidanceStep's 500 ms pace). One upload in flight: a tick that
  // finds the last one still going skips its frame rather than queueing it,
  // so the robot server always holds the newest picture the network could
  // carry. `epoch` ties the loop to its run: a Stop (which bumps
  // guidanceEpoch) ends it at its next tick, and stopFramePush() at once.
  function startFramePush(epoch) {
    stopFramePush();
    const push = state.framePush = {
      epoch: epoch, timerId: null, inFlight: false,
      pushed: 0, skipped: 0, sentAt: [],
    };
    function tick() {
      if (state.framePush !== push || epoch !== state.guidanceEpoch || !state.guidanceRunning) return;
      push.timerId = setTimeout(tick, 1000 / (state.streamFps || 4));
      // A hidden page cannot capture; the mission's stall timer says so.
      if (document.hidden) return;
      if (push.inFlight) { push.skipped += 1; return; }
      let base64;
      try { base64 = captureGuidanceFrame(); } catch (e) { return; }
      push.inFlight = true;
      pushTeleopFrame(base64).then(function () {
        push.pushed += 1;
        const now = Date.now();
        push.sentAt.push(now);
        while (push.sentAt.length && now - push.sentAt[0] > 5000) push.sentAt.shift();
      }, function () { /* the status poll reports a lost robot */ })
        .then(function () { push.inFlight = false; });
    }
    tick();
  }

  function stopFramePush() {
    if (state.framePush && state.framePush.timerId) clearTimeout(state.framePush.timerId);
    state.framePush = null;
  }

  // Frames a second actually delivered over the last 5 s, and the share of
  // ticks skipped because an upload was still going.
  function framePushRate() {
    const push = state.framePush;
    if (!push) return null;
    const now = Date.now();
    const recent = push.sentAt.filter(function (t) { return now - t <= 5000; });
    const span = recent.length > 1 ? (recent[recent.length - 1] - recent[0]) / 1000 : 0;
    return {
      fps: span > 0 ? (recent.length - 1) / span : 0,
      skipped: push.pushed + push.skipped ? push.skipped / (push.pushed + push.skipped) : 0,
    };
  }

  // Reshapes a GET /mission/status payload into the {action, reasoning,
  // target_reached, target_visible, target_direction, obstacle_ahead, error}
  // shape callGuidanceEndpoint()'s /navigate reply has -- so
  // renderRobotOverlay/renderRobotStatus/renderRobotTelemetry/announceRobot
  // and guidanceStep()'s found-streak-to-pause logic all keep working
  // unchanged, whichever source produced the "result". Not a perfect
  // translation: MissionRunner records a *decision*, not the per-frame
  // zone/obstacle facts that produced it, so target_visible/target_direction/
  // obstacle_ahead have nothing honest to report and stay unset. The raw
  // status rides along as _missionStatus for the fields worth showing that
  // /navigate never had (outcome, vision_failures) -- see
  // renderRobotTelemetry.
  function missionStatusToRobotResult(status) {
    const outcome = readOutcome(status).outcome;
    const arrived = outcome === "found" || outcome === "room_reached";
    if (!status.running && (outcome === "exhausted" || outcome === "out_of_budget"
        || outcome === "cancelled")) {
      // 3.70 E6: an end state, said as one -- never the error branch (an
      // ERR LINK block, as if the brain had been lost). No `action`, as for
      // an unconfirmed arrival: nothing decided a move.
      const report = reportText(status.report);
      return { action: null, endState: outcome, endText: endStateText(status),
               reasoning: endStateText(status) + "." + (report ? " " + report : ""),
               target_reached: false, target_visible: null, target_direction: null,
               obstacle_ahead: false, _missionStatus: status };
    }
    if (outcome === "arrived_unconfirmed") {
      // 3.53: an outcome, not a lost link. No `action` -- nothing decided a
      // move, and a recorded walk files it like an error frame (action
      // null), so walk_eval's counts do not change.
      return { action: null, unconfirmed: true, reasoning: unconfirmedText(status),
               target_reached: false, target_visible: null, target_direction: null,
               obstacle_ahead: false, _missionStatus: status };
    }
    if (!status.running && !arrived) {
      // Mission ended in a fault (failed, blocked).
      // Reported as an error so the existing error branches (caption,
      // telemetry, the screen-reader announcement) show it exactly like a
      // lost /navigate connection would -- including a live B3.2/T1-stall
      // failsafe firing.
      return { error: status.error || ("mission ended: " + status.outcome), _missionStatus: status };
    }
    // `target_visible` was hardcoded `false` here, which was harmless while
    // these results were only drawn on screen and became misleading the
    // moment they started being RECORDED (2026-09-08): a walk.jsonl full of
    // "target_visible: false" reads as a claim the robot made, and this
    // project has twice been burned by trusting a walk's own log. Report the
    // local tier's actual tri-state when there is one, and leave it null --
    // not false -- when there is not.
    const perception = status.perception;
    return {
      action: status.last_action,
      reasoning: status.last_reasoning || "",
      target_reached: arrived,
      target_visible: perception ? perception.status === "detected" : null,
      target_direction: null,
      obstacle_ahead: false,
      _missionStatus: status,
    };
  }

  async function driveViaBrainStep(base64, epoch) {
    // 3.90 E: with the stream running, frames go on their own timer and
    // this tick only reads the mission.
    if (base64) await pushTeleopFrame(base64);
    const asked = brainNow().url;
    const status = await brainApi("GET", "/mission/status", undefined, undefined, undefined, statusPlace());
    if (state.recordByBrain && status && status.recording) {
      // Images stored so far; rows follow in batches (3.90 E).
      // Frames a replay can use: stored, with a row stored or to come.
      const r = status.recording;
      state.recordSaved = ("usable" in r ? r.usable : "written" in r ? r.written : r.saved) || 0;
      state.recordFailed = (r.failed || 0) + (r.rows_failed || 0) + (r.over_cap || 0);
      state.recordLost = status.recording.lost || 0;
      renderRecordStatus();
    }
    // 3.76: an answer from a run since stopped changes nothing here -- it
    // used to pause the next run, or watch an old mission over it.
    if (epoch !== undefined && epoch !== state.guidanceEpoch) return missionStatusToRobotResult(status);
    if (!status.running) {
      // The mission ended (any end state or fault, 3.70) -- nothing left
      // to push frames into. Reuses the same
      // pause the found-streak logic already drives, rather than a second
      // stop mechanism; "Resume searching" starts a fresh call loop, not a
      // fresh mission, so this stays a dead end until Stop/Start.
      stopFramePush();   // 3.90 E: nothing reads the frames now
      // 3.399.R: by the autopilot that drives this walk, not another one the page
      // has turned to.
      if (guidanceBrain && asked === guidanceBrain.url) walkSearchOver = true;
      pauseGuidanceSearch();
      watchLateConfirmation(status);
      const ended = missionStatusToRobotResult(status);
      state.guideEndShown = !!ended.endState;
      fetchReportOnce(status);
      return ended;
    }
    state.guideEndShown = false;
    return missionStatusToRobotResult(status);
  }

  // ---- overlay rendering: DOM/SVG elements positioned via CSS, not canvas ----

  const GUIDANCE_ZONE_OFFSET = { far_left: -34, left: -18, center: 0, right: 18, far_right: 34 };
  const GUIDANCE_ZONE_ROTATION = { far_left: 180, left: 180, center: -90, right: 0, far_right: 0 };
  const GUIDANCE_ZONE_SCALE = { far_left: 1.3, left: 1.0, center: 1.1, right: 1.0, far_right: 1.3 };

  // The outline's arrival animation must fire on the transition into
  // found, not on every tick that stays found -- .visible is removed and
  // re-added each tick by hideAllGuidanceOverlays(), which would otherwise
  // restart the animation about once a second.
  let guidanceWasFound = false;

  const robotActionBadge = document.getElementById("robot-action-badge");
  const robotZones = document.getElementById("robot-zones");
  const robotZoneEls = Array.prototype.slice.call(robotZones.querySelectorAll(".robot-zone"));

  // The zone frame itself stays up for the whole robot-view session -- it is
  // the mode's identity, not a per-tick result -- so it is deliberately not
  // cleared by hideAllGuidanceOverlays(). Only the highlight changes per tick.
  const robotHud = document.getElementById("robot-hud");
  const robotScanline = document.getElementById("robot-scanline");
  const robotCountdown = document.getElementById("robot-countdown");

  function setRobotZonesVisible(visible) {
    robotZones.classList.toggle("visible", !!visible);
    robotHud.classList.toggle("visible", !!visible);
    if (!visible) {
      highlightRobotZone(null, false);
      document.getElementById("robot-obstacle").classList.remove("visible");
      document.getElementById("robot-telemetry").innerHTML = "";
      robotCountdown.classList.remove("run");
    }
  }

  // Restarting a CSS animation needs the class removed, a reflow, then the
  // class re-added -- doing both in one frame is a no-op. Same trick the
  // found-outline's arrive animation uses.
  function restartRobotAnimation(el, cls) {
    el.classList.remove(cls);
    void el.offsetWidth;
    el.classList.add(cls);
  }

  // Fired at the moment a frame is actually captured and sent, so the sweep
  // marks a real event rather than running on a decorative timer. Runs in
  // both modes -- the scanline element itself lives outside #robot-hud now,
  // so there's no mode gate here to match.
  function robotSignalCapture() {
    restartRobotAnimation(robotScanline, "sweep");
  }

  // Runs for exactly the delay the next call is scheduled at, including the
  // exponential backoff after an error -- so a stalled loop looks stalled.
  function robotStartCountdown(ms) {
    if (state.guidanceMode !== "robot") return;
    // Important, so the reduced-motion rule's own `!important` 0.01 ms does
    // not win (3.76 O: the bar filled at once): this bar is information, a
    // countdown, not decoration.
    robotCountdown.firstElementChild.style.setProperty("animation-duration", ms + "ms", "important");
    restartRobotAnimation(robotCountdown, "run");
  }

  // 3.70 E6: where an ended mission looked, as HUD rows -- the caption is
  // one line and cuts the report off at phone width.
  function endReportRows(mission) {
    const report = mission && mission.report;
    if (!report) return "";
    const rooms = (report.rooms_entered || []).join(", ") || "none";
    return '<div id="robot-tel-rooms"><b>RMS</b>' + escapeHtml(rooms) + "</div>"
      + (report.mapped_free_m2 == null ? ""
        : '<div id="robot-tel-cov"><b>MAP</b>' + Math.round(report.mapped_free_m2) + " m\u00B2</div>");
  }

  // 3.132 Stage 3B: what operator mode's fullscreen view says in place of
  // the code line -- only what an ending or a fault needs, in words.
  function plainRobotTelemetry(result) {
    if (!result) return "";
    if (result.error) return t("hud.noAnswer");
    const mission = result._missionStatus;
    if (result.unconfirmed) {
      return t("hud.unconfirmed", {target: state.guidanceTarget || t("word.target")});
    }
    const report = mission && mission.report;
    if (result.endState && report) {
      const rooms = (report.rooms_entered || []).join(", ");
      const m2 = report.mapped_free_m2 == null ? "" : t("hud.mapped", {m2: Math.round(report.mapped_free_m2)});
      return rooms ? t("hud.looked", {rooms: rooms}) + (m2 ? " " + m2 : "") : m2;
    }
    return "";
  }

  function renderRobotTelemetry(result) {
    const el = document.getElementById("robot-telemetry");
    const plain = !engineerMode();
    el.classList.toggle("plain", plain);
    if (plain) {
      el.textContent = plainRobotTelemetry(result);
      document.getElementById("robot-obstacle")
        .classList.toggle("visible", !!result && result.obstacle_ahead === true);
      return;
    }
    if (!result || result.error) {
      el.innerHTML = "<div><b>ERR</b><span class=\"v-alert\">LINK</span></div>";
      return;
    }
    // Driving via brain (Phase T3): missionStatusToRobotResult() has no
    // per-frame zone/obstacle facts to report -- MissionRunner records a
    // decision, not the reading that produced it -- so show that honestly
    // as N/A rather than a false CLEAR/NO that looks like a confirmed read.
    const mission = result._missionStatus;
    const vis = mission ? "N/A" : result.target_visible
      ? "YES &middot; " + String(result.target_direction || "?").replace("_", " ")
      : "NO";
    const obs = mission ? "N/A" : result.obstacle_ahead
      ? '<span class="v-alert">BLOCKED</span>' : '<span class="v-safe">CLEAR</span>';
    const END_STA = { exhausted: ["EXHAUSTED", "v-warn"],
                      out_of_budget: ["OUT OF BUDGET", "v-warn"], cancelled: ["CANCELLED", ""] };
    const reached = result.target_reached === true
      ? '<div><b>STA</b><span class="v-safe">REACHED</span></div>'
      : result.endState && END_STA[result.endState]
        ? '<div id="robot-tel-end"><b>STA</b><span class="' + END_STA[result.endState][1] + '">'
          + END_STA[result.endState][0] + "</span></div>" + endReportRows(mission)
      : result.unconfirmed
        ? '<div><b>STA</b><span class="v-warn">UNCONFIRMED</span></div>' +
          (mission && mission.late_confirmation
            ? '<div><b>LATE</b><span class="' +
              (mission.late_confirmation.state === "confirmed" ? "v-safe" : "v-warn") + '">' +
              escapeHtml(String(mission.late_confirmation.state).toUpperCase()) + "</span></div>"
            : "")
        : "";
    // Fields /navigate never had: MissionRunner's own outcome and the B3.2
    // failure count, so a live failsafe firing is visible here too.
    const brainRow = mission
      ? "<div><b>OUT</b>" + escapeHtml(mission.outcome || "running") + "</div>" +
        "<div><b>VF</b>" + String(mission.vision_failures || 0) +
        (mission.vision_failures ? '<span class="v-alert"> !</span>' : "") + "</div>"
      : "";
    // 3.56 follow-up (the user): the cloud row on the Guide HUD too, in the
    // panel's own words (cloudWords: unknown, stale "last seen ...", live).
    const cw = mission && ("cloud" in mission) ? cloudWords(mission.cloud) : null;
    const cloudRow = cw && cw.text
      ? '<div id="robot-tel-cloud"><b>CLD</b><span class="' +
        (cw.cls === "safe" ? "v-safe" : cw.cls === "warn" ? "v-warn" : "") + '">' +
        escapeHtml(cw.text) + "</span></div>"
      : "";
    // 3.90 E: the stream as delivered (FPS, and ticks skipped because an
    // upload was still going) and what the brain skipped (frames it never
    // perceived); the vote's tally when one is set.
    const rate = mission ? framePushRate() : null;
    const tstats = mission && mission.tier && mission.tier.stats;
    const brainSkip = tstats && tstats.frames
      ? (tstats.frames_skipped || 0) / (tstats.frames + (tstats.frames_skipped || 0)) : null;
    const streamRow = rate
      ? '<div id="robot-tel-fps"><b>FPS</b>' + rate.fps.toFixed(1) + "/" + state.streamFps +
        " &middot; skip " + Math.round(100 * rate.skipped) + "%" +
        (brainSkip !== null ? " &middot; unseen " + Math.round(100 * brainSkip) + "%" : "") + "</div>"
      : "";
    const vote = tstats && tstats.vote;
    const voteRow = vote
      ? '<div id="robot-tel-vote"><b>VOTE</b>' + vote.k + "/" + vote.n +
        " &middot; " + String(vote.detected) + " seen</div>"
      : "";
    el.innerHTML =
      "<div><b>TGT</b>" + escapeHtml(state.guidanceTarget || "--") + "</div>" +
      "<div><b>ACT</b>" + escapeHtml(result.action || "--") + "</div>" +
      "<div><b>VIS</b>" + vis + "</div>" +
      "<div><b>OBS</b>" + obs + "</div>" +
      "<div><b>SEQ</b>" + String(state.guidanceCallCount).padStart(3, "0") +
        (isFinite(guidanceCallCap()) ? "/" + String(guidanceCallCap()).padStart(3, "0") : "") + "</div>" +
      brainRow + streamRow + voteRow + cloudRow + reached;
    document.getElementById("robot-obstacle")
      .classList.toggle("visible", result.obstacle_ahead === true);
  }

  function highlightRobotZone(zone, reached) {
    robotZoneEls.forEach(function (el) {
      const isIt = el.dataset.zone === zone;
      el.classList.toggle("active", isIt && !reached);
      el.classList.toggle("reached", isIt && !!reached);
    });
  }

  function hideAllGuidanceOverlays() {
    guidanceChevron.classList.remove("visible");
    guidanceOutline.classList.remove("visible");
    guidanceFoundBadge.classList.remove("visible");
    guidanceEdgeGlowLeft.style.opacity = 0;
    guidanceEdgeGlowRight.style.opacity = 0;
    guidanceChevron.classList.remove("steady");
    guidanceOutline.classList.remove("steady");
    robotActionBadge.classList.remove("visible");
  }

  // "Found" only required a strict position===center AND proximity===near
  // AND-gate originally, matching the old checkmark design where there was
  // no way to show *where* the object was, only a binary yes/no. Now that
  // the outline shows the object's actual position via bounding_box, that
  // strict gate is redundant and, in real-world testing, too narrow to
  // reliably hit on any single ~2s tick -- an object can be close
  // (proximity: near) without being framed dead-center, so "near" alone
  // triggers found regardless of position.
  //
  // Also accept position===center && proximity===medium: after tightening
  // GUIDANCE_PROMPT_TEMPLATE's "near" calibration (it was firing on
  // almost anything visible), real-device testing showed the opposite
  // problem -- a centered, clearly-arrived-at object sometimes gets
  // classified "medium" and got stuck showing a chevron forever, never
  // reaching the outline. Being dead-center already tells us the user
  // aimed the camera right at it; "medium" close plus centered is a
  // reasonable second definition of "found" without loosening the
  // proximity calibration itself back to over-eager.
  function isGuidanceFound(result) {
    if (!result.target_visible) return false;
    if (result.proximity === "near") return true;
    if (result.proximity === "medium" && result.position === "center") return true;
    return false;
  }

  // Each analysis tick is a completely independent vision call with no
  // memory of the previous one -- the model re-locates the object from
  // scratch every ~1s, so its exact bounding-box estimate can legitimately
  // vary tick to tick even for a stationary object (LLM vision estimation
  // noise, not a rendering bug). Blend consecutive found-state boxes
  // (in normalized 0-1 space, so this stays correct across orientation
  // changes) instead of snapping straight to each new raw estimate --
  // damps jitter while staying responsive to genuine movement. Reset
  // whenever the found state is exited so a stale box never drags a
  // freshly-reacquired detection toward an unrelated old position.
  let guidanceLastNormBox = null;
  function smoothGuidanceBox(newBox) {
    if (!guidanceLastNormBox) { guidanceLastNormBox = newBox; return newBox; }
    const alpha = 0.55; // weight toward the new estimate
    const blended = {
      x_min: guidanceLastNormBox.x_min + (newBox.x_min - guidanceLastNormBox.x_min) * alpha,
      y_min: guidanceLastNormBox.y_min + (newBox.y_min - guidanceLastNormBox.y_min) * alpha,
      x_max: guidanceLastNormBox.x_max + (newBox.x_max - guidanceLastNormBox.x_max) * alpha,
      y_max: guidanceLastNormBox.y_max + (newBox.y_max - guidanceLastNormBox.y_max) * alpha,
    };
    guidanceLastNormBox = blended;
    return blended;
  }

  // Maps a (possibly smoothed) bounding_box, normalized 0-1 against the
  // FULL, UNCROPPED captured frame -- see captureGuidanceFrame, which
  // always sends the whole frame -- onto on-screen pixel coordinates
  // within the <video> element's displayed (and CSS
  // object-fit:cover-CROPPED) box.
  // Naively multiplying by the displayed rect's width/height is wrong
  // whenever the camera's native aspect ratio differs from the screen's
  // (true almost all the time in portrait) -- `cover` scales the video up
  // until it fills the container in both dimensions, then crops whichever
  // axis overflows, centered. This reproduces that same scale+crop so the
  // box lands exactly where the object actually is on screen.
  function mapNormalizedBoxToScreen(box) {
    const videoW = guidanceVideo.videoWidth, videoH = guidanceVideo.videoHeight;
    const rect = guidanceVideo.getBoundingClientRect();
    const scale = Math.max(rect.width / videoW, rect.height / videoH);
    const scaledW = videoW * scale, scaledH = videoH * scale;
    const offsetX = (scaledW - rect.width) / 2, offsetY = (scaledH - rect.height) / 2;
    return {
      left: box.x_min * scaledW - offsetX,
      top: box.y_min * scaledH - offsetY,
      width: (box.x_max - box.x_min) * scaledW,
      height: (box.y_max - box.y_min) * scaledH,
    };
  }

  const GUIDANCE_PULSE_DURATION = { far: "1.8s", medium: "1.15s", near: "0.65s", unknown: "1.8s" };
  const GUIDANCE_EDGE_GLOW = { far_left: 0.95, left: 0.45, center: 0, right: 0.45, far_right: 0.95 };

  // Systematic search sweep, shown while the target hasn't been spotted at
  // all (target_visible: false) -- the model has zero information about
  // where the object actually is in this state (it's not in the photo),
  // so any directional suggestion here is a fixed UI convention to
  // encourage full room coverage, not something derived from the vision
  // response. Alternates a horizontal sweep (right, with an edge-glow
  // assist reusing the same element the off-center chevron uses) with a
  // vertical sweep (down -- no edge-glow, no top/bottom glow element
  // exists) every GUIDANCE_SCAN_PHASE_TICKS ticks, so a user stuck
  // scanning one row of the room gets nudged to try a different height.
  const GUIDANCE_SCAN_PHASE_TICKS = 5; // ~5s per phase at the 1s throttle
  const GUIDANCE_SCAN_PHASES = [
    { rotation: 0, icon: "chevronRight", caption: "Pan right to search", edgeGlow: "right" },
    { rotation: 90, icon: "chevronDown", caption: "Tilt down, then keep panning", edgeGlow: null },
  ];

  // Real-device feedback (Esa/Joyce): a target centered in frame, then
  // panned past, made the sweep above keep going the *same* direction it
  // always starts in (right, then down) with no idea the target had just
  // been seen -- for a seated user, "tilt down" means pointing at your
  // own lap. Bridge the gap: remember the last edge zone (not center --
  // that tells us nothing directional) the target was actually seen at,
  // and for a short grace window after it's lost, point back that way
  // instead of restarting the generic room sweep from scratch. Falls
  // through to the normal sweep once the grace window expires, in case
  // the target moved and the last-seen direction is now stale.
  const GUIDANCE_LOST_GRACE_TICKS = 3; // ~5s at the 500ms throttle + Nova Lite's ~1.2s call
  let guidanceLastEdgePosition = null;
  const GUIDANCE_LOST_PHASES = {
    far_left: { rotation: 180, icon: "chevronLeft", caption: "Lost it — go back left", edgeGlow: "left" },
    left: { rotation: 180, icon: "chevronLeft", caption: "Lost it — go back left", edgeGlow: "left" },
    right: { rotation: 0, icon: "chevronRight", caption: "Lost it — go back right", edgeGlow: "right" },
    far_right: { rotation: 0, icon: "chevronRight", caption: "Lost it — go back right", edgeGlow: "right" },
  };
  function currentGuidanceScanPhase() {
    if (guidanceLastEdgePosition && state.guidanceNotVisibleStreak <= GUIDANCE_LOST_GRACE_TICKS) {
      return GUIDANCE_LOST_PHASES[guidanceLastEdgePosition];
    }
    const idx = Math.floor(state.guidanceNotVisibleStreak / GUIDANCE_SCAN_PHASE_TICKS) % GUIDANCE_SCAN_PHASES.length;
    return GUIDANCE_SCAN_PHASES[idx];
  }

  // Renders per the position table: far_left/left/right/far_right get a
  // progressively offset+scaled side chevron (plus a matching edge glow,
  // the primary glanceable "which way" signal), center-but-not-near gets
  // an up chevron, not_visible gets a spinning searching reticle, and
  // found (proximity: near) gets a glowing outline around the model's
  // bounding_box -- falling back to a centered pulse if the model didn't
  // return a confident box that tick (stay graceful rather than show a
  // wrong box). The chevron's pulse speed (CSS custom property, see
  // .guide-chevron-pulse) is the "getting warmer" signal, driven by
  // proximity independent of exact screen position.
  function renderGuidanceOverlay(result) {
    hideAllGuidanceOverlays();

    if (result.position === "not_visible" || !result.target_visible) {
      guidanceLastNormBox = null;
      state.guidanceNotVisibleStreak++;
      const scan = currentGuidanceScanPhase();
      guidanceChevron.style.left = "50%";
      guidanceChevron.style.top = "50%";
      guidanceChevron.style.transform = "translate(-50%, -50%) rotate(" + scan.rotation + "deg) scale(1.15)";
      guidanceChevron.style.color = getCss("--media-ink");
      guidanceChevron.style.setProperty("--pulse-duration", GUIDANCE_PULSE_DURATION.unknown);
      // Read by the reduced-motion rules, which encode proximity as a
      // static size/brightness step instead of a pulse rate.
      guidanceChevron.dataset.proximity = "unknown";
      guidanceChevron.classList.add("visible");
      guidanceWasFound = false;
      if (scan.edgeGlow === "right") guidanceEdgeGlowRight.style.opacity = 0.5;
      else if (scan.edgeGlow === "left") guidanceEdgeGlowLeft.style.opacity = 0.5;
      return;
    }

    state.guidanceNotVisibleStreak = 0;

    if (isGuidanceFound(result)) {
      let box;
      if (result.bounding_box) {
        box = mapNormalizedBoxToScreen(smoothGuidanceBox(result.bounding_box));
      } else {
        // No confident box this tick -- a generic centered pulse rather
        // than a guessed rectangle, and don't let a future real box blend
        // across this gap from whatever the last real box happened to be.
        guidanceLastNormBox = null;
        const rect = guidanceVideo.getBoundingClientRect();
        const size = Math.min(rect.width, rect.height) * 0.35;
        box = { left: rect.width / 2 - size / 2, top: rect.height / 2 - size / 2, width: size, height: size };
      }
      guidanceOutline.style.left = box.left + "px";
      guidanceOutline.style.top = box.top + "px";
      guidanceOutline.style.width = box.width + "px";
      guidanceOutline.style.height = box.height + "px";
      guidanceFoundBadge.textContent = "Found — " + (state.guidanceTarget || "target");
      guidanceOutline.classList.add("visible");
      guidanceFoundBadge.classList.add("visible");
      if (!guidanceWasFound) {
        // Restart the animation from scratch: removing and re-adding the
        // class in one frame is a no-op, so force a reflow between them.
        guidanceOutline.classList.remove("arrive");
        void guidanceOutline.offsetWidth;
        guidanceOutline.classList.add("arrive");
      }
      guidanceWasFound = true;
      return;
    }

    guidanceLastNormBox = null; // left the found state -- don't blend across this gap either
    if (GUIDANCE_LOST_PHASES[result.position]) guidanceLastEdgePosition = result.position;
    const offset = GUIDANCE_ZONE_OFFSET[result.position] || 0;
    const rotation = GUIDANCE_ZONE_ROTATION[result.position] || -90;
    const scale = GUIDANCE_ZONE_SCALE[result.position] || 1;
    guidanceChevron.style.left = (50 + offset) + "%";
    guidanceChevron.style.top = "50%";
    guidanceChevron.style.transform = "translate(-50%, -50%) rotate(" + rotation + "deg) scale(" + scale + ")";
    guidanceChevron.style.color = result.proximity === "medium" ? getCss("--media-safe") : getCss("--media-ink");
    guidanceChevron.style.setProperty("--pulse-duration", GUIDANCE_PULSE_DURATION[result.proximity] || GUIDANCE_PULSE_DURATION.unknown);
    guidanceChevron.dataset.proximity = result.proximity || "unknown";
    guidanceChevron.classList.add("visible");
    guidanceWasFound = false;

    const glowSide = offset < 0 ? guidanceEdgeGlowLeft : offset > 0 ? guidanceEdgeGlowRight : null;
    if (glowSide) glowSide.style.opacity = GUIDANCE_EDGE_GLOW[result.position] || 0;
  }

  // ---- robot view: render /navigate's decision ----
  // The inverse of Guide's job. Guide answers "where is the object, for a
  // person walking"; this answers "what would the robot do next", which is
  // the same question web-twin's Vision Autopilot asks -- except the pixels
  // are a real room instead of the raycaster render. Nothing executes: a
  // photo of your kitchen has no corresponding grid-world state, and driving
  // the simulated robot from it would be meaningless.
  //
  // This is the only check available, without buying the hardware, that says
  // anything about the vision policy's accuracy on real rooms rather than on
  // flat-shaded maze geometry -- see PLAN-sim-hardening.md 3.5.
  const ROBOT_ACTION_ROTATION = { FORWARD: -90, LEFT: 180, RIGHT: 0, REVERSE: 90 };
  const ROBOT_ACTION_OFFSET = { FORWARD: 0, LEFT: -18, RIGHT: 18, REVERSE: 0 };
  const ROBOT_ACTION_ICON = {
    FORWARD: "chevronUp", LEFT: "chevronLeft", RIGHT: "chevronRight",
    REVERSE: "chevronDown", STOP: "warning",
  };
  // One fixed intensity, not a graded scale like GUIDANCE_EDGE_GLOW's --
  // target_direction only has three zones (no "far_left"-style outer
  // tier), so there is nothing to grade against.
  const ROBOT_EDGE_GLOW_OPACITY = 0.5;

  function renderRobotOverlay(result) {
    hideAllGuidanceOverlays();
    // An errored/ended-mission result (driveViaBrainStep's error branch, or
    // a lost /navigate connection) carries no `action` at all -- falling
    // through to the "unrecognized action" default below would paint a big
    // STOP badge that reads as a deliberate stop decision, when nothing
    // decided anything. The ERR/LINK telemetry chip and the caption text
    // already say what actually happened; the overlay just stays empty.
    if (result.error) return;
    // Same problem, different trigger: a "drive via brain" mission that IS
    // running fine but hasn't completed its first tick yet also has no
    // `action` -- MissionRunner's status starts with last_action unset,
    // not "STOP". Only skip when there's also no arrival to show, so a
    // reached-but-somehow-actionless result (shouldn't happen, but cheap to
    // guard) still gets its REACHED badge below.
    if (!result.action && !result.target_reached) return;
    const action = ROBOT_ACTION_ROTATION.hasOwnProperty(result.action) || result.action === "STOP"
      ? result.action : "STOP";

    // Arrival gets its own badge state rather than showing the raw action.
    // The run pauses here, and "STOP" on screen would leave you unable to
    // tell success from a blocked path -- the exact confusion target_reached
    // exists to remove.
    const reached = result.target_reached === true;
    // "not_visible" (and any unexpected value) highlights nothing rather
    // than defaulting to centre -- a lit zone must always mean the model
    // actually reported that zone.
    const zone = result.target_visible ? result.target_direction : null;
    highlightRobotZone(["left", "center", "right"].indexOf(zone) >= 0 ? zone : null, reached);

    // Same edge-glow elements Guide me uses (already reset to opacity 0 by
    // hideAllGuidanceOverlays() above), driven by /navigate's 3-zone
    // target_direction instead of /guidance's 5-zone position -- there's
    // no "far_left"-style outer tier here, just one fixed intensity for
    // "the target is to that side". Suppressed on arrival, same as the
    // chevron below: the REACHED badge carries that state alone.
    if (!reached && zone === "left") guidanceEdgeGlowLeft.style.opacity = ROBOT_EDGE_GLOW_OPACITY;
    else if (!reached && zone === "right") guidanceEdgeGlowRight.style.opacity = ROBOT_EDGE_GLOW_OPACITY;

    robotActionBadge.dataset.action = reached ? "REACHED" : action;
    // 3.132 Stage 3: a person reads the move in words; Engineer mode keeps
    // the verb as sent (the badge's style still keys on the raw action).
    const verb = reached ? t("hud.reached") : actionWords(action);
    document.getElementById("robot-action-verb").textContent = verb.charAt(0).toUpperCase() + verb.slice(1);
    document.getElementById("robot-action-target").textContent = reached
      ? (state.guidanceTarget || "target")
      : (result.target_visible
          ? (state.guidanceTarget || "target") + " visible" + (result.target_direction ? ", " + result.target_direction : "")
          : "target not visible");
    robotActionBadge.classList.add("visible");

    // STOP is the absence of a direction, so showing a chevron for it would
    // be actively misleading -- the badge carries it alone. Same for arrival.
    if (reached || action === "STOP") return;

    guidanceChevron.style.left = (50 + (ROBOT_ACTION_OFFSET[action] || 0)) + "%";
    guidanceChevron.style.top = "50%";
    guidanceChevron.style.transform =
      "translate(-50%, -50%) rotate(" + ROBOT_ACTION_ROTATION[action] + "deg) scale(1.15)";
    guidanceChevron.style.color = action === "FORWARD" ? getCss("--media-safe") : getCss("--media-ink");
    guidanceChevron.style.setProperty("--pulse-duration", GUIDANCE_PULSE_DURATION.unknown);
    guidanceChevron.dataset.proximity = "unknown";
    guidanceChevron.classList.add("visible");
  }

  function renderRobotStatus(result, analyzing) {
    const iconEl = document.getElementById("guide-caption-icon");
    const textEl = document.getElementById("guide-caption-text");
    if (analyzing && !result) { iconEl.innerHTML = ICON.clock; textEl.textContent = "Deciding…"; return; }
    if (!result) { iconEl.innerHTML = ICON.search; textEl.textContent = "Not running."; return; }
    if (result.error) { iconEl.innerHTML = ICON.warning; textEl.textContent = result.error; return; }
    if (result.unconfirmed) { iconEl.innerHTML = ICON.warning; textEl.textContent = result.reasoning; return; }
    if (result.endState) {
      iconEl.innerHTML = result.endState === "cancelled" ? ICON.search : ICON.warning;
      textEl.textContent = result.reasoning;
      return;
    }
    if (result.target_reached === true) {
      iconEl.innerHTML = ICON.target;
      textEl.textContent = "Reached " + (state.guidanceTarget || "the target") +
        " -- paused. " + (result.reasoning || "");
      return;
    }
    iconEl.innerHTML = ICON[ROBOT_ACTION_ICON[result.action] || "search"];
    // The model's stated reason is the thing worth reading here: it is how
    // you tell a correct action from a right answer for a wrong reason.
    textEl.textContent = result.reasoning || "";
  }

  // Same transition-only discipline as announceGuidance(), keyed on the
  // action rather than the zone -- a per-tick live region would interrupt
  // itself continuously.
  let robotLastAnnouncedAction = null;
  function announceRobot(result) {
    const key = result.error ? "error"
      : result.unconfirmed
        ? "unconfirmed|" + ((result._missionStatus.late_confirmation || {}).state || "")
        : result.endState ? "end|" + result.endState
        : (result.target_reached === true ? "reached" : (result.action || "?"));
    if (key === robotLastAnnouncedAction) return;
    robotLastAnnouncedAction = key;
    const msg = result.error
      ? "Decision unavailable. " + (result.error || "")
      : result.unconfirmed || result.endState ? result.reasoning
      : key === "reached"
        ? "Reached " + (state.guidanceTarget || "the target") + ". Search paused."
        : actionWords(key) + ". " + (result.reasoning || "");   // 3.132: words, not the verb
    announce(document.getElementById("guide-announce-polite"), msg);
  }

  const GUIDANCE_CAPTION_ICON = {
    found: "target",
    far_left: "chevronLeft", left: "chevronLeft",
    right: "chevronRight", far_right: "chevronRight",
    center: "chevronUp",
  };

  function renderGuidanceStatus(result, analyzing) {
    const iconEl = document.getElementById("guide-caption-icon");
    const textEl = document.getElementById("guide-caption-text");
    if (analyzing && !result) {
      iconEl.innerHTML = ICON.clock;
      textEl.textContent = "Analyzing…";
      return;
    }
    if (!result) { iconEl.innerHTML = ICON.search; textEl.textContent = "Not running."; return; }
    if (result.error) { iconEl.innerHTML = ICON.warning; textEl.textContent = result.error; return; }
    if (!result.target_visible || result.position === "not_visible") {
      const scan = currentGuidanceScanPhase();
      iconEl.innerHTML = ICON[scan.icon];
      textEl.textContent = scan.caption;
      return;
    }
    iconEl.innerHTML = ICON[isGuidanceFound(result) ? GUIDANCE_CAPTION_ICON.found : (GUIDANCE_CAPTION_ICON[result.position] || "search")];
    textEl.textContent = result.guidance || "";
  }

  // ---- screen-reader announcements ----
  // Guide's entire visible output is geometry: a chevron, two edge glows,
  // a rectangle. None of it has an accessible name, and the caption that
  // paraphrases it is deliberately de-emphasised because the visuals are
  // meant to be the primary channel. For anyone not looking at the screen
  // that ranking inverts completely -- text becomes the only channel --
  // which matters here more than anywhere else in this app, since "point
  // your phone and I'll tell you where the thing is" is close to a
  // canonical assistive use case. The service already returns a
  // human-readable sentence in `guidance`; this speaks it.
  //
  // Announcements fire on TRANSITIONS, never per tick. The analysis loop
  // runs about once a second, and a live region driven off every tick
  // would interrupt itself continuously -- worse than silence. A tick
  // reporting the same zone and proximity as the last announcement says
  // nothing at all.
  const GUIDANCE_ANNOUNCE_MIN_GAP_MS = 1800;
  const ZONE_WORDS = {
    far_left: "far to your left", left: "to your left", center: "straight ahead",
    right: "to your right", far_right: "far to your right",
  };
  const PROXIMITY_WORDS = { near: "close", medium: "nearby", far: "some distance away" };
  let guidanceLastAnnounceKey = null;
  let guidanceLastAnnounceAt = 0;

  // Most screen readers ignore a live-region write that doesn't change the
  // text, so an identical repeated message (found → resume → found) would
  // be silently dropped. Clearing first forces it to register.
  function announce(el, message) {
    el.textContent = "";
    setTimeout(function () { el.textContent = message; }, 50);
  }

  function resetGuidanceAnnouncements() {
    guidanceLastAnnounceKey = null;
    guidanceLastAnnounceAt = 0;
    document.getElementById("guide-announce-polite").textContent = "";
    document.getElementById("guide-announce-assertive").textContent = "";
  }

  // What counts as "the same situation" for announcement purposes. Zone and
  // proximity only -- the wording of `guidance` can vary tick to tick for an
  // unchanged scene (independent LLM calls), and re-reading a reworded
  // sentence describing the same thing is exactly the chatter to avoid.
  function guidanceAnnounceKey(result) {
    if (result.error) return "error";
    if (isGuidanceFound(result)) return "found";
    if (!result.target_visible || result.position === "not_visible") return "searching";
    return (result.position || "?") + "|" + (result.proximity || "?");
  }

  function guidanceAnnounceMessage(result, key) {
    const target = state.guidanceTarget || "the target";
    if (key === "error") return "Guidance unavailable. " + (result.error || "");
    if (key === "found") return "Found " + target + ".";
    if (key === "searching") return "Searching for " + target + ". Keep panning slowly.";
    if (result.guidance) return result.guidance;
    // Fallback for a response with a position but no sentence.
    const zone = ZONE_WORDS[result.position] || "";
    const prox = PROXIMITY_WORDS[result.proximity] || "";
    return target + (zone ? " " + zone : "") + (prox ? ", " + prox : "") + ".";
  }

  function announceGuidance(result) {
    const key = guidanceAnnounceKey(result);
    if (key === guidanceLastAnnounceKey) return; // same situation -- stay quiet
    const now = Date.now();
    // Found is the one state worth interrupting for: it ends the search, so
    // it skips both the pacing floor and the polite queue.
    if (key !== "found" && now - guidanceLastAnnounceAt < GUIDANCE_ANNOUNCE_MIN_GAP_MS) {
      // Deliberately does not record the key. The next eligible tick should
      // still see a change and announce whatever is true by then, rather
      // than swallowing this transition permanently.
      return;
    }
    guidanceLastAnnounceKey = key;
    guidanceLastAnnounceAt = now;
    announce(
      document.getElementById(key === "found" ? "guide-announce-assertive" : "guide-announce-polite"),
      guidanceAnnounceMessage(result, key)
    );
  }

  // ---- haptic (Android-only in practice) + audio (all platforms) cues ----
  // iOS Safari has never implemented the Vibration API (confirmed platform
  // limitation, not a bug) -- navigator.vibrate() below is a real,
  // feature-detected call that will work if this page is ever opened on
  // Android Chrome, but on iOS it silently no-ops. The Web Audio tone
  // system is what actually provides directional feedback on iOS. See
  // PLAN-ar-guidance.md.

  let guidanceAudioCtx = null;
  function ensureGuidanceAudioCtx() {
    if (!guidanceAudioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (Ctx) guidanceAudioCtx = new Ctx();
    }
    if (guidanceAudioCtx && guidanceAudioCtx.state === "suspended") guidanceAudioCtx.resume();
    return guidanceAudioCtx;
  }

  // Guide is meant to be used walking around holding the phone up to scan
  // a room -- without this, the OS dims/locks the screen mid-search on
  // anything longer than a quick glance, same as it would during a video
  // call with no interaction. Best-effort and silent on unsupported
  // browsers (notably iOS Safari pre-16.4) -- Guide works exactly as
  // before there, just without this specific convenience.
  let guidanceWakeLock = null;
  async function requestGuidanceWakeLock() {
    if (!("wakeLock" in navigator)) return;
    const epoch = state.guidanceEpoch;
    try {
      const lock = await navigator.wakeLock.request("screen");
      // 3.76: a stop that ran while this was pending released nothing.
      if (epoch !== state.guidanceEpoch) { lock.release().catch(function () {}); return; }
      guidanceWakeLock = lock;
    } catch (e) { /* best-effort -- e.g. backgrounded before the request resolved */ }
  }
  function releaseGuidanceWakeLock() {
    if (guidanceWakeLock) {
      guidanceWakeLock.release().catch(function () { /* best-effort */ });
      guidanceWakeLock = null;
    }
  }

  // Peak gain for the directional/found tones below, as a fraction of full
  // scale (1.0). Raised from 0.18 -- real-device feedback found the tones
  // too quiet to reliably notice. Roughly doubled rather than maxed out:
  // these fire multiple times a second while searching, so something
  // closer to 1.0 would be fatiguing/jarring rather than a subtle cue.
  // There's no in-app volume control, only the mute toggle (btn-guidance-
  // mute) -- this constant plus the phone's own volume are the only two
  // levers, by design.
  const GUIDANCE_TONE_GAIN = 0.35;

  function playGuidanceTone(freq, pan, durationMs, opts) {
    if (state.guidanceMuted) return;
    const ctx2 = ensureGuidanceAudioCtx();
    if (!ctx2) return;
    try {
      const osc = ctx2.createOscillator();
      const gain = ctx2.createGain();
      const panner = ctx2.createStereoPanner ? ctx2.createStereoPanner() : null;
      osc.type = (opts && opts.type) || "sine";
      osc.frequency.setValueAtTime(freq, ctx2.currentTime);
      if (opts && opts.glideTo) osc.frequency.linearRampToValueAtTime(opts.glideTo, ctx2.currentTime + durationMs / 1000);
      if (panner) panner.pan.setValueAtTime(pan, ctx2.currentTime);
      gain.gain.setValueAtTime(0, ctx2.currentTime);
      gain.gain.linearRampToValueAtTime(GUIDANCE_TONE_GAIN, ctx2.currentTime + 0.02);
      gain.gain.linearRampToValueAtTime(0, ctx2.currentTime + durationMs / 1000);
      osc.connect(gain);
      if (panner) { gain.connect(panner); panner.connect(ctx2.destination); }
      else { gain.connect(ctx2.destination); }
      osc.start();
      osc.stop(ctx2.currentTime + durationMs / 1000 + 0.02);
    } catch (e) { /* best-effort -- never break the guidance loop over audio */ }
  }

  const GUIDANCE_PAN = { far_left: -1, left: -0.5, center: 0, right: 0.5, far_right: 1 };

  // A second, higher confirmation note shortly after the rising glide --
  // reads more unambiguously as a "ta-da" success chime than a single
  // tone, distinct at a glance (well, a listen) from the plain directional
  // tones below. Now that GUIDANCE_FOUND_STREAK_TO_PAUSE is 1, this also
  // only ever plays once per search (polling pauses immediately after),
  // rather than repeating every tick while found.
  function playGuidanceFoundChime() {
    playGuidanceTone(660, 0, 130, { glideTo: 990 });
    setTimeout(function () { playGuidanceTone(990, 0, 160); }, 140);
  }

  function playGuidanceCues(result) {
    try {
      if (navigator.vibrate) {
        if (isGuidanceFound(result)) navigator.vibrate([40, 60, 40, 60, 90]);
        else if (result.position !== "not_visible" && result.target_visible) navigator.vibrate(35);
      }
    } catch (e) { /* best-effort */ }

    if (!result.target_visible || result.position === "not_visible") return;
    const pan = GUIDANCE_PAN[result.position] || 0;
    if (isGuidanceFound(result)) {
      playGuidanceFoundChime();
    } else if (result.proximity === "near") {
      playGuidanceTone(520, pan, 110);
    } else {
      playGuidanceTone(360, pan, 90);
    }
  }

  // ---- robot view: audio/haptic cues keyed to the decision, not proximity ----
  // /navigate has no `proximity` field, so there is nothing to make a
  // Guide-style "getting warmer" pulse/tone mean anything here -- what it
  // does have (an action verb, arrival, an obstacle flag) carries its own
  // real signal instead: a directional tone per action, the same found
  // chime Guide uses on arrival, and a distinct warning buzz on an
  // obstacle. Reuses Guide's existing Web Audio/vibration plumbing
  // (ensureGuidanceAudioCtx/playGuidanceTone/state.guidanceMuted) as-is --
  // only the cue *mapping* is new, not a second audio system.
  const ROBOT_ACTION_TONE = {
    FORWARD: { freq: 440, pan: 0 },
    LEFT: { freq: 440, pan: -0.6 },
    RIGHT: { freq: 440, pan: 0.6 },
    // Descending pitch reads as "moving away" rather than "turning toward" --
    // the one action tone that isn't just a panned copy of the others.
    REVERSE: { freq: 440, pan: 0, glideTo: 260 },
  };

  // A low square-wave double-buzz, deliberately unlike the sine directional
  // tones above and the found chime's rising glide -- an obstacle is a
  // warning, not a direction or a success, and should not be mistaken for
  // either at a glance (well, a listen).
  function playRobotObstacleTone() {
    playGuidanceTone(180, 0, 90, { type: "square" });
    setTimeout(function () { playGuidanceTone(180, 0, 90, { type: "square" }); }, 120);
  }

  function playRobotCues(result) {
    // Same "nothing decided" guard as renderRobotOverlay's -- an errored
    // or not-yet-ticked result has no action to voice, and playing a tone
    // for it would be inventing feedback for a decision that never
    // happened.
    if (result.error || (!result.action && !result.target_reached)) return;

    if (result.target_reached) {
      try { if (navigator.vibrate) navigator.vibrate([40, 60, 40, 60, 90]); } catch (e) { /* best-effort */ }
      playGuidanceFoundChime();
      return;
    }
    if (result.obstacle_ahead) {
      // Haptic reserved for arrival and obstacles only, not every routine
      // tick -- Robot view decides every ~500ms, and buzzing on each one
      // would be a continuous vibration for the length of a walk rather
      // than a meaningful cue. Audio still plays every tick (matching
      // Guide's own while-searching chattiness, muted by the same toggle).
      try { if (navigator.vibrate) navigator.vibrate([80, 40, 80]); } catch (e) { /* best-effort */ }
      playRobotObstacleTone();
      return;
    }
    const tone = ROBOT_ACTION_TONE[result.action];
    if (tone) playGuidanceTone(tone.freq, tone.pan, 90, tone.glideTo ? { glideTo: tone.glideTo } : undefined);
    // No tone for action === "STOP" here (not reached, not obstacle_ahead) --
    // the ambiguous/fallback case (PLAN-ar-guidance.md's schema note: STOP
    // is also the parser's default on a malformed response), same
    // deliberate silence Guide itself falls back to for its own
    // unresolved states.
  }

  // Once "found" holds for this many consecutive ticks, polling pauses
  // entirely (no more paid API calls) -- was 2, requiring a second
  // confirming tick to avoid pausing on a single noisy detection. In
  // practice this backfired: since each ~1s tick is an independent vision
  // call with real per-frame noise (see isGuidanceFound's comment above),
  // a found tick's very next tick would often flicker back to
  // not-found/off-center, resetting the streak to 0 -- so the found
  // badge/outline would flash and immediately get wiped by the next
  // "Analyzing..." with no pause ever happening. Pausing on the first hit
  // trades an occasional false-positive pause (dismissable via "Resume
  // searching") for the outline actually sticking once shown. Camera and
  // the last outline stay on screen either way.
  const GUIDANCE_FOUND_STREAK_TO_PAUSE = 1;
  // Two, not one: Guide's found state is corroborated by a bounding box and
  // a human looking at the screen, while this one silently ends a run, so it
  // is worth one extra tick of confirmation.
  const ROBOT_REACHED_STREAK_TO_PAUSE = 2;

  function pauseGuidanceSearch() {
    state.guidancePaused = true;
    document.getElementById("btn-guidance-resume").classList.add("visible");
    announce(document.getElementById("guide-announce-polite"),
      "Search paused. Activate resume searching to continue.");
  }

  function resumeGuidanceSearch() {
    state.guidancePaused = false;
    state.guidanceCaptionIsAnswer = false;   // the paused caption is not a current answer
    state.guidanceFoundStreak = 0;
    // Clear the transition history so the state we resume into is announced
    // fresh, even if it matches whatever was last spoken before the pause.
    resetGuidanceAnnouncements();
    // A cap-triggered pause (see GUIDANCE_MAX_CALLS in guidanceStep) would
    // otherwise re-trigger on the very next tick -- resuming past it means
    // starting a fresh call budget, same as a brand new Guide session.
    if (state.guidanceCallCount >= guidanceCallCap()) {
      state.guidanceCallCount = 0;
      renderGuidanceBudget();
    }
    document.getElementById("btn-guidance-resume").classList.remove("visible");
    guidanceStep();
  }

  // Safety ceiling on paid API calls for a single Guide session, sized to
  // cover a few minutes of active searching rather than running unattended
  // all day. Originally
  // 200, picked for a ~1s throttle-as-cycle-time approximation (200s ~=
  // 3.3min). The real cycle time is throttle + the /guidance call itself;
  // at Nova Lite's measured ~1.0-1.6s/call plus the 500ms throttle above
  // (~1.7s/cycle typical), 200 calls would run ~5.7min instead -- longer
  // than intended now that the cycle time is actually known. Recalibrated
  // to hit that same ~3.3min window: 200s / ~1.7s =~ 118, rounded to 120.
  // A guess, not a measurement of a full session -- adjust if real Guide
  // sessions end up shorter or longer than that in practice. Reuses the
  // existing pause/"Resume searching" flow rather than a hard stop, since
  // that plumbing already does exactly the right thing here.
  const GUIDANCE_MAX_CALLS = 120;
  // Robot view moved to the same model and throttle as Guide on
  // 2026-08-28 (see ROBOT_THROTTLE_MS above), so the same ~3.3min budget
  // this constant was calibrated for above applies here too -- was 60
  // (~2.5min) back when Robot view paced itself to Sonnet's slower
  // round trip instead. Resume extends it, same as Guide.
  const ROBOT_MAX_CALLS = 120;
  function guidanceCallCap() {
    // 3.76: under Drive via brain a tick is a frame push and a status read,
    // not a paid call; the brain caps its own (vision_max_calls). Pausing
    // here starved the mission of frames until TeleopStall failed it.
    if (state.guidanceViaBrain) return Infinity;
    return state.guidanceMode === "robot" ? ROBOT_MAX_CALLS : GUIDANCE_MAX_CALLS;
  }

  // Skip the paid API call entirely when the phone's orientation sensor
  // says it hasn't moved meaningfully since the last analyzed frame --
  // the framing hasn't changed, so a fresh call would very likely just
  // re-confirm the same answer. Capped at a few consecutive skips so a
  // stationary phone still gets a real re-check periodically (e.g. the
  // target itself could move into/out of frame) rather than freezing on
  // a skip forever. No-ops gracefully when the sensor isn't available
  // (state.guidanceLastOrientation stays null) -- every tick just runs
  // as a real call in that case, same as before this existed.
  const GUIDANCE_STILL_SKIP_DEG_PER_SEC = 3;
  const GUIDANCE_MAX_CONSECUTIVE_SKIPS = 3;

  // Single owner of the HUD budget indicator -- previously three separate
  // "N calls" textContent assignments scattered across start/resume/tick.
  function renderGuidanceBudget() {
    const used = state.guidanceCallCount;
    const cap = guidanceCallCap();
    const pct = Math.min(100, Math.round((used / cap) * 100));
    const fill = document.getElementById("guide-budget-fill");
    fill.style.width = pct + "%";
    fill.classList.toggle("warn", pct >= 80);
    const capText = isFinite(cap) ? String(cap) : "no cap";
    document.getElementById("guidance-call-count").textContent =
      isFinite(cap) ? used + "/" + cap : used + " steps";
    document.getElementById("guide-budget").setAttribute(
      "aria-label", isFinite(cap) ? used + " of " + capText + " vision calls used this session"
        : used + " steps; the brain caps its own calls");
  }

  // The phone hasn't moved, so the previous read still describes what's on
  // screen and no paid call is made. Previously this replaced the caption
  // with skip wording, which read as a stall -- the guidance was still
  // valid, it just hadn't needed refreshing. Now the last answer stays put
  // and the overlay softens to show it's resting rather than live.
  function renderGuidanceSkipped() {
    guidanceChevron.classList.add("steady");
    guidanceOutline.classList.add("steady");
  }

  async function guidanceStep() {
    if (!state.guidanceRunning) return;
    // A tick scheduled at dispatch (below) can fire after the run paused --
    // on arrival, on a mission that ended, at the call cap. It used to
    // dispatch anyway: one more call, a caption reset to "Deciding...", and
    // an answer the paused-at-dispatch guard then dropped, so the HUD sat on
    // "Deciding..." over the reason the run had stopped (found by 3.53's
    // screenshot). resumeGuidanceSearch() clears the pause before calling.
    if (state.guidancePaused) return;
    // Drive-via-brain runs a real MissionRunner mission, which is strictly
    // one action at a time -- the step budget and the failsafes are built
    // on that. Overlapping calls there would have the brain deciding from
    // frames it has already acted past, so that mode stays serial.
    // 3.76: the mode latched at Start, never the live toggle -- one failed
    // liveness probe used to switch a brain walk to paid direct calls.
    const maxInFlight = state.guidanceViaBrain ? 1 : GUIDANCE_MAX_IN_FLIGHT;
    if (state.guidanceInFlight >= maxInFlight) { scheduleGuidanceNext(); return; }

    if (state.guidanceCallCount >= guidanceCallCap()) {
      document.getElementById("guide-caption-icon").innerHTML = ICON.warning;
      document.getElementById("guide-caption-text").textContent = "Call cap reached for this session -- tap Resume to keep going.";
      pauseGuidanceSearch();
      return;
    }

    const isHoldingStill = state.guidanceLastOrientation && state.guidancePanSpeed < GUIDANCE_STILL_SKIP_DEG_PER_SEC;
    if (isHoldingStill && state.guidanceCallCount > 0 && state.guidanceConsecutiveSkips < GUIDANCE_MAX_CONSECUTIVE_SKIPS) {
      state.guidanceConsecutiveSkips++;
      renderGuidanceSkipped();
      scheduleGuidanceNext();
      return;
    }
    state.guidanceConsecutiveSkips = 0;

    const isRobot = state.guidanceMode === "robot";
    // Which run this call belongs to. `guidanceRunning` cannot answer that:
    // it is a boolean, and it is true again the moment the NEXT session
    // starts -- so a call still in flight when you stop would pass the
    // freshness checks below and render the previous session's decision over
    // the new session's camera view. Worse and invisible: it also sets
    // guidanceLastRenderedSeq to its own (higher) seq, which then suppressed
    // the new session's first several real answers. Captured here, in the
    // same synchronous block as the dispatch, and compared on return.
    const epoch = state.guidanceEpoch;
    const seq = ++state.guidanceSeq;
    // Reserved here, in the same synchronous block as the dispatch, so no
    // two overlapping calls can be handed the same frame number. Null
    // when this frame is not being recorded at all.
    // 3.90 E: under Drive via brain the stream pushes the frames and the
    // brain records them; this tick captures nothing and records nothing.
    const streaming = isRobot && state.guidanceViaBrain && !!state.framePush;
    // A walk the brain records is never written from here, stream or not:
    // "Resume searching" after the mission ended would number its frames
    // from 0 over the brain's (review).
    const pageRecords = isRobot && !streaming && !state.recordByBrain;
    const recSeq = (pageRecords && state.recordWalkName) ? state.recordSeq++ : null;
    // Which WALK this frame belongs to, captured in the same synchronous
    // block as its seq. Compared on return -- see recordWalkFrame().
    const recEpoch = state.recordEpoch;
    // A pause that begins DURING this call still gets one final render.
    // `driveViaBrainStep()` itself pauses the run when it sees the mission
    // has ended, and a guard that dropped answers landing in a paused run
    // once dropped that terminal answer by the very pause it had caused:
    // the caption stayed on "Deciding..." over the reason the mission ended
    // (a real rig walk, 2026-09-12, "it eventually got stuck at deciding").
    // Nothing is dispatched while paused (the early return above, 3.53), so
    // that guard is gone rather than kept for a case that cannot happen.
    state.guidanceInFlight++;
    // Budget is reserved at dispatch, not on success. A call that is sent
    // has been paid for whether or not its answer is fresh enough to
    // render, and counting on completion would let the loop dispatch past
    // the cap while calls were still outstanding.
    state.guidanceCallCount += 1;
    renderGuidanceBudget();
    // 3.76: "Deciding..." only while the caption holds no current answer
    // (a run's start, after Resume, after an error) -- with calls pipelined
    // it replaced every answer within one throttle gap.
    if (!state.guidanceCaptionIsAnswer) (isRobot ? renderRobotStatus : renderGuidanceStatus)(null, true);

    // Scheduled here rather than in the finally below: that is the whole
    // change. Pacing the next dispatch on the throttle instead of on this
    // call returning is what lets calls overlap at all.
    scheduleGuidanceNext();

    try {
      const base64 = streaming ? null : captureGuidanceFrame();
      robotSignalCapture();
      const result = (isRobot && state.guidanceViaBrain)
        ? await driveViaBrainStep(base64, epoch)
        : await callGuidanceEndpoint(base64, state.guidanceTarget);
      // Nothing below this line may touch state belonging to a run that is
      // no longer the current one -- not the error streak, not the frame
      // recorder, not the overlay. See `epoch` above.
      if (epoch !== state.guidanceEpoch) return;
      // 3.64 A7: the pending tick was timed at dispatch from the error
      // streak (up to 30 s); the first success after an outage replaces it
      // with the normal throttle instead of sitting out the backoff.
      const recovered = state.guidanceErrorStreak > 0;
      state.guidanceErrorStreak = 0;
      if (recovered) scheduleGuidanceNext({ replace: true });

      // The frame and the answer it got belong together regardless of
      // arrival order, so a recorded walk keeps every pair -- including
      // ones too stale to draw. Dropping them would silently thin a
      // recording that sim/replay_robot.py later plays back frame by
      // frame.
      // 3.76: null outside Drive via brain -- lastTeleopSeq outlives the
      // walk that set it, and a plain walk recorded after one carried it.
      if (pageRecords) recordWalkFrame(base64, result, recSeq, recEpoch,
                                       state.guidanceViaBrain ? state.lastTeleopSeq : null);

      // Everything past here changes what the person sees or the loop
      // believes, so it must not run for an answer that has been overtaken
      // (latency varies per call, so seq 7 can land after seq 9) or for a
      // walk that has since been paused or stopped.
      if (!state.guidanceRunning) return;
      if (seq <= state.guidanceLastRenderedSeq) return;
      state.guidanceLastRenderedSeq = seq;
      state.guidanceCaptionIsAnswer = true;

      if (isRobot) {
        // No found-pause here, deliberately. Guide pauses on arrival
        // because the person has arrived and further calls are waste;
        // robot view is a continuous readout of decisions, and the run
        // ends at the call cap or when you stop it.
        renderRobotOverlay(result);
        renderRobotStatus(result, false);
        renderRobotTelemetry(result);
        announceRobot(result);
        playRobotCues(result);

        // Arrival comes from the service's own target_reached field, never
        // from action === "STOP" -- STOP is also what the model returns for
        // a blocked path, and what the parser defaults to on a malformed
        // response. Same found-streak discipline as Guide so one flaky tick
        // cannot end a walk.
        if (result.target_reached) {
          state.guidanceFoundStreak++;
          if (state.guidanceFoundStreak >= ROBOT_REACHED_STREAK_TO_PAUSE) pauseGuidanceSearch();
        } else {
          state.guidanceFoundStreak = 0;
        }
      } else {
        renderGuidanceOverlay(result);
        renderGuidanceStatus(result, false);
        playGuidanceCues(result);
        announceGuidance(result);

        if (isGuidanceFound(result)) {
          state.guidanceFoundStreak++;
          if (state.guidanceFoundStreak >= GUIDANCE_FOUND_STREAK_TO_PAUSE) pauseGuidanceSearch();
        } else {
          state.guidanceFoundStreak = 0;
        }
      }
    } catch (e) {
      // A previous run's failure must not pace, or discourage, this one --
      // same reasoning as the epoch check on the success path above.
      if (epoch !== state.guidanceEpoch) return;
      // 3.76: a newer call already answered; this older failure says
      // nothing about now -- no error drawn, no backoff.
      if (seq <= state.guidanceLastRenderedSeq) return;
      state.guidanceErrorStreak++;
      // The next tick was already scheduled at the base throttle before
      // this call failed, so the backoff has to replace that timer rather
      // than add to it -- otherwise a failing endpoint keeps getting
      // hammered at 500ms while the backoff sits unused.
      scheduleGuidanceNext({ replace: true });
      if (!state.guidanceRunning || state.guidancePaused) return;
      state.guidanceCaptionIsAnswer = false;
      (isRobot ? renderRobotStatus : renderGuidanceStatus)({ error: e.message }, false);
      if (isRobot) renderRobotTelemetry({ error: e.message });
      // Keyed as "error", so the exponential backoff's repeated failures
      // announce once rather than on every retry.
      (isRobot ? announceRobot : announceGuidance)({ error: e.message });
    } finally {
      // 3.64 A2: only this run's calls count against this run's cap. Stop
      // zeroes the count and bumps the epoch, so a call from before it
      // must not take the new run's count below zero.
      if (epoch === state.guidanceEpoch) state.guidanceInFlight--;
    }
  }

  // Backs off exponentially (capped at 30s) after consecutive failures
  // instead of hammering a possibly-down endpoint every second on
  // someone's phone battery/data -- resets to the normal throttle the
  // moment a call succeeds again (see guidanceErrorStreak reset above).
  function scheduleGuidanceNext(opts) {
    if (!state.guidanceRunning || state.guidancePaused) return;
    // Hidden: the visibilitychange handler cleared the tick on purpose and
    // reschedules on return. A call that lands meanwhile -- a success after
    // an outage (3.64 A7) or a failure's backoff -- must not re-arm it, or a
    // locked phone keeps making paid calls.
    if (document.hidden) return;
    // With calls overlapping, more than one path can want to schedule the
    // next tick. `replace` is for the error path, which needs to push an
    // already-scheduled tick further out; without it a pending timer wins
    // and the caller's delay is silently ignored.
    if (opts && opts.replace && state.guidanceTimerId) {
      clearTimeout(state.guidanceTimerId);
      state.guidanceTimerId = null;
    } else if (state.guidanceTimerId) {
      return;
    }
    // Robot view and Guide share a throttle value now (both on Nova Lite
    // as of 2026-08-28 -- see ROBOT_THROTTLE_MS above), kept as two named
    // constants rather than one shared one so they can diverge again
    // without hunting down every use site.
    const base = state.guidanceMode === "robot" ? ROBOT_THROTTLE_MS : GUIDANCE_THROTTLE_MS;
    const delay = state.guidanceErrorStreak > 0
      ? Math.min(30000, base * Math.pow(2, state.guidanceErrorStreak))
      : base;
    robotStartCountdown(delay);
    state.guidanceTimerId = setTimeout(function () {
      // Cleared before the step runs, so the idempotence guard above sees
      // "no tick pending" and the step it is about to run can schedule the
      // next one.
      state.guidanceTimerId = null;
      guidanceStep();
    }, delay);
  }

  function showGuideStartError(message) {
    const el = document.getElementById("guide-start-error");
    el.textContent = message;
    el.style.display = "";
    updateStopBar();                   // no longer a start's line (3.399.T)
  }

  // ---- fast-pan detection ----
  // Panning the phone faster than the vision model can usefully track
  // produces motion-blurred frames and a jumpy overlay, so this nudges
  // the user to slow down using the phone's orientation sensor (free,
  // continuous, no API cost) rather than anything derived from the
  // throttled /guidance calls themselves.
  //
  // History: started at 10deg/s, briefly tried ~6deg/s after /guidance
  // moved to Nova Lite (reverted the same day -- too aggressive, false
  // "slow down" nudges during normal panning). Both were wrong in the
  // same direction: real-device testing on 2026-08-28 measured a calm,
  // deliberate room-scan -- exactly the motion this feature is supposed
  // to welcome, including the app's own search-sweep telling the user to
  // pan right/down -- at 25-30deg/s, well above either number, so normal
  // use was tripping the warning essentially all the time.
  //
  // Recalibrated 2026-08-28 from the capture cadence itself, not just
  // vibes: a typical phone's rear camera has roughly a 65deg horizontal
  // field of view, and keeping at least 50% overlap between two
  // consecutive analyzed frames -- so the target can't drift clean out of
  // frame between them -- caps the drift budget at half that, ~32.5deg.
  // Captures fire every GUIDANCE_THROTTLE_MS/ROBOT_THROTTLE_MS (500ms),
  // so 32.5deg / 0.5s ~= 65deg/s. That lines up with the same day's
  // measurements: comfortable deliberate scanning tops out around
  // 30-40deg/s (clear margin under it), an actual whip-pan measured
  // 300+deg/s (trips it easily). Using the 500ms capture interval here,
  // not the ~1.7s full round trip (throttle + Nova Lite latency) --
  // that larger number would derive a threshold back down near 19deg/s,
  // right in the over-sensitive range that caused the false positives
  // above. Still a tuning knob, not a settled constant -- adjust the FOV/
  // overlap assumptions above if it under- or over-warns in practice.
  const PAN_SPEED_WARN_DEG_PER_SEC = 65;
  let guidanceOrientationHandler = null;
  let guidanceNoSensorTimerId = null;

  function angleDelta(a, b) {
    // Shortest signed distance from b to a on a 0-360 circle (handles the
    // 359deg -> 1deg wraparound as a 2deg move, not a 358deg one).
    let d = a - b;
    while (d > 180) d -= 360;
    while (d < -180) d += 360;
    return d;
  }

  function updateMotionWarning() {
    const el = document.getElementById("guide-motion-warning");
    el.classList.toggle("visible", state.guidancePanSpeed > PAN_SPEED_WARN_DEG_PER_SEC);
  }

  function handleDeviceOrientation(e) {
    if (e.alpha == null || e.beta == null || e.gamma == null) return;
    if (guidanceNoSensorTimerId) { clearTimeout(guidanceNoSensorTimerId); guidanceNoSensorTimerId = null; }
    const now = performance.now();
    const prev = state.guidanceLastOrientation;
    if (prev) {
      const dt = (now - prev.t) / 1000;
      // Skip stale gaps (tab backgrounded, sensor hiccup) rather than
      // reading them as one huge, meaningless spike in angular speed.
      if (dt > 0 && dt < 1) {
        const dAlpha = angleDelta(e.alpha, prev.alpha);
        const dBeta = e.beta - prev.beta;
        const dGamma = e.gamma - prev.gamma;
        const speed = Math.sqrt(dAlpha * dAlpha + dBeta * dBeta + dGamma * dGamma) / dt;
        // Exponential moving average -- raw sensor deltas are noisy
        // enough to flicker the warning on and off every frame otherwise.
        state.guidancePanSpeed = state.guidancePanSpeed * 0.7 + speed * 0.3;
        updateMotionWarning();
        document.getElementById("guide-pan-readout").textContent = "pan: " + Math.round(state.guidancePanSpeed) + "°/s";
      }
    }
    state.guidanceLastOrientation = { alpha: e.alpha, beta: e.beta, gamma: e.gamma, t: now };
  }

  // iOS 13+ Safari gates DeviceOrientationEvent behind an explicit,
  // gesture-triggered permission prompt; every other browser just fires
  // the event with no ask. Best-effort and silent either way -- this is
  // a nice-to-have nudge, not core functionality, so a denial or an
  // unsupported browser should just mean the warning never shows, never
  // a broken Guide tab.
  async function requestMotionPermissionIfNeeded() {
    const DOE = window.DeviceOrientationEvent;
    if (DOE && typeof DOE.requestPermission === "function") {
      try {
        const result = await DOE.requestPermission();
        return result === "granted";
      } catch (e) {
        return false;
      }
    }
    return !!DOE;
  }

  function startMotionTracking() {
    if (guidanceOrientationHandler) return;
    state.guidancePanSpeed = 0;
    state.guidanceLastOrientation = null;
    document.getElementById("guide-pan-readout").textContent = "pan: waiting…";
    guidanceOrientationHandler = handleDeviceOrientation;
    window.addEventListener("deviceorientation", guidanceOrientationHandler);
    // If not one single event arrives in a few seconds, the browser is
    // granting the permission but never actually delivering data (seen on
    // some Android WebViews/desktop browsers) -- say so explicitly rather
    // than leaving "waiting..." up forever, which looks identical to "just
    // hasn't moved yet."
    guidanceNoSensorTimerId = setTimeout(function () {
      document.getElementById("guide-pan-readout").textContent = "pan: no sensor";
    }, 3000);
  }

  function stopMotionTracking() {
    if (guidanceOrientationHandler) {
      window.removeEventListener("deviceorientation", guidanceOrientationHandler);
      guidanceOrientationHandler = null;
    }
    if (guidanceNoSensorTimerId) { clearTimeout(guidanceNoSensorTimerId); guidanceNoSensorTimerId = null; }
    state.guidancePanSpeed = 0;
    state.guidanceLastOrientation = null;
    document.getElementById("guide-pan-readout").textContent = "pan: --";
    document.getElementById("guide-motion-warning").classList.remove("visible");
  }

  async function startGuidance() {
    // `guidanceRunning` is not set until the bottom of this function, three
    // awaits away (motion permission, getUserMedia, video metadata), so the
    // Start button's own `if (state.guidanceRunning)` guard reads false for
    // both taps of a double-tap and TWO loops start. They share one
    // guidanceEpoch, so neither can orphan the other's calls, and the second
    // beginWalkRecording() renames the walk under the first loop's feet --
    // which is how a frame from the previous walk, with its old wording and
    // its old seq, ended up in the next walk's directory
    // (bottle-opus-4-5-center-third-path-20260902-163923, seq 37). It also
    // doubles the paid call rate against one budget.
    if (state.guidanceRunning || state.guidanceStarting) return;
    state.guidanceStarting = true;
    try {
      await startGuidanceInner();
    } finally {
      state.guidanceStarting = walkStartsVia = false;
    }
  }

  let guidanceBrain = null;          // the autopilot of this walk's start; its stop goes there
  let walkSearchOver = false;        // 3.399.R: its search has ended by itself
  let walkStartsVia = false;         // 3.399.R: tapped with Drive via brain on, not yet handed over
  let guidanceStartOut = false;      // 3.399.T: Drive via brain's start is out, not yet answered

  async function startGuidanceInner() {
    // 3.399.P: Drive via brain is for the robot and the autopilot of this tap.
    // Another address for either, or a STOP, cancels it at its next step; after
    // the last check there is no await before the POST.
    const tapVia = driveViaBrainActive();
    const turn = brainTurn, robot = robotTurn, stops = state.personStops;
    const tap = startTap();                      // 3.399.R
    walkSearchOver = false;
    walkStartsVia = tapVia;
    const turned = function () {
      return turn !== brainTurn || robot !== robotTurn || stops !== state.personStops;
    };
    writeStartLine(startLines.record, null);     // an older start's late answer has no line now
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showGuideStartError(
        "Camera access requires this page to be loaded over https:// or localhost -- " +
        "browsers block it otherwise. This page is currently loaded over " +
        location.protocol + "//" + location.host + "."
      );
      return;
    }
    // Requested first and before any other await -- iOS Safari's "sticky
    // activation" window for a gesture-gated permission prompt can expire
    // after just one prior await (e.g. the getUserMedia call below), so
    // asking in this order gives it the best chance of still counting as
    // user-initiated. Best-effort either way: denied/unsupported just
    // means the warning never shows, never a broken Guide tab.
    if (await requestMotionPermissionIfNeeded()) startMotionTracking();

    try {
      // `ideal`, not `exact`: a device that cannot do 1920x1080 returns its
      // best effort rather than failing outright with OverconstrainedError,
      // which is what `exact` would do to anyone on an older phone. Asking
      // for more than PERCEPTION_MAX_CAPTURE_DIM on purpose -- the encoder
      // downscales to it, and starting above the target means the crop a
      // distant object lands in was sampled from real sensor pixels rather
      // than upscaled from a stream that was already too small.
      state.guidanceStream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: "environment",
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
      });
    } catch (e) {
      showGuideStartError("Camera access failed: " + e.message);
      stopMotionTracking();          // 3.76: started above, for a run that never began
      return;
    }
    // Must happen inside this user-gesture-triggered handler -- iOS's
    // autoplay policy blocks AudioContext creation/resume outside one.
    ensureGuidanceAudioCtx();
    requestGuidanceWakeLock();

    guidanceVideo.srcObject = state.guidanceStream;
    guidanceFullscreen.classList.add("active");
    // 3.76: from here the fullscreen's Close (stopGuidance) is live while
    // this start still awaits -- video metadata, the robot's /health, the
    // primed frame, /mission/start, the brain's /health. Stop bumps the
    // epoch; every await below checks it, so a closed start never carries
    // on into a run with no camera and no one watching.
    const startEpoch = state.guidanceEpoch;
    const closed = function () { return state.guidanceEpoch !== startEpoch; };
    // Closed, or canceled here: the camera and the screen go back as Stop puts
    // them. No mission exists yet, so no /mission/stop goes out.
    const viaBrainOff = function () {
      if (closed()) return true;
      if (!turned()) return false;
      state.guidanceViaBrain = false;
      stopGuidance();
      showToast(t("mission.startCancelled"), "info");
      return true;
    };
    setRobotZonesVisible(state.guidanceMode === "robot");
    updateGuideRotateHint();
    state.guidanceTarget = document.getElementById("guidance-target").value.trim() || "red backpack";
    saveTargetToHistory(state.guidanceTarget);

    // videoWidth/videoHeight are 0 until the stream's metadata actually
    // loads -- capturing or mapping coordinates before then produces a
    // blank frame / NaN math (0 * Infinity), so wait for it explicitly
    // rather than assuming srcObject being set means the video is ready.
    // Moved ahead of the "drive via brain" block below (it used to run
    // after /mission/start) specifically so a real frame can be pushed
    // before the mission exists -- see that block's comment.
    await waitForGuidanceVideoReady();
    if (closed()) return;

    // Phase T3 (PLAN-teleop-robot.md): hand this walk to a real
    // MissionRunner mission instead of a one-off /navigate call per frame.
    // Latched here rather than re-read from driveViaBrainActive() every
    // tick -- the toggle or the brain connection could change mid-walk, and
    // stopGuidance() needs to know whether *this* session actually started
    // a mission, not what the toggle says right now.
    if ((tapVia || driveViaBrainActive()) && viaBrainOff()) return;
    state.guidanceViaBrain = driveViaBrainActive();
    walkStartsVia = false;
    guidanceBrain = brainNow();
    let start = null;                // 3.399.Q: the POST, once it is out
    // Taken, but a STOP or Close came first, or the page has turned to another
    // autopilot or robot: the walk does not begin. Only a stop goes out, and
    // only to the autopilot that took the start.
    const takenForNothing = async function () {
      const stop = closed() || start.stopped();
      const moved = !stop && start.robotMoved();   // 3.399.T: its camera is not that search's
      if (!stop && !moved && start.here()) return false;
      state.streamWalkName = null;   // this start's walk is not the next one's (review)
      if (!closed()) {
        state.guidanceViaBrain = false;
        stopGuidance();
      }
      if (stop || moved) {
        // Start stays off until then: a start sent now could meet this stop.
        const btn = document.getElementById("btn-guidance");
        setButtonBusy(btn, true, "Stopping\u2026");
        try { await stopLateStart(start, moved); }
        finally { setButtonBusy(btn, false); }
      } else showToast(t("mission.startedElsewhere", {stop: start.stopWords()}), "warn");
      return true;
    };
    if (state.guidanceViaBrain) {
      // Checked before /mission/start, not just left to fail on the first
      // frame push: "drive via brain" needs the *robot server* URL (not
      // just the brain URL) pointed at a mode: teleop deployment -- if
      // it's still the plain twin, POST /teleop/frame 404s per frame with
      // no clue why. /health now reports which mode is actually running.
      try {
        const robotHealth = await apiGet("/health");
        if (viaBrainOff()) return;
        if (robotHealth.mode !== "teleop") {
          throw new Error(
            "Robot server URL isn't a teleop deployment (it reports mode: '" +
            (robotHealth.mode || "unknown") + "'). Point Settings' Robot " +
            "server URL at your teleop-robot service instead."
          );
        }
      } catch (e) {
        if (viaBrainOff()) return;
        showGuideStartError("Can't drive via brain: " + e.message);
        state.guidanceViaBrain = false;
        stopGuidance();
        return;
      }
      // Prime a real, fresh frame on the robot server BEFORE the mission
      // exists. Without this, MissionRunner's tick loop starts as soon as
      // /mission/start returns and can call get_camera_frame() before this
      // page's own first guidanceStep() tick has pushed anything -- on a
      // service that's been idle a while, that first tick then reads
      // whatever ancient timestamp TeleopRobot last had (or none at all)
      // and immediately raises TeleopStall, failing the mission before it
      // ever really started. Pushing one frame here guarantees the first
      // tick, whenever it fires, sees something pushed moments ago.
      try {
        await pushTeleopFrame(captureGuidanceFrame());
        if (viaBrainOff()) return;
      } catch (e) {
        if (viaBrainOff()) return;
        showGuideStartError("Could not reach the robot server to prime the first frame: " + e.message);
        state.guidanceViaBrain = false;
        stopGuidance();
        return;
      }
      // A new mission: the last one's late-check watch must never draw
      // its verdict over this session (3.53, review). Whether one WAS
      // watching decides what a refused start resumes: only a check this
      // page was waiting on, never a verdict that finished long before.
      // A resume still in flight counts too: it is about to become a
      // watch, and this start's own resume takes the job over if refused.
      const wasWatchingLate = !!state.lateWatchTimerId || state.lateResumePending;
      stopLateWatch();
      // A refused start leaves the last mission's late check running on
      // the brain (3.53, amendment 1), so watch it again from a fresh
      // status rather than leave its verdict unseen.
      const resumeLateWatch = function () {
        if (!wasWatchingLate || turn !== brainTurn) return;
        // Tied to this moment's watch token: a newer Guide start (which
        // stops the watch, bumping it) makes this answer stale on landing.
        const resumeToken = lateWatchToken;
        state.lateResumePending = true;
        brainApi("GET", "/mission/status").then(function (s) {
          if (resumeToken !== lateWatchToken) return;  // a newer start owns it
          state.lateResumePending = false;
          resumeLateConfirmation(s);
        }, function () {
          if (resumeToken === lateWatchToken) state.lateResumePending = false;
        });
      };
      try {
        // The model picker applies here too, not just to a one-off
        // /navigate call: the brain binds it into the mission's vision_fn,
        // so "Drive via brain" runs the model you chose rather than silently
        // falling back to the service default.
        state.guideEndShown = false;
        // 3.90 E: the brain records this walk from the stream, so it needs
        // the name now; beginWalkRecording() below takes it up.
        state.streamWalkName = null;
        if (recordingActive()) {
          // The brain records this walk itself, which a brain that only
          // forwards recordings to another cannot do (review).
          const h = await brainApi("GET", "/health");
          if (closed()) return;
          if (turned()) throw new Error("canceled");      // said below
          // An older brain has no such field and would refuse record_walk
          // (or, if it ignored it, record nothing): only a yes is a yes.
          if (h.records_streams !== true) {
            throw new Error("this brain cannot record a Drive-via-brain walk itself (it " +
              "stores no walks, or predates 3.90) -- update it, or turn Record this walk off");
          }
          state.streamWalkName = newWalkName();
        }
        const streamExtras = {};
        if (state.streamWalkName) streamExtras.record_walk = state.streamWalkName;
        if (state.drivePolicy === "tiered" && state.frameVote && state.frameVote !== "off") {
          streamExtras.frame_vote = state.frameVote;
        }
        // 3.399.R. A STOP or a Close meanwhile ends these waits.
        const off = function () { return closed() || turned(); };
        const heard = await ownStopsAnswered(tap, off);
        const tooOld = heard && !off() && await autopilotTooOld(guidanceBrain);
        if (closed()) { resumeLateWatch(); return; }
        if (turned()) throw new Error("canceled");        // said below
        if (!heard || tooOld) {
          throw Object.assign(new Error("not started"),
                              { words: t(heard ? "mission.autopilotOld" : "mission.stopNotHeard"), status: 409 });
        }
        start = postStart(Object.assign({
          target_object: state.guidanceTarget,
          // The walk's own policy, not the Sim tab's. "tiered" runs
          // brain/perceive.py's detector and CLIP over these frames inside
          // the brain process and calls /navigate only on a trigger -- the
          // one path in this app where those models see real pixels
          // (PLAN-onboard-perception.md 4.10). A brain without the optional
          // models refuses here, at start, naming the pip command; the
          // catch below surfaces that message rather than letting the walk
          // begin and fail frame by frame.
          policy: state.drivePolicy,
          model_id: state.navigateModelId || null,
          prompt_variant: state.navigatePromptVariant || null,
        }, streamExtras), tap);
        guidanceStartOut = true;
        const inTime = await answeredInTime(start.out).finally(function () {
          guidanceStartOut = false;
          setButtonBusy(document.getElementById("btn-guidance"), false);
        });
        if (!inTime) {
          const shut = closed();
          if (!shut) {
            state.guidanceViaBrain = false;
            stopGuidance();
          }
          startNotAnswered(start, startLines.record, { shut: shut, onFailed: function () {
            if (!startLines.record.busy()) resumeLateWatch();
          } });
          return;
        }
        if (turn === brainTurn) {
          // Only once it is taken, as Home's Start (3.399.M): an older ending's
          // report (3.70) and late check draw nothing from here on, and a
          // refused start leaves an ending that waits for its frame to be told.
          reportToken++;
          stopLateWatch();
        }
        // Closed while the brain was starting it: the Close's own
        // /mission/stop may have landed before the mission existed.
        if (await takenForNothing()) return;
      } catch (e) {
        state.streamWalkName = null;
        const lost = start && startLost(e);        // 3.399.T: said after a Close too
        if (closed()) {
          if (lost) sayStartLost(start, startLines.record);
          return;
        }
        if (lost) {
          state.guidanceViaBrain = false;
          stopGuidance();
          sayStartLost(start, startLines.record);
        } else if (start || !viaBrainOff()) {
          showGuideStartError(startRefusedWords(e)
            || "Could not start the brain-driven mission: " + e.message);
          state.guidanceViaBrain = false;
          stopGuidance();
        }
        resumeLateWatch();
        return;
      } finally {
        if (start && brainStartOut === start.out) brainStartOut = null;
      }
    }

    // A brain deployment that explicitly disables recording (e.g. the
    // teleop-brain stack -- no EFS mount, ALLOW_RECORDING=false, since
    // recording and "drive via brain" are meant to point at different
    // brains -- see cloudformation/teleop-brain.yaml) would otherwise fail
    // every POST /recording/frame with a 403, one per frame, surfaced only
    // as a single easy-to-miss toast on the very first failure and an
    // admin viewer that silently never gains the walk. Checked once up
    // front instead, the same way the "drive via brain" health check above
    // catches a mismatched deployment before wasting a walk on it.
    if (recordingActive()) {
      try {
        const brainHealth = await brainApi("GET", "/health");
        if (closed()) return;
        if (start && await takenForNothing()) return;
        if (!brainHealth.recording_allowed) {
          showGuideStartError(
            "This brain service has recording disabled (no storage attached). " +
            "Point Settings' Brain service URL at a brain deployment with " +
            "recording enabled instead."
          );
          stopGuidance();
          return;
        }
      } catch (e) {
        if (closed()) return;
        if (start && await takenForNothing()) return;
        showGuideStartError("Could not reach the brain service to check recording support: " + e.message);
        stopGuidance();
        return;
      }
    }

    state.guidanceRunning = true;
    state.guidanceCallCount = 0;
    state.guidanceNotVisibleStreak = 0;
    guidanceLastEdgePosition = null;
    state.guidancePaused = false;
    state.guidanceFoundStreak = 0;
    state.guidanceConsecutiveSkips = 0;
    state.guidanceErrorStreak = 0;
    renderGuidanceBudget();
    document.getElementById("btn-guidance-resume").classList.remove("visible");
    updateGuidanceButton();
    resetGuidanceAnnouncements();
    robotLastAnnouncedAction = null;
    announce(document.getElementById("guide-announce-polite"),
      state.guidanceMode === "robot"
        ? "Robot view. Showing the move the robot would make, for " + state.guidanceTarget +
          ". Hold the phone low, about camera height, and walk slowly."
        : "Guiding you to " + state.guidanceTarget + ". Move your phone slowly to scan the room.");
    // Counts against the pacing floor so the first real result doesn't land
    // on top of this one.
    guidanceLastAnnounceAt = Date.now();
    beginWalkRecording();
    if (state.guidanceMode === "robot" && state.guidanceViaBrain) startFramePush(state.guidanceEpoch);
    guidanceStep();
  }

  // 3.76: stopGuidance() ends the wait too. It clears srcObject, so the
  // metadata would never load and a start closed here waited for good,
  // holding guidanceStarting: Start did nothing until a reload.
  let endGuidanceVideoWait = null;
  function waitForGuidanceVideoReady() {
    if (guidanceVideo.videoWidth > 0 && guidanceVideo.videoHeight > 0) return Promise.resolve();
    return new Promise(function (resolve) {
      function done() {
        guidanceVideo.removeEventListener("loadedmetadata", done);
        endGuidanceVideoWait = null;
        resolve();
      }
      endGuidanceVideoWait = done;
      guidanceVideo.addEventListener("loadedmetadata", done);
    });
  }

  // Only releases the camera on explicit Stop / page unload -- backgrounding
  // (visibilitychange) pauses the analysis timer below but leaves the
  // camera live, per PLAN-ar-guidance.md.
  // Returns the autopilot's part, as sayStop() takes it: it speaks only of a
  // failure (undefined: no such part).
  // 3.399.AA: the stop of a walk's search, at the autopilot that drives it.
  function stopWalksSearch(to) {
    stopsMeant++;
    const it = { where: "record", was: walkWas(to), url: to.url, n: ++stopsSent, turn: brainTurn }, turn = brainTurn;
    return stopStartsSearch(to).then(function () {
      if (turn === brainTurn) stopWasTaken(it.n, it.url);
      return {};
    }, function (e) {
      return { spoke: [showToast(t("mission.guideStopFailed", {why: whyOf(e)}), "err")], why: whyOf(e),
               stands: turn === brainTurn ? stopNotTaken(it) : null };
    });
  }
  // What a Stop of that walk does, tapped again once the walk has gone.
  function walkWas(to) {
    const ask = function () {
      return stopWalksSearch(to).then(function (p) { return p.spoke ? p : { worked: true }; });
    };
    return { ask: ask, stop: function () {
      personStopped();
      sayStop(stopRobotToo(true), ask());
    } };
  }
  let recordIsStop = false, recordWas = { stop: null };
  function stopGuidance() {
    let stopping;
    barWasAt = document.getElementById("stop-bar").hidden ? null : barRect();
    if (!stopStandsAt("record")) recordWas = state.guidanceViaBrain ? walkWas(guidanceBrain) : walkStartsVia ? driverWas : { stop: null };
    if (endGuidanceVideoWait) endGuidanceVideoWait();
    stopFramePush();
    state.streamWalkName = null;     // 3.90 E: a start that never began its walk
    endWalkRecording();
    if (state.guidanceViaBrain) {
      // Fire-and-forget, same as recordWalkFrame() -- stopGuidance() isn't
      // async (it runs from a plain onclick), and a failed stop here is not
      // a reason to leave the camera/UI half torn down. /mission/stop
      // always stops the robot too, so the mission ending cleanly matters
      // more than this page's confirmation of it.
      stopping = stopWalksSearch(guidanceBrain);
      state.guidanceViaBrain = false;
    }
    state.guidanceRunning = false;
    state.guideEndShown = false;   // 3.76: a later Sim-tab ending is not this walk's
    if (state.guidanceTimerId) clearTimeout(state.guidanceTimerId);
    state.guidanceTimerId = null;
    stopMotionTracking();
    releaseGuidanceWakeLock();
    if (state.guidanceStream) {
      state.guidanceStream.getTracks().forEach(function (t) { t.stop(); });
      state.guidanceStream = null;
    }
    guidanceVideo.srcObject = null;
    guidanceFullscreen.classList.remove("active");
    setRobotZonesVisible(false);
    document.getElementById("guide-rotate-hint").classList.remove("visible");
    guidanceLastNormBox = null;
    guidanceLastEdgePosition = null;
    state.guidanceNotVisibleStreak = 0;
    state.guidancePaused = false;
    state.guidanceFoundStreak = 0;
    // Calls already in flight will still resolve after this. Bumping the
    // epoch is what orphans them: guidanceRunning is true again as soon as
    // the next session starts, so it cannot tell "this run" from "the run
    // before it", and a late answer used to be drawn over the new session's
    // camera view -- then set guidanceLastRenderedSeq to its own higher
    // seq, silently suppressing the new run's first few real decisions.
    // guidanceStep() captures this at dispatch and compares it on return.
    state.guidanceEpoch++;
    state.guidanceCaptionIsAnswer = false;
    state.guidanceInFlight = 0;
    state.guidanceSeq = 0;
    state.guidanceLastRenderedSeq = 0;
    document.getElementById("btn-guidance-resume").classList.remove("visible");
    hideAllGuidanceOverlays();
    renderGuidanceStatus(null, false);
    resetGuidanceAnnouncements();
    updateGuidanceButton();
    barWasAt = null;
    // 3.399.T: closed with its start still out. Start is off until that is answered.
    if (guidanceStartOut) setButtonBusy(document.getElementById("btn-guidance"), true, t("mission.waitAnswer"));
    if (guidanceAudioCtx && guidanceAudioCtx.state === "running") guidanceAudioCtx.suspend();
    return stopping;
  }

  function updateGuidanceButton() {
    const btn = document.getElementById("btn-guidance");
    const isStop = state.guidanceRunning || stopStandsAt("record");      // 3.399.AA
    if (recordIsStop && !isStop) stopGone(recordWas);
    recordIsStop = isStop;
    if (btn.classList.contains("is-busy")) btn.dataset.idleHtml = isStop ? "Stop" : "Start";      // it keeps its words
    else btn.textContent = isStop ? "Stop" : "Start";
    btn.classList.toggle("active-mode", isStop);
    updateStopBar();
  }

  function updateGuidanceMuteButton() {
    document.getElementById("btn-guidance-mute").innerHTML = state.guidanceMuted ? ICON.volumeOff : ICON.volumeOn;
  }

  // See #guide-rotate-hint's CSS comment for why this is a nudge, not a
  // real orientation lock. Dismissing it now persists: it was previously
  // reset on every startGuidance(), so someone who deliberately prefers
  // portrait had to dismiss the same hint every single session.
  let guideRotateHintDismissed = prefGet(PREF.rotateHintDismissed) === "1";
  function updateGuideRotateHint() {
    const isPortrait = window.innerHeight > window.innerWidth;
    const shouldShow = guidanceFullscreen.classList.contains("active") && isPortrait && !guideRotateHintDismissed;
    document.getElementById("guide-rotate-hint").classList.toggle("visible", shouldShow);
  }
  document.getElementById("btn-guide-rotate-dismiss").onclick = function () {
    guideRotateHintDismissed = true;
    prefSet(PREF.rotateHintDismissed, "1");
    updateGuideRotateHint();
  };

  // Re-sync overlay-dependent absolute positioning (the found-outline's
  // px left/top/width/height) immediately on rotate/resize instead of
  // waiting up to GUIDANCE_THROTTLE_MS for the next analysis tick --
  // rotating the phone should feel instant. The chevron/reticle use %
  // positioning so they're already orientation-safe with no code needed.
  function resyncGuidanceOverlayOnResize() {
    updateGuideRotateHint();
    if (!state.guidanceRunning || !guidanceOutline.classList.contains("visible")) return;
    // Re-run the last render with the last-known result would require
    // caching it; simplest robust fix is to just let the next tick (at
    // most GUIDANCE_THROTTLE_MS away) correct it, but hide the outline
    // immediately so a stale/misaligned box is never shown mid-rotation.
    guidanceOutline.classList.remove("visible");
    guidanceFoundBadge.classList.remove("visible");
  }
  window.addEventListener("resize", resyncGuidanceOverlayOnResize);
  window.addEventListener("orientationchange", resyncGuidanceOverlayOnResize);

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      if (state.guidanceTimerId) { clearTimeout(state.guidanceTimerId); state.guidanceTimerId = null; }
    } else if (state.guidanceRunning && !state.guidanceTimerId) {
      // 3.64 A4: not only when nothing is in flight. Hiding cleared the
      // tick and a success never schedules one, so coming back mid-call
      // stopped the loop for good. guidanceStep() itself waits out the
      // in-flight cap.
      scheduleGuidanceNext();
      // The wake lock itself is auto-released by the browser on
      // backgrounding (spec behavior, not a bug) -- re-request it now that
      // we're back, same as the polling timer just above.
      requestGuidanceWakeLock();
    }
  });
  window.addEventListener("beforeunload", function () {
    if (state.guidanceStream) state.guidanceStream.getTracks().forEach(function (t) { t.stop(); });
  });

  // Shown the first time Start is tapped, before the camera prompt fires,
  // so the chevron/glow/pulse/outline language makes sense before it's
  // actually seen live. Persisted: this used to be a per-page-load flag,
  // which meant an installed PWA re-showed the same four-row explainer on
  // every cold launch. "How it works" on the Guide tab re-opens it
  // deliberately for anyone who wants it again.
  let guidanceOnboardingShown = prefGet(PREF.onboarded) === "1";
  // The same card serves two jobs: the first-run explainer that leads
  // straight into starting the camera, and a "How it works" reference
  // someone opens deliberately later. Only the first should start the
  // camera on dismiss.
  let onboardingIsReview = false;

  function showGuidanceOnboarding(asReview) {
    onboardingIsReview = !!asReview;
    document.getElementById("btn-onboarding-start").textContent =
      onboardingIsReview ? "Close" : "Got it, start";
    document.getElementById("guide-onboarding").classList.add("visible");
  }
  function dismissGuidanceOnboarding(e) {
    const press = presses.of(e);
    if (!onboardingIsReview && (press.again || takenAsStop(press))) return;      // 3.399.AA
    document.getElementById("guide-onboarding").classList.remove("visible");
    if (onboardingIsReview) { onboardingIsReview = false; return; }
    guidanceOnboardingShown = true;
    prefSet(PREF.onboarded, "1");
    startGuidance();
  }
  // Robot view reuses every hard part of Guide -- getUserMedia, the
  // permission and secure-context handling, the fullscreen takeover,
  // orientation re-sync, throttling, the call cap, the backgrounded-tab
  // pause -- and swaps only the route and the renderer. That is why it
  // lives here rather than in the Sim tab, which is also the tab you would
  // load over plain LAN http:// once there is a real Pi, where camera
  // access is blocked outright.
  function setGuidanceMode(mode) {
    state.guidanceMode = mode;
    // A failed-Start error (e.g. last turn's "recording disabled" message)
    // belongs to whichever mode produced it -- #guide-start-error is one
    // shared element, so without this it kept showing after switching to
    // the other mode, where it no longer meant anything.
    document.getElementById("guide-start-error").style.display = "none";
    updateStopBar();                   // and the STOP bar it kept up (3.399.T)
    const isRobot = mode === "robot";
    const guideBtn = document.getElementById("btn-mode-guide");
    const robotBtn = document.getElementById("btn-mode-robot");
    guideBtn.classList.toggle("active-mode", !isRobot);
    robotBtn.classList.toggle("active-mode", isRobot);
    guideBtn.setAttribute("aria-pressed", String(!isRobot));
    robotBtn.setAttribute("aria-pressed", String(isRobot));
    document.getElementById("guide-mode-hint").innerHTML = isRobot
      ? "<b>Robot view</b> shows the move the <i>robot</i> would make from where you\u2019re standing \u2014 nothing moves. Hold the phone low, about camera height."
      : "<b>Guide me</b> steers <i>you</i> to the object with an arrow.";
    updateRecordRow();
    updateDriveViaBrainRow();
    updateModelPickerRow();
    try { localStorage.setItem("guidanceMode", mode); } catch (e) { /* private mode */ }
  }
  document.getElementById("btn-mode-guide").onclick = function () { setGuidanceMode("guide"); };
  document.getElementById("btn-mode-robot").onclick = function () { setGuidanceMode("robot"); };
  // 3.132 Stage 3: Robot view, the recording mode, is the Record tab's
  // default; Guide me is its secondary entry. A device keeps its own choice.
  let savedMode = null;
  try { savedMode = localStorage.getItem("guidanceMode"); } catch (e) { /* private mode */ }
  setGuidanceMode(savedMode === "guide" ? "guide" : "robot");

  document.getElementById("btn-how-it-works").onclick = function () {
    showGuidanceOnboarding(true);
  };

  // 3.399.R: a tap on Record's Stop or Close, of a walk that the autopilot drives
  // or is about to. The page's own calls of stopGuidance() are no tap, and send
  // the robot nothing. Nor does a Close once the walk's search is over; Stop is a
  // Stop whatever the search did. With the page's robot address changed since the
  // start it goes there: that may be the same robot (review).
  function stopWalkTapped(close) {
    const via = state.guidanceViaBrain;
    const counts = via ? !(close && walkSearchOver) : walkStartsVia;
    const tap = counts ? stopRobotToo(via) : null;
    const autopilot = stopGuidance();
    if (close) stopGone(recordWas);          // 3.399.AA: Close goes, also over a start still out
    if (tap) sayStop(tap, autopilot || null);
  }
  function recordStop() {
    if (state.guidanceRunning) stopWalkTapped(false);
    else if (stopStandsAt("record")) standing.was.stop();
    else return null;
    return "stop";
  }
  landOn("btn-guidance", recordStop, function () { return recordWas; });
  clickOn("btn-guidance", function (press) {
    if (recordStop() || takenAsStop(press)) return;
    if (guidanceOnboardingShown) startGuidance();
    else showGuidanceOnboarding();
  });
  document.getElementById("btn-onboarding-start").onclick = dismissGuidanceOnboarding;
  // 3.399.AB: over a camera walk it sends no Stop, so it only closes, at the click.
  landOn("btn-guidance-close", function () {
    if (!state.guidanceViaBrain && !walkStartsVia) return null;
    stopWalkTapped(true);
    return "stop";
  }, function () { return recordWas; });
  clickOn("btn-guidance-close", function () { stopWalkTapped(true); });
  document.getElementById("btn-guidance-mute").onclick = function () {
    state.guidanceMuted = !state.guidanceMuted;
    prefSet(PREF.muted, state.guidanceMuted ? "1" : "0");
    updateGuidanceMuteButton();
  };
  document.getElementById("btn-guidance-resume").onclick = function () { resumeGuidanceSearch(); };

  // ---------- tabs ----------
  // Purely presentational -- toggles which .tab-page is visible and which
  // .tab-btn is marked active. No element ids changed when the panels were
  // grouped into tabs, so nothing else in this file needed to change.

  // 3.132 Stage 3: Home (the mission), Drive (camera, D-pad, map), Record
  // (Guide me and recorded walks) and Settings, which was the header's gear.
  const TAB_NAMES = ["home", "drive", "record", "settings"];
  // Names a device may have saved before: Guide became Record, and Sim's
  // mission panel is Home's ("autonomous" merged into Sim long before).
  // "drive" is a tab again, so it is not an alias.
  const LEGACY_TAB_ALIASES = { guide: "record", sim: "home", autonomous: "home" };

  // Declared here (used only by hideSetupQr()/showSetupQr() down in the
  // "setup sharing" section, well below) rather than nearer that code: the
  // page-load restore at the bottom of this file calls
  // switchTab(savedTab, {restoring:true}) before this script has executed
  // that far, and switchTab -> hideSetupQr() reads this variable. A `let`
  // is in its temporal dead zone until its declaration line actually runs,
  // so declaring it down there threw "Cannot access 'qrHideTimer' before
  // initialization" on every page load that didn't restore straight into
  // the settings tab -- moved up here, ahead of switchTab's first caller,
  // fixes that regardless of which tab a returning user lands on.
  let qrHideTimer = null, qrCountdownTimer = null;

  function switchTab(name, opts) {
    holdEnd("tab");     // 3.219: the D-pad being held leaves with its tab
    document.querySelectorAll(".tab-page").forEach(function (el) {
      el.classList.toggle("active", el.dataset.tab === name);
    });
    document.querySelectorAll(".tab-btn").forEach(function (el) {
      el.classList.toggle("active", el.dataset.tab === name);
      el.setAttribute("aria-selected", el.dataset.tab === name ? "true" : "false");
    });
    // A tab opens at its top (3.398): Settings' longer page left Drive
    // scrolled past its controls.
    if (!(opts && opts.restoring) && document.body.dataset.tab !== name) window.scrollTo(0, 0);
    document.body.dataset.tab = name;
    if (name !== "settings") hideSetupQr();
    maskCodes();        // 3.398: a code shown on one tab is masked again on the next
    if (name === "record") checkVision({ silent: true });     // before the header names it
    renderHeaderConnStatus();
    if (!(opts && opts.restoring)) prefSet(PREF.tab, name);
    // A tab page that was display:none had zero width, so its canvases
    // couldn't measure themselves. This is a no-op where ResizeObserver
    // exists (it fires on its own); it's the actual fix on browsers
    // without it.
    placeAlerts(name);
    relayoutCanvases();
    if (name === "drive") readingTick();     // 3.275: not a poll late
  }
  document.querySelectorAll(".tab-btn").forEach(function (btn) {
    btn.onclick = function () { switchTab(btn.dataset.tab); };
  });

  // ---------- init ----------
  // No server connection yet at page load. render() no-ops until
  // state.lastFrame exists (set once the user taps Connect), and the map
  // comes from GET /world/map rather than from anything this page knows.

  // var: painted before these lines run is fine. Whether the canvas shows a
  // placeholder (painted from the theme's tokens) rather than a frame, and
  // which message -- so a theme change or a resize repaints the same one.
  var fpvPlaceholderMessage = "", fpvShowingPlaceholder = false;
  function renderFpvPlaceholder(message) {
    fpvPlaceholderMessage = message || "";
    fpvShowingPlaceholder = true;
    fpvCtx.fillStyle = getCss("--surface");
    fpvCtx.fillRect(0, 0, FPV_W, FPV_H);
    fpvCtx.fillStyle = getCss("--text-dim");
    fpvCtx.font = "12px " + getCss("--mono");
    fpvCtx.textAlign = "center";
    fpvCtx.fillText(message || "Connect to see the camera view", FPV_W / 2, FPV_H / 2);
  }

  // Re-measures the camera canvas and redraws it if it changed size.
  // Resizing a canvas clears its bitmap, so a redraw here isn't optional.
  // The world map sizes itself in renderMap(), off the map's own dimensions.
  function relayoutCanvases() {
    if (sizeFpvCanvas()) {
      if (state.lastFrame) drawFPV();
      else renderFpvPlaceholder(fpvPlaceholderMessage);
    }
  }

  sizeFpvCanvas();
  renderFpvPlaceholder();
  // 3.132: the placeholder is painted from the theme's tokens, so a change
  // of OS theme repaints it (a real frame is pixels, not theme).
  try {
    window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", function () {
      if (fpvShowingPlaceholder) renderFpvPlaceholder(fpvPlaceholderMessage);
    });
  } catch (e) { /* an old browser without addEventListener on MediaQueryList */ }
  // 3.371: so does the page's own theme control.
  window.addEventListener("vp-theme", function () {
    if (fpvShowingPlaceholder) renderFpvPlaceholder(fpvPlaceholderMessage);
  });


  // 3.371: the Lab console, published at /lab on the deployed site. A twin
  // a robot server served (its picar-robot-origin marker) cannot know where
  // a Lab runs -- through the tunnel /lab is the robot's, and locally 8002
  // may be the simulated body -- so the link is the deployed site's only.
  (function () {
    var a = document.getElementById("lab-link");
    if (a && document.querySelector('meta[name="picar-robot-origin"]')) a.parentNode.style.display = "none";   // .btn-row is flex: [hidden] alone would lose
  })();
  setEmptyState(document.getElementById("brain-log"), BRAIN_EMPTY[0], BRAIN_EMPTY[1]);
  setEmptyState(document.getElementById("log"), LOG_EMPTY[0], LOG_EMPTY[1]);

  if (window.ResizeObserver) {
    const canvasObserver = new ResizeObserver(relayoutCanvases);
    // 3.398.B: and whatever takes height from the view.
    [".drive-view", "header", "#env-banner", "#drive-top", "#drive-controls", ".tab-bar"].forEach(function (sel) { canvasObserver.observe(document.querySelector(sel)); });
    window.addEventListener("resize", relayoutCanvases);      // a height alone changes none of them
  } else {
    window.addEventListener("resize", relayoutCanvases);
  }
  // 3.458.B: an observer of sizes answers a frame later; this one before any
  // frame or tap sees the pad moved.
  new MutationObserver(relayoutCanvases).observe(document.getElementById("env-banner"),
    { attributes: true, attributeFilter: ["class"], childList: true });
  if (window.IntersectionObserver) {
    new IntersectionObserver(function (seen) {
      document.body.classList.toggle("pad-on-screen", seen[seen.length - 1].isIntersecting);
    }).observe(document.getElementById("drive-controls"));
  }

  // ---------- restore prior session ----------
  // Precedence for both URL fields: whatever the user last used > a
  // convention-based default derived from this page's own origin > empty.
  // A remembered value always wins, since it's the only one that reflects
  // a setup actually known to work on this device.

  const cfgServerUrlEl = document.getElementById("cfg-server-url");
  const cfgUrlEl = document.getElementById("cfg-url");
  const cfgBrainUrlEl = document.getElementById("cfg-brain-url");

  // If this page is being served BY robot/server.py itself (the ECS
  // deployment, or local `uvicorn robot.server:app`), rather than opened
  // as a local file:// page, the robot server IS this page's own origin --
  // prefill the field instead of making the user type an IP.
  if (location.protocol !== "file:") {
    // 3.203: only a robot server marks its own page (robot/server.py injects
    // <meta name="picar-robot-origin">); a static host (the deployed twin on
    // CloudFront) is not a robot, and polling its /frame and /battery is a
    // 403 per poll on a first-run page. No marker: the field stays empty
    // and nothing connects until the person saves a robot.
    if (document.querySelector('meta[name="picar-robot-origin"]')) {
      cfgServerUrlEl.value = location.origin;
    }

    // Best-effort default for the vision service URL too, based on this
    // project's own documented conventions (README.md/CLAUDE.md), not a
    // guess: local dev always runs vision-analyze on :8080 alongside the
    // twin's :8000 (see "local smoke test" in README); the real ECS
    // deployment shares one NLB/hostname between the twin (:8000) and the
    // vision service (the shared ALB's default port, no suffix). Still
    // just a starting point -- editable, and won't be right for one-off
    // setups like a path-prefixed local reverse proxy.
    // Not on a page the robot serves (3.398, noVisionHere()).
    cfgUrlEl.value = conventionalVisionUrl();
    derivedEndpoints["cfg-url"] = cfgUrlEl.value;
  }

  const savedServerUrl = prefGet(PREF.serverUrl);
  // 3.132 Stage 3B: read before prefillTesterSecrets() below takes a setup
  // link's parameters off the address.
  const firstRunWanted = !savedServerUrl && !["secret", "robotSecret", "brainSecret", "visionUrl",
    "serverUrl", "brainUrl"].some(function (k) { return new URLSearchParams(location.search).has(k); });
  const savedVisionUrl = prefGet(PREF.visionUrl);
  const savedBrainUrl = prefGet(PREF.brainUrl);
  if (savedServerUrl) cfgServerUrlEl.value = savedServerUrl;
  if (savedVisionUrl) cfgUrlEl.value = savedVisionUrl;
  // The autopilot's address: the saved one, else the guess from the robot's
  // (3.398; it was this host's :8001 whatever the page, wrong behind the
  // tunnel, where the autopilot is at /brain). Only a starting point.
  const guessedBrainUrl = guessBrainUrl(cfgServerUrlEl.value);
  cfgBrainUrlEl.value = savedBrainUrl || guessedBrainUrl;
  if (robotServesThisPage()) derivedEndpoints["cfg-brain-url"] = guessBrainUrl(location.origin);
  // An address saved before 3.398 that is just the guess counts as one.
  const savedBrainAuto = prefGet(PREF.brainAuto);
  brainAutoUrl = !savedBrainUrl ? guessedBrainUrl
    : savedBrainAuto !== null ? savedBrainAuto
    : savedServerUrl && savedBrainUrl === guessedBrainUrl ? savedBrainUrl : "";

  // The model picker's options come from the vision service, so it can only
  // be filled once that URL exists. setGuidanceMode() runs during init well
  // before this point, so its own attempt finds an empty #cfg-url and bails
  // -- this is the call that actually populates the picker on a normal page
  // load, and the URL's change handler below covers the picker being pointed
  // somewhere new afterwards.
  updateModelPickerRow();

  // The vision URL was previously the one setting nothing remembered, so
  // it had to be re-typed after every reload even though its secret was
  // already being persisted right next to it.
  cfgUrlEl.addEventListener("change", function () {
    tidyAddress("vision");
    dropMovedCode("vision");
    renderVisionNote();
    prefSet(PREF.visionUrl, this.value.trim());
    renderHeaderConnStatus();
    renderEndpointNote();
    // A new service may offer a different model set (the allow-list is
    // server-side, deliberately), so re-ask rather than keeping stale options.
    state.navigateModelsLoaded = false;
    resetNavigateModelOptions();
    fetchNavigateModels();
  });
  cfgServerUrlEl.addEventListener("change", function () {
    tidyAddress("robot");
    dropMovedCode("robot");
    renderEndpointNote();
    prefSet(PREF.serverUrl, this.value.trim());
  });
  cfgBrainUrlEl.addEventListener("change", function () {
    tidyAddress("brain");
    setBrainAutoUrl("");           // the person's own now, or empty: guessed again
    dropMovedCode("brain");
    renderEndpointNote();
    prefSet(PREF.brainUrl, this.value.trim());
  });

  // An unknown or missing saved tab opens Home, the default.
  const savedTab = LEGACY_TAB_ALIASES[prefGet(PREF.tab)] || prefGet(PREF.tab);
  switchTab(savedTab && TAB_NAMES.indexOf(savedTab) !== -1 ? savedTab : "home", { restoring: true });

  // Developer readouts: the exact call count and the pan-speed meter. Both
  // are instrumentation for working on this page, not information a person
  // using Guide has any use for, so they're off by default and gated by a
  // single body class the CSS keys off.
  const debugToggleEl = document.getElementById("cfg-debug-readouts");
  function applyDebugReadouts(on) {
    document.body.classList.toggle("debug-readouts", on);
    debugToggleEl.checked = on;
    document.getElementById("connection-advanced").open = on;      // 3.398
    applyDriveView();                                              // 3.398.B
    if (joystickInPlay()) updateJoystick();
  }
  // 3.132 Stage 2A: Engineer mode changes the page's voice, so whatever the
  // script wrote is written again in the new one (the markup's op-only and
  // eng-only copies follow the body class on their own).
  function revoice() {
    renderRecordStatus();
    renderDriveViaBrainStatus();
    updateBrainControls();
    renderBrainPolicyHint();
    redrawVoicedStatus();
    renderVisionNote();
    // Only what is still current: a brain that stopped answering keeps its
    // "unreachable" line, never its last good status (review).
    if (state.brainConnected && !state.brainLost && state.lastBrainStatus) {
      renderBrainStatus(state.lastBrainStatus);
    }
    if (state.connected && state.lastAuthorityHealth) renderAuthority(state.lastAuthorityHealth);
    renderBattery();
    renderHeaderMode();
    renderSchedules();
    if (lastHealthProbe) renderHealthLine(lastHealthProbe[0], lastHealthProbe[1]);
  }
  applyDebugReadouts(prefGet(PREF.debugReadouts) === "1");
  debugToggleEl.addEventListener("change", function () {
    prefSet(PREF.debugReadouts, this.checked ? "1" : "0");
    applyDebugReadouts(this.checked);
    revoice();
  });


  // ---------- setup sharing ----------
  // A QR of the existing magic link (see prefillTesterSecrets below), which
  // is a better delivery vehicle than pasting that URL into a chat: it
  // doesn't persist in someone's message history, and there's nothing to
  // retype. It is still the secrets in visual form, though, so it is
  // revealed on an explicit tap rather than sitting in Settings
  // permanently, and it takes itself back down after a minute.
  const QR_REVEAL_MS = 60000;

  // Why the connection failed, in the words of whatever actually failed.
  //
  // Two genuinely different situations were being reported identically:
  // the request never arrived (wrong URL, server down, CORS), and the
  // server answered with a precise complaint. Only the first is worth
  // advice about networks and origins; repeating it for the second sends
  // someone to check three things that are already fine while the real
  // answer sits in the message they were told to ignore.
  // What failed, how it should look, and whether it is worth interrupting
  // someone about.
  //
  // Everything here used to be one red "Not connected" plus a toast
  // reading "Couldn't reach the robot server" -- which was shown, at one
  // point, directly above a panel explaining that the server was running.
  // A state that needs no action should not be styled as a fault or
  // announce itself, and a state that does need action should say which.
  function connectFailure(url, e, silent) {
    const host = url.replace(/^https?:\/\//, "").split("/")[0];

    if (!e.status) {
      return {
        state: "err", label: "Not connected",
        detail: silent ? t("robot.unreachableQuiet", {url: url})
          : t("robot.unreachableDetail", {url: url, why: e.message}),
        toast: t("robot.unreachable"),
      };
    }

    // A teleop server has no camera of its own -- it serves whatever frame
    // a phone last pushed, so before a walk it has nothing to give. That is
    // the normal resting state of a correctly configured deployment, not a
    // fault, and there is nothing for anyone to do about it here. Neutral
    // styling, no toast: Robot view connects this itself when it starts
    // pushing frames.
    if (e.status === 503 && /frame/i.test(e.message)) {
      return {
        state: "idle", label: "Waiting for a walk",
        detail: t("robot.waitingDetail", {host: host}),
        toast: null,
      };
    }

    if (e.status === 401 && !state.serverSecret) {      // 3.398: none typed is not a wrong one
      return {
        state: "err", label: t("code.neededLabel"),
        detail: t("robot.codeNeededDetail", {host: host}),
        toast: t("robot.secretRejected"),
      };
    }

    if (e.status === 401 || e.status === 403) {
      return {
        state: "err", label: t("code.wrongLabel"),
        detail: t("robot.secretRejectedDetail", {host: host}),
        toast: t("robot.secretRejected"),
      };
    }

    return {
      state: "err", label: "Not connected",
      detail: t("robot.errorDetail", {host: host, status: e.status, why: e.message}),
      toast: t("robot.error"),
    };
  }

  function setupLinkParts() {
    return {
      visionSecret: document.getElementById("cfg-secret").value.trim(),
      robotSecret: document.getElementById("cfg-server-secret").value.trim(),
      brainSecret: document.getElementById("cfg-brain-secret").value.trim(),
      visionUrl: document.getElementById("cfg-url").value.trim(),
      serverUrl: document.getElementById("cfg-server-url").value.trim().replace(/\/$/, ""),
      brainUrl: document.getElementById("cfg-brain-url").value.trim().replace(/\/$/, ""),
    };
  }

  // Mirrors the default computed during init, so the two stay in step.
  function conventionalVisionUrl() {
    if (location.protocol === "file:" || robotServesThisPage()) return "";
    const isLocalHost = location.hostname === "localhost" || location.hostname === "127.0.0.1";
    return isLocalHost
      ? location.protocol + "//" + location.hostname + ":8080"
      : location.protocol + "//" + location.hostname;
  }

  function buildSetupUrl() {
    const p = setupLinkParts();
    const params = new URLSearchParams();
    if (p.visionSecret) params.set("secret", p.visionSecret);
    if (p.robotSecret) params.set("robotSecret", p.robotSecret);
    if (p.brainSecret) params.set("brainSecret", p.brainSecret);
    // The vision URL is worth carrying when it differs from what the
    // recipient's own page would derive (a tunnel, a path-prefixed proxy).
    // When it matches, omitting it keeps the payload short, which is what
    // decides the QR's version and therefore how big its modules are.
    if (p.visionUrl && p.visionUrl !== conventionalVisionUrl()) {
      params.set("visionUrl", p.visionUrl);
    }
    // The robot server is this page's own origin in every normal
    // deployment and the recipient derives that themselves, so it only
    // earns its payload length when pointed somewhere else.
    if (p.serverUrl && p.serverUrl !== location.origin) params.set("serverUrl", p.serverUrl);
    // Only worth carrying once someone has actually connected to a brain:
    // an unused derived default would cost QR payload for nothing.
    if (p.brainUrl && prefGet(PREF.brainUrl)) params.set("brainUrl", p.brainUrl);
    const qs = params.toString();
    return location.origin + location.pathname + (qs ? "?" + qs : "");
  }

  function hideSetupQr() {
    document.getElementById("qr-reveal").hidden = true;
    if (qrHideTimer) { clearTimeout(qrHideTimer); qrHideTimer = null; }
    if (qrCountdownTimer) { clearInterval(qrCountdownTimer); qrCountdownTimer = null; }
  }

  function showSetupQr() {
    if (location.protocol === "file:") {
      showToast(t("share.fileUrl"), "err");
      return;
    }
    const url = buildSetupUrl();
    let code;
    try {
      code = qrEncode(url);
    } catch (e) {
      showToast(t("share.tooLong"), "err");
      return;
    }
    const reveal = document.getElementById("qr-reveal");
    // Unhide before measuring: a hidden container reports clientWidth 0,
    // which would silently pin every screen to the fallback size.
    reveal.hidden = false;
    const frame = document.querySelector(".qr-frame");
    const avail = Math.max(220, frame.clientWidth - 24); // minus .qr-frame padding
    qrRenderToCanvas(document.getElementById("qr-canvas"), code.matrix, avail);

    const p = setupLinkParts();
    const carried = [];
    if (p.visionSecret) carried.push("vision secret");
    if (p.robotSecret) carried.push("robot secret");
    if (p.brainSecret) carried.push("brain secret");
    const what = carried.length
      ? "Carries the " + carried.join(" and ") + "."
      : "No secrets are configured, so this only opens the app.";

    const meta = document.getElementById("qr-meta");

    let remaining = Math.round(QR_REVEAL_MS / 1000);
    const tick = function () {
      meta.innerHTML = escapeHtml(what) +
        '<br><span class="qr-countdown">Hides in ' + remaining + 's</span>';
    };
    tick();
    qrCountdownTimer = setInterval(function () {
      remaining -= 1;
      if (remaining >= 0) tick();
    }, 1000);
    qrHideTimer = setTimeout(hideSetupQr, QR_REVEAL_MS);
  }

  document.getElementById("btn-show-qr").onclick = showSetupQr;
  document.getElementById("btn-hide-qr").onclick = hideSetupQr;

  // ---------- tester debug capture ----------
  // For a build handed to a group of remote testers, "it broke" with no
  // further detail is hard to act on. Every uncaught error/rejection gets
  // appended to a small ring buffer in localStorage; "Copy debug info" in
  // Settings bundles the last 20 of those plus basic context into one
  // paste-able block for a bug report, no screen recording required.
  // 3.399.D: enough to diagnose with -- the twin's version, both servers'
  // health (control/health.py's verdict list, as the Settings check reads
  // it) and revision, the modes, the mission's line, the last refusal and
  // the autopilot's log, its last LOG_KEPT lines. Picked field by field, never a
  // whole server answer: no map, no picture, no code, no address (a server
  // is named by kind: addressKind()). Every access code this page holds is
  // then scrubbed from the text, then scrubSecrets()'s patterns (every URL's
  // address, query and fragment; header and key= values), and any long
  // base64 run, in case an error message carried one. A clipboard that
  // refuses shows the text in a box to select (a phone has no console).
  function twinVersion() {
    const base = document.querySelector("base[href]");
    const m = base && /\/v\/([^/]+)\/?/.exec(base.getAttribute("href"));
    return m ? m[1] : "unversioned";
  }
  function healthSummary(url, probe, problemOf) {
    const out = { where: addressKind(url) };   // review: a kind, never the address
    if (probe.status !== "ok") {
      out.health = probe.status;
      if (probe.problem) out.problem = probe.problem;
      return out;
    }
    const body = probe.body || {}, ident = body.identity || {};
    const problem = problemOf(body);
    out.health = problem ? "unhealthy" : "ok";
    if (problem) out.problem = problem;
    out.version = ident.version || null;
    out.revision = ident.git_revision || null;
    return out;
  }
  function heldCodes() {
    const codes = [];
    ["wiz-robot-secret", "cfg-server-secret", "cfg-brain-secret", "cfg-secret"].forEach(function (id) {
      const el = document.getElementById(id);
      if (el && el.value.trim()) codes.push(el.value.trim());
    });
    [state.serverSecret, state.brainSecret].forEach(function (c) { if (c) codes.push(String(c)); });
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (/secret/i.test(key) && localStorage.getItem(key)) codes.push(localStorage.getItem(key));
      }
    } catch (e) { /* best-effort */ }
    return codes.filter(function (c) { return c.length >= 3; })
      .sort(function (a, b) { return b.length - a.length; });
  }
  // Codes under 3 characters are not scrubbed by value: one or two letters
  // would blank them inside ordinary words. scrubSecrets() still takes them
  // where they follow a header or a key=.
  function scrubDebug(text) {
    heldCodes().forEach(function (code) { text = text.split(code).join("[access code]"); });
    return scrubSecrets(text).replace(/data:[a-z]+\/[\w.+-]+;base64,[A-Za-z0-9+/=]*/gi, "[removed]")
      .replace(/[A-Za-z0-9+/=]{200,}/g, "[removed]");
  }
  // Each read of the copy is given up after DEBUG_READ_MS (review): a server
  // that never answers must not hold the copy for good. The copy names what
  // timed out.
  var DEBUG_READ_MS = 4000;
  function readInTime(read) {
    const ctl = new AbortController();
    const timer = setTimeout(function () { ctl.abort(); }, DEBUG_READ_MS);
    return read(ctl.signal).then(function (value) { return { value: value, late: ctl.signal.aborted }; },
                                 function () { return { value: null, late: ctl.signal.aborted }; })
      .finally(function () { clearTimeout(timer); });
  }
  async function debugInfoText() {
    let errors = [];
    try { errors = JSON.parse(localStorage.getItem(DEBUG_LOG_KEY) || "[]"); } catch (e) { /* best-effort */ }
    const robotUrl = state.serverUrl || addressOf("robot");
    const brainUrl = state.brainUrl || addressOf("brain");
    const gen = brainPollGen;
    const reads = await Promise.all([
      readInTime(function (signal) { return probeHealth(robotUrl, codeOf("robot") || state.serverSecret || "", signal); }),
      readInTime(function (signal) { return probeHealth(brainUrl, codeOf("brain") || state.brainSecret || "", signal); }),
      state.brainConnected ? readInTime(function (signal) { return brainApi("GET", "/mission/status", null, signal); })
        : Promise.resolve(null),
    ]);
    const late = [];
    const probes = ["robot health", "autopilot health"].map(function (what, i) {
      if (reads[i].late) { late.push(what); return { status: "timed out" }; }
      return reads[i].value;
    });
    // The last status seen, unless the autopilot answered in time and no
    // Stop or end of watching came meanwhile (then its answer is stale, and
    // must not rewrite the log this page kept).
    let status = state.lastBrainStatus;
    if (reads[2] && reads[2].late) late.push("autopilot status");
    else if (reads[2] && reads[2].value && gen === brainPollGen) { status = reads[2].value; keepBrainLog(status); }
    const robotBody = probes[0].status === "ok" ? probes[0].body || {} : (state.lastAuthorityHealth || {});
    const refusal = robotBody.watchdog ? robotBody.last_stop_reason : robotBody.last_refusal;
    const mission = status ? {
      running: !!status.running, job: status.job || null, outcome: readOutcome(status).outcome,
      cancelled_by: readOutcome(status).cancelledBy, reason: status.error || status.end_reason || null,
      last_decision: status.last_reasoning || null,
      policy: status.policy || null, picker_policy: state.brainPolicy || null,
      step: status.step == null ? null : status.step, max_steps: status.max_steps || null,
      mission_id: status.mission_id || null, target: status.target_object || null,
      refusals: refusalsWords(status),
    } : null;
    const kept = state.brainLogKept;
    const log = status && kept.mission === (status.mission_id || null) ? kept.lines.slice() : [];
    const text = JSON.stringify({
      twin: { version: twinVersion(), where: addressKind(location.href),
              mode: engineerMode() ? "engineer" : "standard",
              user_agent: navigator.userAgent, timestamp: new Date().toISOString() },
      robot: Object.assign(healthSummary(robotUrl, probes[0], robotProblem),
                           { mode: robotBody.mode || state.robotMode || null }),
      autopilot: healthSummary(brainUrl, probes[1], brainProblem),
      timed_out: late,
      mission: mission,
      last_refusal: refusal ? { reason: refusal.reason || null, detail: refusal.detail || null,
                                driver: refusal.driver || null,
                                seconds_ago: typeof refusal.seconds_ago === "number"
                                  ? Math.round(refusal.seconds_ago * 10) / 10 : null } : null,
      log: log,
      errors: errors,
    }, null, 2);
    return scrubDebug(text);
  }
  // One copy at a time: a second tap while it gathers does nothing (review).
  // Where the browser has ClipboardItem, the clipboard is written in the tap
  // itself with the text still to come, so a browser that grants it only
  // during a tap (Safari) keeps the grant; else, or if that write fails,
  // writeText once the text is ready, and then the box to select.
  // A copy that cannot be gathered says so and frees the guard (second review).
  let debugGathering = false;
  function copyDebugInfo(statusEl, box) {
    if (debugGathering) return;
    function failed(e) {
      try { statusEl.textContent = t("debug.failed", {why: (e && e.message) || "unknown error"}); }
      catch (e2) { statusEl.textContent = "Couldn't gather the details."; }
    }
    debugGathering = true;
    let gathered;
    try {
      box.hidden = true;
      statusEl.textContent = t("debug.gathering");
      gathered = debugInfoText();
    } catch (e) {
      debugGathering = false;
      failed(e);
      return;
    }
    gathered.catch(function () { /* said below */ });
    const clip = navigator.clipboard;
    function writeText(text) {
      if (!clip || !clip.writeText) throw new Error("no clipboard");
      return clip.writeText(text);
    }
    let wrote;
    if (clip && clip.write && typeof ClipboardItem === "function") {
      try {
        wrote = clip.write([new ClipboardItem({ "text/plain": gathered.then(function (text) {
          return new Blob([text], { type: "text/plain" });
        }) })]);
      } catch (e) { wrote = Promise.reject(e); }
      wrote = wrote.catch(function () { return gathered.then(writeText); });
    } else {
      wrote = gathered.then(writeText);
    }
    wrote = wrote.then(function () { return true; }, function () { return false; });
    (async function () {
      try {
        const text = await gathered;           // a rejection is said below
        let errors = 0;
        try { errors = JSON.parse(text).errors.length; } catch (e) { /* best-effort */ }
        if (await wrote) {
          statusEl.textContent = t("debug.copiedWhat");
          showToast(errors ? t("debug.copiedErrors", {n: errors}) : t("debug.copied"), "ok");
        } else {
          box.value = text;
          box.hidden = false;
          box.focus();
          box.select();
          statusEl.textContent = t("debug.selectIt");
        }
      } catch (e) {
        failed(e);
      } finally {
        debugGathering = false;
      }
    })();
  }
  document.getElementById("btn-copy-debug").onclick = function () {
    copyDebugInfo(document.getElementById("copy-debug-status"), document.getElementById("copy-debug-text"));
  };
  // 3.399.D: the result line's two buttons. Its copy says how it went on the
  // line itself.
  document.getElementById("btn-result-debug").onclick = function () {
    copyDebugInfo(document.getElementById("eng-result-status"), document.getElementById("eng-result-text"));
  };
  document.getElementById("btn-result-log").onclick = function () {
    const log = document.getElementById("brain-log");
    log.scrollIntoView({ block: "start" });
    log.focus({ preventScroll: true });
  };

  // ---------- tester onboarding: magic-link secret prefill ----------
  // For handing this build to a group of testers, a shareable link that
  // carries the shared secret(s) as query params means nobody has to be
  // told "go copy this value into Settings." Saved to localStorage after
  // the first load, so the link only needs to be opened once -- revisiting
  // the plain URL (or a home-screen bookmark) keeps working after that.
  // The query string is stripped from the address bar immediately after
  // reading it, so the secret doesn't linger visibly there or get carried
  // along if someone re-shares the link straight from their address bar.
  let setupLinkRobot = false;      // 3.398: a link that names a robot connects its autopilot too
  (function prefillTesterSecrets() {
    // localStorage can throw in some private-browsing modes -- never let
    // that take down the rest of page init (icons, header status) below.
    try {
      const params = new URLSearchParams(location.search);
      const urlSecret = params.get("secret");
      const urlRobotSecret = params.get("robotSecret");
      const urlBrainSecret = params.get("brainSecret");
      // The setup QR also carries the service URLs, since the
      // convention-derived defaults computed above are wrong for plenty of
      // real setups (a tunnel, a path-prefixed proxy) -- and the point of
      // scanning is to have nothing left to type.
      const urlVisionUrl = params.get("visionUrl");
      const urlServerUrl = params.get("serverUrl");
      const urlBrainUrl = params.get("brainUrl");
      // 3.76: a link that moves a service to ANOTHER origin without that
      // service's own secret must not inherit the secret saved here -- the
      // page auto-connects on load, so it would go straight to whatever host
      // the link named. That service's saved secret is dropped and Settings
      // asks for it; a link to the same origin (the setup QR) keeps it.
      const originOf = function (u) {
        try { return new URL(u, location.href).origin; } catch (e) { return null; }
      };
      const moved = [];
      [[urlVisionUrl, urlSecret, "cfg-url", "vp_cfg_secret", "svc.vision"],
       [urlServerUrl, urlRobotSecret, "cfg-server-url", "vp_cfg_server_secret", "svc.robot"],
       [urlBrainUrl, urlBrainSecret, "cfg-brain-url", "vp_cfg_brain_secret", "svc.brain"]]
        .forEach(function (row) {
          const linkUrl = row[0], linkSecret = row[1], field = document.getElementById(row[2]);
          if (!linkUrl || linkSecret) return;
          if (originOf(linkUrl) !== originOf(field ? field.value : "")) {
            if (localStorage.getItem(row[3])) moved.push(row[4]);
            localStorage.removeItem(row[3]);
          }
        });
      if (moved.length) {
        setTimeout(function () {
          showToast(t("setup.moved", {what: moved.map(function (k) { return t(k); }).join(t("svc.and"))}), "warn");
        }, 0);
      }
      if (urlSecret) localStorage.setItem("vp_cfg_secret", urlSecret);
      if (urlRobotSecret) localStorage.setItem("vp_cfg_server_secret", urlRobotSecret);
      if (urlBrainSecret) localStorage.setItem("vp_cfg_brain_secret", urlBrainSecret);
      if (urlVisionUrl) localStorage.setItem(PREF.visionUrl, urlVisionUrl);
      if (urlServerUrl) localStorage.setItem(PREF.serverUrl, urlServerUrl);
      if (urlBrainUrl) localStorage.setItem(PREF.brainUrl, urlBrainUrl);
      if (urlSecret || urlRobotSecret || urlBrainSecret || urlVisionUrl || urlServerUrl || urlBrainUrl) {
        history.replaceState(null, "", location.pathname + location.hash);
      }

      const cfgSecretEl = document.getElementById("cfg-secret");
      const cfgServerSecretEl = document.getElementById("cfg-server-secret");
      const cfgBrainSecretEl = document.getElementById("cfg-brain-secret");
      const savedSecret = localStorage.getItem("vp_cfg_secret");
      const savedRobotSecret = localStorage.getItem("vp_cfg_server_secret");
      const savedBrainSecret = localStorage.getItem("vp_cfg_brain_secret");
      if (savedSecret) cfgSecretEl.value = savedSecret;
      if (savedRobotSecret) cfgServerSecretEl.value = savedRobotSecret;
      if (savedBrainSecret) cfgBrainSecretEl.value = savedBrainSecret;
      // Applied to the fields directly: the restore block above already ran
      // and read localStorage before these query params were stored.
      if (urlVisionUrl) document.getElementById("cfg-url").value = urlVisionUrl;
      if (urlServerUrl) document.getElementById("cfg-server-url").value = urlServerUrl;
      if (urlBrainUrl) {
        document.getElementById("cfg-brain-url").value = urlBrainUrl;
        setBrainAutoUrl("");           // the link's own, never the guess (3.398)
      }
      if (urlBrainSecret) setBrainCodeAuto(false);
      setupLinkRobot = !!(urlServerUrl || urlRobotSecret);

    } catch (e) { /* best-effort -- localStorage unavailable, just skip prefill */ }
  })();

  // 3.398: each saved code belongs to the address saved with it. Then the
  // autopilot's follow the robot's, which a link may just have moved.
  Object.keys(SERVICES).forEach(function (name) {
    if (codeOf(name)) codeHome[name] = addressOf(name) || NO_HOME;
    const field = serviceField(name, "code");
    // Typed by hand: remembered too, and entered for whatever is connected next.
    field.addEventListener("input", function () {
      codeHome[name] = null;
      if (name === "brain") setBrainCodeAuto(false);
    });
    field.addEventListener("change", function () { prefSet(SERVICES[name].saved, this.value.trim()); });
  });
  const savedCodeAuto = prefGet(PREF.brainCodeAuto);
  brainCodeAuto = savedCodeAuto !== null ? savedCodeAuto === "1"
    : codeOf("brain") === codeOf("robot") && mayCarryCode(addressOf("robot"), addressOf("brain"));
  // Tried at load once a person has connected here, or a link named a robot.
  const brainWanted = !!(prefGet(PREF.brainUrl) || prefGet(PREF.brainAuto) || setupLinkRobot || firstRunWanted);
  if (brainWanted && addressOf("robot")) followRobot(addressOf("robot"));
  renderVisionNote();

  renderTargetHistory();
  renderHeaderConnStatus();

  // After applyStaticIcons() (called near the top), which stamps the
  // button's data-icon="volumeOn" default and would otherwise overwrite a
  // restored muted state.
  state.guidanceMuted = prefGet(PREF.muted) === "1";
  updateGuidanceMuteButton();

  // Last, so it runs after prefillTesterSecrets() above has populated the
  // secret fields -- connect() reads cfg-server-secret, and a deployment
  // that requires one would otherwise auto-connect without it and fail.
  // Reconnecting here rather than leaving every control disabled behind a
  // Connect button on a tab the user has to go find: the URL is either
  // remembered or derived from this page's own origin, so in the common
  // case there is nothing left to ask. Failure is quiet and non-blocking
  // (see connect()'s `silent`); the manual button remains the retry path.
  // 3.398: and the autopilot with it, except where nobody ever connected
  // one: a failure on every load would be noise to a robot that has none.
  if (firstRunWanted) showFirstRun(true);

  // The brain is optional, so its silent attempt is only made when a URL
  // was actually remembered from a previous session -- the derived
  // localhost:8001 default should not produce a failure message on every
  // load for the many setups that run no brain service at all.
  const brainPolicyEl = document.getElementById("brain-policy");
  const savedPolicy = prefGet(PREF.brainPolicy);
  if (savedPolicy === "vision" || savedPolicy === "frontier" || savedPolicy === "tiered"
      || savedPolicy === "explore") {
    state.brainPolicy = savedPolicy;
    state.brainPolicyChosen = true;
    brainPolicyEl.value = savedPolicy;
    // A remembered "vision" has to bring the Guide tab's pickers back with
    // it, or the panel names a model nobody can see or change.
    updateModelPickerRow();
  }
  // 3.364: the dropdown shows the policy a Find will run, saved or default
  // (its first option is not the default).
  brainPolicyEl.value = state.brainPolicy;
  startStateReady = true;               // 3.399.B
  updateBrainControls();
  const recordToggleEl = document.getElementById("cfg-record-walk");
  state.recordWalk = prefGet(PREF.recordWalk) === "1";
  recordToggleEl.checked = state.recordWalk;
  updateRecordRow();
  const driveViaBrainToggleEl = document.getElementById("cfg-drive-via-brain");
  state.driveViaBrain = prefGet(PREF.driveViaBrain) === "1";
  driveViaBrainToggleEl.checked = state.driveViaBrain;
  const drivePolicyEl = document.getElementById("cfg-drive-policy");
  const savedDrivePolicy = prefGet(PREF.drivePolicy);
  if (savedDrivePolicy === "vision" || savedDrivePolicy === "tiered") {
    state.drivePolicy = savedDrivePolicy;
    drivePolicyEl.value = savedDrivePolicy;
  }
  const streamFpsEl = document.getElementById("cfg-stream-fps");
  const savedFps = prefGet(PREF.streamFps);
  if (savedFps === "2" || savedFps === "4" || savedFps === "8") {
    state.streamFps = Number(savedFps);
    streamFpsEl.value = savedFps;
  }
  const frameVoteEl = document.getElementById("cfg-frame-vote");
  const savedVote = prefGet(PREF.frameVote);
  if (savedVote === "off" || savedVote === "2of3" || savedVote === "3of5") {
    state.frameVote = savedVote;
    frameVoteEl.value = savedVote;
  }
  updateDriveViaBrainRow();
  if (brainWanted && addressOf("robot")) connectAll({ silent: true });
  else {
    if (addressOf("robot")) connect({ silent: true });
    if (prefGet(PREF.brainUrl)) connectBrain({ silent: true });
  }
  startBrainLiveness();
  startBoardHealth();
  renderEnvBanner();
  renderEndpointNote();
})();
