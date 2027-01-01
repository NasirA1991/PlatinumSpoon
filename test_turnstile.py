"""Headless checks for solver browser discovery. Run: python test_turnstile.py

find_browsers() is pure path probing; nodriver is only needed to actually drive
a browser, so stub it when the optional dependency isn't installed.
"""
import os
import stat
import sys
import tempfile
import types
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import nodriver  # noqa: F401
except ModuleNotFoundError:
    nodriver = types.ModuleType("nodriver")
    cdp = types.ModuleType("nodriver.cdp")
    nodriver.cdp = cdp
    sys.modules["nodriver"] = nodriver
    sys.modules["nodriver.cdp"] = cdp

import cf_turnstile


def test_find_browsers_picks_up_arch_brave_binary():
    # Arch's brave-bin (and the Brave snap) install `brave`, while the
    # .deb/.rpm packages install `brave-browser`.
    with tempfile.TemporaryDirectory() as tmp:
        fake_brave = os.path.join(tmp, "brave")
        with open(fake_brave, "w", encoding="utf-8"):
            pass
        os.chmod(fake_brave, stat.S_IRWXU)

        real_which = cf_turnstile.shutil.which
        cf_turnstile.shutil.which = (
            lambda name: fake_brave if name == "brave" else None
        )
        try:
            browsers = cf_turnstile.find_browsers()
        finally:
            cf_turnstile.shutil.which = real_which

        assert fake_brave in browsers, browsers


def test_mac_user_applications_browser():
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
            patch.object(sys, "platform", "darwin"):
        binary = os.path.join(home, "Applications", "Chromium.app", "Contents", "MacOS", "Chromium")
        os.makedirs(os.path.dirname(binary))
        with open(binary, "wb"):
            pass
        os.chmod(binary, 0o700)
        assert binary in cf_turnstile._browser_candidates()


def test_browser_profiles_private_and_temporary():
    first, second = cf_turnstile.TurnstileSolver(), cf_turnstile.TurnstileSolver()
    assert first._profile_dir != second._profile_dir
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(first._profile_dir).st_mode) == 0o700
    first.stop()
    assert not os.path.exists(first._profile_dir)
    assert os.path.isdir(second._profile_dir)
    second.stop()
    with tempfile.TemporaryDirectory() as custom:
        cf_turnstile.TurnstileSolver(profile_dir=custom).stop()
        assert os.path.isdir(custom)


def test_no_browser_error_lists_install_options():
    solver = cf_turnstile.TurnstileSolver()
    real_find_browsers = cf_turnstile.find_browsers
    cf_turnstile.find_browsers = lambda: []
    try:
        try:
            solver._submit(solver._ensure_browser())
        except RuntimeError as e:
            message = str(e)
        else:
            raise AssertionError("expected RuntimeError when no browser is found")
    finally:
        cf_turnstile.find_browsers = real_find_browsers
        solver.stop()

    for option in ("Chrome", "Chromium", "Edge", "Brave", "playwright install chromium"):
        assert option in message, (option, message)


def test_transient_browser_errors_are_detected():
    for message in (
        "no close frame received or sent",
        "Event loop is closed",
        "Target closed",
        "Browser closed unexpectedly",
        "WebSocket connection closed",
        "Tab crashed",
    ):
        assert cf_turnstile._is_transient_browser_error(
            RuntimeError(message)), message

    for message in (
        "CAPTCHA Timeout",
        "Could not resolve direct link. POST /go returned HTTP 500.",
        "HTTP 403",
        "CAPTCHA was not solved after 10 seconds",
    ):
        assert not cf_turnstile._is_transient_browser_error(
            RuntimeError(message)), message


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
