"""Headless checks for the provider core contract (design rev 2).

Run: python test_provider_core.py

Covers the review decisions:
- B1  resolution_kind/transfer_mode declarations, CLI eligibility, derived
      facade views, and the mode-cannot-contradict-declaration invariant;
- B2  the single browser-adapter translation: the four cf_turnstile timeout
      shapes (baseline lines 489, 565, 710, 784) plus missing/empty
      direct_url -> ProviderTimeout, a non-timeout control -> Transient,
      missing browser -> BrowserUnavailable, typed pass-through;
- D3  the instantiable WorkerContext: cancellable waits, cancellation that
      wins over late errors and late success, FileKeeper's before-form-
      submission checkpoint through the legacy sleep hook;
- D4  the frozen read-only registry: validated HTTP(S) input (invalid ports,
      malformed URLs, file:// URLs), misleading domains in query/path/
      fragment, longest dot-boundary match, duplicate rejection, direct
      fallback, scanner-safe supports();
- D5  minimal ResolvedLink fields: scoped credentials, defensive copies,
      read-only cookies, redacted repr;
- import isolation: the registry imports without Qt, nodriver or curl_cffi.
"""
import os
import sys
import threading
import time
import types
import traceback
from unittest.mock import patch
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import host_providers as hp
from host_providers import (BrowserUnavailable, FileUnavailable,
                            OperationCancelled, ProviderTimeout, ResolutionKind,
                            ResolvedLink, TransferMode, TransientProviderError,
                            UnsupportedLink, WorkerContext, default_registry,
                            ensure_declared_mode)
from host_providers.browser_adapter import (resolve_with_browser,
                                            solved_to_resolved_link,
                                            translate_browser_exception)
from host_providers.registry import ProviderRegistry

import providers as legacy

BROWSER_HOST_LINKS = (
    "https://fuckingfast.co/abc",
    "https://datanodes.to/x",
    "https://cdn.datanodes.to/x",
    "https://bzzhr.to/hj",
    "https://gofile.io/d/abc123",
    "https://www.gofile.io/d/abc123",
    "https://filesyard.com/f/abc123",
    "https://fileditchfiles.st/alpha1/id/file.rar",
    "https://itsfileditchfiles.st/alpha1/id/file.rar",
)
NON_BROWSER_LINKS = (
    "https://filekeeper.net/c/n.rar",       # FORM: desktop-only
    "https://disk.yandex.ru/d/abc123",      # DIRECT: desktop-only
    "https://yadi.sk/d/abc123",             # DIRECT: desktop-only
    "https://example.com/file.zip",         # direct
    "https://evil.com/?u=https://bzzhr.to/x",
)


# --------------------------------------------------------------------------
# decision 4: registry matching, validation, fallback
# --------------------------------------------------------------------------

def test_registry_matches_exact_hosts_case_www_port_and_subdomains():
    registry = default_registry()
    for link, name in (
        ("https://fuckingfast.co/abc123", "fuckingfast"),
        ("https://www.fuckingfast.co/abc123#file.rar", "fuckingfast"),
        ("http://fuckingfast.co/x", "fuckingfast"),
        ("https://fuckingfast.co:443/abc123", "fuckingfast"),
        ("https://FuckingFast.co/abc123", "fuckingfast"),
        ("https://user@fuckingfast.co/xyz", "fuckingfast"),
        ("https://datanodes.to/xyz", "datanodes"),
        ("https://user@datanodes.to/xyz", "datanodes"),
        ("https://cdn.datanodes.to/x", "datanodes"),
        ("https://bzzhr.to/hjcobfz259jz", "bzzhr"),
        ("https://www.filekeeper.net:443/x", "filekeeper"),
        ("https://filekeeper.net/16moao3mygr6/Game.part01.rar", "filekeeper"),
        ("https://gofile.io/d/demoGofile", "gofile"),
        ("https://www.gofile.io/d/demoGofile", "gofile"),
        ("https://filesyard.com/f/demoFilesyard", "filesyard"),
        ("https://www.filesyard.com/f/demoFilesyard", "filesyard"),
        ("https://fileditchfiles.st/alpha1/id/file.rar", "fileditch"),
        ("https://itsfileditchfiles.st/alpha1/id/file.rar", "fileditch"),
        ("https://fileditchvids.st/alpha1/id/file.mp4", "fileditch"),
        ("https://disk.yandex.ru/d/demoYandex", "yandex"),
        ("https://disk.yandex.com/d/demoYandex", "yandex"),
        ("https://yadi.sk/d/demoYandex", "yandex"),
    ):
        provider = registry.lookup(link)
        assert provider.name == name, (link, provider.name)
        assert registry.supports(link) is True, link


def test_registry_rejects_invalid_input_before_any_matching():
    registry = default_registry()
    for bad in (
        "",                                    # empty
        "not a url",                           # no scheme
        "::::",                                # malformed
        "ftp://example.com/file.zip",          # wrong scheme
        "file:///etc/passwd",                   # file URL
        "javascript:void(0)",                   # wrong scheme
        "https://",                             # no host
        "https://example.com:notaport/",        # non-numeric port
        "https://example.com:99999/",           # out-of-range port
        None,                                  # not a string
        123,                                   # not a string
    ):
        try:
            registry.lookup(bad)
        except UnsupportedLink:
            pass
        else:
            raise AssertionError(f"lookup accepted {bad!r}")
        assert registry.supports(bad) is False, bad


def test_registry_ignores_misleading_domains_and_lookalikes():
    registry = default_registry()
    for link in (
        "https://evil.com/?u=https://datanodes.to/x",     # host in query
        "https://evil.com/datanodes.to/file.rar",        # host in path
        "https://evil.com/#datanodes.to",                # host in fragment
        "https://notfuckingfast.co.evil.com/x",           # lookalike suffix
        "https://mydatanodes.to.example.com/x",           # embedded label
        "https://example.com/?next=https://bzzhr.to/y",
        "https://bzzhr.to.evil.com/x",
    ):
        provider = registry.lookup(link)
        assert provider.name == "direct", (link, provider.name)
        assert registry.supports(link) is False, link


def test_registry_direct_fallback_for_unknown_valid_https():
    registry = default_registry()
    for link in (
        "https://example.com/file.zip",
        "http://example.org/get?id=5",
        "https://github.com/o/r/releases/download/v1/x.zip",
        "https://objects.githubusercontent.com/x/PlatinumSpoon.zip",
    ):
        provider = registry.lookup(link)
        assert provider.name == "direct", link
        assert provider.resolution_kind is ResolutionKind.DIRECT
        assert provider.transfer_mode is TransferMode.DIRECT
        assert registry.supports(link) is False, link
    # Host claims without an archive extension still match: the scanner can
    # recognize a host page through supports() alone (decision 4).
    assert registry.supports("https://datanodes.to/page") is True
    assert registry.supports("https://filekeeper.net/abc123") is True


def test_registry_longest_domain_wins_overlaps_deterministically():
    class _P:
        resolution_kind = ResolutionKind.DIRECT
        transfer_mode = TransferMode.DIRECT

        def __init__(self, name, domains):
            self.name, self.domains = name, domains

        def resolve(self, url, context):
            return ResolvedLink(url=url, mode=TransferMode.DIRECT)

    broad, deep = _P("broad", ("example.com",)), _P("deep", ("deep.example.com",))
    registry = ProviderRegistry()
    registry.register(broad)
    registry.register(deep)  # registered later, still wins by specificity
    assert registry.lookup("https://x.deep.example.com/f") is deep
    assert registry.lookup("https://plain.example.com/f") is broad
    assert registry.lookup("https://unrelated.org/f").name == "direct"


def test_registry_rejects_duplicate_and_invalid_registrations():
    class _P:
        resolution_kind = ResolutionKind.FORM
        transfer_mode = TransferMode.DIRECT
        name = "dup"

        def __init__(self, domains):
            self.domains = domains

        def resolve(self, url, context):
            raise AssertionError("never resolved")

    registry = ProviderRegistry()
    registry.register(_P(("dup.example",)))
    for dup in (_P(("dup.example",)), _P(("other.example", "dup.example"))):
        try:
            registry.register(dup)
        except ValueError as e:
            assert "Duplicate provider domain" in str(e), e
        else:
            raise AssertionError("duplicate domain accepted")
    # A provider duplicating a domain within its own tuple is rejected too.
    try:
        registry.register(_P(("x.example", "x.example")))
    except ValueError:
        pass
    else:
        raise AssertionError("self-duplicate accepted")
    # 'www.' must not be declared: matching strips it from the host instead.
    try:
        registry.register(_P(("www.example",)))
    except ValueError as e:
        assert "www" in str(e), e
    else:
        raise AssertionError("www. domain accepted")
    # Providers missing required members fail fast at registration.
    resolve = lambda url, context: None  # noqa: E731
    broken_shapes = (
        {"domains": ("x.example",), "resolve": resolve},          # no name
        {"name": "d", "resolve": resolve},                       # no domains
        {"name": "d", "domains": ("x.example",), "resolve": resolve},   # no kinds
        {"name": "d", "domains": ("x.example",),
         "resolution_kind": ResolutionKind.DIRECT, "resolve": resolve},  # no mode
        {"name": "d", "domains": ("x.example",),
         "resolution_kind": ResolutionKind.DIRECT,
         "transfer_mode": TransferMode.DIRECT},                 # no resolve
    )
    for shape in broken_shapes:
        try:
            registry.register(types.SimpleNamespace(**shape))
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid provider accepted: {sorted(shape)}")
    # Invalid domain syntax is rejected (no scheme, path or bare dot).
    for domains in (("bad domain",), ("has/slash",), (".leading",), ("",)):
        try:
            registry.register(_P(domains))
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid domain accepted: {domains}")
    # A trailing dot is normalized away (FQDN form), not rejected.
    dotted = _P(("dotted.example.",))
    registry.register(dotted)
    assert registry.lookup("https://host.dotted.example/x") is dotted


def test_default_registry_is_frozen_singleton():
    registry = default_registry()
    assert default_registry() is registry
    try:
        registry.register(hp.DIRECT)
    except TypeError as e:
        assert "read-only" in str(e), e
    else:
        raise AssertionError("frozen registry accepted a registration")
    assert [p.name for p in registry.providers] == [
        "fuckingfast", "datanodes", "bzzhr", "filekeeper",
        "gofile", "fileditch", "filesyard", "yandex"]


# --------------------------------------------------------------------------
# decision B1: kinds, modes, CLI eligibility, derived facade views
# --------------------------------------------------------------------------

def test_b1_providers_declare_both_kinds():
    expected = {
        "direct": (ResolutionKind.DIRECT, TransferMode.DIRECT),
        "filekeeper": (ResolutionKind.FORM, TransferMode.DIRECT),
        "bzzhr": (ResolutionKind.BROWSER, TransferMode.DIRECT),
        "datanodes": (ResolutionKind.BROWSER, TransferMode.SESSION),
        "fuckingfast": (ResolutionKind.BROWSER, TransferMode.SESSION),
        "gofile": (ResolutionKind.BROWSER, TransferMode.SESSION),
        "fileditch": (ResolutionKind.BROWSER, TransferMode.DIRECT),
        "filesyard": (ResolutionKind.BROWSER, TransferMode.DIRECT),
        "yandex": (ResolutionKind.DIRECT, TransferMode.DIRECT),
    }
    registry = default_registry()
    for provider in registry.providers:
        kinds = (provider.resolution_kind, provider.transfer_mode)
        assert kinds == expected[provider.name], (provider.name, kinds)
    direct = registry.direct
    assert (direct.resolution_kind, direct.transfer_mode) == expected["direct"]


def test_b1_browser_hosts_and_cli_eligibility():
    registry = default_registry()
    for link in BROWSER_HOST_LINKS:
        provider = registry.lookup(link)
        assert provider.resolution_kind is ResolutionKind.BROWSER, link
        assert getattr(provider, "cli_enabled", False) == (
            provider.name in ("fuckingfast", "datanodes", "bzzhr"))
    for link in NON_BROWSER_LINKS:
        provider = registry.lookup(link)
        assert provider.resolution_kind is not ResolutionKind.BROWSER, link


def test_b1_facade_views_derive_from_registry_metadata():
    assert legacy.RESOLVER_HOSTS == (
        "fuckingfast.co", "datanodes.to", "bzzhr.to", "gofile.io",
        "fileditchfiles.st", "itsfileditchfiles.st", "fileditchfiles.me",
        "fileditchvids.st", "fileditchvids.me", "filesyard.com")
    assert legacy.DIRECT_AFTER_SOLVE_HOSTS == (
        "bzzhr.to", "fileditchfiles.st", "itsfileditchfiles.st",
        "fileditchfiles.me", "fileditchvids.st", "fileditchvids.me",
        "filesyard.com")
    assert legacy.FORM_HOSTS == ("filekeeper.net",)
    registry = default_registry()
    derived_resolver = tuple(
        d for p in registry.providers
        if p.resolution_kind is ResolutionKind.BROWSER for d in p.domains)
    derived_direct_after_solve = tuple(
        d for p in registry.providers
        if p.resolution_kind is ResolutionKind.BROWSER
        and p.transfer_mode is TransferMode.DIRECT for d in p.domains)
    derived_form = tuple(
        d for p in registry.providers
        if p.resolution_kind is ResolutionKind.FORM for d in p.domains)
    assert legacy.RESOLVER_HOSTS == derived_resolver
    assert legacy.DIRECT_AFTER_SOLVE_HOSTS == derived_direct_after_solve
    assert legacy.FORM_HOSTS == derived_form
    # The legacy helpers agree with the registry's metadata on every shape.
    for link in BROWSER_HOST_LINKS + NON_BROWSER_LINKS + (
            "https://mydatanodes.to.example.com/x",
            "https://notfilekeeper.net/x", "https://FUCKINGFAST.co/x",
            "https://bzzhr.to/x", "https://filekeeper.net/x"):
        provider = registry.lookup(link)
        assert legacy.needs_resolution(link) == (
            provider.resolution_kind is ResolutionKind.BROWSER), link
        assert legacy.download_resolved_directly(link) == (
            provider.resolution_kind is ResolutionKind.BROWSER
            and provider.transfer_mode is TransferMode.DIRECT), link
        assert legacy.needs_form_resolution(link) == (
            provider.resolution_kind is ResolutionKind.FORM), link


def test_b1_resolved_mode_cannot_contradict_declaration():
    link = ResolvedLink(url="https://host/file", mode=TransferMode.SESSION)
    assert ensure_declared_mode(hp.DATANODES, link) is link  # SESSION provider
    try:
        ensure_declared_mode(hp.BZZHR, link)  # BZZHR declares DIRECT
    except ValueError as e:
        assert "bzzhr" in str(e) and "SESSION" in str(e), e
    else:
        raise AssertionError("contradicting mode accepted")
    # The adapter builds links with the declared mode by construction.
    fake = {"direct_url": "https://file/x", "cookies": {"a": "b"},
            "user_agent": "UA"}
    for provider in default_registry().providers:
        result = solved_to_resolved_link(fake, provider.transfer_mode)
        assert ensure_declared_mode(provider, result).mode is provider.transfer_mode


# --------------------------------------------------------------------------
# decision B2: the single legacy translation point
# --------------------------------------------------------------------------

# The four baseline timeout shapes, exactly as cf_turnstile.py raises them
# at lines 489, 565, 710 and 784 (with representative interpolations).
_B2_TIMEOUT_MESSAGES = (
    "FuckingFast did not return a download link after 130 seconds "
    "(last response: HTTP 200). The page's check may not have been completed "
    "in the browser window.",                                        # line 489
    "Cloudflare Turnstile was not completed after 110 seconds. "
    "Your IP may be flagged, or the check in the browser window wasn't "
    "completed.",                                                     # line 565
    "DataNodes Turnstile was not completed after 100 seconds. "
    "Your IP may be flagged, or the check in the browser window wasn't "
    "completed.",                                                     # line 710
    "bzzhr.to's Cloudflare check was not completed after 100 seconds. "
    "Your IP may be flagged, or the check in the browser window wasn't "
    "completed.",                                                     # line 784
)


def test_b2_timeout_shapes_map_to_provider_timeout():
    for message in _B2_TIMEOUT_MESSAGES:
        translated = translate_browser_exception(RuntimeError(message))
        assert isinstance(translated, ProviderTimeout), (message, translated)
        assert str(translated) == message  # message preserved for the user


def test_b2_missing_direct_url_maps_to_provider_timeout():
    for result in ({}, {"direct_url": ""}, {"cookies": {}},
                   {"direct_url": None, "user_agent": "UA"}):
        for mode in (TransferMode.DIRECT, TransferMode.SESSION):
            try:
                solved_to_resolved_link(result, mode)
            except ProviderTimeout as e:
                assert str(e) == (
                    "The file host did not return a direct download link. "
                    "The link may be expired or unavailable.")
            else:
                raise AssertionError(f"missing url accepted: {result!r}")


def test_b2_non_timeout_control_is_transient_not_timeout():
    # The non-timeout control (decision B2): browser failures that are not
    # one of the four timeout shapes stay TransientProviderError —
    # retry-eligible like today, never "CAPTCHA Timeout".
    for message in (
        "Tab hijacked or failed to load correct URL.",
        "Could not resolve direct link. POST /go returned HTTP 500.",
        "HTTP 403",
        "The bzzhr.to page has no download button. The file may have been "
        "removed, or the page layout changed.",
        "bzzhr.to keeps sending the browser to https://partner.example/ "
        "instead of the file page.",
    ):
        translated = translate_browser_exception(RuntimeError(message))
        assert type(translated) is TransientProviderError, (message, translated)
        assert not isinstance(translated, ProviderTimeout), message
        assert not isinstance(translated, BrowserUnavailable), message


def test_b2_missing_browser_is_distinguishable():
    for message in (
        "No Chromium-based browser was found. Install Google Chrome, "
        "Chromium, Microsoft Edge or Brave, run `python -m playwright "
        "install chromium`, or keep the playwright-chromium folder beside "
        "the executable.",
        "Couldn't start the CAPTCHA browser. Close all Edge/Chrome windows "
        "and retry, or turn on Settings > Show solver browser. "
        "(Last error: nope)",
    ):
        translated = translate_browser_exception(RuntimeError(message))
        assert isinstance(translated, BrowserUnavailable), (message, translated)
    # The context distinguishes it too: no injected browser service.
    context = WorkerContext(should_cancel=lambda: False)
    try:
        context.require_browser()
    except BrowserUnavailable as e:
        assert "No browser service" in str(e), e
    else:
        raise AssertionError("missing browser service accepted")
    # Other solver failures stay plain Transient — three distinct outcomes.
    assert type(translate_browser_exception(
        RuntimeError("Target closed"))) is TransientProviderError


def test_b2_typed_errors_pass_through_unwrapped():
    typed = FileUnavailable("This file is password-protected.")
    assert translate_browser_exception(typed) is typed
    cancelled = OperationCancelled("stop")
    assert translate_browser_exception(cancelled) is cancelled


def test_b2_resolve_with_browser_translates_and_classifies():
    class _Solver:
        def __init__(self, exc=None, result=None):
            self.exc, self.result = exc, result
            self.notified = []

        def get_direct_link(self, link, notify=None):
            if notify:
                notify(True)
                self.notified.append(True)
            if self.exc:
                raise self.exc
            return self.result

    ok_solver = _Solver(result={"direct_url": "https://file/x",
                                "cookies": {"s": "1"}, "user_agent": "UA"})
    ok = WorkerContext(should_cancel=lambda: False, browser=ok_solver)
    link = resolve_with_browser("https://bzzhr.to/hj", ok, TransferMode.DIRECT)
    assert link.mode is TransferMode.DIRECT and not link.cookies
    assert ok_solver.notified == [True]

    for exc, want in (
        (RuntimeError(_B2_TIMEOUT_MESSAGES[0]), ProviderTimeout),
        (RuntimeError("Tab navigation failed/hung."), TransientProviderError),
        (RuntimeError("No Chromium-based browser was found."), BrowserUnavailable),
        (FileUnavailable("removed"), FileUnavailable),
    ):
        ctx = WorkerContext(should_cancel=lambda: False,
                            browser=_Solver(exc=exc))
        try:
            resolve_with_browser("https://datanodes.to/x", ctx, TransferMode.SESSION)
        except want:
            pass
        else:
            raise AssertionError(
                f"{type(exc).__name__} not translated to {want.__name__}")


# --------------------------------------------------------------------------
# decision 3: the instantiable context and cancellation-wins
# --------------------------------------------------------------------------

def test_context_wait_sleeps_and_cancels():
    ctx = WorkerContext(should_cancel=lambda: False, slice_seconds=0.05)
    start = time.monotonic()
    assert ctx.wait(0.15) is True
    assert time.monotonic() - start >= 0.14
    # A cancelled context returns False promptly (well under the interval).
    cancelled = WorkerContext(should_cancel=lambda: True, slice_seconds=0.05)
    start = time.monotonic()
    assert cancelled.wait(30) is False
    assert time.monotonic() - start < 5
    # Flip the flag mid-wait: slices pick it up without waiting the interval.
    flag = [False]
    flipping = WorkerContext(should_cancel=lambda: flag[0], slice_seconds=0.05)
    threading.Timer(0.1, lambda: flag.__setitem__(0, True)).start()
    start = time.monotonic()
    assert flipping.wait(30) is False
    assert time.monotonic() - start < 5


def test_context_checks_notifications_and_construction():
    ctx = WorkerContext(should_cancel=lambda: False)
    ctx.check_cancelled()  # no-op when not cancelled
    seen = []
    notifying = WorkerContext(should_cancel=lambda: False,
                              notify_user=seen.append)
    notifying.notify_user(True)
    notifying.notify_user(False)
    assert seen == [True, False]
    quiet = WorkerContext(should_cancel=lambda: False)
    quiet.notify_user(True)  # default callback must be safe
    for bad in (None, "nope", 42):
        try:
            WorkerContext(should_cancel=bad)
        except TypeError:
            pass
        else:
            raise AssertionError("non-callable should_cancel accepted")
    try:
        WorkerContext(should_cancel=lambda: False, slice_seconds=0)
    except ValueError:
        pass
    else:
        raise AssertionError("non-positive slice accepted")


def test_cancellation_wins_over_late_errors_and_late_success():
    # The fake solver blocks until the flag flips, so whatever it returns
    # (an error or a success) is "late": cancellation must still win.
    flag = [False]

    class _LateSolver:
        def __init__(self, outcome):
            self.outcome = outcome

        def get_direct_link(self, link, notify=None):
            deadline = time.monotonic() + 10
            while not flag[0] and time.monotonic() < deadline:
                time.sleep(0.01)
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    def run(outcome):
        flag[0] = False
        threading.Timer(0.05, lambda: flag.__setitem__(0, True)).start()
        ctx = WorkerContext(should_cancel=lambda: flag[0],
                            browser=_LateSolver(outcome))
        try:
            resolve_with_browser("https://datanodes.to/x", ctx,
                                 TransferMode.SESSION)
        except OperationCancelled:
            return True
        except Exception as e:  # noqa: BLE001
            return f"wrong error: {type(e).__name__}: {e}"
        return "no error at all"

    late_timeout = run(RuntimeError(_B2_TIMEOUT_MESSAGES[2]))
    assert late_timeout is True, late_timeout
    late_success = run({"direct_url": "https://file/x", "cookies": {},
                        "user_agent": "UA"})
    assert late_success is True, late_success


def _mock_form_host(code="abc123", countdown="2", answer=302):
    """Local stand-in for FileKeeper (same shape as test_providers.py):
    /<code>/<name> sets a cookie and redirects to /download; POST
    op=download2 (with the cookie) redirects to the file."""
    posts = []
    gets = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            gets.append(self.path)
            if self.path.startswith("/download"):
                body = (f'<div id="download-countdown" data-countdown="{countdown}" '
                        f'data-code="{code}" data-referer="" data-rand="r1" '
                        f'data-method="" data-has-password="false" '
                        f'data-has-captcha="false"></div>').encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(302)
                self.send_header("Set-Cookie", f"file_code={code}; path=/")
                self.send_header("Location", "/download")
                self.end_headers()

        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            posts.append(dict(urllib.parse.parse_qsl(data, keep_blank_values=True)))
            self.send_response(answer)
            if answer == 302:
                self.send_header("Location", "https://tunnel.example/download/XYZ?sig=1")
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return (server, gets, posts,
            f"http://127.0.0.1:{server.server_address[1]}/{code}/Game.part01.rar")


def test_filekeeper_cancels_before_form_submission():
    # The legacy sleep hook returning False is the before-submission
    # checkpoint: no POST may leave the process (decision 3).
    server, gets, posts, link = _mock_form_host()
    try:
        try:
            hp.resolve_form_link(link, sleep=lambda seconds: False)
        except OperationCancelled as e:
            assert "paused or cancelled" in str(e), e
        else:
            raise AssertionError("False sleep did not cancel")
        assert posts == [], posts  # the form was never submitted
        assert len(gets) >= 2       # but the page flow did reach /download
    finally:
        server.shutdown()

    # Through the provider: a cancel flipped during the countdown also stops
    # before the form.
    server, gets, posts, link = _mock_form_host()
    try:
        flag = [False]
        threading.Timer(0.1, lambda: flag.__setitem__(0, True)).start()
        ctx = WorkerContext(should_cancel=lambda: flag[0], slice_seconds=0.05)
        try:
            hp.FILEKEEPER.resolve(link, ctx)
        except OperationCancelled:
            pass
        else:
            raise AssertionError("mid-countdown cancel did not stop the provider")
        assert posts == [], posts
    finally:
        server.shutdown()
    # Cancelled at entry: the provider never talks to the network.
    server, gets, posts, link = _mock_form_host()
    try:
        ctx = WorkerContext(should_cancel=lambda: True)
        try:
            hp.FILEKEEPER.resolve(link, ctx)
        except OperationCancelled:
            pass
        else:
            raise AssertionError("entry cancel did not stop the provider")
        assert gets == [] and posts == []
    finally:
        server.shutdown()


def test_filekeeper_provider_maps_errors_and_results():
    # Host refusals become FileUnavailable with the legacy message.
    for kwargs, expected in (({"countdown": "0", "code": ""}, "no download button"),
                             ({"countdown": "0", "answer": 200}, "didn't return a download link")):
        server, _, _, link = _mock_form_host(**kwargs)
        try:
            hp.FILEKEEPER.resolve(
                link, WorkerContext(should_cancel=lambda: False,
                                    slice_seconds=0.05))
        except FileUnavailable as e:
            assert expected in str(e), (kwargs, str(e))
        else:
            raise AssertionError(f"no FileUnavailable for {kwargs}")
        finally:
            server.shutdown()
    # Success resolves to a DIRECT link with no credentials attached.
    server, _, _, link = _mock_form_host(countdown="0")
    try:
        link_obj = hp.FILEKEEPER.resolve(
            link, WorkerContext(should_cancel=lambda: False, slice_seconds=0.05))
    finally:
        server.shutdown()
    assert link_obj.mode is TransferMode.DIRECT
    assert link_obj.url == "https://tunnel.example/download/XYZ?sig=1"
    assert not link_obj.cookies and link_obj.user_agent is None


# --------------------------------------------------------------------------
# decision 5: minimal, scoped, redacted results
# --------------------------------------------------------------------------

def test_resolved_link_is_frozen_copied_and_redacted():
    source = {"session": "secret", "other": "z"}
    link = ResolvedLink(url="https://signed.example/file?token=abc",
                        mode=TransferMode.SESSION,
                        user_agent="solver-UA/1", cookies=source)
    source["session"] = "mutated"          # later mutation must not leak in
    assert dict(link.cookies) == {"session": "secret", "other": "z"}
    try:
        link.cookies["session"] = "x"      # the mapping is read-only
    except TypeError:
        pass
    else:
        raise AssertionError("cookies mapping is writable")
    text = repr(link)
    assert "signed.example" not in text and "token" not in text
    assert "secret" not in text and "solver-UA" not in text
    assert "url=[redacted]" in text and "cookies=[redacted]" in text
    try:
        link.url = "https://other/"
    except Exception:  # frozen dataclass: AttributeError on assignment
        pass
    else:
        raise AssertionError("ResolvedLink is not frozen")
    for bad in ("", None, 5):
        try:
            ResolvedLink(url=bad, mode=TransferMode.DIRECT)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid url accepted: {bad!r}")
    try:
        ResolvedLink(url="https://ok/", mode="direct")
    except ValueError:
        pass
    else:
        raise AssertionError("non-enum mode accepted")


def test_session_credentials_stay_scoped_to_session_links():
    solved = {"direct_url": "https://file/x", "cookies": {"cf": "1"},
              "user_agent": "browserUA"}
    session_link = solved_to_resolved_link(solved, TransferMode.SESSION)
    assert session_link.user_agent == "browserUA"
    assert dict(session_link.cookies) == {"cf": "1"}
    # BZZHR-style DIRECT resolution drops the browser credentials entirely:
    # the direct downloader keeps its own UA and no cookies, as today.
    direct_link = solved_to_resolved_link(solved, TransferMode.DIRECT)
    assert direct_link.user_agent is None and not direct_link.cookies


# --------------------------------------------------------------------------
# import isolation and packaging invariants
# --------------------------------------------------------------------------

def test_import_is_qt_free_and_starts_nothing():
    # This file imports providers/host_providers only (plus stdlib): neither
    # Qt, the browser driver nor curl may have been pulled in, and no solver
    # thread or browser may exist.
    for module in ("PyQt6", "PyQt6.QtCore", "nodriver", "curl_cffi", "cf_turnstile"):
        assert module not in sys.modules, module
    assert not any(t.name == "TurnstileSolver-AsyncLoop" for t in threading.enumerate())


def test_packaged_modules_share_one_directory():
    # The AUR subpackage installs root modules and host_providers side by
    # side; both import paths must resolve from the same installed tree.
    import host_providers
    package_root = os.path.dirname(os.path.dirname(
        os.path.abspath(host_providers.__file__)))
    assert os.path.dirname(os.path.abspath(legacy.__file__)) == package_root
    assert os.path.isfile(os.path.join(package_root, "host_providers", "__init__.py"))


def test_cancel_suppresses_late_notifications_and_empty_result():
    stopped = threading.Event()
    seen = []

    def finish(url, notify):
        stopped.set()
        notify(True)
        notify(False)
        return {}

    ctx = WorkerContext(should_cancel=stopped.is_set, notify_user=seen.append,
                        browser=types.SimpleNamespace(get_direct_link=finish))
    try:
        hp.BZZHR.resolve("https://bzzhr.to/test", ctx)
    except OperationCancelled:
        assert not seen
    else:
        raise AssertionError("cancelled result accepted")


def test_zero_countdown_and_late_form_errors_respect_cancel():
    for code in ("abc", ""):
        server, gets, posts, url = _mock_form_host(code=code, countdown="0")
        try:
            ctx = WorkerContext(should_cancel=lambda: bool(gets))
            try:
                hp.FILEKEEPER.resolve(url, ctx)
            except OperationCancelled:
                assert gets and not posts
            else:
                raise AssertionError("cancelled form submitted")
        finally:
            server.shutdown()

    stopped = threading.Event()

    def fail(*args, **kwargs):
        stopped.set()
        raise OSError("late network error")

    with patch("host_providers.filekeeper.urllib.request.build_opener", side_effect=fail):
        try:
            hp.FILEKEEPER.resolve("https://filekeeper.net/test",
                                  WorkerContext(should_cancel=stopped.is_set))
        except OperationCancelled:
            pass
        else:
            raise AssertionError("late failure won over cancellation")


def test_untrusted_error_details_stay_out_of_diagnostics():
    secret = "https://files.example/file?token=private-fixture"

    def fail(*args, **kwargs):
        raise RuntimeError(secret)

    ctx = WorkerContext(should_cancel=lambda: False,
                        browser=types.SimpleNamespace(get_direct_link=fail))
    with patch("host_providers.filekeeper.urllib.request.build_opener", side_effect=fail):
        for provider in (hp.FILEKEEPER, hp.DATANODES):
            try:
                provider.resolve(secret, ctx)
            except TransientProviderError as exc:
                assert secret not in str(exc)
                assert secret not in traceback.format_exc()
            else:
                raise AssertionError("unexpected resolution success")


def test_input_and_result_validation():
    for url in ("https://bad host/file.zip", "https://a..example/file.zip",
                "https://example.com:/f", "https://example.com:0/f",
                "https://bad\n.example/f", "file:///tmp/archive.zip"):
        try:
            default_registry().lookup(url)
        except UnsupportedLink:
            pass
        else:
            raise AssertionError("invalid input accepted")
        try:
            ResolvedLink(url, TransferMode.SESSION)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid result accepted")
    try:
        ResolvedLink("https://files.example/x", TransferMode.DIRECT, cookies={"id": "dummy"})
    except ValueError:
        pass
    else:
        raise AssertionError("direct result accepted cookies")


def test_registry_rejects_wrong_enum_and_protects_builtin_metadata():
    for provider in (*default_registry().providers, default_registry().direct):
        try:
            provider.transfer_mode = provider.transfer_mode
        except AttributeError:
            pass
        else:
            raise AssertionError("shared provider is mutable")
    bad = types.SimpleNamespace(name="bad", domains=("bad.example",),
                                resolution_kind=TransferMode.DIRECT,
                                transfer_mode=TransferMode.SESSION,
                                resolve=lambda *args: None)
    try:
        ProviderRegistry().register(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("registered provider with swapped enum types")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
