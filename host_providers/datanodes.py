"""DataNodes (datanodes.to): a browser host with a session transfer.

The host-specific page flow lives here and runs through the injected browser
session seam (``BrowserSession`` in ``browser_adapter``). Browser lifecycle,
the asyncio loop, locking, navigation-origin checks, sync/async bridging,
cleanup and cookie scoping stay in ``cf_turnstile`` and the adapter.
"""
import asyncio
import json
import logging

from .browser_adapter import resolve_with_browser
from .types import ResolutionKind, TransferMode

logger = logging.getLogger(__name__)


#   step 1  "Continue to Download" (#method_free, enabled after a short
#           "Preparing File" animation) -> form POST op=download1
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
        const btns = Array.from(document.querySelectorAll('button, input[type="submit"]'));
        for (const b of btns) {
            // First line only: the buttons carry a subtitle ("Standard speed").
            const txt = (b.innerText || b.value || '').trim().split('\\n')[0].trim();
            if (!/^(Continue to Download|Free Download|Start Download)/i.test(txt)) continue;
            // Disabled while "Preparing File" runs; give a click 5 s to take effect.
            if (b.disabled || !b.offsetParent || Date.now() - (+b.dataset.dnClicked || 0) < 5000) {
                return {waiting: txt, hasCaptcha};
            }
            b.dataset.dnClicked = Date.now();
            b.scrollIntoView({behavior: 'instant', block: 'center'});
            b.click();
            return {clicked: txt, hasCaptcha};
        }
        return {hasCaptcha};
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

    await session.listen_response_urls(on_response_url)

    logger.info("DataNodes: working through download steps...")
    # Turnstile gets reveal_after seconds to pass on its own, then the window
    # is shown and the user gets USER_SOLVE_TIME more to complete it.
    reveal_after = max(10, session.token_timeout)
    captcha_timeout = reveal_after + session.user_solve_time
    # Step 1 animation (~10 s) + Turnstile + countdown (~10 s) + POST;
    # extended below if the user is asked to solve the check.
    deadline = (
        asyncio.get_running_loop().time()
        + max(30, session.token_timeout + 15) + 45)
    captcha_since = None
    state = {}
    while not direct_url:
        if session.stop_requested:
            raise RuntimeError(
                "Solver stopped while waiting for DataNodes download link.")
        now = asyncio.get_running_loop().time()
        if now > deadline:
            break
        await asyncio.sleep(1)
        try:
            state = json.loads(await session.evaluate(_DATANODES_STEP_JS)) or {}
        except Exception:
            # Mid-navigation (step 1 submits a form); try again next tick.
            continue

        if state.get("url"):
            direct_url = state["url"]
            logger.info("DataNodes: captured direct URL from page state")
            break
        if state.get("clicked"):
            logger.info("DataNodes: clicked '%s'", state["clicked"])

        # Turnstile showing with no download button yet means it hasn't passed.
        if state.get("hasCaptcha") and not (
                state.get("clicked") or state.get("waiting")):
            captcha_since = captcha_since or now
            if now - captcha_since > reveal_after and not session.revealed:
                await session.reveal()
                deadline += session.user_solve_time
            if now - captcha_since > captcha_timeout:
                raise RuntimeError(
                    f"DataNodes Turnstile was not completed after "
                    f"{int(captcha_timeout)} seconds. Your IP may be flagged, or the "
                    "check in the browser window wasn't completed.")
        else:
            captcha_since = None
            await session.hide()  # passed (no-op if it was never shown)

    if not direct_url:
        raise RuntimeError(
            "DataNodes did not produce a direct download link "
            f"(last step seen: {state.get('clicked') or state.get('waiting') or 'no download button'}). "
            "The page layout may have changed.")

    return direct_url


class DataNodesProvider:
    __slots__ = ()
    name = "datanodes"
    domains = ("datanodes.to",)
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.SESSION

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=resolve_datanodes, expected_domains=self.domains)


DATANODES = DataNodesProvider()
