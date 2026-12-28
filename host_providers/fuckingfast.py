"""FuckingFast (fuckingfast.co): a browser host with a session transfer.

The host-specific page flow lives here and runs through the injected browser
session seam (``BrowserSession`` in ``browser_adapter``). Browser lifecycle,
the asyncio loop, locking, navigation-origin checks, sync/async bridging,
cleanup and cookie scoping stay in ``cf_turnstile`` and the adapter.
"""
import asyncio
import json
import logging
import urllib.parse

from .browser_adapter import check_probe_error, resolve_with_browser
from .types import ResolutionKind, TransferMode, TransientProviderError

logger = logging.getLogger(__name__)


# FuckingFast's current page has no Turnstile widget to wait for: DOWNLOAD
# is an htmx link (hx-post="/f/<id>/go") and the answer arrives as an
# HX-Redirect header on that request. This records the header and cancels
# htmx's own redirect so the solver browser never starts downloading the file.
_FF_HOOK_JS = """
    (() => {
        if (window.__ff) return 'already';
        window.__ff = {redirect: null, status: null, body: '', responses: 0};
        const onLoad = e => {
            const x = e.detail && e.detail.xhr;
            if (!x) return;
            window.__ff.responses++;
            window.__ff.status = x.status;
            window.__ff.body = String(x.responseText || '').slice(0, 200);
            const h = x.getResponseHeader('HX-Redirect');
            if (h) { window.__ff.redirect = h; e.preventDefault(); }
        };
        for (const name of ['htmx:beforeOnLoad', 'htmx:before-on-load'])
            document.addEventListener(name, onLoad, true);
        return 'ok';
    })()
"""


async def _click_download(session, link):
    waited = session.token_timeout * session.max_attempts + session.user_solve_time
    state = {}
    for attempt in range(session.max_attempts):
        last = attempt == session.max_attempts - 1
        if attempt:
            logger.warning("FuckingFast: no link yet; reloading the page")
            await session.navigate(link, fresh_tab=True)
        await session.evaluate(_FF_HOOK_JS)
        if last:
            # Last attempt: show the window so the user can click too.
            await session.reveal()
        wait = session.token_timeout + (session.user_solve_time if last else 0)
        clicks = 0
        for i in range(int(wait)):
            if session.stop_requested:
                raise RuntimeError("Solver stopped while waiting for the download link.")
            # The page's first click only opens an ad (popups are blocked
            # here); click again every few seconds until the link arrives.
            if clicks < 3 and i % 5 == 0:
                try:
                    await session.click('a[hx-post*="/go"]', timeout=3)
                    clicks += 1
                    logger.info("FuckingFast: clicked DOWNLOAD (%s)", clicks)
                except Exception as exc:
                    check_probe_error(exc)
                    logger.warning("FuckingFast: could not click DOWNLOAD")
            try:
                raw = await session.evaluate(
                    "JSON.stringify(window.__ff || null)", timeout=2.0)
                state = json.loads(raw) if isinstance(raw, str) else {}
            except Exception as exc:
                check_probe_error(exc)
                state = {}
            if state and state.get("redirect"):
                logger.info("FuckingFast: got the download link after %ss", i + 1)
                await session.hide()
                return urllib.parse.urljoin(link, state["redirect"])
            await asyncio.sleep(1)
    raise RuntimeError(
        f"FuckingFast did not return a download link after {int(waited)} seconds "
        f"(last response: HTTP {(state or {}).get('status')}). "
        "The page's check may not have been completed in the browser window.")


async def resolve_fuckingfast(session, link):
    """Resolve one FuckingFast page through the shared browser session."""
    await session.open(link)
    # Query parameters and filename fragments can themselves contain slashes.
    # Only the final path component belongs in the legacy form endpoint.
    parsed = urllib.parse.urlsplit(link)
    file_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    # A #fragment in HX-Current-URL/Referer makes the host's /go verification
    # reject the request (403); strip it for the POST headers.
    base_url = link.split("#")[0]
    has_button = await session.evaluate(
        "JSON.stringify(!!document.querySelector('a[hx-post*=\"/go\"]'))")
    if has_button == "true" or has_button is True:
        return await _click_download(session, link)
    challenge_state = await session.evaluate(
        "JSON.stringify({token:window.turnstileToken||"
        "document.querySelector('[name=\"cf-turnstile-response\"]')?.value||'',"
        "hasWidget:!!(document.querySelector('.cf-turnstile')||"
        "document.querySelector('[name=\"cf-turnstile-response\"]')||"
        "document.querySelector('iframe[src*=\"turnstile\"]'))})")
    try:
        challenge_state = (
            json.loads(challenge_state)
            if isinstance(challenge_state, str) else {})
    except (TypeError, ValueError):
        challenge_state = {}

    token = challenge_state.get("token", "")
    has_widget = bool(challenge_state.get("hasWidget"))
    logger.info("FuckingFast: has_widget=%s token_present=%s",
                has_widget, bool(len(token) > 20))

    if has_widget and len(token) <= 20:
        for attempt in range(session.max_attempts):
            last = attempt == session.max_attempts - 1
            # The last attempt runs with the window shown, so it also gets
            # time for the user to click an interactive check.
            wait = session.token_timeout + (session.user_solve_time if last else 0)
            for i in range(int(wait)):
                if session.stop_requested:
                    raise RuntimeError("Solver stopped while waiting for token.")
                try:
                    raw = await session.evaluate(
                        "JSON.stringify(window.turnstileToken || "
                        "document.querySelector('[name=\"cf-turnstile-response\"]')"
                        "?.value || null)",
                        timeout=2.0,
                    )
                except Exception as exc:
                    check_probe_error(exc)
                    raw = None

                if isinstance(raw, str):
                    try:
                        token = json.loads(raw)
                    except (TypeError, ValueError):
                        token = None
                    if isinstance(token, str) and len(token) > 20:
                        logger.info(
                            "FuckingFast: token received after %ss", i + 1)
                        break
                if i % 5 == 0:
                    logger.info(
                        "FuckingFast: waiting for token; attempt=%s elapsed=%ss",
                        attempt + 1, i)
                await asyncio.sleep(1)

            if isinstance(token, str) and len(token) > 20:
                break

            if not last:
                logger.warning(
                    "FuckingFast: no token yet; reloading with the window shown")
                await session.navigate(link, fresh_tab=True)
                await session.reveal()
                await asyncio.sleep(3)

        if not isinstance(token, str) or len(token) <= 20:
            waited = (
                session.token_timeout * session.max_attempts
                + session.user_solve_time)
            raise RuntimeError(
                f"Cloudflare Turnstile was not completed after {int(waited)} seconds. "
                "Your IP may be flagged, or the check in the browser window "
                "wasn't completed.")
        await session.hide()

    if not file_id or file_id in (".", ".."):
        raise TransientProviderError("FuckingFast could not identify the file. Check the file page link.")
    file_id = urllib.parse.quote(file_id, safe="%")
    header_url = json.dumps(base_url)
    fetch_js = (
        "(async()=>{const r=await fetch('/f/" + file_id + "/go',"
        "{method:'POST',headers:{'HX-Request':'true','HX-Target':'',"
        "'HX-Current-URL':" + header_url + ",'Referer':" + header_url + "},"
        "body:new URLSearchParams({'cf-turnstile-response':window.turnstileToken||"
        "document.querySelector('[name=\"cf-turnstile-response\"]')?.value||''})});"
        "const h=r.headers.get('Hx-Redirect')||r.headers.get('hx-redirect');"
        "const t=await r.text();"
        "return JSON.stringify({status:r.status,hxRedirect:h,"
        "bodyLen:t.length,bodyHead:t.substring(0,200)});})()"
    )

    raw = await session.evaluate(fetch_js, await_promise=True, timeout=30)

    if isinstance(raw, dict):
        result = raw
    elif isinstance(raw, str):
        try:
            result = json.loads(raw)
        except Exception:
            result = json.loads(raw.replace("\\'", "'").replace('\\"', '"'))
    else:
        raise RuntimeError(f"Unexpected fetch result type: {type(raw)}")

    status = result.get("status")
    direct_url = result.get("hxRedirect")
    logger.info(
        "FuckingFast: POST /go status=%s redirect=%s body_length=%s",
        status, bool(direct_url), len(result.get("bodyHead", "")),
    )
    if status != 200 or not direct_url:
        if type(status) is int and 100 <= status <= 599:
            raise TransientProviderError(
                f"FuckingFast returned HTTP {status} without a download link.")
        raise TransientProviderError("FuckingFast did not return a download link.")
    return urllib.parse.urljoin(link, direct_url)


class FuckingFastProvider:
    __slots__ = ()
    name = "fuckingfast"
    domains = ("fuckingfast.co",)
    resolution_kind = ResolutionKind.BROWSER
    cli_enabled = True
    transfer_mode = TransferMode.SESSION

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=resolve_fuckingfast, expected_domains=self.domains)


FUCKINGFAST = FuckingFastProvider()
