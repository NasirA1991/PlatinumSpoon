"""DataNodes (datanodes.to): a browser host with a session transfer.

The host-specific page flow lives here and runs through the injected browser
session seam (``BrowserSession`` in ``browser_adapter``). Browser lifecycle,
the asyncio loop, locking, navigation-origin checks, sync/async bridging,
cleanup and cookie scoping stay in ``cf_turnstile`` and the adapter.
"""
import asyncio
import json
import logging

from .browser_adapter import check_probe_error, resolve_with_browser
from .types import ProviderTimeout, ResolutionKind, TransferMode

logger = logging.getLogger(__name__)


#   step 1  "Continue to Download" or the shorter "Continue" on the
#           "Your download is ready" page -> form POST op=download1
#   step 2  Turnstile widget; the button only renders once it passes:
#           "Free Download" -> countdown ("Ready in Ns") -> "Start Download"
#           -> fetch POST op=download2 answering JSON {url}
# Each page load wipes window state, so the fetch hook is (re)installed on
# every tick. The hook keeps the URL and hands the page an empty reply, so
# the solver's own browser never starts downloading the file itself.
_DATANODES_STEP_JS = """
    JSON.stringify((() => {
        if (!window.__dn_hooked) {
            window.__dn_hooked = true;
            window.__dn_direct_url = null;
            const origFetch = window.fetch;
            window.fetch = async function(...args) {
                const resp = await origFetch.apply(this, args);
                try {
                    const data = await resp.clone().json();
                    if (data && data.url) {
                        window.__dn_direct_url = decodeURIComponent(data.url);
                        return new Response('{}', {status: 200, headers: {'Content-Type': 'application/json'}});
                    }
                } catch (e) {}
                return resp;
            };
        }
        if (window.__dn_direct_url) {
            return {url: window.__dn_direct_url};
        }
        const links = Array.from(document.querySelectorAll('a')).map(a => a.href).filter(h => h && (h.includes('dlproxy') || h.includes('.rar') || (h.includes(':8080') && !h.includes('datanodes.to/app'))));
        if (links.length) {
            return {url: links[0]};
        }
        const hasCaptcha = !!document.querySelector('.cf-turnstile, iframe[src*="turnstile"]');
        const btns = document.querySelectorAll('button, input[type="submit"], input[type="button"], a[href]');
        const isReadyPage = /your download is ready/i.test(document.body.innerText)
            && /press continue below/i.test(document.body.innerText);
        let waiting = null;
        for (const b of btns) {
            // First line only: the buttons carry a subtitle ("Standard speed").
            const txt = (b.innerText || b.value || '').trim().split('\\n')[0].trim();
            const shortContinue = isReadyPage && /^Continue[ ]*[→➜➝›»]?$/i.test(txt);
            if (!shortContinue && !/^(Continue to Download|Free Download|Start Download)/i.test(txt)) continue;
            if (b.tagName === 'A' && (!shortContinue || b.origin !== location.origin)) continue;
            if (shortContinue && b.form && new URL(b.formAction || b.form.action).origin !== location.origin) continue;
            // Earlier steps can remain in the DOM after the next control appears.
            if (!b.getClientRects().length || getComputedStyle(b).visibility !== 'visible') continue;
            if (b.matches(':disabled, [aria-disabled="true"]') || b.closest('[inert]')) {
                waiting = waiting || txt;
                continue;
            }
            // Give a click five seconds to take effect before another attempt.
            if (Date.now() - (+b.dataset.dnClicked || 0) < 5000) {
                return {waiting: txt, hasCaptcha};
            }
            b.dataset.dnClicked = Date.now();
            b.scrollIntoView({behavior: 'instant', block: 'center'});
            b.click();
            return {clicked: txt, hasCaptcha};
        }
        return {waiting, hasCaptcha};
    })())
"""


async def resolve_datanodes(session, link):
    """Resolve one DataNodes page through the shared browser session."""
    await session.open(link)
    direct_url = None

    def on_response_url(url):
        nonlocal direct_url
        if any(keyword in url for keyword in ('dlproxy', '/d/', '.rar')) \
                and 'datanodes.to' not in url:
            direct_url = url
            logger.info("DataNodes: captured direct URL via CDP network")

    try:
        await asyncio.wait_for(session.listen_response_urls(on_response_url), timeout=8)
    except asyncio.TimeoutError:
        raise ProviderTimeout("DataNodes browser did not respond. Restart the browser and retry.") from None

    logger.info("DataNodes: working through download steps...")
    # Turnstile gets reveal_after seconds to pass on its own, then the window
    # is shown and the user gets USER_SOLVE_TIME more to complete it.
    reveal_after = max(10, session.token_timeout)
    captcha_timeout = reveal_after + session.user_solve_time
    # Initial page deadline. Once shown, use the separate user deadline.
    deadline = (
        asyncio.get_running_loop().time()
        + max(30, session.token_timeout + 15) + 45)
    last_step = None
    last_change = asyncio.get_running_loop().time()
    prompted_at = None
    failures = 0
    state = {}
    while not direct_url:
        if session.stop_requested:
            raise RuntimeError(
                "Solver stopped while waiting for DataNodes download link.")
        now = asyncio.get_running_loop().time()
        if now > deadline and prompted_at is None:
            raise ProviderTimeout("DataNodes did not finish preparing the download. Retry later.")
        await asyncio.sleep(1)
        try:
            state = json.loads(await session.evaluate(_DATANODES_STEP_JS, timeout=5))
            if not isinstance(state, dict):
                raise ValueError("No page state")
            failures = 0
        except Exception as exc:
            check_probe_error(exc)
            # A form navigation briefly invalidates the page. A dead tab must
            # not hold the shared browser lock indefinitely.
            if direct_url:
                break
            failures += 1
            if failures >= 5:
                raise ProviderTimeout("DataNodes stopped responding in the browser. "
                                      "Retry with Show the CAPTCHA browser window enabled.") from None
            continue

        if state.get("url"):
            direct_url = state["url"]
            logger.info("DataNodes: captured direct URL from page state")
            break
        if state.get("clicked"):
            logger.info("DataNodes: clicked '%s'", state["clicked"])

        # A disabled button can coexist with a challenge. Repeated clicks
        # on the same control are not progress. A changed page can also lack
        # the expected markers, so surface a stalled page for user inspection.
        step = state.get("clicked") or state.get("waiting")
        if step != last_step:
            last_change = now
            last_step = step
        delay = reveal_after if state.get("hasCaptcha") else max(15, reveal_after)
        if prompted_at is None and now - last_change >= delay:
            await session.reveal()
            prompted_at = asyncio.get_running_loop().time()
        if prompted_at is not None and now - prompted_at > session.user_solve_time:
            if state.get("hasCaptcha"):
                raise RuntimeError(
                    f"DataNodes Turnstile was not completed after "
                    f"{int(captcha_timeout)} seconds. Your IP may be flagged, or the "
                    "check in the browser window wasn't completed.")
            raise ProviderTimeout("DataNodes did not advance in the browser. "
                                  "Check the file page and retry.")

    return direct_url


class DataNodesProvider:
    __slots__ = ()
    name = "datanodes"
    domains = ("datanodes.to",)
    resolution_kind = ResolutionKind.BROWSER
    cli_enabled = True
    transfer_mode = TransferMode.SESSION

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=resolve_datanodes, expected_domains=self.domains)


DATANODES = DataNodesProvider()
