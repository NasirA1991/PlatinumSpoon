"""The single translation point for legacy solver signals (decision B2).

Everything the current ``cf_turnstile.TurnstileSolver`` can produce —
exceptions and result dicts — is interpreted **here and nowhere else**:

- the four "…after N seconds" timeout shapes (cf_turnstile.py baseline
  lines 489, 565, 710 and 784) and a result whose ``direct_url`` is
  missing or empty map to :class:`ProviderTimeout`, which the worker
  turns into the existing ``CAPTCHA Timeout`` status with no retry and
  no retry-counter change;
- "no browser found / couldn't start" failures map to
  :class:`BrowserUnavailable` (distinct from every other failure);
- anything else is a :class:`TransientProviderError`, keeping today's
  treatment (status ``Error``, eligible for the existing optional retry);
- already-typed provider errors pass through unwrapped;
- cancellation always wins: a set cancel flag overrides a late error and
  a late successful result alike (decision 3).

The solver's own retry (transient browser disconnects, at most two
resolution attempts per worker attempt) is untouched and happens entirely
inside ``get_direct_link`` — this adapter adds no retry layer.

Qt-free (stdlib only); no import of cf_turnstile, ever: the browser is a
duck-typed :class:`~host_providers.types.BrowserService` injected through
the context.
"""
import re
import time
import urllib.parse
from collections.abc import Mapping
from typing import Callable, Optional, Protocol

from .types import (BrowserUnavailable, ProviderError,
                    ProviderTimeout, ResolvedLink, TransferMode,
                    TransientProviderError, UnsupportedLink, _parse_validated)

# Messages at cf_turnstile.py lines 489, 565, 710 and 784 (lower-cased for
# matching). Kept in one tuple so migration extends this module, never adds
# a parallel mapping.
_TIMEOUT_MARKERS = (
    "did not return a download link after",           # FuckingFast page flow (line 489)
    "cloudflare turnstile was not completed after",   # FuckingFast token wait (line 565)
    "datanodes turnstile was not completed after",    # DataNodes (line 710)
    "cloudflare check was not completed after",      # BZZHR (line 784)
)
_MISSING_BROWSER_MARKERS = (
    "no chromium-based browser was found",
    "couldn't start the captcha browser",
)
_NO_DIRECT_LINK_MESSAGE = (
    "The file host did not return a direct download link. "
    "The link may be expired or unavailable."
)


class UnexpectedNavigationOrigin(TransientProviderError):
    """The browser landed on an origin the provider did not allow.

    Kept as a typed provider error so an uncaught mismatch remains a safe
    transient failure. BZZHR catches it explicitly to handle its uploader
    partner redirect without teaching the solver any host names (decision 5:
    the message and attribute contain only the origin, never a path/query).
    """

    def __init__(self, origin):
        super().__init__("The page navigated to an unexpected origin.")
        self.origin = origin or None


class ProviderFlowBrowser:
    """Nominal opt-in for browser services that expose provider page flows.

    ``BrowserService`` stays the minimal ``get_direct_link`` contract for
    injected/fake services. Only real runners that deliberately inherit this
    base class are asked for ``run_provider_flow``; arbitrary objects are
    never probed with ``getattr`` (which can trigger foreign attribute access
    on strict test doubles).
    """

    __slots__ = ()


class RedirectError(Exception):
    """A redirect response could not be followed safely.

    ``str()`` is a fixed user-presentable message and never contains the
    request URL, Location header, or credentials.
    """


_REDIRECT_STATUSES = (301, 302, 303, 307, 308)


def _response_header(response, name):
    headers = getattr(response, "headers", {}) or {}
    try:
        value = headers.get(name)
        if value is None:
            value = headers.get(name.title())
    except Exception:
        return None
    return value


def _close_response(response):
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def request_with_safe_redirects(session, method, url, *, headers, cookies,
                                stream=False, timeout=None, max_redirects=10):
    """One shared redirect/cookie policy for desktop and CLI session transfers.

    Response cookies are discarded on every hop (``discard_cookies=True``) so
    a long-lived shared session never accumulates another origin's or task's
    cookies and no shared cookie jar has to be cleared concurrently.
    Destination cookies are supplied per hop only for the resolved URL's
    origin. Each joined redirect target is validated as HTTP(S) before it is
    requested. Missing Location headers and redirect loops fail explicitly;
    a closed redirect response is never returned to the caller.
    """
    method = str(method).upper()
    if method not in ("GET", "HEAD"):
        raise ValueError("request_with_safe_redirects supports GET and HEAD.")
    try:
        _parse_validated(url)
    except UnsupportedLink:
        raise RedirectError(
            "The download URL is not a valid HTTP(S) address.") from None
    current = url
    for redirects in range(max_redirects + 1):
        hop_cookies = dict(cookies or {}) if same_origin(url, current) else {}
        kwargs = {
            # A resumed byte offset refers to the file on disk, never to
            # the encoded representation used by HTTP compression.
            "headers": {**headers, "Accept-Encoding": "identity"},
            "cookies": hop_cookies,
            "allow_redirects": False,
            "discard_cookies": True,
        }
        if timeout is not None:
            kwargs["timeout"] = timeout
        if method == "HEAD":
            response = session.head(current, **kwargs)
        else:
            response = session.get(current, stream=stream, **kwargs)
        status = getattr(response, "status_code", None)
        if status not in _REDIRECT_STATUSES:
            return response
        location = _response_header(response, "location")
        if not location or not str(location).strip():
            _close_response(response)
            raise RedirectError(
                "The server returned a redirect without a Location header.")
        try:
            next_url = urllib.parse.urljoin(current, str(location).strip())
            _parse_validated(next_url)
        except (UnsupportedLink, ValueError):
            _close_response(response)
            raise RedirectError(
                "The server redirected to an unsupported URL.") from None
        _close_response(response)
        if redirects >= max_redirects:
            raise RedirectError(
                "Too many redirects while downloading "
                f"(last response: HTTP {status}).")
        current = next_url
    raise RedirectError("Too many redirects while downloading.")


class BrowserSession(Protocol):
    """The page-flow seam reached through ``require_browser()``.

    Browser lifecycle, locking, sync/async bridging, cleanup and cookie/path
    handling live in the solver. Host modules only use these page primitives:
    expected-origin navigation, evaluation, clicks, network-response URLs and
    the shared reveal/hide window controls. The concrete implementation is
    ``cf_turnstile._BrowserPageSession``.
    """

    token_timeout: float
    max_attempts: int
    user_solve_time: float
    stop_requested: bool
    revealed: bool

    async def open(self, link: str) -> None: ...

    async def navigate(self, link: str, *, referrer: Optional[str] = None,
                       fresh_tab: bool = False) -> None: ...

    async def evaluate(self, script: str, *, await_promise: bool = False,
                       timeout: Optional[float] = None): ...

    async def click(self, selector: str, *, timeout: float = 3) -> None: ...

    async def listen_response_urls(self,
                                   callback: Callable[[str], None]) -> None: ...

    async def reveal(self) -> None: ...

    async def hide(self) -> None: ...

    async def user_agent(self) -> str: ...

    async def cookies_for(self, destination_url: str) -> dict[str, str]: ...


_TRANSIENT_BROWSER_ERROR_MARKERS = (
    "no close frame received or sent",
    "event loop is closed",
    "target closed",
    "browser closed",
    "connection closed",
    "websocket",
    "web socket",
    "session closed",
    "tab crashed",
    "failed to connect to browser",
)


def is_transient_browser_error(exc):
    """True for browser/CDP disconnects where a fresh browser can retry."""
    text = str(exc).casefold()
    return any(marker in text for marker in _TRANSIENT_BROWSER_ERROR_MARKERS)


def check_probe_error(exc):
    """Only tolerate brief navigation failures while polling a page."""
    if isinstance(exc, ProviderError) or is_transient_browser_error(exc):
        raise exc


class PageWait:
    """Allow extra time for a visible verification prompt only when detected."""
    def __init__(self, session, host):
        self.session = session
        self.host = host
        self.deadline = time.monotonic() + session.token_timeout * session.max_attempts
        self.prompted = False

    async def pending(self, challenge):
        if time.monotonic() < self.deadline:
            return
        if challenge and not self.prompted and self.session.user_solve_time > 0:
            await self.session.reveal()
            self.prompted = True
            self.deadline = time.monotonic() + self.session.user_solve_time
            return
        if challenge:
            raise ProviderTimeout(f"{self.host} verification timed out.")
        raise TransientProviderError(f"{self.host} did not finish loading. Try again.")

    async def close(self):
        if self.prompted:
            await self.session.hide()


class _CheckedSession:
    def __init__(self, session, check):
        self._session = session
        self._check = check

    def __getattr__(self, name):
        # Cleanup must still be able to dismiss the browser on cancellation.
        if name == "hide":
            return self._session.hide
        self._check()
        value = getattr(self._session, name)
        if not callable(value):
            return value

        async def checked(*args, **kwargs):
            self._check()
            result = await value(*args, **kwargs)
            self._check()
            return result

        return checked


class CancellableFlow:
    """Keep cancellation local to one task, including on a shared solver."""
    def __init__(self, flow, check_cancelled):
        self.flow = flow
        self.check_cancelled = check_cancelled

    async def __call__(self, session, link):
        self.check_cancelled()
        return await self.flow(_CheckedSession(session, self.check_cancelled), link)


def translate_browser_exception(exc):
    """Map one solver exception to the typed provider errors (decision B2).

    Keep the four known timeout texts. Never echo arbitrary driver details.
    """
    if isinstance(exc, ProviderError):
        return exc  # already typed — never double-wrap
    text = str(exc)
    lowered = text.lower()
    if any(marker in lowered for marker in _TIMEOUT_MARKERS):
        # Only pass through the legacy messages with their expected variable
        # fields. Driver failures may contain URLs, headers or local paths.
        if re.fullmatch(
                r"FuckingFast did not return a download link after \d+ seconds "
                r"\(last response: HTTP (?:\d+|None)\)\. The page's check may not have "
                r"been completed in the browser window\.|"
                r"(?:Cloudflare Turnstile|DataNodes Turnstile|bzzhr\.to's Cloudflare check) "
                r"was not completed after \d+ seconds\. Your IP may be flagged, or the "
                r"check in the browser window wasn't completed\.", text):
            return ProviderTimeout(text)
        return ProviderTimeout("The browser check timed out.")
    if any(marker in lowered for marker in _MISSING_BROWSER_MARKERS):
        return BrowserUnavailable("Could not open the browser. Check your browser installation.")
    return TransientProviderError("The browser could not resolve the download link.")


def solved_to_resolved_link(result, mode):
    """Convert the solver's result dict to a ResolvedLink (decision B2 + 5).

    A missing/empty ``direct_url`` in a result dictionary is a
    ProviderTimeout — today this outcome becomes "CAPTCHA Timeout". The
    mode must be the *provider's declared* transfer_mode, so the resolved
    mode cannot contradict the declaration. Credentials stay scoped to
    their destination: only SESSION links receive cookies and the browser
    User-Agent; DIRECT links (BZZHR) carry neither, exactly as today.
    """
    if not isinstance(result, dict):
        raise TransientProviderError(
            "The browser solver returned an unexpected result.")
    url = result.get("direct_url")
    if not url:
        raise ProviderTimeout(_NO_DIRECT_LINK_MESSAGE)
    if mode is TransferMode.DIRECT:
        return ResolvedLink(url=url, mode=mode)
    # Defensive copies inside ResolvedLink: the solver's live cookie state
    # can never leak into a resolved link after the fact.
    return ResolvedLink(
        url=url,
        mode=mode,
        user_agent=result.get("user_agent") or None,
        cookies=result.get("cookies") or {},
    )


def _cookie_attr(cookie, name, default=None):
    if isinstance(cookie, Mapping):
        return cookie.get(name, default)
    return getattr(cookie, name, default)


def _cookie_path_matches(request_path, cookie_path):
    request_path = request_path or "/"
    cookie_path = cookie_path or "/"
    if cookie_path == "/":
        return True
    if request_path == cookie_path:
        return True
    if not request_path.startswith(cookie_path):
        return False
    return cookie_path.endswith("/") or request_path[len(cookie_path):len(cookie_path) + 1] == "/"


def scope_cookies(raw_cookies, destination_url):
    """Select cookies for *destination_url* before flattening the browser store.

    The legacy service returned a flat name/value dict with no domain or path
    metadata, which let a session cookie travel to any host. Selection happens
    here while the browser's cookie objects still carry their domain, path and
    secure attributes; only the selected cookies are flattened. Host-only
    cookies (domain without a leading dot) do not match subdomains. For
    duplicate names the most specific path wins, as a browser would send it.
    """
    try:
        parsed = urllib.parse.urlparse(destination_url)
        host = (parsed.hostname or "").rstrip(".").lower()
        request_path = parsed.path or "/"
        is_secure = parsed.scheme == "https"
    except ValueError:
        return {}
    if parsed.scheme not in ("http", "https") or not host:
        return {}
    selected = {}
    selected_path_len = {}
    for cookie in raw_cookies or ():
        name = _cookie_attr(cookie, "name")
        value = _cookie_attr(cookie, "value")
        if not isinstance(name, str) or not name or not isinstance(value, str):
            continue
        raw_domain = (_cookie_attr(cookie, "domain", "") or "").strip().lower().rstrip(".")
        if not raw_domain:
            continue
        if raw_domain.startswith("."):
            domain = raw_domain[1:]
            host_matches = host == domain or host.endswith("." + domain)
        else:
            domain = raw_domain
            host_matches = host == domain
        if not host_matches:
            continue
        if _cookie_attr(cookie, "secure", False) and not is_secure:
            continue
        cookie_path = _cookie_attr(cookie, "path", "/") or "/"
        if not _cookie_path_matches(request_path, cookie_path):
            continue
        path_len = len(cookie_path)
        if name not in selected or path_len >= selected_path_len[name]:
            selected[name] = value
            selected_path_len[name] = path_len
    return selected


def same_origin(first_url, second_url):
    """True when two HTTP(S) URLs share scheme, host and effective port.

    Used by the session transports to decide whether a redirect is still the
    intended destination before forwarding destination-scoped credentials.
    """
    def origin(url):
        try:
            parsed = urllib.parse.urlparse(url)
            scheme = (parsed.scheme or "").lower()
            host = (parsed.hostname or "").lower()
            port = parsed.port
        except ValueError:
            return None
        if scheme not in ("http", "https") or not host:
            return None
        if port is None:
            port = 443 if scheme == "https" else 80
        return scheme, host, port

    first = origin(first_url)
    second = origin(second_url)
    return first is not None and first == second


def resolve_with_browser(url, context, mode, *, flow=None, expected_domains=()):
    """Resolve one browser-host link end to end (decision B2 + 3).

    Entry cancel check → require_browser → page flow (or the legacy
    get_direct_link(notify) for older/fake browser services) →
    translate any exception (cancellation wins) → convert the result →
    exit cancel check. ``mode`` is the provider's declared transfer_mode.
    """
    context.check_cancelled()
    browser = context.require_browser()
    try:
        if flow is not None and isinstance(browser, ProviderFlowBrowser):
            result = browser.run_provider_flow(
                url, CancellableFlow(flow, context.check_cancelled), notify=context.notify_user,
                expected_domains=tuple(expected_domains))
        else:
            result = browser.get_direct_link(url, notify=context.notify_user)
    except Exception as exc:  # noqa: BLE001 — one translation point by design
        # Cancellation wins over the late error this solver call produced.
        context.check_cancelled()
        if isinstance(exc, ProviderError):
            raise
        raise translate_browser_exception(exc) from None
    context.check_cancelled()
    try:
        link = solved_to_resolved_link(result, mode)
    except (TypeError, ValueError):
        context.check_cancelled()
        raise TransientProviderError("The browser returned invalid download details.") from None
    # Cancellation wins over a late successful resolution.
    context.check_cancelled()
    return link
