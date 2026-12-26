"""3.385 fix (c) probe, kept as a record; copied into tests/ only for the run.
Opens the editor as test_the_editors_states_meet_3132s_bars does, then:
1. without the wait, measures M7 at 3.25 s after the brain's "ok" toast
   appeared (inside its 3.2 s + 0.2 s exit): M7 must name toast-out;
2. with the fix's wait, runs the full bars: they must be clean."""
import time

from tests import test_ui_room_names as t
from tests.test_ui_room_names import brain, browser, twin_server  # noqa: F401


def test_m7_inside_the_toast_exit_and_after_the_wait(browser, twin_server, brain):
    m = t._house()
    page, errors, _ = t._open(browser, twin_server, brain(m), m)
    # The newest toast's age: the page stamps nothing, so watch for the next
    # change instead. The brain's toast is the last one shown by _open.
    born = page.evaluate("""() => new Promise((res, rej) => {
        const s = document.getElementById('toast-stack');
        // the newest toast not yet leaving; resolve when its exit starts
        const el = [...s.querySelectorAll('.toast:not(.leaving)')].pop();
        if (!el) return res(null);
        const t0 = performance.now();
        new MutationObserver(() => { if (el.classList.contains('leaving')) res(performance.now() - t0); })
            .observe(el, {attributes: true});
        setTimeout(() => rej(new Error('no toast started leaving in 8 s')), 8000);
    })""")
    assert born is not None, "no toast was showing after connect"
    # `born` resolved when the newest toast's exit began (3.2 s after it
    # appeared); about 50 ms later is about 3.25 s, plus the round trips.
    time.sleep(0.05)
    early = page.evaluate(t.ux.JS_MOVING)
    print("M7 at 3.25 s, no wait:", early)
    t0 = time.monotonic()
    bars = t._bars(page)          # waits for an empty stack, then every bar
    print(f"after the wait ({time.monotonic() - t0:.2f} s incl. axe):", bars)
    assert any(a.get("name") == "toast-out" for a in early), early
    assert t._clean(bars), bars
    page.context.close()
