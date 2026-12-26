# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.392 criterion 1: tools/jetson/tailnet_serve.sh's checks, Tailscale stubbed.

The stubs live on PATH in a temporary directory: `tailscale` answers from
files beside it and logs every call, `sudo` runs its arguments, `curl` exits
with the code in a file, and `sleep` returns at once.
"""
import json
import os
import shutil
import stat
import subprocess

from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "tools" / "jetson" / "tailnet_serve.sh"
INSTALLER = REPO_ROOT / "tools" / "jetson" / "install_services.sh"
NAME = "rover.example-tailnet.ts.net"
TARGET = "http://127.0.0.1:8080"

TAILSCALE_STUB = r"""#!/bin/sh
d="$(dirname "$0")"
echo "$*" >> "$d/calls.log"
case "$1 $2" in
  "status --json") cat "$d/status.json" 2>/dev/null || exit 1 ;;
  "serve status")
    [ -f "$d/serve_status_fails" ] && { echo "permission denied" >&2; exit 1; }
    cat "$d/serve.json" 2>/dev/null || true ;;
  "serve --bg")
    [ -f "$d/serve_fails" ] && exit 1
    if [ -f "$d/funnel_after" ]; then
      printf '{"AllowFunnel":{"x:443":true}}' > "$d/serve.json"; exit 0
    fi
    printf '{"TCP":{"443":{"HTTPS":true}},"Web":{"%s:443":{"Handlers":{"/":{"Proxy":"%s"}}}}}' \
      "$(cat "$d/name")" "$3" > "$d/serve.json" ;;
  *) exit 2 ;;
esac
"""
CURL_STUB = r"""#!/bin/sh
d="$(dirname "$0")"
echo "$*" >> "$d/curl.log"
exit "$(cat "$d/curl_rc" 2>/dev/null || echo 0)"
"""
SUDO_STUB = '#!/bin/sh\n[ "$1" = timeout ] && shift 2\nexec "$@"\n'
SLEEP_STUB = "#!/bin/sh\nexit 0\n"


def _stubs(tmp_path, status=None, serve=None, curl_rc=0, with_tailscale=True,
           serve_fails=False, serve_status_fails=False, funnel_after=False):
    d = tmp_path / "bin"
    d.mkdir()
    stubs = {"curl": CURL_STUB, "sudo": SUDO_STUB, "sleep": SLEEP_STUB}
    if with_tailscale:
        stubs["tailscale"] = TAILSCALE_STUB
    for name, body in stubs.items():
        p = d / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    (d / "name").write_text(NAME)
    if status is not None:
        (d / "status.json").write_text(json.dumps(status))
    if serve is not None:
        (d / "serve.json").write_text(serve if isinstance(serve, str) else json.dumps(serve))
    (d / "curl_rc").write_text(str(curl_rc))
    if serve_fails:
        (d / "serve_fails").write_text("")
    if serve_status_fails:
        (d / "serve_status_fails").write_text("")
    if funnel_after:
        (d / "funnel_after").write_text("")
    return d


def _run(d, path=None):
    env = {"PATH": path or f"{d}:/usr/bin:/bin", "HOME": str(d.parent)}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True,
                          env=env, timeout=60)


def _calls(d):
    log = d / "calls.log"
    return log.read_text().splitlines() if log.exists() else []


RUNNING = {"BackendState": "Running", "Self": {"DNSName": NAME + "."}}
SERVED = {"TCP": {"443": {"HTTPS": True}},
          "Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": TARGET}}}}}


def test_no_tailscale_is_refused(tmp_path):
    """PATH is the stubs alone: a machine that has the real Tailscale in
    /usr/bin (the desktop, from 2026-12-20) must not answer for it."""
    d = _stubs(tmp_path, with_tailscale=False)
    for tool in ("bash", "dirname", "python3"):
        (d / tool).symlink_to(shutil.which(tool))
    r = _run(d, path=str(d))
    assert r.returncode == 1
    assert "tailscale is not installed" in r.stderr


def test_not_signed_in_is_refused_and_nothing_is_set(tmp_path):
    for status in ({"BackendState": "NeedsLogin", "Self": {}}, None, "garbage"):
        sub = tmp_path / str(len(list(tmp_path.iterdir())))
        sub.mkdir()
        d = _stubs(sub, status=status if status != "garbage" else None)
        if status == "garbage":
            (d / "status.json").write_text("not json")
        r = _run(d)
        assert r.returncode == 1, status
        assert "tailscale is not up" in r.stderr
        assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_no_dns_name_is_refused(tmp_path):
    d = _stubs(tmp_path, status={"BackendState": "Running", "Self": {"DNSName": ""}})
    r = _run(d)
    assert r.returncode == 1
    assert "MagicDNS" in r.stderr
    assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_funnel_on_anywhere_is_refused_and_nothing_is_set(tmp_path):
    funnel = dict(SERVED, AllowFunnel={f"{NAME}:8443": True})
    d = _stubs(tmp_path, status=RUNNING, serve=funnel)
    r = _run(d)
    assert r.returncode == 1
    assert "Funnel is on" in r.stderr
    assert not any(c.startswith("serve --bg") for c in _calls(d))
    assert not (d / "curl.log").exists()


def test_a_foreground_funnel_session_is_refused(tmp_path):
    """Thermos pass of B: a `tailscale funnel 8080` left in a terminal."""
    fg = {"Foreground": {"abc123": {"AllowFunnel": {f"{NAME}:443": True},
                                    "Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": TARGET}}}}}}}
    d = _stubs(tmp_path, status=RUNNING, serve=fg)
    r = _run(d)
    assert r.returncode == 1
    assert "Funnel is on" in r.stderr
    assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_a_foreground_that_is_not_an_object_is_refused(tmp_path):
    for fg in ([1], "x", {"abc": [1]}, {"abc": {"AllowFunnel": [True]}}):
        sub = tmp_path / str(len(list(tmp_path.iterdir())))
        sub.mkdir()
        d = _stubs(sub, status=RUNNING, serve={"Foreground": fg})
        r = _run(d)
        assert r.returncode == 1 and "not a config" in r.stderr, fg
        assert not any(c.startswith("serve --bg") for c in _calls(d)), fg


def test_funnel_appearing_after_serve_is_refused(tmp_path):
    d = _stubs(tmp_path, status=RUNNING, serve="{}", funnel_after=True)
    r = _run(d)
    assert r.returncode == 1
    assert "Funnel is on after serve" in r.stderr
    assert not (d / "curl.log").exists()


def test_the_serve_call_is_bounded():
    text = SCRIPT.read_text()
    assert 'sudo timeout 60 tailscale serve --bg "$TARGET" </dev/null' in text


def test_a_funnel_entry_that_is_off_is_not_a_refusal(tmp_path):
    d = _stubs(tmp_path, status=RUNNING, serve=dict(SERVED, AllowFunnel={f"{NAME}:443": False}))
    r = _run(d)
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_a_missing_entry_is_set_and_checked_over_the_name(tmp_path):
    for serve in (None, "", "{}", "null"):
        sub = tmp_path / str(len(list(tmp_path.iterdir())))
        sub.mkdir()
        d = _stubs(sub, status=RUNNING, serve=serve)
        r = _run(d)
        assert r.returncode == 0, (serve, r.stderr)
        assert r.stdout.strip() == f"https://{NAME}"
        assert f"serve --bg {TARGET}" in _calls(d)
        assert f"https://{NAME}/health" in (d / "curl.log").read_text()


def test_an_entry_pointing_elsewhere_is_replaced(tmp_path):
    other = {"Web": {f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}}}}
    d = _stubs(tmp_path, status=RUNNING, serve=other)
    r = _run(d)
    assert r.returncode == 0, r.stderr
    assert f"serve --bg {TARGET}" in _calls(d)


def test_a_correct_entry_is_left_alone(tmp_path):
    d = _stubs(tmp_path, status=RUNNING, serve=SERVED)
    r = _run(d)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"https://{NAME}"
    assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_a_serve_that_fails_is_reported(tmp_path):
    d = _stubs(tmp_path, status=RUNNING, serve="{}", serve_fails=True)
    r = _run(d)
    assert r.returncode != 0
    assert not (d / "curl.log").exists()


def test_health_that_never_answers_fails_after_ten_tries(tmp_path):
    d = _stubs(tmp_path, status=RUNNING, serve=SERVED, curl_rc=7)
    r = _run(d)
    assert r.returncode == 1
    assert "did not answer" in r.stderr
    assert len((d / "curl.log").read_text().splitlines()) == 10


def test_a_serve_config_it_cannot_read_stops_everything(tmp_path):
    """Review of B: a failed read must never pass for a config without Funnel."""
    d = _stubs(tmp_path, status=RUNNING, serve=dict(SERVED, AllowFunnel={f"{NAME}:443": True}),
               serve_status_fails=True)
    r = _run(d)
    assert r.returncode == 1
    assert "cannot read" in r.stderr
    assert not any(c.startswith("serve --bg") for c in _calls(d))


def test_a_serve_config_that_is_not_an_object_stops_without_a_traceback(tmp_path):
    for serve in ("[]", '"x"', "not json", '{"AllowFunnel": [1], "Web": 3}'):
        sub = tmp_path / str(len(list(tmp_path.iterdir())))
        sub.mkdir()
        d = _stubs(sub, status=RUNNING, serve=serve)
        r = _run(d)
        assert "Traceback" not in r.stderr, serve
        assert r.returncode == 1 and "not a config" in r.stderr, serve
        assert not any(c.startswith("serve --bg") for c in _calls(d)), serve


def test_the_installer_calls_it_and_never_fails_on_it():
    text = INSTALLER.read_text()
    tail = text[text.index("# 3.392:"):]
    assert 'bash "$HERE/tailnet_serve.sh"' in tail
    assert "|| echo \"WARNING:" in tail          # a tailnet failure is a warning
    # Review of B: before the closing checks, which end the script under set -e.
    assert tail.index('tailnet_serve.sh') < tail.index("systemctl is-active picar-stack")
    assert os.access(SCRIPT, os.X_OK)
