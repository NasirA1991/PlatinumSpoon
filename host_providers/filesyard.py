"""FilesYard (filesyard.com): timer and optional Turnstile download page.

The page shows a countdown before its Download button is enabled.  Clicking
the button posts a small JSON request to ``/downloading``; the reply carries
a short-lived signed CDN URL.  The provider performs the same request from
the page context, waits for an optional Turnstile token and uses the solver
browser when the page asks for one.  The signed URL needs no cookies and
supports range requests, so the transfer mode is DIRECT.
"""
import asyncio
from functools import partial
import json
import logging
import time
import urllib.parse

from .browser_adapter import resolve_with_browser
from .types import (FileUnavailable, ProviderTimeout, ResolutionKind,
                    TransferMode, TransientProviderError)

logger = logging.getLogger(__name__)

_MAX_COUNTDOWN = 300.0
_PAGE_STATE_JS = """
JSON.stringify((() => {
  const button = document.querySelector('button.download-button[data-file-id]');
  const id = button ? button.getAttribute('data-file-id') : null;
  const byFile = window.countdownByFile || {};
  let countdown = window.countdownSeconds;
  if (id !== null && Object.prototype.hasOwnProperty.call(byFile, String(id))) {
    countdown = byFile[String(id)];
  }
  countdown = Number(countdown);
  return {
    fileId: id,
    statId: button ? button.getAttribute('data-stat-id') : null,
    fileLink: button ? button.getAttribute('data-file-link') : null,
    countdown: Number.isFinite(countdown) && countdown > 0 ? countdown : 0,
    captchaRequired: window.captchaRequired === true,
    captchaReady: !!(window.captchaToken ||
      (document.querySelector('[name="cf-turnstile-response"]') || {}).value),
    text: (document.body ? document.body.innerText : '').slice(0, 1000)
  };
})())
"""
_CAPTCHA_STATE_JS = """
JSON.stringify({
  token: window.captchaToken ||
    (document.querySelector('[name="cf-turnstile-response"]') || {}).value || ''
})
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


def _download_js(file_id, stat_id, file_link):
    return f"""
(async () => {{
  try {{
    const body = {{
      u_id: {json.dumps(file_id)},
      s_id: {json.dumps(stat_id)},
      file_link: {json.dumps(file_link)}
    }};
    if (window.captchaRequired) {{
      const token = window.captchaToken ||
        (document.querySelector('[name="cf-turnstile-response"]') || {{}}).value || '';
      if (!token) return JSON.stringify({{status: 0, error: 'captcha-required'}});
      body['cf-turnstile-response'] = token;
    }}
    const response = await fetch('/downloading', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json', 'Accept': 'application/json'}},
      body: JSON.stringify(body)
    }});
    let data = {{}};
    try {{ data = await response.json(); }} catch (error) {{}}
    return JSON.stringify({{status: response.status, data: data}});
  }} catch (error) {{
    return JSON.stringify({{status: 0, error: 'request-failed'}});
  }}
}})()
"""


def _valid_http_url(url):
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        parsed = None
    if parsed is None or parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise TransientProviderError("FilesYard returned an invalid download address.")
    return url


async def _sleep_cancellable(check_stopped, seconds):
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        check_stopped()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(min(0.5, remaining))


async def _wait_for_captcha(session, state, check_stopped):
    """Wait for the page's Turnstile callback; reveal the window if needed."""
    if not state.get("captchaRequired") or state.get("captchaReady"):
        return
    revealed = False
    attempts = max(1, int(getattr(session, "max_attempts", 1) or 1))
    try:
        for attempt in range(attempts):
            check_stopped()
            last = attempt == attempts - 1
            wait = session.token_timeout
            if last:
                await session.reveal()
                revealed = True
                wait += session.user_solve_time
            deadline = time.monotonic() + wait
            while True:
                check_stopped()
                poll = _json_object(
                    await session.evaluate(_CAPTCHA_STATE_JS, timeout=5))
                if poll.get("token"):
                    return
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(
                    min(0.5, max(0.0, deadline - time.monotonic())))
    finally:
        if revealed:
            try:
                await session.hide()
            except Exception:
                pass
    raise ProviderTimeout(
        "FilesYard's Turnstile check was not completed in time. Try again, "
        "or complete the check in the browser window.")


async def resolve_filesyard(session, link, *, check_cancelled):
    """Resolve one FilesYard file page through its download request."""
    def check_stopped():
        # The shared solver's shutdown flag does not reflect a single task's
        # pause, cancellation or scheduled cutoff.
        check_cancelled()
        if session.stop_requested:
            raise RuntimeError("Solver stopped while waiting for FilesYard.")

    check_stopped()
    await session.open(link)
    check_stopped()
    state = _json_object(await session.evaluate(_PAGE_STATE_JS, timeout=10))
    file_id = state.get("fileId")
    stat_id = state.get("statId")
    file_link = state.get("fileLink")
    if not all(isinstance(value, str) and value
               for value in (file_id, stat_id, file_link)):
        text = state.get("text") if isinstance(state.get("text"), str) else ""
        folded = text.casefold()
        if any(marker in folded for marker in
               ("not found", "no longer", "removed", "unavailable")):
            raise FileUnavailable("This FilesYard file is no longer available.")
        raise TransientProviderError(
            "FilesYard did not show a download button. The page may have "
            "changed or the file may be unavailable.")

    countdown = state.get("countdown")
    try:
        countdown = float(countdown)
    except (TypeError, ValueError):
        countdown = 0.0
    await _sleep_cancellable(
        check_stopped, max(0.0, min(countdown, _MAX_COUNTDOWN)) + 1.0)
    await _wait_for_captcha(session, state, check_stopped)

    check_stopped()
    result = _json_object(await session.evaluate(
        _download_js(file_id, stat_id, file_link),
        await_promise=True, timeout=40))
    status = result.get("status")
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    direct = data.get("download_url")
    if status == 200 and isinstance(direct, str) and direct:
        return _valid_http_url(direct)

    error = result.get("error") or data.get("error")
    if error == "captcha-required":
        raise ProviderTimeout(
            "FilesYard's browser check was not completed in time.")
    if error == "captcha_failed":
        raise ProviderTimeout("FilesYard rejected the browser check. Try again.")
    if error == "page-used" or status == 409:
        raise TransientProviderError(
            "FilesYard already issued this page's download link. Try again "
            "to start a fresh browser check.")
    if status == 429:
        raise TransientProviderError(
            "FilesYard is rate-limiting downloads. Try again later.")
    if status == 404:
        raise FileUnavailable("This FilesYard file is no longer available.")
    if status == 0:
        raise TransientProviderError(
            "FilesYard could not be reached from the browser. Try again.")
    raise TransientProviderError(
        "FilesYard did not return a download link. Try again.")


class FilesYardProvider:
    __slots__ = ()
    name = "filesyard"
    domains = ("filesyard.com",)
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        return resolve_with_browser(
            url, context, self.transfer_mode,
            flow=partial(resolve_filesyard, check_cancelled=context.check_cancelled),
            expected_domains=self.domains)


FILESYARD = FilesYardProvider()
