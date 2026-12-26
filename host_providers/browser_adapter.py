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
from .types import (BrowserUnavailable, OperationCancelled, ProviderError,
                    ProviderTimeout, ResolvedLink, TransferMode,
                    TransientProviderError)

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


def translate_browser_exception(exc):
    """Map one solver exception to the typed provider errors (decision B2).

    The message is preserved verbatim for the user; messages never contain
    the submitted URL (solver errors already follow that rule).
    """
    if isinstance(exc, ProviderError):
        return exc  # already typed — never double-wrap
    text = str(exc)
    lowered = text.lower()
    if any(marker in lowered for marker in _TIMEOUT_MARKERS):
        return ProviderTimeout(text)
    if any(marker in lowered for marker in _MISSING_BROWSER_MARKERS):
        return BrowserUnavailable(text)
    return TransientProviderError(text)


def solved_to_resolved_link(result, mode):
    """Convert the solver's result dict to a ResolvedLink (decision B2 + 5).

    A missing dict, or a missing/empty ``direct_url``, is a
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
        return ResolvedLink(url=url, mode=TransferMode.DIRECT)
    # Defensive copies inside ResolvedLink: the solver's live cookie state
    # can never leak into a resolved link after the fact.
    return ResolvedLink(
        url=url,
        mode=TransferMode.SESSION,
        user_agent=result.get("user_agent") or None,
        cookies=result.get("cookies") or {},
    )


def resolve_with_browser(url, context, mode):
    """Resolve one browser-host link end to end (decision B2 + 3).

    Entry cancel check → require_browser → get_direct_link(notify) →
    translate any exception (cancellation wins) → convert the result →
    exit cancel check. ``mode`` is the provider's declared transfer_mode.
    """
    context.check_cancelled()
    browser = context.require_browser()
    try:
        result = browser.get_direct_link(url, notify=context.notify_user)
    except Exception as exc:  # noqa: BLE001 — one translation point by design
        # Cancellation wins over the late error this solver call produced.
        context.check_cancelled()
        raise translate_browser_exception(exc) from exc
    link = solved_to_resolved_link(result, mode)
    # Cancellation wins over a late successful resolution.
    context.check_cancelled()
    return link
