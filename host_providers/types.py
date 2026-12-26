"""Qt-free provider contract types (design rev 2, decision B1/B2/B3).

Standard library only. Nothing here imports Qt, nodriver, curl_cffi or any
other module of this package's consumers, so the registry and its types can
be imported and unit-tested headlessly, including from a staged install.
"""
import time
import urllib.parse
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Callable, Mapping, Optional, Protocol


class ResolutionKind(Enum):
    """How a link must be resolved before anything is transferred.

    DIRECT  the URL is (or resolves to) the file itself; no host flow,
    FORM    a countdown + form host; plain HTTP, no browser,
    BROWSER a solver browser is required before any transfer.
    The CLI uses this to decide whether it may attempt a link at all.
    """

    DIRECT = "direct"
    FORM = "form"
    BROWSER = "browser"


class TransferMode(Enum):
    """Which desktop transport runs after resolution.

    DIRECT  urllib/segmented path: range probing, resume, server filename,
    SESSION curl_cffi session transport with the solver's cookies + UA.
    """

    DIRECT = "direct"
    SESSION = "session"


class ProviderError(Exception):
    """Base for all resolution failures.

    str() is user-presentable and never contains the submitted URL or
    credentials (design decision 5).
    """


class UnsupportedLink(ProviderError):
    """The input is malformed or not an HTTP(S) URL."""


class OperationCancelled(ProviderError):
    """The user paused or cancelled while the link was being resolved.

    Cancellation wins over late errors, notifications and retries; a worker
    must never turn this into an automatic retry or an error status.
    """


class ProviderTimeout(ProviderError):
    """A host check or page flow was not completed in time.

    The worker maps this to the existing 'CAPTCHA Timeout' status with no
    auto-retry and no retry-counter change (design decision B2).
    """


class FileUnavailable(ProviderError):
    """The file is gone or the page refuses: expired, removed, password or
    CAPTCHA demanded. Remains eligible for the existing optional worker
    retry policy (v1.7.2 parity)."""


class TransientProviderError(ProviderError):
    """A browser/navigation/network hiccup. Eligible for the existing
    optional worker retry policy; the solver's own transient-disconnect
    retry (at most two attempts) happens before this is raised."""


class BrowserUnavailable(TransientProviderError):
    """No usable browser was found or the browser could not start."""


def _parse_validated(url):
    """Validate the URL without rewriting its query, path or fragment."""
    if not isinstance(url, str) or any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise UnsupportedLink("Invalid URL.")
    try:
        parsed = urllib.parse.urlparse(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise UnsupportedLink("Invalid URL or port.") from None
    if parsed.scheme not in ("http", "https") or not host:
        raise UnsupportedLink("Expected an HTTP(S) URL with a host.")
    if (any(c.isspace() for c in parsed.netloc) or "\\" in parsed.netloc
            or host.startswith(".") or ".." in host or port == 0
            or parsed.netloc.endswith(":")):
        raise UnsupportedLink("Invalid host or port.")
    return parsed


@dataclass(frozen=True)
class ResolvedLink:
    """The minimal result of one successful resolution (decision 5).

    Session-scoped: lives in worker scope for one attempt only; the worker
    clears its task-level copies at the start of every attempt. ``cookies``
    is a read-only defensive copy, and ``repr`` never exposes the URL,
    cookies or user agent, so logging a link can't leak signed URLs or
    credentials.
    """

    url: str
    mode: TransferMode
    user_agent: Optional[str] = None
    cookies: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        try:
            _parse_validated(self.url)
        except UnsupportedLink:
            raise ValueError("ResolvedLink requires an HTTP(S) URL.") from None
        if self.mode is TransferMode.DIRECT and (self.cookies or self.user_agent is not None):
            raise ValueError("Direct transfers cannot carry browser session data.")
        if not isinstance(self.mode, TransferMode):
            raise ValueError("ResolvedLink.mode must be a TransferMode.")
        if self.user_agent is not None and not isinstance(self.user_agent, str):
            raise ValueError("ResolvedLink.user_agent must be a string or None.")
        # Defensive copy: later mutations of the source mapping (e.g. the
        # solver's cookie state) must never leak into a resolved link.
        object.__setattr__(self, "cookies",
                           MappingProxyType(dict(self.cookies or {})))

    def __repr__(self):
        # Redacted by contract: no URL, cookies or user agent (decision 5).
        return (f"ResolvedLink(mode={self.mode.name}, url=[redacted], "
                f"cookies=[redacted], user_agent=[redacted])")


def ensure_declared_mode(provider, link):
    """Assert the resolved link's transfer mode matches the provider's
    declaration (decision B1). Providers build links through helpers that
    take the declared mode, so this should be unreachable; it exists as a
    cheap invariant check for the worker and the tests. Returns the link.
    """
    expected = getattr(provider, "transfer_mode", None)
    if expected is not None and link.mode is not expected:
        raise ValueError(
            f"Provider {getattr(provider, 'name', '?')} declared "
            f"{expected.name} but resolved {link.mode.name}.")
    return link


class BrowserService(Protocol):
    """What a browser host needs from a solver (structural typing only).

    ``cf_turnstile.TurnstileSolver`` already satisfies this shape; the core
    stage does not modify it. Returns a plain dict:
    {'direct_url': str, 'cookies': dict, 'user_agent': str}.
    """

    def get_direct_link(self, link: str,
                        notify: Optional[Callable[[bool], None]] = None) -> dict: ...


class WorkerContext:
    """The instantiable resolution context (decision 3).

    Constructed fresh per resolution attempt by the app with the worker's
    existing ``_stopped`` predicate (pause/cancel flags plus the scheduled
    cutoff) as ``should_cancel``. Protocols above are typing aids only;
    this class is the concrete implementation providers receive.
    """

    def __init__(self, *, should_cancel, browser=None, notify_user=None,
                 slice_seconds=0.25):
        if not callable(should_cancel):
            raise TypeError("WorkerContext requires a callable should_cancel.")
        if slice_seconds <= 0:
            raise ValueError("slice_seconds must be positive.")
        self._should_cancel = should_cancel
        self._browser = browser
        self._notify_user = notify_user if callable(notify_user) else None
        self._slice_seconds = slice_seconds

    def should_cancel(self) -> bool:
        """True when the worker's predicate says stop (pause, cancel or the
        scheduled cutoff). Checked before and after resolution, before form
        submission and before transfer."""
        return bool(self._should_cancel())

    def check_cancelled(self) -> None:
        """Raise OperationCancelled if should_cancel() — cancellation wins
        over late errors, notifications and retries."""
        if self.should_cancel():
            raise OperationCancelled(
                "The download was paused or cancelled while its link was "
                "being resolved.") from None

    def wait(self, seconds: float) -> bool:
        """Cancellable sleep in small slices (0.25 s by default, like the
        form host's countdown today). Returns True when the interval elapsed,
        False when cancelled — a provider seeing False must stop before its
        next side effect (for FileKeeper: before submitting the form)."""
        deadline = time.monotonic() + max(0.0, float(seconds))
        while True:
            if self.should_cancel():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(self._slice_seconds, remaining))

    def notify_user(self, waiting: bool) -> None:
        """Forward the solver's human-check notification (window shown /
        hidden). Callbacks must be quick and must not throw; the app maps
        this to the existing 'Waiting for you to solve CAPTCHA' status."""
        if self._notify_user is not None and not self.should_cancel():
            self._notify_user(bool(waiting))

    def require_browser(self) -> BrowserService:
        """The browser service injected by the app, or BrowserUnavailable —
        a missing browser is distinct from other failures (decision B2)."""
        if self._browser is None:
            raise BrowserUnavailable(
                "No browser service was provided for this resolution.")
        return self._browser


class Provider(Protocol):
    """What the registry registers (structural typing; providers are
    ordinary classes). Domains are lowercase registrable domains; matching
    strips a leading 'www.' from the *host* and requires a dot boundary, so
    lookalike domains never match (decision 4)."""

    name: str
    domains: tuple[str, ...]
    resolution_kind: ResolutionKind
    transfer_mode: TransferMode

    def resolve(self, url: str, context: WorkerContext) -> ResolvedLink: ...
