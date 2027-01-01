"""Read supported links from a user-supplied, browser-rendered paste."""
import asyncio
import json
import re
import urllib.parse

import linkfiles

_HOST = "paste.fitgirl-repacks.site"
_ORIGIN = "https://" + _HOST


class PasteScanError(Exception):
    """Safe to display. Never include the paste ID, key, content or browser errors."""


# Read only the paste body. Exclude the site's navigation, comments and other UI.
# Let the site's own browser client display the paste using the supplied link.
_READ_BODY = r"""
(() => {
    if (location.href === 'about:blank') return '';
    if (location.origin !== ORIGIN || location.pathname !== '/' ||
        location.search !== QUERY) return 'redirect';
    const visible = node => node && node.getClientRects().length > 0;
    if (visible(document.querySelector('#passwordmodal'))) return 'password';
    if (visible(document.querySelector('#errormessage'))) return 'error';
    const body = [...document.querySelectorAll('#plaintext, #prettyprint')]
        .find(node => visible(node) && node.innerText.trim());
    if (!body) return '';
    const content = body.cloneNode(true);
    for (const anchor of content.querySelectorAll('a[href]')) {
        const href = anchor.getAttribute('href');
        if (/^https?:\/\//i.test(href)) anchor.replaceWith(' ' + href + ' ');
    }
    for (const br of content.querySelectorAll('br')) br.replaceWith('\n');
    for (const block of content.querySelectorAll('li, p, div, tr')) block.append('\n');
    return JSON.stringify(content.textContent);
})()
"""


def is_paste_url(text):
    try:
        return (len(text.split()) == 1 and urllib.parse.urlsplit(text).hostname == _HOST)
    except ValueError:
        return False


def scan_paste(url, browser, interrupted):
    """Return None for ordinary pages so their static scanner stays unchanged."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        raise PasteScanError("Invalid page address.") from None
    if parsed.hostname != _HOST:
        return None
    if (parsed.scheme != "https" or parsed.netloc.lower() not in (_HOST, _HOST + ":443")
            or parsed.path not in ("", "/") or not re.fullmatch(r"[0-9a-fA-F]{16}", parsed.query)
            or not parsed.fragment or any(c.isspace() or ord(c) < 32 for c in url)):
        raise PasteScanError("Use the complete HTTPS paste link, including everything after #.")
    script = _READ_BODY.replace("ORIGIN", json.dumps(_ORIGIN)).replace(
        "QUERY", json.dumps("?" + parsed.query))

    async def read(evaluate):
        while not interrupted():
            result = await evaluate(script)
            if result == "password":
                raise PasteScanError("This paste requires a password. Open it in your browser and paste the links manually.")
            if result in ("redirect", "error"):
                raise PasteScanError("The paste could not be opened. Check that the link is complete and still available.")
            if result:
                body = json.loads(result)
                if not isinstance(body, str) or len(body.encode()) > linkfiles.MAX_BYTES:
                    raise PasteScanError("The paste is too large or unreadable.")
                return linkfiles.extract_urls(body)
            await asyncio.sleep(0.25)
        return []

    try:
        return browser.read_isolated_page(url, read, interrupted)
    except PasteScanError:
        raise
    except Exception:
        raise PasteScanError("Could not read the paste. Check that Chromium is available, "
                             "or open the paste in your browser and copy its links.") from None
