"""Black-box behavior checks for the provider contract (DESIGN.md rev 2 §6).

Run: python test_provider_behavior.py

These checks drive the public contract the way DESIGN.md says the migrated
consumers will:

- a reference worker classification (§6.1): stale state cleared per attempt,
  `_stopped` checkpoints (pause/cancel plus the real scheduled cutoff from
  scheduler.py), typed errors mapped to task statuses, the existing retry
  policy (auto-retry <= 3 for FileUnavailable/Transient, never for
  CAPTCHA Timeout, never for cancellation, no counter change on timeout);
- a reference CLI eligibility gate (§6.2): browser opt-in decides, failures
  are counted clearly without echoing URLs, valid lines always run;
- the real FileKeeper provider against a synthetic local HTTP fixture
  (redirects, expired answers, countdowns, re-resolution on fresh attempts);
- the real browser providers against fake solver services (timeout shapes,
  session isolation, browser boundary, late notifications);
- the real transfer.diagnostic_text redaction on provider-style failures.

No live hosts, no credentials, no display, no new dependencies. The real
downloader.py/platinumspoon.py wiring is migration work (DeepSeek) and is
exercised in test_provider_behavior_app.py where it is stable today; the
contract-level checks here must pass both before and after the migration
is synchronized.

Migration note: this file contains no test-only production branches; if a
check fails after the migration sync, it marks either a core regression or a
migration divergence from §6, to be reported to DeepSeek.
"""
import datetime as dt
import os
import sys
import threading
import time
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scheduler as offpeak
import transfer

import host_providers as hp
from host_providers import (BrowserUnavailable, FileUnavailable,
                            OperationCancelled, ProviderError,
                            ProviderTimeout, ResolutionKind, TransferMode,
                            TransientProviderError, UnsupportedLink,
                            WorkerContext, default_registry,
                            ensure_declared_mode)
from host_providers.registry import ProviderRegistry

REG = default_registry()


def fixture_registry():
    """A read-only registry for the synthetic FileKeeper fixture: its FORM
    provider claims the loopback host (the only host a local fixture can
    serve on) and delegates to the REAL FileKeeperProvider.resolve, so the
    §6.1 routing runs end to end against synthetic URLs."""
    fixture_form = types.SimpleNamespace(
        name="fixture-form", domains=("127.0.0.1",),
        resolution_kind=ResolutionKind.FORM, transfer_mode=TransferMode.DIRECT,
        resolve=hp.FILEKEEPER.resolve)
    registry = ProviderRegistry()
    registry.register(fixture_form)
    registry.freeze()
    return registry

# The four baseline timeout shapes, exactly as cf_turnstile.py raises them at
# lines 489, 565, 710 and 784 (representative interpolations), plus the two
# missing-result shapes a solver dict can produce.
TIMEOUT_SHAPES = (
    "FuckingFast did not return a download link after 130 seconds "
    "(last response: HTTP 200). The page's check may not have been "
    "completed in the browser window.",
    "Cloudflare Turnstile was not completed after 110 seconds. Your IP may "
    "be flagged, or the check in the browser window wasn't completed.",
    "DataNodes Turnstile was not completed after 100 seconds. Your IP may "
    "be flagged, or the check in the browser window wasn't completed.",
    "bzzhr.to's Cloudflare check was not completed after 100 seconds. "
    "Your IP may be flagged, or the check in the browser window wasn't "
    "completed.",
)
MISSING_RESULT_SHAPES = ({}, {"direct_url": ""})

BROWSER_HOSTS = {
    "bzzhr": "https://bzzhr.to/hjcobfz259jz",
    "datanodes": "https://datanodes.to/xyz",
    "fuckingfast": "https://fuckingfast.co/abc123#Game.rar",
}


# ---------------------------------------------------------------------------
# reference consumers (DESIGN §6.1 worker, §6.2 CLI) — test-side only
# ---------------------------------------------------------------------------

class FakeTask:
    """The task fields the worker policy touches — nothing else."""

    def __init__(self, link, auto_retry=True):
        self.link = link
        self.status = "Pending"
        self.retry_count = 0
        self.error_message = ""
        self.pause_flag = False
        self.cancel_flag = False
        self.auto_retry = auto_retry
        # Session state a previous attempt could have left behind.
        self._dl_url = "https://stale.example/old?sig=stale"
        self._dl_cookies = {"stale": "1"}
        self._dl_user_agent = "stale-UA"


def stopped(task, sched=None, now=None):
    """The worker's existing _stopped predicate (platinumspoon.py:4385):
    pause/cancel flags plus the scheduled off-peak cutoff, which flips the
    pause flag when the window has closed."""
    if sched is not None and not offpeak.is_within_window(
            now or dt.datetime.now(), sched):
        task.pause_flag = True
    return task.pause_flag or task.cancel_flag


def worker_attempt(task, browser=None, notify_user=None, sched=None,
                   slice_seconds=0.05, registry=None):
    """Reference consumer implementing DESIGN §6.1: clear stale state,
    `_stopped` before resolution, resolve through the context, classify
    typed errors, `_stopped` before transfer. Returns the ResolvedLink on
    success, None otherwise. The transfer itself is worker-owned and out of
    scope here (see test_provider_behavior_app.py)."""
    registry = registry or REG
    task._dl_url = task._dl_cookies = task._dl_user_agent = None
    if stopped(task, sched):
        return None
    try:
        provider = registry.lookup(task.link)
        context = WorkerContext(should_cancel=lambda: stopped(task, sched),
                                browser=browser, notify_user=notify_user,
                                slice_seconds=slice_seconds)
        resolved = provider.resolve(task.link, context)
        ensure_declared_mode(provider, resolved)
    except OperationCancelled:
        return None
    except ProviderError as error:
        if stopped(task, sched):
            return None
        if isinstance(error, (FileUnavailable, TransientProviderError)):
            if task.auto_retry and task.retry_count < 3:
                task.retry_count += 1
                task.status = "Pending"
                task.error_message = ""
            else:
                task.status = "Error"
                task.error_message = str(error)
        elif isinstance(error, ProviderTimeout):
            task.status = "CAPTCHA Timeout"
            task.error_message = str(error)
        else:  # UnsupportedLink
            task.status = "Error"
            task.error_message = str(error)
        return None
    if stopped(task, sched):
        return None
    task._dl_url = resolved.url
    if resolved.mode is TransferMode.DIRECT:
        task._dl_cookies = task._dl_user_agent = None
    else:
        task._dl_cookies, task._dl_user_agent = resolved.cookies, resolved.user_agent
    return resolved


def cli_run(lines, browser):
    """Reference consumer implementing DESIGN §6.2: browser opt-in gates
    eligibility, failures are counted clearly and never block valid lines.
    Returns (completed links, failure messages)."""
    completed, failed = [], []
    for line in lines:
        try:
            provider = REG.lookup(line)
            if (provider.resolution_kind is not ResolutionKind.BROWSER
                    or not getattr(provider, "cli_enabled", False)):
                raise UnsupportedLink("Use the desktop app for this link type.")
            resolved = provider.resolve(line, WorkerContext(
                should_cancel=lambda: False, browser=browser))
            ensure_declared_mode(provider, resolved)
        except UnsupportedLink as error:
            failed.append(str(error))
        except ProviderError as error:
            failed.append(str(error))
        else:
            completed.append(resolved)
    return completed, failed


class StrictFakeBrowser:
    """A fake BrowserService that records any attribute touched besides
    get_direct_link — the contract must never reach into solver internals
    (lifecycle and cleanup stay with the app)."""

    def __init__(self, script):
        self._script = list(script)
        self.get_direct_link_calls = 0
        self.foreign_access = []

    def get_direct_link(self, link, notify=None):
        self.get_direct_link_calls += 1
        if notify is not None:
            notify(True)
            notify(False)
        item = self._script.pop(0) if self._script else {}
        if isinstance(item, Exception):
            raise item
        return item

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        self.foreign_access.append(name)
        raise AttributeError(name)


# ---------------------------------------------------------------------------
# synthetic FileKeeper fixture
# ---------------------------------------------------------------------------

class FormHostFixture:
    """Synthetic FileKeeper: /<code>/<name> sets a cookie and redirects to
    /download; /download answers a countdown page; POST op=download2 answers
    a configurable redirect (or none, an "expired" answer). Every request is
    recorded; `on_page` fires right after the countdown page is served so
    tests can flip flags at a deterministic point, and the /files/ route
    records any attempt to fetch the file itself (resolution must never
    start a transfer)."""

    def __init__(self, code="abc123", countdown="0", answer=302,
                 location="/files/Game.part01.rar?sig=synthetic-1"):
        self.code, self.countdown = code, countdown
        self.answer, self.location = answer, location
        self.gets, self.posts, self.file_gets = [], [], []
        self.on_page = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fixture.gets.append(self.path)
                if self.path.startswith("/download"):
                    body = (f'<div id="download-countdown" data-countdown='
                            f'"{fixture.countdown}" data-code="{fixture.code}" '
                            f'data-referer="" data-rand="r1" data-method="" '
                            f'data-has-password="false" data-has-captcha='
                            f'"false"></div>').encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    if fixture.on_page is not None:
                        fixture.on_page()
                elif self.path.startswith("/files/"):
                    fixture.file_gets.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_response(302)
                    self.send_header("Set-Cookie",
                                     f"file_code={fixture.code}; path=/")
                    self.send_header("Location", "/download")
                    self.end_headers()

            def do_POST(self):
                data = self.rfile.read(
                    int(self.headers.get("Content-Length", 0))).decode()
                fixture.posts.append(dict(urllib.parse.parse_qsl(
                    data, keep_blank_values=True)))
                self.send_response(fixture.answer)
                if fixture.answer == 302:
                    self.send_header("Location", fixture.location)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def link(self):
        return f"http://127.0.0.1:{self.port}/{self.code}/Game.part01.rar"


# ---------------------------------------------------------------------------
# B2 worker mapping: timeouts are CAPTCHA Timeout, never retried
# ---------------------------------------------------------------------------

def test_timeouts_classify_as_captcha_timeout_without_counter_change():
    for shape in TIMEOUT_SHAPES:
        task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=True)
        browser = StrictFakeBrowser([RuntimeError(shape)])
        assert worker_attempt(task, browser=browser) is None, shape
        assert task.status == "CAPTCHA Timeout", (shape, task.status)
        assert task.retry_count == 0, shape          # no counter change
        assert task.error_message == shape, shape    # known text passes through
        assert task._dl_url is None, shape            # no stale session data
    for result in MISSING_RESULT_SHAPES:
        task = FakeTask(BROWSER_HOSTS["bzzhr"], auto_retry=True)
        browser = StrictFakeBrowser([result])
        assert worker_attempt(task, browser=browser) is None
        assert task.status == "CAPTCHA Timeout", (result, task.status)
        assert task.retry_count == 0
        assert "expired or unavailable" in task.error_message
    # The same mapping holds for FuckingFast links and when the retry
    # setting is on: a timeout is never an automatic retry candidate.
    task = FakeTask(BROWSER_HOSTS["fuckingfast"], auto_retry=True)
    worker_attempt(task, browser=StrictFakeBrowser([RuntimeError(TIMEOUT_SHAPES[0])]))
    assert task.status == "CAPTCHA Timeout" and task.retry_count == 0


def test_non_timeout_controls_are_retry_eligible_errors():
    # A non-timeout browser failure: generic safe message, retry-eligible.
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=True)
    browser = StrictFakeBrowser([RuntimeError(
        "Tab hijacked or failed to load correct URL.")])
    worker_attempt(task, browser=browser)
    assert task.status == "Pending" and task.retry_count == 1
    assert task.error_message == ""
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=False)
    worker_attempt(task, browser=StrictFakeBrowser([RuntimeError("HTTP 403")]))
    assert task.status == "Error" and task.retry_count == 0
    assert task.error_message == "The browser could not resolve the download link."
    # A missing browser is distinguishable but shares the retry-eligible path.
    task = FakeTask(BROWSER_HOSTS["fuckingfast"], auto_retry=True)
    worker_attempt(task, browser=StrictFakeBrowser([RuntimeError(
        "No Chromium-based browser was found. Install Google Chrome.")]))
    assert task.status == "Pending" and task.retry_count == 1
    # FileKeeper host refusals keep their exact legacy text.
    fixture = FormHostFixture(countdown="0", code="").start()
    try:
        task = FakeTask(fixture.link, auto_retry=True)
        worker_attempt(task, registry=fixture_registry())
        assert task.status == "Pending" and task.retry_count == 1
        fixture.stop()
        fixture = FormHostFixture(countdown="0", answer=200).start()
        task = FakeTask(fixture.link, auto_retry=False)
        worker_attempt(task, registry=fixture_registry())
        assert task.status == "Error"
        assert "didn't return a download link" in task.error_message
    finally:
        fixture.stop()


def test_retry_bounds_stop_at_three_retries():
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=True)
    browser = StrictFakeBrowser([RuntimeError("Target closed")] * 6)
    statuses = []
    for _ in range(6):
        worker_attempt(task, browser=browser)
        statuses.append((task.status, task.retry_count))
    # Attempts 1-3 auto-retry (counter 1, 2, 3); the 4th failure is final
    # and the counter never exceeds the existing bound of three.
    assert statuses[:3] == [("Pending", 1), ("Pending", 2), ("Pending", 3)]
    assert statuses[3:] == [("Error", 3)] * 3, statuses
    # A timeout inside the same series never consumes or adds a retry.
    worker_attempt(task, browser=StrictFakeBrowser(
        [RuntimeError(TIMEOUT_SHAPES[2])]))
    assert task.status == "CAPTCHA Timeout" and task.retry_count == 3


def test_cancellation_never_becomes_a_retry():
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=True)

    class BlockingBrowser:
        get_direct_link_calls = 0

        def get_direct_link(self, link, notify=None):
            BlockingBrowser.get_direct_link_calls += 1
            deadline = time.monotonic() + 10
            while not task.pause_flag and time.monotonic() < deadline:
                time.sleep(0.01)
            raise RuntimeError(TIMEOUT_SHAPES[2])  # a late error

    threading.Timer(0.05, lambda: setattr(task, "pause_flag", True)).start()
    assert worker_attempt(task, browser=BlockingBrowser()) is None
    # The worker's release step marks a paused task, like download_manager.
    assert task.pause_flag
    task.status = "Paused"
    assert task.retry_count == 0            # cancellation is never retried
    assert task._dl_url is None
    assert task.error_message == ""         # the late error never surfaced


# ---------------------------------------------------------------------------
# B1: CLI mixed input and the BZZHR eligibility/direct-mode orthogonality
# ---------------------------------------------------------------------------

def test_cli_mixed_input_counts_failures_without_url_dumps():
    lines = [
        BROWSER_HOSTS["bzzhr"],                    # eligible
        "not a url",                               # malformed
        "https://gofile.io/d/demoGofile",          # browser, desktop-only
        "https://filekeeper.net/abc/Game.rar",     # FORM: desktop-only
        "https://example.com/file.zip",            # ordinary direct link
        "https://evil.com/?next=https://datanodes.to/x",  # misleading
        BROWSER_HOSTS["datanodes"],                # eligible (after failures)
        BROWSER_HOSTS["fuckingfast"],              # eligible
    ]
    browser = StrictFakeBrowser([
        {"direct_url": "https://b.example/1?sig=a", "cookies": {"c": "1"},
         "user_agent": "UA"},
        {"direct_url": "https://d.example/2?sig=b", "cookies": {"c": "2"},
         "user_agent": "UA"},
        {"direct_url": "https://f.example/3?sig=c", "cookies": {"c": "3"},
         "user_agent": "UA"},
    ])
    completed, failed = cli_run(lines, browser)
    assert len(completed) == 3, (completed, failed)
    assert len(failed) == 5
    # Failures are clear but never echo the offending URL.
    for message in failed:
        for secret in ("bzzhr.to", "gofile.io", "filekeeper.net", "example.com",
                       "evil.com", "datanodes.to", "not a url"):
            assert secret not in message, message
    assert any("desktop app" in m for m in failed), failed
    # Valid lines after invalid ones still ran, in order.
    assert [link.url for link in completed] == [
        "https://b.example/1?sig=a", "https://d.example/2?sig=b",
        "https://f.example/3?sig=c"]


def test_bzzhr_cli_eligible_but_desktop_direct_mode():
    solved = {"direct_url": "https://files.example/f?sig=s", "cookies": {"cf": "1"},
              "user_agent": "browserUA"}
    # CLI: the three original browser hosts are eligible regardless of desktop mode.
    completed, failed = cli_run(list(BROWSER_HOSTS.values()),
                                StrictFakeBrowser([solved] * 3))
    assert not failed and len(completed) == 3
    by_host = dict(zip(BROWSER_HOSTS, completed))
    # Desktop: BZZHR is BROWSER + DIRECT — the resolved link carries no
    # browser cookies or UA; the worker routes it to the direct downloader.
    bzzhr = by_host["bzzhr"]
    assert bzzhr.mode is TransferMode.DIRECT
    task = FakeTask(BROWSER_HOSTS["bzzhr"])
    resolved = worker_attempt(task, browser=StrictFakeBrowser([solved]))
    assert resolved.url == solved["direct_url"]
    assert task._dl_url == solved["direct_url"]
    assert task._dl_cookies is None and task._dl_user_agent is None
    # Desktop: FuckingFast/DataNodes are BROWSER + SESSION — defensive
    # cookie copies ride along for the curl transport.
    for host in ("fuckingfast", "datanodes"):
        task = FakeTask(BROWSER_HOSTS[host])
        resolved = worker_attempt(task, browser=StrictFakeBrowser([solved]))
        assert resolved.mode is TransferMode.SESSION, host
        assert dict(task._dl_cookies) == {"cf": "1"} and task._dl_user_agent == "browserUA"
    # Ordinary links: desktop direct fallback, but never CLI-eligible.
    task = FakeTask("https://example.com/file.zip")
    resolved = worker_attempt(task, browser=StrictFakeBrowser([]))
    assert resolved.mode is TransferMode.DIRECT
    assert task._dl_url == "https://example.com/file.zip"
    assert task._dl_cookies is None


def test_session_state_isolated_between_links_and_attempts():
    shared = {"session": "initial"}

    class StatefulBrowser:
        """The solver's live session state moves on between calls; each
        result snapshot is what the adapter must defensively copy."""

        def __init__(self):
            self.calls = 0

        def get_direct_link(self, link, notify=None):
            self.calls += 1
            snapshot = {"session": f"s{self.calls}"}
            shared.update(snapshot)      # live state moves on afterwards
            return {"direct_url": f"https://files.example/{self.calls}",
                    "cookies": dict(snapshot), "user_agent": "UA"}

    browser = StatefulBrowser()
    first = worker_attempt(FakeTask(BROWSER_HOSTS["datanodes"]), browser=browser)
    second = worker_attempt(FakeTask(BROWSER_HOSTS["fuckingfast"]), browser=browser)
    assert dict(first.cookies) == {"session": "s1"}
    assert dict(second.cookies) == {"session": "s2"}
    try:
        first.cookies["session"] = "x"
    except TypeError:
        pass
    else:
        raise AssertionError("resolved cookies are writable")
    # The solver's live state changing later cannot leak into a resolved link.
    shared["session"] = "mutated-after-the-fact"
    assert dict(first.cookies) == {"session": "s1"}
    # BZZHR never receives session data even from the same solver.
    bzzhr = worker_attempt(FakeTask(BROWSER_HOSTS["bzzhr"]), browser=browser)
    assert not bzzhr.cookies and bzzhr.user_agent is None
    # A failed attempt leaves no stale session data on the task.
    task = FakeTask(BROWSER_HOSTS["datanodes"])
    worker_attempt(task, browser=StrictFakeBrowser([RuntimeError("HTTP 500")]))
    assert task._dl_url is None and task._dl_cookies is None


# ---------------------------------------------------------------------------
# FileKeeper form behavior: redirects, expiry, pause/resume, cutoff
# ---------------------------------------------------------------------------

def test_form_redirects_resolve_absolute_without_starting_a_transfer():
    fixture = FormHostFixture(countdown="0",
                              location="/files/Game.part01.rar?sig=synthetic-1").start()
    try:
        task = FakeTask(fixture.link)
        resolved = worker_attempt(task, registry=fixture_registry())
        assert resolved is not None
        # A relative Location resolves against the page URL, absolutely.
        assert resolved.url == (f"http://127.0.0.1:{fixture.port}"
                                "/files/Game.part01.rar?sig=synthetic-1")
        assert resolved.mode is TransferMode.DIRECT
        assert task._dl_url == resolved.url
        # The redirect must not be followed: resolution never downloads.
        assert fixture.file_gets == [], fixture.file_gets
        assert fixture.posts and fixture.posts[0]["op"] == "download2"
    finally:
        fixture.stop()
    # A cross-host redirect target is preserved verbatim.
    fixture = FormHostFixture(countdown="0",
                              location="http://127.0.0.1:1/files/other.rar").start()
    try:
        resolved = worker_attempt(FakeTask(fixture.link), registry=fixture_registry())
        assert resolved.url == "http://127.0.0.1:1/files/other.rar"
    finally:
        fixture.stop()


def test_form_expired_answer_then_fresh_resolution():
    fixture = FormHostFixture(countdown="0", answer=200).start()
    try:
        task = FakeTask(fixture.link, auto_retry=False)
        assert worker_attempt(task, registry=fixture_registry()) is None
        assert task.status == "Error"
        assert "didn't return a download link (HTTP 200)" in task.error_message
        assert task._dl_url is None          # nothing stale from the failure
        # The host recovers: a fresh attempt re-resolves from the page and
        # gets the new signed location.
        fixture.answer = 302
        fixture.location = "/files/Game.part01.rar?sig=synthetic-2"
        pages_before = len(fixture.gets)
        task2 = FakeTask(fixture.link)
        resolved = worker_attempt(task2, registry=fixture_registry())
        assert resolved.url.endswith("sig=synthetic-2")
        assert len(fixture.gets) > pages_before   # the page was fetched afresh
        assert fixture.file_gets == []
    finally:
        fixture.stop()


def test_pause_during_countdown_then_resume_resolves_fresh():
    fixture = FormHostFixture(countdown="1").start()
    task = FakeTask(fixture.link, auto_retry=True)

    def pause_on_first_page():
        task.pause_flag = True
        task.status = "Pausing..."
        fixture.countdown = "0"      # the "server" drops the wait on resume

    fixture.on_page = pause_on_first_page
    try:
        assert worker_attempt(task, registry=fixture_registry()) is None  # cancelled mid-countdown
        assert fixture.posts == []              # no form was submitted
        task.status = "Paused"                  # the manager's release step
        assert task.retry_count == 0 and task.error_message == ""
        # Resume: a fresh attempt resolves from scratch.
        fixture.on_page = None
        task.pause_flag = False
        resolved = worker_attempt(task, registry=fixture_registry())
        assert resolved is not None
        assert task._dl_url == resolved.url
        assert len(fixture.posts) == 1
        assert fixture.file_gets == []
    finally:
        fixture.stop()


def test_scheduled_cutoff_cancels_resolution_and_never_retries():
    # A window that closed long ago (once recurrence, past date): the
    # predicate behaves exactly like the worker's _stopped.
    closed = {"enabled": True, "start": "01:00", "end": "05:00",
              "recurrence": "once", "date": "2020-01-01"}
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=True)
    browser = StrictFakeBrowser([])
    fixture = FormHostFixture().start()
    try:
        assert worker_attempt(task, browser=browser, sched=closed) is None
        assert browser.get_direct_link_calls == 0     # stopped before resolve
        assert task.pause_flag and task.retry_count == 0
        assert task._dl_url is None
        form_task = FakeTask(fixture.link, auto_retry=True)
        assert worker_attempt(form_task, sched=closed,
                                registry=fixture_registry()) is None
        assert fixture.gets == []                     # no page was fetched
    finally:
        fixture.stop()
    # The cutoff can also land mid-resolution: the countdown wait observes
    # it and the form is never submitted.
    now = dt.datetime.now()
    window = {"enabled": True, "start": "00:00", "end": "23:59",
              "recurrence": "once", "date": now.date().isoformat(),
              "days": [now.weekday()]}
    assert offpeak.is_within_window(now, window) is True
    fixture = FormHostFixture(countdown="1").start()
    task = FakeTask(fixture.link, auto_retry=True)

    def close_window_on_page():
        window["enabled"] = False

    fixture.on_page = close_window_on_page
    try:
        assert worker_attempt(task, sched=window,
                                registry=fixture_registry()) is None
        assert fixture.posts == [], fixture.posts
        assert task.pause_flag and task.retry_count == 0
    finally:
        fixture.stop()


# ---------------------------------------------------------------------------
# browser boundary, late notifications, diagnostics
# ---------------------------------------------------------------------------

def test_browser_boundary_never_touches_solver_internals():
    script_flows = [
        [{"direct_url": "https://f.example/1?sig=a", "cookies": {}, "user_agent": "UA"}],
        [RuntimeError(TIMEOUT_SHAPES[0])],
        [RuntimeError("Tab navigation failed/hung.")],
        [RuntimeError("No Chromium-based browser was found.")],
    ]
    for script in script_flows:
        browser = StrictFakeBrowser(script)
        task = FakeTask(BROWSER_HOSTS["bzzhr"])
        worker_attempt(task, browser=browser)   # outcome classified elsewhere
        assert browser.foreign_access == [], browser.foreign_access
        assert browser.get_direct_link_calls == 1
    # With no browser injected, resolution fails before any solver contact,
    # and the failure is the distinguishable missing-browser outcome.
    task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=False)
    assert worker_attempt(task, browser=None) is None
    assert task.status == "Error"
    assert "browser" in task.error_message.lower(), task.error_message


def test_late_notifications_pass_through_until_cancelled():
    statuses = []

    def app_style_notify(waiting):
        statuses.append("Waiting for you to solve CAPTCHA" if waiting
                        else "Solving CAPTCHA...")

    solved = {"direct_url": "https://f.example/x?sig=a", "cookies": {},
              "user_agent": "UA"}
    task = FakeTask(BROWSER_HOSTS["datanodes"])
    worker_attempt(task, browser=StrictFakeBrowser([solved]),
                   notify_user=app_style_notify)
    # While the attempt runs, the human-check notifications map through in
    # order, like the worker's status callback.
    assert statuses == ["Waiting for you to solve CAPTCHA", "Solving CAPTCHA..."]
    # Once cancellation wins, a late notification is suppressed.
    task = FakeTask(BROWSER_HOSTS["bzzhr"])

    class LateNotifyBrowser:
        def get_direct_link(self, link, notify=None):
            deadline = time.monotonic() + 10
            while not task.pause_flag and time.monotonic() < deadline:
                time.sleep(0.01)
            if notify is not None:
                notify(True)     # late: after the pause flag flipped
            return solved

    statuses.clear()
    threading.Timer(0.05, lambda: setattr(task, "pause_flag", True)).start()
    worker_attempt(task, browser=LateNotifyBrowser(),
                   notify_user=app_style_notify)
    assert statuses == []           # the late callback never reached the UI
    assert task.retry_count == 0 and task.status == "Pending"


def test_diagnostics_stay_safe_for_display():
    # The real redaction used by the app's error dialog.
    for message, needle in (
        ("Download failed. https://files.example/f?token=private-fixture signed",
         "token=private-fixture"),
        ("Server said Cookie: session=abc123; Authorization: Bearer xyz",
         "abc123"),
    ):
        task = FakeTask(BROWSER_HOSTS["datanodes"])
        task.status = "Error"
        task.error_message = message
        text = transfer.diagnostic_text(task)
        assert needle not in text, text
        assert "[URL]" in text or "[redacted]" in text
        assert text.startswith("Status: Error")
    # Every message the contract can surface is display-safe: known timeout
    # texts (no URLs or schemes — "HTTP 200" there is a status code), or
    # generic categories — never raw driver details.
    for shape in TIMEOUT_SHAPES:
        assert "://" not in shape and "http://" not in shape.lower(), shape
    messages = set()
    for script in ([RuntimeError("Target closed https://evil.example/x?token=1")],
                  [RuntimeError("Couldn't start the CAPTCHA browser. "
                                "(Last error: /home/someone/chrome)")]):
        task = FakeTask(BROWSER_HOSTS["datanodes"], auto_retry=False)
        worker_attempt(task, browser=StrictFakeBrowser(script))
        messages.add(task.error_message)
    assert messages == {"The browser could not resolve the download link.",
                        "Could not open the browser. Check your browser installation."}


def test_ordinary_links_direct_fallback_and_scanner_safe():
    for link in ("https://example.com/file.zip", "http://example.org/get?id=5"):
        provider = REG.lookup(link)
        assert provider is REG.direct
        assert REG.supports(link) is False       # scanner never claims it
        task = FakeTask(link)
        resolved = worker_attempt(task, browser=None)   # no browser involved
        assert resolved.mode is TransferMode.DIRECT
        assert task._dl_url == link and task._dl_cookies is None
    # Misleading domains stay direct for every consumer view.
    for link in ("https://evil.com/?u=https://datanodes.to/x",
                 "https://evil.com/datanodes.to/file.rar",
                 "https://evil.com/#bzzhr.to"):
        assert REG.lookup(link) is REG.direct
        assert REG.supports(link) is False


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
