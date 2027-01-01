"""Browser provider-flow behavior checks (review findings F1, F2, F4).

Run: python test_provider_behavior_browser.py

These checks close the browser-seam coverage gap (MISTRAL_REVIEW.md F1):
the production resolution route — ``resolve_with_browser``'s
``ProviderFlowBrowser`` branch, the three real page flows, and the real
``TurnstileSolver.run_provider_flow`` / ``_BrowserPageSession`` wrapper —
is driven end to end with deterministic offline doubles:

- a scripted page answers the flows' JS probes; a ``FakePageSession``
  implements the BrowserSession seam; a nominal ``FlowRunnerService``
  exposes ``run_provider_flow`` and deliberately NO ``get_direct_link``,
  so any legacy fallback fails these tests (the adapter must take the flow
  branch);
- a virtual clock (patched ``asyncio.sleep`` + ``time.monotonic``) keeps
  the flows' polling loops fast and independent of real time;
- for the representative end-to-end case, the REAL solver, its REAL
  ``_BrowserPageSession`` and the shared lock/cleanup wrapper run against
  a fake nodriver browser/tab — no browser is ever launched.

Coverage: success and a timeout for each of the three host flows (both
legacy FuckingFast timeout shapes), mode + session isolation, typed
ProviderTimeout mapping of the flows' own error texts, recovery after a
failed flow without lock or thread leaks, invalid ports failing both
registry lookup and navigation (F2), intended subdomains routing without
parent-domain cookie sharing, and the worker reporting "Solving
CAPTCHA..." during a silent solve (F4). No live hosts, no credentials,
no display, no CAPTCHA interactions, no new dependencies.
"""
import asyncio
import contextlib
import json
import os
import sys
import tempfile
import threading
import time
import types
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cf_turnstile
from host_providers import (ProviderTimeout, TransferMode, WorkerContext,
                            default_registry)
from host_providers.browser_adapter import (ProviderFlowBrowser,
                                           UnexpectedNavigationOrigin,
                                           same_origin, scope_cookies)
from host_providers.fuckingfast import resolve_fuckingfast
from host_providers.datanodes import resolve_datanodes
from host_providers.bzzhr import resolve_bzzhr
from host_providers.types import UnsupportedLink

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name


# ---------------------------------------------------------------------------
# controlled clock: the flows' polling loops never touch real time
# ---------------------------------------------------------------------------

class ControlledClock:
    """Virtual monotonic clock: ``asyncio.sleep`` advances it instantly, so
    token waits, reveal windows and challenge deadlines elapse in
    microseconds while the flows' own comparisons stay untouched."""

    def __init__(self, start=1000.0):
        self.now = start
        self.sleeps = []

    @contextlib.contextmanager
    def install(self):
        clock = self
        real_yield = asyncio.sleep          # captured before patching

        async def fast_sleep(seconds, *args, **kwargs):
            clock.sleeps.append(seconds)
            clock.now += max(0.0, float(seconds or 0))
            await real_yield(0)              # one real yield: loops stay fair

        with patch("asyncio.sleep", fast_sleep), \
                patch("time.monotonic", lambda: clock.now):
            yield self


# ---------------------------------------------------------------------------
# scripted page + session doubles (flow level)
# ---------------------------------------------------------------------------

class ScriptedPage:
    """A fake host page: answers JS probes from an ordered (fragment,
    result) table; unknown scripts answer JSON null. ``open_errors`` pops
    scripted navigation failures (e.g. BZZHR's partner redirect)."""

    def __init__(self, rules, cookies=None, user_agent='"syntheticUA/1.0"'):
        self.rules = list(rules)
        self.cookies = cookies or {}
        self.user_agent = user_agent
        self.evaluate_calls = []
        self.open_errors = []

    def evaluate(self, script, **kwargs):
        self.evaluate_calls.append(script)
        for fragment, result in self.rules:
            if fragment in script:
                return result
        if "navigator.userAgent" in script:
            return self.user_agent       # JSON-encoded, like a real page
        return "null"

    def cookies_for(self, destination_url):
        return dict(self.cookies)


class FakePageSession:
    """Deterministic BrowserSession double: scripted JS results, recorded
    seam calls, reveal/hide driving the notify callback like the real one."""

    def __init__(self, page, notify=None, token_timeout=1, max_attempts=1,
                 user_solve_time=0):
        self.page = page
        self.notify = notify
        self.token_timeout = token_timeout
        self.max_attempts = max_attempts
        self.user_solve_time = user_solve_time
        self.stop_requested = False
        self.revealed = False
        self.calls = []
        self.response_listeners = []

    async def open(self, link):
        self.calls.append(("open", link))
        if self.page.open_errors:
            raise self.page.open_errors.pop(0)
        self.page.current_url = link

    async def navigate(self, link, *, referrer=None, fresh_tab=False):
        self.calls.append(("navigate", link, referrer, fresh_tab))
        self.page.current_url = link

    async def evaluate(self, script, *, await_promise=False, timeout=None):
        self.calls.append(("evaluate", script))
        return self.page.evaluate(script)

    async def click(self, selector, *, timeout=3):
        self.calls.append(("click", selector))

    async def listen_response_urls(self, callback):
        self.calls.append(("listen",))
        self.response_listeners.append(callback)

    async def reveal(self):
        self.calls.append(("reveal",))
        self.revealed = True
        if self.notify is not None:
            self.notify(True)

    async def hide(self):
        self.calls.append(("hide",))
        if self.revealed and self.notify is not None:
            self.notify(False)
        self.revealed = False

    async def user_agent(self):
        # The real session seam unwraps the JSON-encoded evaluate result.
        raw = self.page.evaluate("navigator.userAgent")
        return json.loads(raw) if isinstance(raw, str) else raw

    async def cookies_for(self, destination_url):
        return self.page.cookies_for(destination_url)


class FlowRunnerService(ProviderFlowBrowser):
    """Nominal provider-flow browser service (review F1's remedy): runs the
    REAL provider flow on a scripted page under the documented result
    contract. It deliberately exposes NO ``get_direct_link`` — if the
    adapter ever falls back to the legacy branch, every test using this
    double fails with a translated AttributeError instead of passing."""

    def __init__(self, page, **session_kwargs):
        self.page = page
        self.session_kwargs = session_kwargs
        self.notifications = []
        self.last_session = None

    def run_provider_flow(self, link, flow, notify=None, expected_domains=()):
        notifications = self.notifications

        def recording_notify(shown):
            notifications.append(shown)
            if notify is not None:
                notify(shown)

        session = FakePageSession(self.page, notify=recording_notify,
                                  **self.session_kwargs)
        self.last_session = session

        async def run():  # mirrors the solver wrapper's documented tail
            direct_url = await flow(session, link)
            if not isinstance(direct_url, str):
                direct_url = ""
            cookies = await session.cookies_for(direct_url)
            user_agent = await session.user_agent()
            return direct_url, cookies, user_agent

        direct_url, cookies, user_agent = asyncio.run(run())
        return {"direct_url": direct_url,
                "cookies": cookies,
                "user_agent": user_agent}


def resolve_via_provider(link, service):
    """The full production route minus the solver wrapper: registry lookup,
    the provider's resolve, the adapter's ProviderFlowBrowser branch."""
    context = WorkerContext(should_cancel=lambda: False, browser=service)
    provider = default_registry().lookup(link)
    return provider.resolve(link, context)


FF_LINK = "https://fuckingfast.co/abc123#Game.rar"
DN_LINK = "https://datanodes.to/xyz"
BZ_LINK = "https://bzzhr.to/hjcobfz259jz"


# ---------------------------------------------------------------------------
# F1: the three real flows through the ProviderFlowBrowser branch
# ---------------------------------------------------------------------------

def test_fuckingfast_click_path_success_and_timeout():
    # Success: the page has the DOWNLOAD button; the htmx hook records the
    # HX-Redirect and the flow returns it, revealing then hiding the window.
    page = ScriptedPage([
        ("a[hx-post", "true"),                          # has_button probe
        ("window.__ff", '{"redirect": "/f/abc123/dl?sig=synthetic", '
                        '"status": 200}'),              # hook state poll
    ])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(FF_LINK, service)
    assert link.mode is TransferMode.SESSION
    assert link.url == "https://fuckingfast.co/f/abc123/dl?sig=synthetic"
    assert service.last_session.calls[0] == ("open", FF_LINK)
    assert ("click", 'a[hx-post*="/go"]') in service.last_session.calls
    # The last attempt shows the window for the user; success hides it again.
    assert ("reveal",) in service.last_session.calls
    assert ("hide",) in service.last_session.calls
    assert service.notifications == [True, False]

    # Timeout (baseline line 489 shape): the button never yields a link.
    page = ScriptedPage([("a[hx-post", "true"),
                         ("window.__ff", '{"redirect": null}')])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        try:
            resolve_via_provider(FF_LINK, service)
        except ProviderTimeout as error:
            message = str(error)
        else:
            raise AssertionError("click-path timeout was not a ProviderTimeout")
    assert "FuckingFast did not return a download link after" in message
    assert "seconds (last response: HTTP" in message
    assert "may not have been completed in the browser window" in message


def test_fuckingfast_token_path_success_and_timeout():
    # Success: a Turnstile widget is present, the token arrives, the /go
    # fetch answers an HX-Redirect.
    token = "tok" + "synthetic" * 5                     # longer than 20 chars
    page = ScriptedPage([
        ("a[hx-post", "false"),                         # has_button probe
        ("hasWidget", '{"token": "", "hasWidget": true}'),   # challenge state
        ("JSON.stringify(window.turnstileToken", json.dumps(token)),  # token poll
        ("fetch('/f/", '{"status": 200, "hxRedirect": '
                       '"https://dl.example/f?sig=synthetic"}'),
    ], cookies={"cf_clearance": "synthetic"})
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(FF_LINK, service)
    assert link.url == "https://dl.example/f?sig=synthetic"
    assert link.mode is TransferMode.SESSION
    assert dict(link.cookies) == {"cf_clearance": "synthetic"}
    assert link.user_agent == "syntheticUA/1.0"
    assert ("hide",) in service.last_session.calls      # window hidden after

    # Timeout (baseline line 565 shape): the widget never passes.
    page = ScriptedPage([
        ("a[hx-post", "false"),
        ("hasWidget", '{"token": "", "hasWidget": true}'),
        ("JSON.stringify(window.turnstileToken", "null"),   # token never arrives
    ])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        try:
            resolve_via_provider(FF_LINK, service)
        except ProviderTimeout as error:
            message = str(error)
        else:
            raise AssertionError("token timeout was not a ProviderTimeout")
    assert "Cloudflare Turnstile was not completed after" in message
    assert message != "The browser check timed out."   # known shape passes through


def test_datanodes_flow_success_and_turnstile_timeout():
    # Success: the step JS reports the captured direct URL; the network
    # listener was registered through the seam.
    page = ScriptedPage([
        ("__dn_hooked", '{"url": "https://dlproxy.example/d/file.rar?sig=synthetic", '
                        '"hasCaptcha": false}'),
    ])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(DN_LINK, service)
    assert link.url == "https://dlproxy.example/d/file.rar?sig=synthetic"
    assert link.mode is TransferMode.SESSION
    assert service.last_session.calls[0] == ("open", DN_LINK)
    assert ("listen",) in service.last_session.calls
    assert service.notifications == []               # silent solve: no reveal

    # Timeout (baseline line 710 shape): the challenge never clears. The
    # flow reveals the window for the user before giving up.
    page = ScriptedPage([
        ("__dn_hooked", '{"hasCaptcha": true}'),
    ])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        try:
            resolve_via_provider(DN_LINK, service)
        except ProviderTimeout as error:
            message = str(error)
        else:
            raise AssertionError("DataNodes timeout was not a ProviderTimeout")
    assert "DataNodes Turnstile was not completed after" in message
    assert ("reveal",) in service.last_session.calls
    assert service.notifications == [True]


def test_bzzhr_flow_success_and_challenge_timeout():
    # Success, including the partner-origin policy: the first open is sent
    # to the partner site, the flow reopens with it as referrer, the page
    # then offers the htmx download button and the fetch answers HX-Redirect.
    page = ScriptedPage([
        ("download-btn", '{"origin": "https://bzzhr.to", "href": "/dl?t=synthetic", '
                         '"challenge": false}'),
        ("hx: r.headers", '{"status": 204, "hx": "/file?sig=synthetic"}'),
    ])
    page.open_errors = [UnexpectedNavigationOrigin("https://partner.example")]
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(BZ_LINK, service)
    assert link.url == "https://bzzhr.to/file?sig=synthetic"   # urljoin absolute
    assert ("navigate", BZ_LINK, "https://partner.example/", False) \
        in service.last_session.calls

    # Timeout (baseline line 784 shape): the Cloudflare challenge persists.
    page = ScriptedPage([
        ("download-btn", '{"origin": "https://bzzhr.to", "href": null, '
                         '"challenge": true}'),
    ])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        try:
            resolve_via_provider(BZ_LINK, service)
        except ProviderTimeout as error:
            message = str(error)
        else:
            raise AssertionError("bzzhr timeout was not a ProviderTimeout")
    assert "bzzhr.to's Cloudflare check was not completed after" in message
    assert service.notifications == [True]           # revealed before giving up


def test_resolved_modes_and_session_isolation_per_host():
    solved_page = lambda: ScriptedPage([
        ("__dn_hooked", '{"url": "https://dl.example/d?sig=synthetic"}'),
    ], cookies={"cf_clearance": "shared"})
    ff_page = ScriptedPage([
        ("a[hx-post", "true"),
        ("window.__ff", '{"redirect": "https://ff.example/d?sig=synthetic"}'),
    ], cookies={"cf_clearance": "shared"})
    bz_page = ScriptedPage([
        ("download-btn", '{"origin": "https://bzzhr.to", "href": "/dl?t=s", '
                         '"challenge": false}'),
        ("hx: r.headers", '{"status": 204, "hx": "/file?sig=synthetic"}'),
    ], cookies={"cf_clearance": "shared"})
    with ControlledClock().install():
        dn = resolve_via_provider(DN_LINK, FlowRunnerService(solved_page()))
        ff = resolve_via_provider(FF_LINK, FlowRunnerService(ff_page))
        bz = resolve_via_provider(BZ_LINK, FlowRunnerService(bz_page))
    # FuckingFast and DataNodes are SESSION: the browser's scoped cookies and
    # UA ride along as defensive copies for the curl transport.
    assert dn.mode is TransferMode.SESSION and ff.mode is TransferMode.SESSION
    assert dict(dn.cookies) == {"cf_clearance": "shared"}
    assert dict(ff.cookies) == {"cf_clearance": "shared"}
    # BZZHR is BROWSER + DIRECT: the adapter drops the browser credentials
    # entirely even though the page offered them.
    assert bz.mode is TransferMode.DIRECT
    assert not bz.cookies and bz.user_agent is None


def test_flow_branch_required_not_the_legacy_fallback():
    page = ScriptedPage([
        ("__dn_hooked", '{"url": "https://dl.example/d?sig=synthetic"}'),
    ])
    service = FlowRunnerService(page)
    # The double is a nominal flow browser with no legacy entry point: any
    # fallback to get_direct_link would raise and fail this test.
    assert isinstance(service, ProviderFlowBrowser)
    assert not hasattr(service, "get_direct_link")
    with ControlledClock().install():
        link = resolve_via_provider(DN_LINK, service)
    assert link.url == "https://dl.example/d?sig=synthetic"
    assert page.evaluate_calls, "the real page flow never ran"


# ---------------------------------------------------------------------------
# the real solver wrapper: run_provider_flow, _BrowserPageSession, cleanup
# ---------------------------------------------------------------------------

class FakeElement:
    def __init__(self, recorder):
        self._recorder = recorder

    async def click(self):
        self._recorder.append(("element-click",))


class FakeTab:
    """The nodriver surface _BrowserPageSession and _navigate touch."""

    def __init__(self, page, recorder):
        self.page = page
        self.recorder = recorder
        self.handlers = []

    async def get(self, url):
        self.recorder.append(("tab.get", url))
        if url != "about:blank":
            self.page.current_url = url
        return self

    async def send(self, command):
        url = getattr(command, "url", None)
        self.recorder.append(("tab.send", type(command).__name__, url))
        if url:                                    # cdp.page.navigate
            self.page.current_url = url
        return None

    async def evaluate(self, script, **kwargs):
        self.recorder.append(("tab.evaluate", script[:60]))
        return self.page.evaluate(script)

    async def select(self, selector, timeout=3):
        self.recorder.append(("tab.select", selector))
        return FakeElement(self.recorder)

    def add_handler(self, event_type, callback):
        self.handlers.append((event_type.__name__, callback))
        self.recorder.append(("add_handler", event_type.__name__))

    async def set_window_state(self, **kwargs):
        self.recorder.append(("set_window_state",))

    async def bring_to_front(self):
        self.recorder.append(("bring_to_front",))


class FakeCookieJar:
    def __init__(self, cookies):
        self._cookies = cookies

    async def get_all(self):
        return list(self._cookies)


class FakeBrowser:
    instances = []

    def __init__(self, page, cookies):
        self.page = page
        self.cookies = FakeCookieJar(cookies)
        self.targets = []
        self.stopped = 0
        FakeBrowser.instances.append(self)

    async def get(self, url):
        self.targets.append(object())
        return FakeTab(self.page, self.page.recorder)

    async def update_targets(self):
        return None

    def stop(self):
        self.stopped += 1


def _cookie(name, value, domain, path="/", secure=False):
    return types.SimpleNamespace(name=name, value=value, domain=domain,
                                 path=path, secure=secure)


def solver_patches(page, cookies):
    """Patch the browser-discovery surface: find_browsers and nodriver.start
    return fakes; no process or browser is ever launched."""

    async def fake_start(**kwargs):
        return FakeBrowser(page, cookies)

    return (patch.object(cf_turnstile, "find_browsers",
                         lambda: ["/fake/synthetic-chromium"]),
            patch.object(cf_turnstile.nodriver, "start", fake_start))


def test_solver_end_to_end_datanodes_with_fake_browser_io():
    recorder = []
    page = ScriptedPage([
        ("location.href", '"https://datanodes.to/xyz"'),
        ("__dn_hooked", '{"url": "https://dlproxy.example/d/file.rar?sig=synthetic", '
                        '"hasCaptcha": false}'),
        ("navigator.userAgent", '"solverUA/1.0"'),
    ])
    page.recorder = recorder
    # The fake browser store: one cookie for the destination host, one for an
    # unrelated host — the REAL scope_cookies must select only the first.
    cookies = [_cookie("cf_clearance", "synthetic", "dlproxy.example"),
               _cookie("other", "nope", "unrelated.example")]
    solver = cf_turnstile.TurnstileSolver(
        timeout=1, profile_dir=os.path.join(_home.name, "solver-e2e"))
    assert isinstance(solver, ProviderFlowBrowser)
    try:
        with contextlib.ExitStack() as stack:
            for p in solver_patches(page, cookies):
                stack.enter_context(p)
            with ControlledClock().install():
                link = resolve_via_provider(DN_LINK, solver)
        assert link.url == "https://dlproxy.example/d/file.rar?sig=synthetic"
        assert link.mode is TransferMode.SESSION
        assert dict(link.cookies) == {"cf_clearance": "synthetic"}
        assert link.user_agent == "solverUA/1.0"
        # The real session registered the network listener through the seam.
        assert ("add_handler", "ResponseReceived") in recorder
        # The wrapper cleaned the tab up (about:blank) after the flow.
        assert ("tab.get", "about:blank") in recorder
    finally:
        solver.stop()
    assert _wait_solver_threads_gone(), "solver loop thread leaked"


def test_solver_recovery_after_failed_flow_without_leaks():
    class CrashingPage(ScriptedPage):
        """Every in-page probe dies: the wrapper must tear the browser
        down, and a later flow on the same solver must recover."""

        def evaluate(self, script, **kwargs):
            if "location.href" in script:
                return '"https://datanodes.to/xyz"'
            raise RuntimeError("synthetic page step exploded")

    recorder = []
    page = CrashingPage([
        ("__dn_hooked", '{"url": "https://dl.example/d?sig=synthetic"}'),
    ])
    page.recorder = recorder
    cookies = [_cookie("cf_clearance", "synthetic", "dl.example")]
    solver = cf_turnstile.TurnstileSolver(
        timeout=1, profile_dir=os.path.join(_home.name, "solver-recovery"))
    FakeBrowser.instances.clear()
    try:
        with contextlib.ExitStack() as stack:
            for p in solver_patches(page, cookies):
                stack.enter_context(p)
            with ControlledClock().install():
                # The first flow fails on a non-transient page error: the
                # wrapper gives up and tears the browser down.
                try:
                    resolve_via_provider(DN_LINK, solver)
                except Exception as error:
                    failure = error
                else:
                    raise AssertionError("crashing flow unexpectedly succeeded")
                failed_instances = list(FakeBrowser.instances)
                assert failed_instances, "no browser was ever created"
                assert all(browser.stopped >= 1
                           for browser in failed_instances), \
                    "a failed flow left its browser running"
            with ControlledClock().install():
                # Recovery: the second flow acquires the same lock, gets a
                # fresh browser against a healthy page and completes. The
                # later patch (inner stack) wins over the crashing one.
                good_page = ScriptedPage([
                    ("location.href", '"https://datanodes.to/xyz"'),
                    ("__dn_hooked", '{"url": "https://dl.example/d?sig=synthetic"}'),
                ])
                good_page.recorder = recorder
                with contextlib.ExitStack() as inner:
                    for p in solver_patches(good_page, cookies):
                        inner.enter_context(p)
                    link = resolve_via_provider(DN_LINK, solver)
        assert link.url == "https://dl.example/d?sig=synthetic"
        # A fresh instance served the recovery (none of the failed ones was
        # reused), and it may legitimately stay alive for the next link.
        reused = [b for b in FakeBrowser.instances if b in failed_instances
                  and b.stopped < 1]
        assert not reused, "a torn-down browser was reused"
        assert len(FakeBrowser.instances) == len(failed_instances) + 1
        # Exactly one solver loop thread throughout: no thread leaks.
        assert len(_solver_loop_threads()) == 1
    finally:
        solver.stop()
    assert all(browser.stopped >= 1 for browser in FakeBrowser.instances), \
        "stop() left a browser instance running"
    assert _wait_solver_threads_gone(), "solver loop thread leaked"


def _solver_loop_threads():
    return [t for t in threading.enumerate() if t.name == "TurnstileSolver-AsyncLoop"]


def _wait_solver_threads_gone(timeout=10.0):
    """stop() stops the loop thread asynchronously; wait it out (bounded,
    real-time spin — never depends on the controlled clock)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _solver_loop_threads():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------------------
# F2: navigation validation and subdomain cookie isolation
# ---------------------------------------------------------------------------

def test_invalid_ports_fail_registry_and_navigation():
    registry = default_registry()
    for bad in ("https://datanodes.to:notaport/x", "https://datanodes.to:99999/x"):
        # The registry rejects the input...
        try:
            registry.lookup(bad)
        except UnsupportedLink:
            pass
        else:
            raise AssertionError(f"registry accepted {bad!r}")
        # ...and the solver's navigation allow-list must agree, so a link
        # can never route but be blocked, or vice versa (review F2).
        assert cf_turnstile._navigation_allowed(bad, ("datanodes.to",)) is False, bad
        assert cf_turnstile._page_origin(bad) is None, bad
    # Valid ports still navigate.
    assert cf_turnstile._navigation_allowed(
        "https://datanodes.to:443/x", ("datanodes.to",)) is True


def test_intended_subdomains_route_without_parent_cookie_sharing():
    registry = default_registry()
    sub = "https://cdn.danodes.to/x".replace("danodes", "datanodes")
    # Intended subdomains route to the provider in BOTH matching places.
    assert registry.lookup(sub).name == "datanodes"
    assert registry.supports(sub) is True
    assert cf_turnstile._navigation_allowed(sub, ("datanodes.to",)) is True
    # ...but a host-only cookie set on the subdomain never travels to the
    # parent, in either direction across a redirect (different origin).
    sub_cookie = [_cookie("sess", "sub", "cdn.danodes.to".replace("danodes", "datanodes"))]
    assert scope_cookies(sub_cookie, "https://datanodes.to/file.rar") == {}
    assert scope_cookies(sub_cookie, sub) == {"sess": "sub"}
    assert same_origin(sub, "https://datanodes.to/file.rar") is False
    # A dotted parent-domain cookie legitimately reaches the subdomain.
    parent_cookie = [_cookie("wide", "1", ".datanodes.to")]
    assert scope_cookies(parent_cookie, sub) == {"wide": "1"}
    assert scope_cookies(parent_cookie, "https://datanodes.to/f.rar") == {"wide": "1"}


# ---------------------------------------------------------------------------
# F4: the worker reports the solve before any reveal
# ---------------------------------------------------------------------------

def test_worker_reports_solving_captcha_during_silent_flow():
    import platinumspoon as app
    from http.server import BaseHTTPRequestHandler, HTTPServer
    qt = app.QApplication.instance() or app.QApplication([])

    # A local HTTP fixture serves the resolved link, so the task can finish
    # for real without ever touching the network.
    payload = b"synthetic fixture bytes\n" * 64

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    direct_url = f"http://127.0.0.1:{server.server_port}/file.rar"

    entered = threading.Event()
    release = threading.Event()

    class BlockingPage(ScriptedPage):
        """The DataNodes step probe blocks inside the page until released,
        letting the test observe the task status mid-resolution."""

        def evaluate(self, script, **kwargs):
            if "__dn_hooked" in script and not release.is_set():
                entered.set()
                for _ in range(3000):          # real-time watchdog: <= 30 s
                    if release.is_set():
                        break
                    time.sleep(0.01)
            return super().evaluate(script, **kwargs)

    recorder = []
    page = BlockingPage([
        ("location.href", '"https://datanodes.to/slow"'),
        ("__dn_hooked", '{"url": %s, "hasCaptcha": false}' % json.dumps(direct_url)),
        ("navigator.userAgent", '"solverUA/1.0"'),
    ])
    page.recorder = recorder
    cookies = [_cookie("cf_clearance", "synthetic", "127.0.0.1")]
    solver = cf_turnstile.TurnstileSolver(
        timeout=1, profile_dir=os.path.join(_home.name, "solver-f4"))
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    win.turnstile_solver = solver
    task = app.DownloadTask("https://datanodes.to/slow", _home.name, "Browser F4")
    task.status = "Starting..."                  # what download_manager sets
    try:
        with contextlib.ExitStack() as stack:
            for p in solver_patches(page, cookies):
                stack.enter_context(p)
            worker = threading.Thread(target=win.download_worker, args=(task,))
            worker.start()
            try:
                for _ in range(1500):           # <= 15 s real time
                    if entered.is_set():
                        break
                    time.sleep(0.01)
                assert entered.is_set(), "the flow never reached the page"
                observed = task.status
            finally:
                release.set()
                worker.join(60)
            # Before any reveal, the worker reports the silent solve.
            assert observed == "Solving CAPTCHA...", observed
            assert task.status == "Completed", task.error_message
            assert task._dl_url == direct_url
        assert len(_solver_loop_threads()) == 1
    finally:
        release.set()
        solver.stop()
        server.shutdown()
        server.server_close()
    assert _wait_solver_threads_gone(), "solver loop thread leaked"


def test_cancel_at_first_probe_stops_browser_actions():
    from host_providers import OperationCancelled
    for url in (FF_LINK, DN_LINK, BZ_LINK, "https://fileditchfiles.st/fixture/demoFile/sample.rar"):
        page = ScriptedPage([])
        service = FlowRunnerService(page)
        context = WorkerContext(should_cancel=lambda: bool(page.evaluate_calls), browser=service)
        with ControlledClock().install():
            try:
                default_registry().lookup(url).resolve(url, context)
            except OperationCancelled:
                pass
            else:
                raise AssertionError("expected cancellation")
        assert len(page.evaluate_calls) == 1 and not service.notifications
        assert service.last_session.calls[-1][0] == "evaluate"


def test_bounded_probes_and_disconnected_tabs():
    from host_providers import TransientProviderError
    for url, failure, count in ((BZ_LINK, asyncio.TimeoutError(), 5),
                                (BZ_LINK, RuntimeError("Target closed"), 1),
                                (DN_LINK, RuntimeError("Target closed"), 1),
                                (FF_LINK, RuntimeError("Target closed"), 1)):
        page = ScriptedPage([])
        service = FlowRunnerService(page)
        with patch.object(page, "evaluate", side_effect=failure) as probe, ControlledClock().install():
            try:
                resolve_via_provider(url, service)
            except TransientProviderError:
                pass
            else:
                raise AssertionError("expected transient error")
            assert probe.call_count == count


def test_cancel_stalled_browser_operation_releases_lock():
    from host_providers import OperationCancelled
    from host_providers.browser_adapter import CancellableFlow

    async def run():
        solver = cf_turnstile.TurnstileSolver()
        lock = asyncio.Lock()
        context = WorkerContext(should_cancel=lock.locked, browser=solver)

        async def stalled():
            async with lock:
                await asyncio.Event().wait()

        flow = CancellableFlow(stalled, context.check_cancelled)
        try:
            await asyncio.wait_for(solver._run_checked(stalled, flow), timeout=2)
        except OperationCancelled:
            pass
        else:
            raise AssertionError("stalled operation ignored cancellation")
        assert not lock.locked()

    asyncio.run(run())


def test_interactive_challenges_follow_user_timeout_and_hide():
    for url in ("https://gofile.io/d/demo", "https://fileditchfiles.st/fixture/demoFile/sample.rar"):
        page = ScriptedPage([("challenge:", '{"challenge":true}')])
        service = FlowRunnerService(page, token_timeout=2, max_attempts=2, user_solve_time=3)
        clock = ControlledClock()
        with clock.install():
            try:
                resolve_via_provider(url, service)
            except ProviderTimeout:
                pass
            else:
                raise AssertionError("expected verification timeout")
        assert service.notifications == [True, False], service.notifications
        assert 7 <= sum(clock.sleeps) <= 8


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
