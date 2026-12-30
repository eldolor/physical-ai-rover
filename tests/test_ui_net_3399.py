# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD: `web-twin/js/net.js` by itself, in a real browser, with a `fetch()` that answers
when the test says. What the page does with it is in `test_ui_stop_queue_3399.py`."""
import re

import pytest

pytest.importorskip("playwright")

from tests.test_ui import browser, twin_server  # noqa: F401,E402
from tests.twin_sources import TWIN  # noqa: E402

# `asked`: every request, with answer() and fail(). `log`: what happened, in order.
START = """async () => {
  const { createNet, createTaps } = await import("/js/net.js");
  window.log = []; window.asked = []; window.faults = [];
  const fetcher = (url, opts) => new Promise((yes, no) => {
    const o = opts || {}, one = { path: new URL(url, "http://a").pathname, m: o.method || "GET", ended: false };
    log.push(one.m + " " + one.path);
    one.answer = (body, status) => yes(new Response(JSON.stringify(body), { status: status || 200 }));
    one.fail = (e) => no(e);
    if (o.signal) {
      const end = () => { one.ended = true; log.push("end " + one.path); no(o.signal.reason); };
      if (o.signal.aborted) end(); else o.signal.addEventListener("abort", end);
    }
    asked.push(one);
  });
  window.net = createNet(fetcher, () => "http://a/", (e) => faults.push(String(e)));
  window.createTaps = createTaps;
  window.tick = (ms) => new Promise((r) => setTimeout(r, ms || 0));
  window.A = "http://a"; window.B = "http://b";
  window.get = (path, opts, how) => {
    const g = { said: "waits" };
    g.done = net.send(A + path, opts || {}, how).then(
      (r) => { g.status = r.status; return r.json().then((b) => { g.said = b; }); }).catch((e) => { g.said = "failed: " + (e.message || e); });
    return g;
  };
  window.post = (path, how, at) => net.send((at || A) + path, { method: "POST" }, how);
}"""


@pytest.fixture
def net(browser, twin_server):  # noqa: F811
    page = browser.new_page()
    page.goto(twin_server + "/manifest.json")
    page.evaluate(START)
    yield lambda body: page.evaluate("async () => {" + body + "}")
    assert page.evaluate("faults") == []
    page.close()


def test_a_stop_is_handed_over_first_and_then_the_reads_go(net):
    log = net("""for (const p of ["/a", "/b", "/c", "/d"]) get(p);
                 post("/stop", { room: 4 }); return log;""")
    assert log == ["GET /a", "GET /b", "GET /c", "GET /d", "POST /stop"], "4 open are left alone"
    log = net("""get("/e"); post("/stop", { room: 4 }); return log.slice(5);""")
    assert log[:2] == ["GET /e", "POST /stop"] and sorted(log[2:]) == [f"end /{c}" for c in "abcde"]


def test_dropped_reads_are_asked_again_two_at_a_time_once_the_stop_is_answered(net):
    got = net("""const g = ["/a", "/b", "/c", "/d", "/e"].map((p) => get(p));
                 post("/stop", { room: 4 });
                 await tick(50); const before = log.filter((l) => l.startsWith("GET")).length;
                 asked[5].answer({}); await tick(20);
                 const first = asked.slice(6).map((o) => o.path), open = net.open();
                 asked[6].answer({ n: 6 }); await tick(20); const next = asked.slice(8).map((o) => o.path);
                 for (let i = 7; i < 11; i++) { asked[i].answer({ n: i }); await tick(20); }
                 return { before, first, open, next, said: g.map((x) => x.said), last: net.open(), n: asked.length };""")
    assert got == {"before": 5, "first": ["/a", "/b"], "open": [2, 3], "next": ["/c"],
                   "said": [{"n": 6}, {"n": 7}, {"n": 8}, {"n": 9}, {"n": 10}], "last": [0, 0], "n": 11}


def test_a_stop_that_is_never_answered_holds_the_reads_for_a_second(net):
    got = net("""["/a", "/b", "/c", "/d", "/e"].forEach((p) => get(p)); post("/stop", { room: 4 });
                 await tick(800); const early = asked.length; await tick(400); return [early, asked.length];""")
    assert got == [6, 8]


def test_a_newer_stop_holds_them_on(net):
    got = net("""["/a", "/b", "/c", "/d", "/e"].forEach((p) => get(p)); post("/stop", { room: 4 });
                 ["/f", "/g", "/h", "/i"].forEach((p) => get(p)); post("/stop", { room: 4 });
                 asked[5].answer({}); await tick(20); const n = asked.length; asked[10].answer({}); await tick(20);
                 return [n, asked.length];""")
    assert got == [11, 13], "the first Stop's answer is not the newest one's"


def test_its_caller_ends_a_read_that_is_out_or_waits(net):
    got = net("""const c = new AbortController(), d = new AbortController();
                 const out = get("/out", { signal: d.signal }); d.abort(new Error("limit")); await tick();
                 const g = get("/a", { signal: c.signal });
                 ["/b", "/c", "/d", "/e"].forEach((p) => get(p)); post("/stop", { room: 4 }); await tick();
                 c.abort(new Error("limit")); await tick(); const open = net.open();
                 asked[asked.length - 1].answer({}); await tick(20);
                 return { out: out.said, g: g.said, open, again: asked.slice(7).map((o) => o.path) };""")
    assert got == {"out": "failed: limit", "g": "failed: limit", "open": [1, 4], "again": ["/b", "/c"]}


def test_a_request_that_never_settles_counts_no_longer_once_it_is_ended(net):
    """An iPhone's request to a host that went away may never settle, even once aborted (3.232.B)."""
    got = net("""const { createNet } = await import("/js/net.js"), c = new AbortController(), said = [];
                 const n = createNet(() => new Promise(() => {}), () => "http://a/", (e) => said.push(e));
                 n.send(A + "/health", { signal: c.signal }).catch(() => said.push("told"));
                 n.send(A + "/action", { method: "POST", signal: c.signal }); const before = n.open();
                 c.abort(); await tick(20); return [before, n.open(), said];""")
    assert got == [[2, 0], [0, 0], []]


def test_a_dropped_reads_own_limit_can_stand_still(net):
    got = net("""const said = []; get("/health", {}, { waits: (w) => said.push(w) });
                 ["/b", "/c", "/d", "/e"].forEach((p) => get(p)); const stop = post("/stop", { room: 4 });
                 const first = said.slice(); asked[5].answer({}); await tick(20); return [first, said];""")
    assert got == [[True], [True, False]]


def test_it_says_that_reads_were_dropped(net):
    got = net("""["/a", "/b", "/c", "/d"].forEach((p) => get(p)); post("/stop", { room: 4 }); const none = net.drops();
                 get("/e"); post("/stop", { room: 4 }); return [none, net.drops()];""")
    assert got == [0, 1]


def test_two_that_hang_again_do_not_hold_the_others(net):
    got = net("""["/a", "/b", "/c", "/d", "/e"].forEach((p) => get(p)); post("/stop", { room: 4 }); asked[5].answer({});
                 await tick(800); const early = asked.length; await tick(400); const then = asked.length;
                 await tick(1000); return [early, then, asked.length, net.open()];""")
    assert got == [8, 10, 11, [5, 0]]


def test_a_read_dropped_twice_has_its_whole_second_again(net):
    got = net("""["/a", "/b", "/c"].forEach((p) => get(p)); post("/stop", { room: 1 }); asked[3].answer({});
                 await tick(600); post("/stop", { room: 1 }); asked[6].answer({});
                 await tick(600); const early = asked.length; await tick(600); return [early, asked.length];""")
    assert got == [9, 10]


def test_a_read_dropped_in_its_body_has_the_body_of_the_second_asking(net):
    """Its status was told already, so the second one's must be the same."""
    got = net("""const body = () => { let c; const s = new ReadableStream({ start(x) { c = x; } }); return [s, c]; };
                 const [s1] = body();
                 const real = Response; const g = get("/a"), h = get("/b");
                 window.Response = function () { return new real(s1, { status: 200 }); }; asked[0].answer({});
                 const [s2] = body(); window.Response = function () { return new real(s2, { status: 200 }); }; asked[1].answer({});
                 window.Response = real; await tick(20);
                 ["/c", "/d", "/e"].forEach((p) => get(p)); const stop = post("/stop", { room: 4 }); asked[5].answer({});
                 await tick(20); asked[6].answer({ again: 1 }); asked[7].answer({ again: 2 }, 503); await tick(20);
                 return [asked[6].path, g.status, g.said, asked[7].path, h.status, h.said];""")
    assert got == ["/a", 200, {"again": 1}, "/b", 200, "failed: the answer changed as it was asked again"]


def test_the_read_that_is_kept_is_never_dropped(net):
    got = net("""const g = get("/mission/status", {}, { keep: true });
                 ["/b", "/c", "/d", "/e"].forEach((p) => get(p)); post("/stop", { room: 4 }); await tick();
                 const ended = asked[0].ended; asked[0].answer({ ok: 1 }); await tick(20); return [ended, g.said];""")
    assert got == [False, {"ok": 1}]


def test_the_count_is_of_an_address_and_ends_with_the_body(net):
    got = net("""const g = post("/action"); post("/action", null, B); const out = [net.open()];
                 ["/a", "/b", "/c"].forEach((p) => get(p));
                 post("/stop", { room: 4 }, B); out.push(asked.filter((o) => o.ended).length);      // 2 open there
                 asked[0].answer({ executed: true }); const r = await g; await tick(20);
                 out.push(net.open(), (await r.json()).executed); return out;""")
    assert got == [[2, 0], 0, [5, 0], True]


def test_a_fetch_that_throws_throws_to_its_caller(net):
    got = net("""const { createNet } = await import("/js/net.js");
                 const n = createNet(() => { throw new Error("no fetch"); }, () => "http://a/", () => {});
                 try { n.send(A + "/stop", { method: "POST" }, { room: 4 }); return "sent"; } catch (e) { return [e.message, n.open()]; }""")
    assert got == ["no fetch", [0, 0]]


def test_the_cap_is_of_one_address_and_a_place_is_freed_once(net):
    got = net("""const t = createTaps(2), a = t.take(A), b = t.take(A), out = [!!a, !!b, !!t.take(A), !!t.take(B)];
                 a.done(); a.done(); out.push(!!t.take(A), !!t.take(A)); return out;""")
    assert got == [True, True, False, True, True, False]


def test_every_request_to_the_two_servers_goes_through_it():
    """A fetch() of its own would not be counted, and no Stop could drop it. The vision
    service's three have their own address."""
    app = (TWIN / "app.js").read_text(encoding="utf-8")
    code = "\n".join(line.split("//")[0] if "://" not in line else line for line in app.splitlines())
    bare = re.findall(r"(?<![.\w])fetch\((.*)", code)
    assert [b.split(",")[0].split("(")[0] for b in bare] == ['url + "/health"', "deriveServiceUrl", "deriveServiceUrl"], bare
    kept = [line for line in app.splitlines() if re.search(r"brainApi\(.*, true\)", line)]
    assert len(kept) == 1 and '"/mission/status"' in kept[0]
