"""FileDitch (fileditchfiles.st and siblings): browser-checked file pages.

A FileDitch file page redirects visitors to the site that linked it unless
the request carries that site as its referrer.  The solver browser retries
once with the redirect's origin as the referrer.  The page then runs a
WebAssembly browser check and places a short-lived signed download URL on
the page.  The signed URL works without cookies and supports range requests,
so this provider is BROWSER + DIRECT.
"""
import asyncio
import base64
import binascii
import html
import json
import logging
import re
import time
import urllib.parse

from .browser_adapter import PageWait, UnexpectedNavigationOrigin, resolve_with_browser
from .types import (FileUnavailable, ResolutionKind, TransferMode,
                    TransientProviderError)

logger = logging.getLogger(__name__)

_DOMAINS = (
    "fileditchfiles.st",
    "itsfileditchfiles.st",
    "fileditchfiles.me",
    "fileditchvids.st",
    "fileditchvids.me",
)
_POLL_SECONDS = 0.5
_UNREACHABLE_MARKERS = (
    "file unreachable",
    "file not found",
    "file has been removed",
)
_TOKEN_URL_RE = re.compile(
    r"https?://[A-Za-z0-9.-]+/([A-Za-z0-9_-]{32,}={0,2})"
    r"(?![A-Za-z0-9_/.%=-])",
    re.IGNORECASE,
)
_PAGE_STATE_JS = """
JSON.stringify({
  challenge: !!document.querySelector('iframe[src*="challenges.cloudflare.com"], #challenge-form'),
  href: location.href,
  text: (document.body ? document.body.innerText : '').slice(0, 2000),
  html: (document.documentElement ? document.documentElement.outerHTML : '')
})
"""
_CLICK_DOWNLOAD_JS = """
JSON.stringify((() => {
  const button = document.querySelector('a.btn.btn-main');
  if (!button) return {clicked: false, reason: 'missing'};
  if (button.getAttribute('href')) return {clicked: false, reason: 'has-link'};
  try {
    // The page's own click handler cancels the navigation and requests the
    // signed URL with its current X-FD-DL browser token.
    button.click();
    return {clicked: true};
  } catch (error) {
    return {clicked: false, reason: 'error'};
  }
})())
"""


def _json_object(raw):
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _page_key(page_url):
    """How a signed token must end to belong to this page's file."""
    try:
        parsed = urllib.parse.urlsplit(page_url)
    except ValueError:
        return None
    segments = [urllib.parse.unquote(segment)
                for segment in parsed.path.split("/") if segment]
    values = urllib.parse.parse_qs(parsed.query).get("f") or []
    if values and "/" in values[0]:
        segments = [segment for segment in values[0].split("/") if segment]
    if len(segments) < 2:
        return None
    if len(segments) == 2:
        return 1, segments[-1]
    return 2, segments[-2] + "/" + segments[-1]


def _decode_token(token):
    value = token.replace("-", "+").replace("_", "/")
    value += "=" * (-len(value) % 4)
    try:
        raw = base64.b64decode(value, validate=True)
        text = raw.decode("utf-8", "replace")
    except (binascii.Error, ValueError):
        return None
    seconds, sep, rest = text.partition(":")
    if not sep or not seconds.isdigit():
        return None
    _signature, sep, path = rest.partition(":")
    if not sep:
        return None
    segments = [urllib.parse.unquote(segment)
                for segment in path.split("/") if segment]
    return int(seconds), segments


def _token_key(segments, needed):
    if len(segments) < needed:
        return None
    if needed == 1:
        return segments[-1]
    return segments[-2] + "/" + segments[-1]


def extract_signed_url(page_html, page_url, now=None):
    """The signed download URL embedded in a verified FileDitch page."""
    if not isinstance(page_html, str) or not page_html:
        return None
    wanted = _page_key(page_url)
    if wanted is None:
        return None
    needed, key = wanted
    text = html.unescape(page_html.replace("\\/", "/"))
    current = time.time() if now is None else now
    for match in _TOKEN_URL_RE.finditer(text):
        info = _decode_token(match.group(1))
        if info is None:
            continue
        expires, segments = info
        if expires <= current:
            continue
        if _token_key(segments, needed) == key:
            return match.group(0)
    return None


def _is_file_page_url(page_url):
    try:
        host = (urllib.parse.urlsplit(page_url).hostname or "").lower()
    except ValueError:
        return False
    host = host.rstrip(".").removeprefix("www.")
    return any(host == domain or host.endswith("." + domain)
               for domain in _DOMAINS)


def _is_unreachable(text):
    folded = text.casefold()
    return any(marker in folded for marker in _UNREACHABLE_MARKERS)


async def resolve_fileditch(session, link):
    """Resolve one FileDitch page through its browser and WASM checks."""
    try:
        await session.open(link)
    except UnexpectedNavigationOrigin as exc:
        if not exc.origin:
            raise FileUnavailable(
                "FileDitch redirected this link away from its file page.") from None
        try:
            await session.navigate(link, referrer=exc.origin, fresh_tab=True)
        except UnexpectedNavigationOrigin:
            raise FileUnavailable(
                "FileDitch redirected this link to another site. The file may "
                "have been removed or protected by a hotlink rule.") from None

    wait = PageWait(session, "FileDitch")
    try:
        next_click = 0.0
        while True:
            if session.stop_requested:
                raise RuntimeError("Solver stopped while waiting for FileDitch.")
            state = _json_object(await session.evaluate(_PAGE_STATE_JS, timeout=10))
            page_url = state.get("href") if isinstance(state.get("href"), str) else link
            if not _is_file_page_url(page_url):
                raise FileUnavailable(
                    "FileDitch redirected this link to another site. The file may "
                    "have been removed or protected by a hotlink rule.")
            text = state.get("text") if isinstance(state.get("text"), str) else ""
            if _is_unreachable(text):
                raise FileUnavailable(
                    "This FileDitch file is unavailable. It may have been removed.")
            page_html = state.get("html") if isinstance(state.get("html"), str) else ""
            direct = extract_signed_url(page_html, page_url)
            if direct:
                logger.info("FileDitch: resolved signed download link")
                return direct
            # The page only requests its signed URL when its Download button is
            # clicked. Only click while the anchor has no href, so a populated
            # link can never start a browser download.
            if not state.get("challenge") and time.monotonic() >= next_click:
                await session.evaluate(_CLICK_DOWNLOAD_JS, timeout=5)
                next_click = time.monotonic() + 3.0
            await wait.pending(state.get("challenge"))
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await wait.close()


class FileDitchProvider:
    __slots__ = ()
    name = "fileditch"
    domains = _DOMAINS
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=resolve_fileditch, expected_domains=self.domains)


FILEDITCH = FileDitchProvider()
