"""Observation-only pytest plugin (-p diaglab): timestamps each fresh-link
request the Lab test's stub answers. The stub's behavior is unchanged."""
import json
import os
import time

import pytest

T = []


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    import tests.test_ui_lab as lab
    orig = lab._evaluation_routes

    def wrapped(admin_server, asked):
        routes = orig(admin_server, asked)
        out = []
        for pattern, handler in routes:
            if pattern.endswith("url*"):
                def make(h):
                    def timed(route):
                        T.append(time.monotonic())
                        return h(route)
                    return timed
                out.append((pattern, make(handler)))
            else:
                out.append((pattern, handler))
        return out
    lab._evaluation_routes = wrapped


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    T.clear()
    outcome = yield
    row = {"test": item.nodeid.split("::")[-1], "passed": outcome.excinfo is None,
           "link_requests": len(T),
           "second_after_first_ms": round((T[1] - T[0]) * 1000, 1) if len(T) > 1 else None}
    with open(os.environ.get("DIAG385_OUT", "diaglab.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")
