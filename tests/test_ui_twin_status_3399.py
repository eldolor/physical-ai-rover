# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.B: Home's card agrees with Start, server text in plain words, and the
full-screen camera view's text is readable over any scene
(docs/plans/ros-alignment/3.399-twin-ux.md, criteria 1, 2 and 12; the Log
says how each is measured).

Against a live simulator robot server and autopilot that need a dummy code.
The page is the robot's own. Each test was seen to fail on the page before
3.399.B, and `evaluations/twin-ux-3399/B/mutants.py` puts each fix back.
The two tests of a second Stop tap came later: what they fail on is in
`evaluations/twin-ux-3399/AA/`.
"""

import contextlib
import json
import os
import re
import urllib.request
from urllib.parse import urlsplit

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.conftest import REPO_ROOT  # noqa: E402
from tests.test_ui import _json, browser, free_port, twin_server  # noqa: F401,E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402
from tests.test_ui_stage3b import _live  # noqa: E402

CODE = "dummy-code-1234"
WRONG = "dummy-wrong-0000"
PHONE = {"width": 430, "height": 740}
expect = sync_api.expect

# Server words a person must never read in standard mode (criterion 1),
# beside the M5 deny-list.
RAW = re.compile(r"Failed to fetch|Load failed|NetworkError|x-app-secret|WORLD_MODE|HTTP \d{3}|"
                 r"\babort", re.I)

VISIBLE = r"""() => {
  const out = [], vis = el => el && el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  for (const root of [document.querySelector('#tab-home'), document.querySelector('header')]) {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      const t = n.textContent.replace(/\s+/g, " ").trim(), p = n.parentElement;
      if (t && p && !["SCRIPT", "STYLE", "OPTION"].includes(p.tagName) && vis(p)) out.push(t);
    }
  }
  // Every toast, also one still fading in or out.
  for (const el of document.querySelectorAll('.toast')) out.push(el.textContent);
  return out.join(" | ");
}"""


def _env(cwd, robot_port):
    return {**os.environ, "PYTHONPATH": str(REPO_ROOT), "APP_SHARED_SECRET": CODE,
            "ROBOT_URL": f"http://127.0.0.1:{robot_port}", "VISION_URL": "http://127.0.0.1:9",
            "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": str(cwd / "interventions")}


@contextlib.contextmanager
def _stack(cwd):
    rp, bp = free_port(), free_port()
    env = _env(cwd, rp)
    with _live("robot.server:app", rp, env, cwd) as robot:
        with _live("control.brain_server:app", bp, env, cwd) as brain:
            yield robot, brain


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    """Shared: no test here moves its robot or shuts it down."""
    with _stack(tmp_path_factory.mktemp("status-3399")) as s:
        yield s


@pytest.fixture
def own_stack(tmp_path):
    """A test's own, for one that searches or shuts the robot down."""
    with _stack(tmp_path) as s:
        yield s


@pytest.fixture
def home(browser):  # noqa: F811
    made = []

    def open_(stack, *, robot=None, brain=None, robot_code=CODE, brain_code=CODE, engineer=False,
              page_from=None, seed=None, plant=None):
        """`seed`: more saved settings; `plant(page)` runs before the page opens."""
        more = seed or {}
        ctx = browser.new_context(viewport=PHONE, legacy_tab=None)
        seed = {"vp_active_tab": "home", "vp_debug_readouts": "1" if engineer else "0",
                "vp_server_url": robot or stack[0], "vp_cfg_server_secret": robot_code,
                "vp_brain_url": brain or stack[1], "vp_cfg_brain_secret": brain_code, **more}
        ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                            % _json(seed))
        page = ctx.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        if plant:
            plant(page)
        page.goto(page_from or stack[0], wait_until="load")
        page.wait_for_function("() => !!document.body.dataset.tab")
        made.append((ctx, page))
        return page
    yield open_
    for ctx, page in made:
        assert not page.errors, page.errors
        ctx.close()


def plain_home(page):
    text = page.evaluate(VISIBLE)
    assert jargon_hits(text) == [], (jargon_hits(text), text)
    assert not RAW.search(text), text
    return text


def card_says(page, pattern, timeout=15000):
    page.wait_for_function(
        "(rx) => { const c = document.getElementById('mission-card');"
        " return c && c.checkVisibility() && new RegExp(rx).test(c.textContent); }",
        arg=pattern, timeout=timeout)
    return page.locator("#mission-card").inner_text()


START = "#btn-brain-mission"
FIX = "#btn-card-fix"


# ---------- criterion 1: the card agrees with Start ----------

def test_ready_says_ready_and_start_is_on(home, stack):
    page = home(stack)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    assert "Ready" in card_says(page, "Ready")
    expect(page.locator(FIX)).to_be_hidden()
    plain_home(page)


STATES = {
    # state: (open_ kwargs, the card's words, whether a button fixes it)
    "wrong_code": ({"robot_code": WRONG, "brain_code": WRONG}, r"access code", True),
    "robot_code": ({"robot_code": WRONG}, r"robot didn.t accept the access code", True),
    "brain_code": ({"brain_code": WRONG}, r"autopilot didn.t accept the access code", True),
    "robot_unreachable": ({"robot": "dead"}, r"Can.t reach the robot", True),
    "brain_unreachable": ({"brain": "dead"}, r"Can.t reach the autopilot", True),
}


@pytest.mark.parametrize("case", list(STATES))
def test_start_off_is_said_on_the_card_with_one_fix(home, stack, case):
    kw, words, fixes = STATES[case]
    kw = {k: (f"http://127.0.0.1:{free_port()}" if v == "dead" else v) for k, v in kw.items()}
    page = home(stack, **kw)
    text = card_says(page, words)
    expect(page.locator(START)).to_be_disabled()
    assert "Ready" not in text
    page.wait_for_timeout(1500)          # a late answer must not bring Ready back
    assert "Ready" not in page.locator("#mission-card").inner_text()
    expect(page.locator(START)).to_be_disabled()
    expect(page.locator("#brain-connect-hint")).to_be_hidden()    # said once, on the card
    plain_home(page)
    if fixes:
        expect(page.locator(FIX)).to_be_visible()
        expect(page.locator(FIX)).to_have_text("Open Settings")
        page.click(FIX)
        assert page.evaluate("() => document.body.dataset.tab") == "settings"


def test_after_shut_down_the_card_says_so_and_start_is_off(home, own_stack):
    page = home(own_stack)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click("#btn-settings")
    expect(page.locator("#btn-shutdown")).to_be_enabled(timeout=10000)
    page.click("#btn-shutdown")
    page.click("#btn-shutdown-yes")
    page.click("#tab-btn-home")
    text = card_says(page, "shut down")
    # True whether the robot's computer is off or still answering (the stub).
    assert "restart" in text and "back on" not in text
    assert "Ready" not in text
    expect(page.locator(START)).to_be_disabled()
    expect(page.locator(FIX)).to_be_hidden()      # Settings cannot switch it back on
    plain_home(page)


def test_a_running_search_and_a_failed_stop_are_in_plain_words(home, own_stack):
    page = home(own_stack)
    page.fill("#brain-target", "red backpack")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Stop", timeout=20000)
    expect(page.locator(START)).to_be_enabled()
    text = card_says(page, "Searching for the red backpack")
    assert "Ready" not in text
    # The autopilot's Stop does not arrive: the page says so without the browser's words.
    page.route("**/mission/stop", lambda route: route.abort())
    page.click(START)
    expect(page.locator(".toast").last).to_contain_text("Couldn't stop", timeout=10000)
    plain_home(page)
    page.unroute("**/mission/stop")
    expect(page.locator(START)).to_be_enabled(timeout=10000)
    expect(page.locator(START)).to_have_text("Start", timeout=15000)


def _posts(page):
    """The Stops and Starts the page sends from here on, by path, blocked ones too."""
    sent = []
    page.on("request", lambda r: sent.append(urlsplit(r.url).path)
            if r.method == "POST" and r.url.endswith(("/stop", "/mission/start")) else None)
    return sent


def _search(brain):
    """The autopilot's own word on its search, not the page's."""
    req = urllib.request.Request(brain + "/mission/status", headers={"x-app-secret": CODE})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def _start_a_search(page):
    page.fill("#brain-target", "red backpack")
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Stop", timeout=20000)
    expect(page.locator(START)).to_be_enabled()


def test_a_stop_that_reached_neither_server_is_tapped_again_and_ends_the_search(home, own_stack):
    """What the second tap above was for. Judged by the requests and the autopilot's status:
    the button still says "Start" just after a tap that starts a search."""
    page = home(own_stack)
    _start_a_search(page)
    first = _search(own_stack[1])
    page.route("**/stop", lambda route: route.abort())      # both servers' /stop
    sent = _posts(page)
    page.click(START)
    expect(page.locator(".toast").last).to_contain_text("The search may still be running", timeout=10000)
    expect(page.locator(START)).to_have_text("Stop")
    expect(page.locator(START)).to_be_enabled(timeout=10000)
    assert sorted(sent) == ["/mission/stop", "/stop"]
    now = _search(own_stack[1])
    assert now["running"] and now["mission_id"] == first["mission_id"]
    page.unroute("**/stop")
    sent.clear()
    page.click(START)
    page.wait_for_timeout(2000)                             # a start sent late counts too
    assert sorted(sent) == ["/mission/stop", "/stop"]
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
    now = _search(own_stack[1])
    assert not now["running"] and now["mission_id"] == first["mission_id"]


class SecondTapStarted(AssertionError):
    """Row 3.399.AA's fault, and nothing else, so no other failure hides under its xfail."""


@pytest.mark.xfail(strict=True, raises=SecondTapStarted,
                   reason="3.399.AA: the robot took the Stop and the search ended, the page says "
                          "\"Couldn't stop\", and the second tap starts a new search")
def test_a_second_tap_on_a_stop_the_autopilot_missed_starts_no_search(home, own_stack):
    page = home(own_stack)
    _start_a_search(page)
    page.route("**/mission/stop", lambda route: route.abort())
    sent = _posts(page)
    page.click(START)
    expect(page.locator(".toast").last).to_contain_text("Couldn't stop", timeout=10000)
    expect(page.locator(START)).to_have_text("Start", timeout=15000)      # the order that shows it
    expect(page.locator(START)).to_be_enabled(timeout=10000)
    assert sorted(sent) == ["/mission/stop", "/stop"]
    page.click(START)
    for _ in range(150):       # 15 s: a Start may wait out a claim on the robot (HOLD_WAIT_MAX_MS) first
        if "/mission/start" in sent:
            raise SecondTapStarted(sent)
        page.wait_for_timeout(100)


def test_survey_on_a_robot_that_cannot_is_off_before_a_tap(home, stack):
    """The simulator's world takes no goals: GET /world/goal answers 501."""
    page = home(stack)
    starts = []
    page.on("request", lambda r: starts.append(r.url) if r.url.endswith("/mission/start") else None)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.select_option("#brain-job", "survey")
    card_says(page, r"can.t survey")
    expect(page.locator(START)).to_be_disabled()
    plain_home(page)
    page.select_option("#brain-job", "find")
    expect(page.locator(START)).to_be_enabled(timeout=10000)
    assert starts == []


def test_engineer_mode_keeps_the_raw_survey_reason(home, stack):
    page = home(stack, engineer=True)
    expect(page.locator(START)).to_be_enabled(timeout=15000)
    page.select_option("#brain-job", "survey")
    expect(page.locator("#brain-job-hint")).to_contain_text("WORLD_MODE=ros", timeout=10000)
    expect(page.locator(START)).to_be_disabled()


def test_engineer_mode_says_why_start_is_off_under_it(home, stack):
    """Engineer mode has no card: the line under Start says it."""
    page = home(stack, robot=f"http://127.0.0.1:{free_port()}", engineer=True)
    expect(page.locator("#brain-connect-hint")).to_contain_text("Can't reach the robot", timeout=15000)
    expect(page.locator("#brain-connect-hint")).to_be_visible()
    expect(page.locator(START)).to_be_disabled()


# ---------- the review of 1c7237924 ----------

def test_a_robot_off_at_load_is_connected_when_it_comes_up(home, twin_server, tmp_path):  # noqa: F811
    rp, bp = free_port(), free_port()
    env = _env(tmp_path, rp)
    with _live("control.brain_server:app", bp, env, tmp_path) as brain:
        robot = f"http://127.0.0.1:{rp}"
        page = home((robot, brain), page_from=twin_server)
        card_says(page, r"Can.t reach the robot")
        with _live("robot.server:app", rp, env, tmp_path):
            # The battery poll asks every 15 s while unanswered; one answer connects.
            expect(page.locator(START)).to_be_enabled(timeout=40000)
            card_says(page, "Ready")


def test_a_start_waiting_out_a_hold_can_still_be_cancelled_when_the_robot_goes_quiet(home, stack):
    page = home(stack)
    expect(page.locator(START)).to_be_enabled(timeout=15000)

    def held(route):
        r = route.fetch()
        body = r.json()
        body["authority_holder"] = "twin-dpad"          # a person holds the robot
        route.fulfill(response=r, json=body)
    page.route(stack[0] + "/health", held)
    starts = []
    page.on("request", lambda r: starts.append(r.url) if r.url.endswith("/mission/start") else None)
    page.click(START)
    expect(page.locator(START)).to_contain_text("Waiting", timeout=5000)
    page.route(stack[0] + "/battery", lambda route: route.abort())   # the robot goes quiet
    card_says(page, r"Can.t reach the robot", timeout=9000)
    expect(page.locator(START)).to_be_enabled()
    page.click(START)
    expect(page.locator(".toast").last).to_contain_text("canceled", timeout=5000)
    assert starts == []


def test_a_connect_says_connecting_not_the_last_codes_refusal(home, stack):
    page = home(stack, robot_code=WRONG)
    card_says(page, r"robot didn.t accept the access code")
    held = []
    page.route(stack[0] + "/frame*", lambda route: held.append(route))
    page.click("#btn-settings")
    page.fill("#cfg-server-secret", CODE)
    page.click("#btn-connect")
    page.click("#tab-btn-home")
    text = card_says(page, "Connecting", timeout=5000)
    assert "access code" not in text
    for route in held:
        with contextlib.suppress(sync_api.Error):
            route.continue_()
    page.unroute(stack[0] + "/frame*")
    expect(page.locator(START)).to_be_enabled(timeout=15000)


# ---------- criterion 1: server text through strings.js ----------

SERVER_TEXT = [
    "Missing or invalid x-app-secret header.",
    "Failed to fetch",
    "Load failed",
    "NetworkError when attempting to fetch resource.",
    "signal is aborted without reason",
    "The operation was aborted.",
    "The explore policy needs nav2: this robot server's world cannot take goals (run it with "
    "WORLD_MODE=ros and the ROS container up -- service/slam/README.md)",
    "HTTP 502",
    "shutting_down: every move is refused",
    "GET /world/goal answered 503",
]
# robot/safety.py's own refusals: each keeps its meaning in plain words.
SAFETY_TEXT = {
    "Blocked FORWARD: distance=12.0cm < min=18cm (depth_grid)": "too close in front",
    "Blocked BACKWARD: rear clearance=9.5cm < min=15cm (scan_footprint)": "too close behind",
    "turn left clamped: a corner would come within 1.1cm < 1.3cm (scan_footprint)": "corner is too close",
}
# Plain text that only looks like a pattern: left as it is.
PLAIN_ALREADY = ["the walk was aborted by you", "room 401 is the study", "step 503 of 4800",
                 "the battery is low"]


@pytest.mark.parametrize("engineer", [False, True], ids=["standard", "engineer"])
def test_server_text_is_put_in_plain_words_only_in_standard_mode(home, stack, engineer):
    page = home(stack, engineer=engineer)
    got = page.evaluate("(xs) => xs.map(x => window.twinStrings.plain(x))", SERVER_TEXT)
    safety = page.evaluate("(xs) => xs.map(x => window.twinStrings.plain(x))", list(SAFETY_TEXT))
    if engineer:
        assert got == SERVER_TEXT and safety == list(SAFETY_TEXT)
        return
    for raw, said in zip(SAFETY_TEXT, safety):
        assert SAFETY_TEXT[raw] in said, (raw, said)
    kept = page.evaluate("(xs) => xs.map(x => window.twinStrings.plain(x))", PLAIN_ALREADY)
    assert kept == PLAIN_ALREADY
    for raw, said in zip(SERVER_TEXT, got):
        assert said and said != raw, raw
        assert jargon_hits(said) == [] and not RAW.search(said), (raw, said)
    # And a template's server text is mapped on its way in.
    said = page.evaluate("() => window.twinStrings.t('drive.stopLost', {why: 'Failed to fetch'})")
    assert "Failed to fetch" not in said and said.startswith("Stop didn't reach the robot")


# ---------- criterion 12 (the camera view): contrast over any scene ----------

CONTRAST = r"""([sel, scene]) => {
  const parse = c => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) throw new Error('colour ' + c);
    const p = m[1].split(/[\s,\/]+/).filter(Boolean).map(Number);
    return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
  };
  const over = (top, bot) => [0, 1, 2].map(i => top[i] * top[3] + bot[i] * (1 - top[3])).concat(1);
  const lum = c => { const f = v => (v /= 255) <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
                     return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const el = document.querySelector(sel), chain = [];
  for (let n = el; n && n.id !== 'guide-fullscreen'; n = n.parentElement) chain.unshift(n);
  let bg = scene.concat(1);
  for (const n of chain) {
    const s = getComputedStyle(n);
    if (Number(s.opacity) < 1) throw new Error(sel + ' is see-through: ' + n.className);
    bg = over(parse(s.backgroundColor), bg);
  }
  const fg = over(parse(getComputedStyle(el).color), bg);
  const a = lum(fg), b = lum(bg);
  return Math.round((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) * 100) / 100;
}"""

SHOW = r"""(action) => {
  const fs = document.getElementById('guide-fullscreen');
  fs.classList.add('active');
  document.getElementById('guidance-video').style.visibility = 'hidden';
  const b = document.getElementById('robot-action-badge');
  b.dataset.action = action;
  document.getElementById('robot-action-verb').textContent = 'Turn left';
  document.getElementById('robot-action-target').textContent = 'red backpack visible, left';
  document.getElementById('guide-caption-text').textContent = 'Turn left a little';
  b.classList.add('visible');
}"""


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", [(430, 740), (390, 664)])
def test_the_camera_views_words_read_over_a_black_and_a_white_scene(browser, twin_server, theme, size):  # noqa: F811
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, legacy_tab=None,
                              color_scheme=theme)
    ctx.add_init_script("(() => { localStorage.setItem('vp_theme', %s);"
                        " localStorage.setItem('vp_active_tab', 'record'); })()" % _json(theme))
    page = ctx.new_page()
    page.goto(twin_server, wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    low = []
    for action in ("LEFT", "FORWARD", "STOP", "REACHED"):
        page.evaluate(SHOW, action)
        page.wait_for_timeout(300)                      # the badge's fade in
        for scene in ([0, 0, 0], [255, 255, 255]):
            for sel in ("#robot-action-verb", "#robot-action-target", "#guide-caption-text"):
                r = page.evaluate(CONTRAST, [sel, scene])
                if r < 4.5:
                    low.append((action, scene[0], sel, r))
    ctx.close()
    assert low == [], low
