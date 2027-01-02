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


def test_cancel_during_browser_shutdown():
    import asyncio
    from unittest.mock import Mock

    async def exercise():
        solver = cf_turnstile.TurnstileSolver(background=True)
        started, release = asyncio.Event(), asyncio.Event()

        async def stop():
            started.set()
            await release.wait()

        solver._browser = Mock(stop=stop)
        solver._tab = Mock()
        work = asyncio.create_task(solver._close_browser())
        await started.wait()
        work.cancel()
        await asyncio.sleep(0)
        assert not work.done()
        assert solver._browser is None and solver._tab is None
        release.set()
        await asyncio.gather(work, return_exceptions=True)
        assert work.cancelled()
        solver.stop()

    asyncio.run(asyncio.wait_for(exercise(), 3))


def test_background_browser_verification():
    import asyncio
    from unittest.mock import AsyncMock, Mock

    async def exercise(action):
        notices, modes = [], []
        solver = cf_turnstile.TurnstileSolver(background=True)
        solver._browser_lock = asyncio.Lock()

        async def start(**kwargs):
            modes.append(kwargs["headless"])
            browser = Mock()
            browser.get = AsyncMock(return_value=AsyncMock())
            browser.cookies.get_all = AsyncMock(return_value=[])
            return browser

        async def flow(session, link):
            if solver._headless:
                await session.reveal()
                assert solver.window_request and not solver.window_request.is_set()
                solver._tab.bring_to_front.assert_not_awaited()
                if action == "open":
                    solver.window_request.set()
                if action != "automatic":
                    await asyncio.Event().wait()
            return "https://example.invalid/file"

        with patch.object(nodriver, "start", start, create=True), \
                patch.object(cf_turnstile, "find_browsers", return_value=["fixture"]), \
                patch.object(cf_turnstile.cdp, "page", Mock(), create=True), \
                patch.object(cf_turnstile._BrowserPageSession, "user_agent",
                             AsyncMock(return_value="synthetic")):
            work = asyncio.create_task(solver._resolve_provider_flow_async(
                "https://example.invalid/", flow, notices.append, ()))
            try:
                if action == "cancel":
                    while not notices and not work.done():
                        await asyncio.sleep(0.01)
                    work.cancel()
                    try:
                        await work
                    except asyncio.CancelledError:
                        pass
                    else:
                        raise AssertionError("expected cancellation")
                else:
                    result = await asyncio.wait_for(work, 3)
                    assert result["user_agent"] == "synthetic"
                assert notices == [True, False]
                assert modes == ([True, False] if action == "open" else [True])
                assert not solver._browser_lock.locked() and solver.window_request is None
                if action == "open":
                    assert solver._browser is None
            finally:
                await solver._close_browser()
                solver.stop()

    for action in ("open", "automatic", "cancel"):
        asyncio.run(asyncio.wait_for(exercise(action), 5))


def test_wayland_browser_visibility():
    import asyncio
    from unittest.mock import AsyncMock, Mock

    async def exercise(show):
        tab = AsyncMock()
        tab.get_window.return_value = (123, None)
        browser = AsyncMock()
        browser.get.return_value = tab
        start = AsyncMock(return_value=browser)
        with tempfile.TemporaryDirectory() as profile, patch.object(sys, "platform", "linux"), \
                patch.dict(os.environ, XDG_SESSION_TYPE="wayland"), \
                patch.object(nodriver, "start", start, create=True), \
                patch.object(cf_turnstile.cdp, "browser", Mock(), create=True) as api:
            solver = cf_turnstile.TurnstileSolver(profile_dir=profile, show_window=show)
            await solver._start_with_retries("fixture")
            assert ("--start-minimized" in start.call_args.kwargs["browser_args"]) == (not show)
            assert tab.send.await_count == (0 if show else 1)
            tab.bring_to_front.assert_not_awaited()
            await solver._ask_user(tab)
            tab.bring_to_front.assert_awaited_once()
            await solver._user_done(tab)
            assert tab.send.await_count == (0 if show else 2)
            if not show:
                api.Bounds.assert_called_with(window_state=api.WindowState.MINIMIZED)
                assert tab.set_window_state.call_args.kwargs["state"] == "normal"

    asyncio.run(exercise(False))
    asyncio.run(exercise(True))


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
