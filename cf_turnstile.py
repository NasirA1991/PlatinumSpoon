import asyncio
import glob
import inspect
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading

import browser_health
import nodriver
import nodriver.cdp as cdp

from host_providers.browser_adapter import (CancellableFlow, ProviderFlowBrowser,
                                            is_transient_browser_error as _is_transient_browser_error,
                                            UnexpectedNavigationOrigin,
                                            scope_cookies)
from host_providers.registry import host_matches
from host_providers.types import UnsupportedLink, _parse_validated

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _unwrap_remote(raw):
    """Newer nodriver versions return a RemoteObject (or a (RemoteObject,
    exception) tuple) from tab.evaluate instead of the plain value."""
    if isinstance(raw, tuple) and raw:
        raw = raw[0]
    if raw is None or isinstance(raw, (str, int, float, bool, dict, list)):
        return raw
    val = getattr(raw, "value", None)
    if val is None:
        deep = getattr(raw, "deep_serialized_value", None)
        val = getattr(deep, "value", None)
    return val if val is not None else raw


async def _evaluate(tab, *args, **kwargs):
    return _unwrap_remote(await tab.evaluate(*args, **kwargs))


def _parsed_http_url(url):
    try:
        return _parse_validated(url)
    except UnsupportedLink:
        return None


def _navigation_allowed(page_url, allowed_domains):
    """True when *page_url* is on one of the provider-supplied domains.

    Matching mirrors the registry: normalized hostname, leading ``www.``
    stripped, exact or dot-boundary suffix. The solver never owns a host list;
    providers pass their declared domains through the browser session seam.
    """
    parsed = _parsed_http_url(page_url)
    if parsed is None:
        return False
    return any(host_matches(parsed.hostname, domain)
               for domain in (allowed_domains or ()))


def _page_origin(url):
    parsed = _parsed_http_url(url)
    if parsed is None:
        return None
    host = parsed.hostname.lower()
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None or (
            parsed.scheme == "http" and port == 80) or (
            parsed.scheme == "https" and port == 443):
        return f"{parsed.scheme}://{host}"
    return f"{parsed.scheme}://{host}:{port}"


class _OpenVerificationWindow(Exception):
    """The user requested a visible replay of the current headless flow."""


class _BrowserPageSession:
    """Concrete browser-session seam for provider page flows.

    One instance is created per resolution attempt inside the solver's
    asyncio lock. Host modules use only these page primitives; they never
    touch nodriver, the browser lock, the asyncio loop, or the sync/async
    bridge directly.
    """

    def __init__(self, solver, allowed_domains):
        self._solver = solver
        self._allowed_domains = tuple(
            str(domain).lower().removesuffix(".")
            for domain in (allowed_domains or ()))
        self._tab = None

    @property
    def token_timeout(self):
        return self._solver.TOKEN_TIMEOUT

    @property
    def max_attempts(self):
        return self._solver.MAX_ATTEMPTS

    @property
    def user_solve_time(self):
        return self._solver.USER_SOLVE_TIME

    @property
    def stop_requested(self):
        return bool(self._solver._stop_requested)

    @property
    def revealed(self):
        return bool(self._solver._revealed)

    async def open(self, link):
        """Initial navigation: one shared restart-and-retry on navigation
        failure, then the normal settle delay. Origin mismatches propagate so
        a provider (BZZHR) can apply its partner-redirect policy."""
        try:
            await self._solver._navigate(
                link, allowed_domains=self._allowed_domains)
        except UnexpectedNavigationOrigin:
            raise
        except Exception as exc:
            logger.warning(
                "TurnstileSolver: initial navigation failed (%s); restarting browser",
                type(exc).__name__)
            await self._solver._close_browser()
            await self._solver._ensure_browser()
            await self._solver._navigate(
                link, allowed_domains=self._allowed_domains)
        await asyncio.sleep(2)
        self._tab = self._solver._tab

    async def navigate(self, link, *, referrer=None, fresh_tab=False):
        if fresh_tab:
            self._solver._tab = None
        self._tab = await self._solver._navigate(
            link, referrer=referrer, allowed_domains=self._allowed_domains)

    async def evaluate(self, script, *, await_promise=False, timeout=None):
        kwargs = {"return_by_value": True}
        if await_promise:
            kwargs["await_promise"] = True

        async def call():
            return await _evaluate(self._tab, script, **kwargs)

        if timeout is not None:
            return await asyncio.wait_for(call(), timeout=timeout)
        return await call()

    async def click(self, selector, *, timeout=3):
        button = await self._tab.select(selector, timeout=timeout)
        await button.click()

    async def listen_response_urls(self, callback):
        def on_event(event):
            try:
                url = event.response.url
            except Exception:
                return
            callback(url)

        self._tab.add_handler(cdp.network.ResponseReceived, on_event)
        await self._tab.send(cdp.network.enable())

    async def reveal(self):
        await self._solver._ask_user(self._tab)

    async def hide(self):
        await self._solver._user_done(self._tab)

    async def user_agent(self):
        raw = await self.evaluate("JSON.stringify(navigator.userAgent)")
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except Exception:
                return raw
        return str(raw)

    async def cookies_for(self, destination_url):
        raw_cookies = await self._solver._browser.cookies.get_all()
        return scope_cookies(raw_cookies, destination_url)


def _browser_candidates():
    """Return the Playwright Chromium shipped beside the application, or fall back to system browsers during dev."""
    root = str(browser_health.bundle_root())
    exe = "chrome.exe" if sys.platform == "win32" else "chrome"
    browser_path = os.path.join(root, exe)
    found = [browser_path] if os.path.isfile(browser_path) else []

    # macOS ships Chromium as an .app bundle inside the app's
    # playwright-chromium folder (see packaging/macos/build-app.sh).
    if sys.platform == "darwin":
        mac_root = root
        for candidate in sorted(glob.glob(os.path.join(mac_root, "*.app", "Contents", "MacOS", "*"))):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK) and candidate not in found:
                found.append(candidate)

    # Local Playwright Chromium is the second choice during development.
    la = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", "")
    pf86 = os.environ.get("PROGRAMFILES(X86)", "")
    
    pw_roots = [
        (os.path.join(la, "ms-playwright"), "chrome-win64", "chrome.exe"),
        # Newer Playwright (Chrome for Testing builds) uses chrome-linux64 / chrome-linux-arm64;
        # older releases used chrome-linux.
        *((os.path.expanduser("~/.cache/ms-playwright"), sub, "chrome")
          for sub in ("chrome-linux64", "chrome-linux-arm64", "chrome-linux")),
    ]
    for pw_root, pw_sub, pw_exe in pw_roots:
        if not os.path.isdir(pw_root):
            continue
        for entry in sorted(os.listdir(pw_root), reverse=True):
            if entry.startswith("chromium-") and not entry.startswith("chromium_headless"):
                dev_path = os.path.join(pw_root, entry, pw_sub, pw_exe)
                if os.path.isfile(dev_path):
                    found.append(dev_path)

    # macOS Playwright cache (Library/Caches instead of .cache) holds .app bundles.
    if sys.platform == "darwin":
        mac_cache = os.path.expanduser("~/Library/Caches/ms-playwright")
        if os.path.isdir(mac_cache):
            for entry in sorted(os.listdir(mac_cache), reverse=True):
                if entry.startswith("chromium-") and not entry.startswith("chromium_headless"):
                    for candidate in sorted(glob.glob(os.path.join(
                            mac_cache, entry, "chrome-mac*", "*.app", "Contents", "MacOS", "*"))):
                        if os.path.isfile(candidate) and os.access(candidate, os.X_OK)                                 and candidate not in found:
                            found.append(candidate)

    # System browser fallbacks
    system_paths = [
        os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(la, "Google", "Chrome", "Application", "chrome.exe"),
        shutil.which("chrome"),
        os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(la, "Microsoft", "Edge", "Application", "msedge.exe"),
        shutil.which("msedge"),
        *(shutil.which(name) for name in (
            "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
            # Arch's brave-bin and the Brave snap install `brave`; the .deb/.rpm
            # packages install `brave-browser`.
            "brave", "brave-browser", "microsoft-edge", "microsoft-edge-stable",
            "vivaldi", "vivaldi-stable", "opera",
        )),
        "/snap/bin/chromium",
        # Official Brave tarball installs live here without a PATH wrapper.
        "/opt/brave.com/brave/brave",
    ]
    if sys.platform == "darwin":
        for root in ("/Applications", os.path.expanduser("~/Applications")):
            for name in ("Google Chrome", "Chromium", "Microsoft Edge",
                         "Brave Browser", "Vivaldi", "Opera"):
                system_paths.append(os.path.join(root, name + ".app", "Contents", "MacOS", name))

    for path in system_paths:
        if path and os.path.isfile(path) and path not in found:
            found.append(path)
            
    return found


def browser_status():
    try:
        return browser_health.checked_browsers(_browser_candidates())
    except OSError:
        return [], ["unreadable browser installation"]


def find_browsers():
    return browser_status()[0]


class TurnstileSolver(ProviderFlowBrowser):
    MAX_ATTEMPTS = 2
    RESOLVE_TRIES = 2
    # Extra time the user gets once the window is shown for a check that
    # didn't pass on its own (an interactive "Verify you are human").
    USER_SOLVE_TIME = 90

    def __init__(self, profile_dir=None, timeout=10, show_window=False, *, background=False):
        self.TOKEN_TIMEOUT = timeout
        # Wayland compositors control placement and may ignore off-screen
        # coordinates. Elsewhere keep the page rendered off-screen.
        self._wayland = sys.platform.startswith("linux") and (
            os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))
        self.show_window = show_window
        self._background = background
        self._headless = background and not show_window
        self.window_request = None
        self._notify = None      # per resolution: notify(waiting_for_user: bool)
        self._revealed = False   # window currently shown for the user
        self._temporary_profile = None
        if not profile_dir:
            self._temporary_profile = tempfile.TemporaryDirectory(
                prefix="platinumspoon-browser-", ignore_cleanup_errors=True)
            profile_dir = self._temporary_profile.name
        self._profile_dir = profile_dir
        self._loop = None
        self._loop_thread = None
        self._browser = None
        self._tab = None
        self._browser_lock = None
        self._user_agent = None
        self._cookies = None
        self._stop_requested = False
        self._init_lock = threading.Lock()

    def _ensure_loop(self):
        with self._init_lock:
            if self._loop is not None:
                return
            ready = threading.Event()
    
            def _run_loop():
                self._loop = asyncio.new_event_loop()
                asyncio.set_event_loop(self._loop)
                self._browser_lock = asyncio.Lock()
                ready.set()
                self._loop.run_forever()
    
            self._loop_thread = threading.Thread(
                target=_run_loop, name="TurnstileSolver-AsyncLoop", daemon=True
            )
            self._loop_thread.start()
            ready.wait(timeout=5)

    def _submit(self, coro, timeout=None):
        self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    async def _close_browser(self):
        browser, self._browser = self._browser, None
        self._tab = None
        if browser is None:
            return
        # Keep the lock until the profile is free even if the user pauses
        # during the switch from headless to interactive Chromium.
        shutdown = asyncio.create_task(self._stop_instance(browser))
        try:
            await asyncio.shield(shutdown)
        except asyncio.CancelledError:
            await shutdown
            raise

    @staticmethod
    async def _stop_instance(browser):
        try:
            logger.info("TurnstileSolver: stopping browser")
            # nodriver's stop() is synchronous (it terminates the process
            # itself); only await it if a version returns a coroutine. The
            # timeout guards against that hanging on a frozen browser.
            process = getattr(browser, "_process", None)
            result = browser.stop()
            if inspect.isawaitable(result):
                await asyncio.wait_for(result, timeout=3.0)
            # nodriver.stop() signals termination. Wait before reusing the profile.
            if isinstance(process, asyncio.subprocess.Process):
                await asyncio.wait_for(process.wait(), timeout=5)
        except Exception as e:
            logger.error("TurnstileSolver: error stopping browser gracefully (%s)",
                         type(e).__name__)
            # Force kill the underlying process if gracefully stopping failed
            try:
                proc = process or getattr(getattr(browser, "config", None), "browser_process", None)
                if proc:
                    proc.kill()
                    if isinstance(proc, asyncio.subprocess.Process):
                        await asyncio.wait_for(proc.wait(), timeout=2)
            except Exception as kill_e:
                logger.error("TurnstileSolver: failed to force kill browser (%s)",
                             type(kill_e).__name__)

    # Edge/Chrome sometimes take longer than nodriver waits for to open their
    # debugging port ("Failed to connect to browser"). It is intermittent, so
    # retry before giving up on a browser.
    LAUNCH_TRIES = 3

    def _kill_stray_browsers(self):
        """Kill browser processes still holding this solver's profile folder
        (a failed start leaves one running, which makes the next start fail)."""
        # Never use a caller-supplied path as a process name pattern.
        if self._temporary_profile is None:
            return
        marker = os.path.basename(self._temporary_profile.name)
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "
                     f"'*{marker}*' -and $_.Name -match 'msedge|chrome' }} | "
                     "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                    capture_output=True, timeout=20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                subprocess.run(["pkill", "-f", marker], capture_output=True, timeout=10)
        except Exception as e:
            logger.warning("TurnstileSolver: could not clean up stray browser processes (%s)",
                           type(e).__name__)

    async def _start_with_retries(self, bp):
        for attempt in range(1, self.LAUNCH_TRIES + 1):
            try:
                self._browser = await nodriver.start(
                    headless=self._headless,
                    browser_executable_path=bp,
                    user_data_dir=self._profile_dir,
                    sandbox=False,
                    browser_args=[
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-restore-session-state",
                        "--window-size=500,550",
                        *(["--start-minimized"] if self._wayland and not self._background and not self.show_window else []),
                        "--window-position=50,50" if self._background or self.show_window
                        else "--window-position=-32000,-32000",
                        # Keep timers and rendering at full speed while the
                        # window is off-screen or covered by other windows.
                        "--disable-backgrounding-occluded-windows",
                        "--disable-renderer-backgrounding",
                        "--disable-background-timer-throttling",
                    ],
                )
                self._tab = await self._browser.get("about:blank")
                if self._wayland and not self._background and not self.show_window:
                    await self._minimize(self._tab)
                return
            except Exception as e:
                self._browser = None
                self._tab = None
                await asyncio.get_running_loop().run_in_executor(None, self._kill_stray_browsers)
                if attempt == self.LAUNCH_TRIES:
                    raise
                logger.warning("TurnstileSolver: start attempt %s/%s failed (%s); retrying",
                               attempt, self.LAUNCH_TRIES, type(e).__name__)
                await asyncio.sleep(1)

    async def _ensure_browser(self):
        if self._browser is not None:
            return
        candidates = find_browsers()
        if not candidates:
            raise RuntimeError(
                "No Chromium-based browser was found. Install Google Chrome, "
                "Chromium, Microsoft Edge or Brave, run "
                "`python -m playwright install chromium`, or keep the "
                "playwright-chromium folder beside the executable."
            )
        os.makedirs(self._profile_dir, exist_ok=True)
        # A crashed/orphaned Chromium can leave Singleton* files behind; nodriver
        # then hands the new launch off to the dead instance and fails to
        # connect. Nothing else can be using this profile (self._browser is
        # None here), so clear them before starting.
        for stale in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            stale_path = os.path.join(self._profile_dir, stale)
            if os.path.lexists(stale_path):
                try:
                    os.remove(stale_path)
                except OSError:
                    pass
        last_err = None
        for bp in candidates:
            try:
                logger.info("TurnstileSolver: starting browser %s", bp)
                await self._start_with_retries(bp)
                await self._tab.send(cdp.page.add_script_to_evaluate_on_new_document(
                    """(() => {
                        Object.defineProperty(window, 'open', {
                            configurable: true, writable: false, value: () => null,
                        });
                        const blockBlank = e => {
                            const el = e.target?.closest?.('a[target="_blank"], form[target="_blank"]');
                            if (el) { el.target = '_self'; e.preventDefault(); }
                        };
                        document.addEventListener('click', blockBlank, true);
                        document.addEventListener('auxclick', blockBlank, true);
                        const origAnchorClick = HTMLAnchorElement.prototype.click;
                        HTMLAnchorElement.prototype.click = function () {
                            if (this.target === '_blank') this.target = '_self';
                            return origAnchorClick.call(this);
                        };
                        const origFormSubmit = HTMLFormElement.prototype.submit;
                        HTMLFormElement.prototype.submit = function () {
                            if (this.target === '_blank') this.target = '_self';
                            return origFormSubmit.call(this);
                        };
                        new MutationObserver(records => {
                            for (const r of records)
                                for (const n of r.addedNodes)
                                    if (n.nodeType === 1 && n.getAttribute?.('target') === '_blank')
                                        n.setAttribute('target', '_self');
                        }).observe(document, {childList: true, subtree: true});
                    })();"""
                ))
                logger.info("TurnstileSolver: browser ready, popup creation blocked")
                return
            except Exception as e:
                last_err = e
                logger.warning("TurnstileSolver: %s failed (%s)", bp, type(e).__name__)
                self._browser = None
        detail = [ln.strip() for ln in str(last_err or "").splitlines()
                  if ln.strip() and set(ln.strip()) != {"-"}]
        raise RuntimeError(
            "Couldn't start the CAPTCHA browser. Close all Edge/Chrome windows and retry, "
            f"or turn on Settings > Show solver browser. (Last error: {detail[0] if detail else 'unknown'})")

    async def _navigate(self, link, referrer=None, allowed_domains=()):
        if self._tab is None:
            logger.info("TurnstileSolver: retained tab missing; recreating")
            try:
                self._tab = await self._browser.get("about:blank")
            except Exception:
                raise RuntimeError("Failed to create new tab in browser.")

        tab = self._tab
        targets_before = len(self._browser.targets)
        logger.info("TurnstileSolver: navigating tab; targets_before=%s", targets_before)
        try:
            if referrer:
                # Same as following a link on the referrer's page.
                await asyncio.wait_for(tab.send(cdp.page.navigate(url=link, referrer=referrer)), timeout=15.0)
            else:
                await asyncio.wait_for(tab.get(link), timeout=15.0)
            await asyncio.sleep(2)
        except Exception as e:
            logger.warning(
                "TurnstileSolver: navigation timed out or failed (%s); tab is likely dead.",
                type(e).__name__)
            self._tab = None
            raise RuntimeError("Tab navigation failed/hung.") from None

        await self._browser.update_targets()
        logger.info(
            "TurnstileSolver: navigation settled; targets=%s (delta=%+d)",
            len(self._browser.targets), len(self._browser.targets) - targets_before,
        )

        try:
            page_url = await asyncio.wait_for(
                _evaluate(tab, "JSON.stringify(location.href)", return_by_value=True),
                timeout=5.0
            )
            page_url = json.loads(page_url) if isinstance(page_url, str) else str(page_url)
        except Exception:
            page_url = ""

        if not _navigation_allowed(page_url, allowed_domains):
            logger.warning(
                "TurnstileSolver: navigation left the provider's allowed origins; "
                "tab might be hijacked or blank.")
            self._tab = None
            origin = _page_origin(page_url)
            if origin:
                raise UnexpectedNavigationOrigin(origin)
            raise RuntimeError("Tab hijacked or failed to load correct URL.")
            
        logger.info("TurnstileSolver: page loaded on an allowed origin")
        return tab

    async def _minimize(self, tab):
        # nodriver's set_window_state("minimized") restores the window first.
        # Request only the state change to avoid flashing a full-size window.
        try:
            window_id, _ = await tab.get_window()
            bounds = cdp.browser.Bounds(window_state=cdp.browser.WindowState.MINIMIZED)
            await tab.send(cdp.browser.set_window_bounds(window_id, bounds=bounds))
        except Exception as exc:
            logger.warning("Could not minimize verification browser (%s)", type(exc).__name__)

    async def _ask_user(self, tab):
        """Bring the (normally off-screen) window in front of the user so they
        can complete a check that didn't pass on its own."""
        if self._revealed:
            return
        self._revealed = True
        if self._headless:
            self.window_request = threading.Event()
            if self._notify:
                self._notify(True)
            return
        logger.warning("TurnstileSolver: check didn't pass on its own; showing the window for the user")
        try:
            if not self.show_window:
                await tab.set_window_state(left=50, top=50, width=500, height=550, state="normal")
            await tab.bring_to_front()
        except Exception as e:
            logger.warning("TurnstileSolver: could not show the window (%s)",
                           type(e).__name__)
        if self._notify:
            self._notify(True)

    async def _user_done(self, tab):
        """Send the window back off-screen once the check has passed."""
        if not self._revealed:
            return
        self._revealed = False
        self.window_request = None
        if self._background:
            if self._notify:
                self._notify(False)
            return
        try:
            if self._wayland and not self.show_window:
                await self._minimize(tab)
            elif not self.show_window:
                await tab.set_window_state(left=-32000, top=-32000, width=500, height=550, state="normal")
        except Exception as e:
            logger.warning("TurnstileSolver: could not hide the window (%s)",
                           type(e).__name__)
        if self._notify:
            self._notify(False)

    async def _resolve_provider_flow_async(self, link, flow, notify,
                                           expected_domains):
        async with self._browser_lock:
            # Time spent waiting for another task does not use this budget.
            budget = self.TOKEN_TIMEOUT * self.MAX_ATTEMPTS + self.USER_SOLVE_TIME + 120
            return await asyncio.wait_for(
                self._run_locked_flow(link, flow, notify, expected_domains), budget)

    async def _run_locked_flow(self, link, flow, notify, expected_domains):
        headless = self._background and not self.show_window
        if headless != self._headless:
            await self._close_browser()
            self._headless = headless
        try:
            return await self._run_page_flow(link, flow, notify, expected_domains)
        except _OpenVerificationWindow:
            # Chromium cannot switch modes in place. Replay under the same
            # lock and timeout, then close only after collecting cookies.
            await self._close_browser()
            self._headless = False
            try:
                return await self._run_page_flow(link, flow, notify, expected_domains)
            finally:
                await self._close_browser()

    async def _watch_headless_flow(self, operation):
        # Keep polling the page while the button is available. A challenge
        # may complete without intervention.
        work = asyncio.create_task(operation)
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=0.2)
                request = self.window_request
                if not work.done() and request is not None and request.is_set():
                    raise _OpenVerificationWindow
            return await work
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    async def _run_page_flow(self, link, flow, notify, expected_domains):
        self._notify, self._revealed = notify, False
        try:
            await self._ensure_browser()
            session = _BrowserPageSession(self, expected_domains)
            if self._headless:
                direct_url = await self._watch_headless_flow(flow(session, link))
            else:
                direct_url = await flow(session, link)
        finally:
            # Never leave the window on screen (a failure closes the browser).
            if self._revealed and self._tab is not None:
                try:
                    await asyncio.wait_for(self._user_done(self._tab), timeout=5)
                except Exception:
                    pass
            self.window_request = None
            self._notify, self._revealed = None, False

        if not isinstance(direct_url, str):
            direct_url = ""
        session._tab = self._tab
        user_agent = await session.user_agent()
        cookies = await session.cookies_for(direct_url)
        self._user_agent = user_agent
        self._cookies = cookies
        logger.info("TurnstileSolver: provider flow resolved")

        # Navigating back to about:blank cleans up the solver window visually
        # and prevents the page from continuing to execute scripts or use RAM
        # while waiting for the next link.
        try:
            if self._tab is not None:
                await asyncio.wait_for(self._tab.get("about:blank"), timeout=5)
        except Exception as e:
            logger.warning(
                "TurnstileSolver: could not clear tab after solve (%s)",
                type(e).__name__)

        return {"direct_url": direct_url, "cookies": cookies,
                "user_agent": user_agent}

    async def _run_checked(self, operation, flow):
        # Also interrupt lock waits, navigation and stalled driver calls.
        if not isinstance(flow, CancellableFlow):
            return await self._resolve_with_cleanup(operation)
        flow.check_cancelled()
        work = asyncio.create_task(self._resolve_with_cleanup(operation))
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=0.2)
                flow.check_cancelled()
            return await work
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    def read_isolated_page(self, url, reader, interrupted):
        """Run on the scanner thread, separate from interactive CAPTCHA tabs."""
        async def scan():
            candidates = find_browsers()
            if not candidates:
                raise RuntimeError("No scan browser available")
            with tempfile.TemporaryDirectory(
                    prefix="platinumspoon-scan-", ignore_cleanup_errors=True) as profile:
                browser = await nodriver.start(
                    headless=True, user_data_dir=profile, browser_executable_path=candidates[0],
                    browser_args=["--no-first-run", "--no-default-browser-check",
                                  "--disable-background-networking"])
                try:
                    await browser.send(cdp.browser.set_download_behavior("deny"))
                    tab = await browser.get(url)

                    async def evaluate(script):
                        return await _evaluate(tab, script, return_by_value=True)

                    return await reader(evaluate)
                finally:
                    result = browser.stop()
                    if inspect.isawaitable(result):
                        await result

        async def run():
            job = asyncio.create_task(asyncio.wait_for(scan(), timeout=40))
            try:
                while not job.done():
                    if interrupted() or self._stop_requested:
                        return []
                    await asyncio.wait([job], timeout=0.2)
                return job.result()
            finally:
                if not job.done():
                    job.cancel()
                    await asyncio.gather(job, return_exceptions=True)

        if interrupted() or self._stop_requested:
            return []
        return asyncio.run(run())

    def run_provider_flow(self, link, flow, notify=None, expected_domains=()):
        """Run one provider page flow under the shared browser lock/loop.

        ``flow(session, link)`` is defined in the host provider module and
        uses only the ``BrowserSession`` seam. Shared cleanup and the existing
        disconnect-only solver retry wrap every flow attempt.
        """
        return self._submit(self._run_checked(
            lambda: self._resolve_provider_flow_async(
                link, flow, notify, tuple(expected_domains)), flow))

    def get_direct_link(self, link, notify=None):
        """Compatibility wrapper for older callers.

        Routing comes from the frozen registry and the same provider flows;
        this method contains no host list or page behavior of its own.
        """
        from host_providers import default_registry
        from host_providers.types import WorkerContext
        provider = default_registry().lookup(link)
        context = WorkerContext(
            should_cancel=lambda: bool(self._stop_requested),
            browser=self,
            notify_user=notify,
        )
        resolved = provider.resolve(link, context)
        return {"direct_url": resolved.url,
                "cookies": dict(resolved.cookies),
                "user_agent": resolved.user_agent}

    async def _resolve_with_cleanup(self, operation):
        last_error = None
        for attempt in range(1, self.RESOLVE_TRIES + 1):
            try:
                return await operation()
            except Exception as exc:
                last_error = exc
                # A browser that disconnected can leave the task stuck in the
                # "waiting for you" state; clear that before a fresh attempt.
                if self._revealed and self._notify is not None:
                    try:
                        self._notify(False)
                    except Exception:
                        pass
                self._revealed = False
                # Any failed resolution tears the browser down so a broken
                # instance is never reused.
                async with self._browser_lock:
                    await self._close_browser()
                if (
                    self._stop_requested
                    or attempt >= self.RESOLVE_TRIES
                    or not _is_transient_browser_error(exc)
                ):
                    raise
                logger.warning(
                    "TurnstileSolver: browser disconnected while resolving "
                    "(%s); starting a fresh browser and retrying (%s/%s)",
                    type(exc).__name__, attempt + 1, self.RESOLVE_TRIES,
                )
                await asyncio.sleep(1)
        raise last_error

    @property
    def user_agent(self):
        return self._user_agent

    @property
    def cookies(self):
        return self._cookies or {}

    def stop(self):
        self._stop_requested = True
        if self._browser is not None and self._loop is not None:
            try:
                self._submit(self._stop_browser_async(), timeout=10)
            except Exception:
                pass
        self._browser = None
        if self._loop is not None and self._loop.is_running():
            try:
                # Cancel lingering tasks (wedged listeners/websockets) before
                # stopping the loop; otherwise Python can hang at exit.
                async def _cancel_pending():
                    current = asyncio.current_task()
                    pending = [t for t in asyncio.all_tasks() if t is not current]
                    for t in pending:
                        t.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)

                future = asyncio.run_coroutine_threadsafe(_cancel_pending(), self._loop)
                future.result(timeout=5)
            except Exception:
                pass
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        self._loop = None
        if self._temporary_profile is not None:
            self._temporary_profile.cleanup()

    async def _stop_browser_async(self):
        if self._browser is not None:
            try:
                result = self._browser.stop()
                if inspect.isawaitable(result):
                    await asyncio.wait_for(result, timeout=5.0)
            except Exception:
                # Graceful stop can hang on a wedged listener; kill instead.
                try:
                    proc = getattr(getattr(self._browser, "config", None),
                                   "browser_process", None)
                    if proc:
                        proc.kill()
                except Exception:
                    pass
