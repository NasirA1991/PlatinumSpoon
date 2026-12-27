"""The FileKeeper form host (design rev 2, §6.4).

The facade retains the public sleep hook. The provider also checks the
worker stop predicate before submitting a form, even with no countdown.
"""
import html
import http.cookiejar
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .types import (FileUnavailable, OperationCancelled, ResolutionKind,
                    ResolvedLink, TransferMode, TransientProviderError)

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)


class ResolveError(Exception):
    """A form host page couldn't be turned into a direct download link."""


def parse_countdown(page):
    """The data-* attributes of the page's #download-countdown element, e.g.
    {"countdown": "5", "code": "16moao3mygr6", "has-captcha": "false", ...}."""
    m = re.search(r'<[a-z]+\s[^>]*\bid="download-countdown"[^>]*>', page, re.IGNORECASE)
    if not m:
        return {}
    return {
        name.lower(): html.unescape(value)
        for name, value in re.findall(r'\bdata-([\w-]+)="([^"]*)"', m.group(0))
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # The download post answers with a redirect to the file itself; keep it as
    # an HTTPError so the Location can be read without starting the download.
    def redirect_request(self, *args, **kwargs):
        return None


def resolve_form_link(link, sleep=time.sleep, timeout=30):
    """Direct download URL for a FileKeeper-style link: open the page, wait out
    its countdown, then post the same form its "Free download" button posts
    (op=download2) and return the redirect target. sleep(seconds) does the
    waiting, so callers can make it stop early on cancel; a sleep callback
    returning False cancels before the form is submitted."""
    return _resolve_form_link(link, sleep, timeout, check_cancelled=lambda: None)


def _resolve_form_link(link, sleep, timeout, check_cancelled):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    headers = {"User-Agent": _BROWSER_UA}

    # The file link sets a file_code cookie and redirects to /download.
    with opener.open(urllib.request.Request(link, headers=headers), timeout=timeout) as r:
        page_url = r.geturl()
        page = r.read().decode("utf-8", "replace")

    check_cancelled()
    info = parse_countdown(page)
    if not info.get("code"):
        raise ResolveError(
            "The file page has no download button. The file may have been removed, "
            "or the page layout changed.")
    if info.get("has-captcha") == "true":
        raise ResolveError("The host is asking for a CAPTCHA for this file, which PlatinumSpoon can't fill in.")
    if info.get("has-password") == "true":
        raise ResolveError("This file is password-protected.")

    try:
        countdown = int(info.get("countdown") or 0)
    except ValueError:
        countdown = 0
    if countdown > 0:
        # The server checks the wait; one spare second. Decision 3: a sleep
        # callback returning False is the "before form submission" cancel
        # checkpoint (None — every legacy callback — keeps waiting as before).
        if sleep(countdown + 1) is False:
            raise OperationCancelled(
                "The download was paused or cancelled while waiting out "
                "the countdown.")

    form = urllib.parse.urlencode({
        "op": "download2",
        "id": info["code"],
        "rand": info.get("rand", ""),
        "referer": info.get("referer", ""),
        "method_free": info.get("method") or "Free download",
        "down_direct": "1",
    }).encode()
    poster = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect)
    request = urllib.request.Request(page_url, data=form, headers={**headers, "Referer": page_url})
    check_cancelled()
    try:
        with poster.open(request, timeout=timeout) as r:
            location = None
            status = r.status
    except urllib.error.HTTPError as e:
        location = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
        status = e.code
    if not location:
        raise ResolveError(
            f"The host didn't return a download link (HTTP {status}). "
            "The file may be unavailable or the download limit reached.")
    return urllib.parse.urljoin(page_url, location)


class FileKeeperProvider:
    __slots__ = ()
    name = "filekeeper"
    domains = ("filekeeper.net",)
    resolution_kind = ResolutionKind.FORM
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        """Countdown + form post over plain HTTP; the resolved link goes to
        the direct downloader with no cookies, exactly as today."""
        context.check_cancelled()
        try:
            direct = _resolve_form_link(url, context.wait, 30, context.check_cancelled)
            context.check_cancelled()
            return ResolvedLink(url=direct, mode=self.transfer_mode)
        except OperationCancelled:
            raise
        except ResolveError as exc:
            context.check_cancelled()
            raise FileUnavailable(str(exc)) from None
        except Exception as exc:
            context.check_cancelled()
            # Network exceptions can include private URLs. Report only the failure type.
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(exc, urllib.error.HTTPError):
                message = f"FileKeeper returned HTTP {exc.code} while opening the file page."
            elif isinstance(reason, ssl.SSLCertVerificationError):
                message = "FileKeeper certificate verification failed. Check the system clock and trusted certificates."
            elif isinstance(reason, TimeoutError):
                message = "The connection to FileKeeper timed out."
            elif isinstance(exc, urllib.error.URLError):
                message = "Could not connect to FileKeeper. Check your network connection."
            else:
                message = "FileKeeper could not resolve the download link."
            raise TransientProviderError(message) from None


FILEKEEPER = FileKeeperProvider()
