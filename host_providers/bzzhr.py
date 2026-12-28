"""BZZHR (bzzhr.to): a browser host whose resolved link needs no cookies.

The host-specific page flow lives here and runs through the injected browser
session seam (``BrowserSession`` in ``browser_adapter``). The file itself
goes to the direct downloader (resume, multiple connections, server file
name), so the adapter drops browser credentials for this provider.
"""
import asyncio
import json
import logging
import urllib.parse

from .browser_adapter import (UnexpectedNavigationOrigin, check_probe_error, resolve_with_browser)
from .types import ResolutionKind, TransferMode, TransientProviderError

logger = logging.getLogger(__name__)


# bzzhr.to: the whole site sits behind a Cloudflare "Just a moment..." page;
# past it, the file page's "Download File" button is an htmx GET
# (/<code>/download?t=<signed>) answering 204 with an HX-Redirect to the file.
_BZZHR_STATE_JS = """
    JSON.stringify((() => {
        const btn = document.querySelector('a.download-btn[hx-get]');
        return {
            origin: location.origin,
            href: btn ? btn.getAttribute('hx-get') : null,
            challenge: !btn && (/just a moment/i.test(document.title)
                || !!document.querySelector('iframe[src*="challenges.cloudflare.com"], [name="cf-turnstile-response"]')),
        };
    })())
"""


async def resolve_bzzhr(session, link):
    """Resolve one BZZHR page through the shared browser session."""
    parsed = urllib.parse.urlparse(link)
    link_origin = f"{parsed.scheme}://{parsed.netloc}"
    partner = None
    try:
        await session.open(link)
    except UnexpectedNavigationOrigin as exc:
        if not exc.origin:
            raise RuntimeError(
                "Tab hijacked or failed to load correct URL.") from None
        # bzzhr only serves a partner's upload to visitors coming from the
        # partner's site; anyone else is sent there (seen: uploader pages ->
        # partner site). Come back the way a click on that site would, with
        # it as the referrer.
        partner = exc.origin + "/"
        logger.info("bzzhr: sent to a partner origin; reopening with it as referrer")
        try:
            await session.navigate(link, referrer=partner)
        except UnexpectedNavigationOrigin:
            raise RuntimeError(
                f"bzzhr.to keeps sending the browser to {exc.origin} "
                "instead of the file page.") from None

    # Cloudflare gets reveal_after seconds to clear on its own, then the
    # window is shown and the user gets USER_SOLVE_TIME more.
    reveal_after = max(10, session.token_timeout)
    challenge_timeout = reveal_after + session.user_solve_time
    loop = asyncio.get_running_loop()
    start = loop.time()
    challenge_since = None
    failures = 0
    deadline = start + 60 + challenge_timeout
    href = None
    while href is None:
        if session.stop_requested:
            raise RuntimeError("Solver stopped while waiting for the bzzhr.to page.")
        await asyncio.sleep(1)
        now = loop.time()
        if now >= deadline:
            raise TransientProviderError("BZZHR stopped responding. Try again.")
        try:
            state = json.loads(await session.evaluate(_BZZHR_STATE_JS, timeout=5)) or {}
            failures = 0
        except Exception as exc:
            check_probe_error(exc)
            failures += 1
            if failures >= 5:
                raise TransientProviderError("BZZHR stopped responding. Try again.") from None
            continue  # mid-navigation (the challenge reloads the page)
        if state.get("href"):
            href = state["href"]
            break
        if state.get("origin") and state["origin"] != link_origin:
            if partner:
                raise RuntimeError(
                    f"bzzhr.to keeps sending the browser to {state.get('origin')} "
                    "instead of the file page.")
            partner = state["origin"] + "/"
            logger.info("bzzhr: sent to a partner origin; reopening with it as referrer")
            try:
                await session.navigate(link, referrer=partner)
            except UnexpectedNavigationOrigin as exc:
                raise RuntimeError(
                    f"bzzhr.to keeps sending the browser to "
                    f"{exc.origin or 'another site'} instead of the file page.") from None
            start, challenge_since = loop.time(), None
            continue
        if state.get("challenge"):
            challenge_since = challenge_since or now
            if now - challenge_since > reveal_after and not session.revealed:
                await session.reveal()
            if now - challenge_since > challenge_timeout:
                raise RuntimeError(
                    f"bzzhr.to's Cloudflare check was not completed after "
                    f"{int(challenge_timeout)} seconds. Your IP may be flagged, or the "
                    "check in the browser window wasn't completed.")
        elif now - start > 30:
            raise RuntimeError(
                "The bzzhr.to page has no download button. The file may have been removed, "
                "or the page layout changed.")
    await session.hide()
    logger.info("bzzhr: page ready; requesting download link")

    raw = await session.evaluate(
        "(async () => { const r = await fetch(" + json.dumps(href) + ", {headers: "
        "{'HX-Request': 'true', 'HX-Current-URL': location.href}, redirect: 'manual'});"
        " return JSON.stringify({status: r.status, hx: r.headers.get('HX-Redirect')}); })()",
        await_promise=True, timeout=30,
    )
    result = json.loads(raw) if isinstance(raw, str) else (raw or {})
    if not result.get("hx"):
        raise RuntimeError(
            f"bzzhr.to didn't return a download link (HTTP {result.get('status')}). "
            "The link may have expired or the file is unavailable.")
    return urllib.parse.urljoin(link, result["hx"])


class BzzhrProvider:
    __slots__ = ()
    name = "bzzhr"
    domains = ("bzzhr.to",)
    resolution_kind = ResolutionKind.BROWSER
    cli_enabled = True
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=resolve_bzzhr, expected_domains=self.domains)


BZZHR = BzzhrProvider()
