"""Offline checks for the Gofile, FileDitch, FilesYard and Yandex providers."""
import base64
import json
import os
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name

from downloader import cli_provider
import host_providers as hp
import providers
from host_providers import (FileUnavailable, OperationCancelled, ProviderError,
                            ProviderTimeout, ResolutionKind, TransferMode,
                            WorkerContext, default_registry)
from host_providers import fileditch, gofile, yandex
from host_providers.browser_adapter import UnexpectedNavigationOrigin
from test_provider_behavior_browser import (
    ControlledClock, FlowRunnerService, ScriptedPage, resolve_via_provider,
)


GF_LINK = "https://gofile.io/d/demoGofile"
FD_LINK = ("https://fileditchfiles.st/fixture/demoFile/"
           "sample.rar")
FY_LINK = "https://filesyard.com/f/demoFilesyard"
YD_LINK = "https://disk.yandex.ru/d/demoYandex"


# ---------------------------------------------------------------------------
# registry and queue labels
# ---------------------------------------------------------------------------

def test_new_hosts_are_registered_with_expected_kinds_and_labels():
    registry = default_registry()
    expected = {
        GF_LINK: ("gofile", ResolutionKind.BROWSER, TransferMode.SESSION),
        FD_LINK: ("fileditch", ResolutionKind.BROWSER, TransferMode.DIRECT),
        FY_LINK: ("filesyard", ResolutionKind.BROWSER, TransferMode.DIRECT),
        YD_LINK: ("yandex", ResolutionKind.DIRECT, TransferMode.DIRECT),
    }
    for link, (name, kind, mode) in expected.items():
        provider = registry.lookup(link)
        assert provider.name == name, (link, provider.name)
        assert provider.resolution_kind is kind, (link, provider.resolution_kind)
        assert provider.transfer_mode is mode, (link, provider.transfer_mode)
        assert registry.supports(link) is True, link
    assert providers.source_label(GF_LINK) == "Gofile"
    assert providers.source_label(FD_LINK) == "FileDitch"
    assert providers.source_label(FY_LINK) == "FilesYard"
    assert providers.source_label(YD_LINK) == "Yandex Disk"
    # A short link from FileDitch's share page is routed too.
    assert registry.lookup("https://itsfileditchfiles.st/x/y/file.rar").name == "fileditch"


# ---------------------------------------------------------------------------
# Gofile
# ---------------------------------------------------------------------------

def _gofile_wrapper(payload):
    return json.dumps({"status": 200, "body": json.dumps(payload)})


def _gofile_page(payload):
    page = ScriptedPage([
        (".test(document.cookie", '{"token": true, "signer": true}'),
        ("api.gofile.io", _gofile_wrapper(payload)),
    ], cookies={"accountToken": "synthetic-guest-token"})
    return page


def test_gofile_resolves_file_page_with_session_cookie_and_user_agent():
    direct = "https://cold8.gofile.io/download/web/abc/sample.rar"
    payload = {"status": "ok", "data": {
        "type": "file", "canAccess": True, "link": direct,
        "name": "sample.rar", "size": 1024}}
    page = _gofile_page(payload)
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(GF_LINK, service)
    assert link.url == direct
    assert link.mode is TransferMode.SESSION
    assert dict(link.cookies) == {"accountToken": "synthetic-guest-token"}
    assert link.user_agent == "syntheticUA/1.0"
    assert service.last_session.calls[0] == ("open", GF_LINK)
    scripts = [call[1] for call in service.last_session.calls
               if call[0] == "evaluate"]
    assert any("X-Website-Token" in script for script in scripts)
    assert any("generateWT" in script for script in scripts)


def test_gofile_resolves_a_single_file_folder_and_rejects_multiple_items():
    child = {
        "type": "file", "canAccess": True,
        "name": "sample.rar",
        "link": "https://cold8.gofile.io/download/web/abc/sample.rar",
    }
    folder = {"status": "ok", "data": {
        "type": "folder", "canAccess": True, "childrenCount": 1,
        "children": {"abc": child}}}
    page = _gofile_page(folder)
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(GF_LINK, service)
    assert link.url == child["link"]
    assert link.mode is TransferMode.SESSION

    two = {"status": "ok", "data": {
        "type": "folder", "canAccess": True, "childrenCount": 2,
        "children": {"a": child, "b": dict(child, name="other.rar")}}}
    try:
        gofile.parse_gofile_result({"status": 200, "body": json.dumps(two)})
    except ProviderError as error:
        assert "more than one item" in str(error)
    else:
        raise AssertionError("multi-file Gofile folder was accepted")


def test_gofile_maps_api_gates_and_errors_without_leaking_details():
    private = {"status": "ok", "data": {
        "type": "folder", "canAccess": False, "password": True,
        "childrenCount": 0, "children": {}}}
    try:
        gofile.parse_gofile_result({"status": 200, "body": json.dumps(private)})
    except FileUnavailable as error:
        assert "private or password-protected" in str(error)
    else:
        raise AssertionError("private Gofile folder was accepted")
    try:
        gofile.parse_gofile_result({
            "status": 404,
            "body": json.dumps({"status": "error-notFound", "data": {}})})
    except FileUnavailable as error:
        assert "unavailable" in str(error)
    else:
        raise AssertionError("missing Gofile file was accepted")
    try:
        gofile.parse_gofile_result({"status": 0, "error": "request-failed"})
    except hp.TransientProviderError:
        pass
    else:
        raise AssertionError("failed Gofile page request was accepted")
    try:
        gofile.extract_content_code("https://gofile.io/not-a-file-page")
    except hp.UnsupportedLink:
        pass
    else:
        raise AssertionError("non-file Gofile URL was accepted")


# ---------------------------------------------------------------------------
# FileDitch
# ---------------------------------------------------------------------------

def _signed_fileditch_url(page_url, *, expires_in=3600, path=None,
                          host="download.example"):
    token_path = path if path is not None else "25400" + urllib.parse.urlsplit(page_url).path
    payload = f"{int(time.time()) + expires_in}:synthetic-signature:{token_path}"
    token = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    return f"https://{host}/{token}"


def test_fileditch_extracts_only_matching_unexpired_signed_links():
    signed = _signed_fileditch_url(FD_LINK)
    escaped = signed.replace("/", "\\/")
    page_html = f'<a href="{signed}">Download</a><script>var u="{escaped}"</script>'
    assert fileditch.extract_signed_url(page_html, FD_LINK) == signed

    # A token for another file and an expired token are both rejected.
    other = _signed_fileditch_url(
        FD_LINK, path="/25400/fixture/otherid/other-file.rar")
    expired = _signed_fileditch_url(FD_LINK, expires_in=-10)
    assert fileditch.extract_signed_url(
        f'<a href="{other}">{other}</a>', FD_LINK) is None
    assert fileditch.extract_signed_url(
        f'<a href="{expired}">{expired}</a>', FD_LINK) is None


def test_fileditch_retries_with_redirect_origin_referrer_and_returns_link():
    signed = _signed_fileditch_url(FD_LINK)
    state = {
        "href": FD_LINK,
        "text": "FILE DITCH sample.rar 1 MB Download",
        "html": f'<a class="btn btn-main" href="{signed}">Download</a>',
    }
    page = ScriptedPage([("outerHTML", json.dumps(state))])
    page.open_errors.append(UnexpectedNavigationOrigin("https://referrer.example"))
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(FD_LINK, service)
    assert link.url == signed
    assert link.mode is TransferMode.DIRECT
    assert dict(link.cookies) == {}
    assert link.user_agent is None
    calls = service.last_session.calls
    assert ("open", FD_LINK) in calls
    assert ("navigate", FD_LINK, "https://referrer.example", True) in calls


class _FileDitchClickPage:
    """Page whose Download anchor fills its href only after the click handler."""

    def __init__(self, signed):
        self.signed = signed
        self.open_errors = []
        self.clicked = False
        self.evaluate_calls = []

    def evaluate(self, script, **kwargs):
        self.evaluate_calls.append(script)
        if "navigator.userAgent" in script:
            return '"syntheticUA/1.0"'
        if "button.click()" in script:
            self.clicked = True
            return '{"clicked": true}'
        if "outerHTML" in script:
            anchor = ('<a class="btn btn-main" href="%s">Download</a>' % self.signed
                      if self.clicked else '<a class="btn btn-main">Download</a>')
            return json.dumps({
                "href": FD_LINK,
                "text": "FILE DITCH sample.rar Download",
                "html": f"<html><body>{anchor}</body></html>",
            })
        return "null"

    def cookies_for(self, destination_url):
        return {}


def test_fileditch_clicks_its_download_button_when_href_is_missing():
    signed = _signed_fileditch_url(FD_LINK)
    page = _FileDitchClickPage(signed)
    service = FlowRunnerService(page)
    with ControlledClock().install():
        link = resolve_via_provider(FD_LINK, service)
    assert link.url == signed
    assert link.mode is TransferMode.DIRECT
    assert page.clicked is True
    assert any("button.click()" in script for script in page.evaluate_calls)


def test_fileditch_reports_unreachable_file_pages():
    state = {"href": FD_LINK, "text": "File unreachable", "html": ""}
    page = ScriptedPage([("outerHTML", json.dumps(state))])
    service = FlowRunnerService(page)
    with ControlledClock().install():
        try:
            resolve_via_provider(FD_LINK, service)
        except FileUnavailable as error:
            assert "unavailable" in str(error)
        else:
            raise AssertionError("unreachable FileDitch page was accepted")


# ---------------------------------------------------------------------------
# FilesYard
# ---------------------------------------------------------------------------

def test_filesyard_waits_out_countdown_then_returns_signed_url():
    state = {
        "fileId": "101", "statId": "202", "fileLink": "demoFilesyard",
        "countdown": 5, "captchaRequired": False, "captchaReady": False,
        "text": "Preparing download 5s",
    }
    response = {"status": 200, "data": {
        "success": True, "download_url": "https://dl.filesyard.com/d/synthetic"}}
    page = ScriptedPage([
        ("countdownByFile", json.dumps(state)),
        ("/downloading", json.dumps(response)),
    ])
    service = FlowRunnerService(page)
    clock = ControlledClock()
    with clock.install():
        link = resolve_via_provider(FY_LINK, service)
    assert link.url == "https://dl.filesyard.com/d/synthetic"
    assert link.mode is TransferMode.DIRECT
    assert dict(link.cookies) == {}
    assert link.user_agent is None
    assert abs(sum(clock.sleeps) - 6.0) < 0.01, clock.sleeps
    download_scripts = [call[1] for call in service.last_session.calls
                        if call[0] == "evaluate" and "/downloading" in call[1]]
    assert download_scripts and "101" in download_scripts[-1]
    assert "cf-turnstile-response" in download_scripts[-1]


def test_filesyard_turnstile_timeout_reveals_and_hides_window():
    state = {
        "fileId": "101", "statId": "202", "fileLink": "demoFilesyard",
        "countdown": 0, "captchaRequired": True, "captchaReady": False,
        "text": "Verifying",
    }
    page = ScriptedPage([
        ("countdownByFile", json.dumps(state)),
        ("token: window.captchaToken", '{"token": ""}'),
    ])
    service = FlowRunnerService(
        page, token_timeout=1, max_attempts=1, user_solve_time=0)
    with ControlledClock().install():
        try:
            resolve_via_provider(FY_LINK, service)
        except ProviderTimeout as error:
            assert "Turnstile check was not completed" in str(error)
        else:
            raise AssertionError("FilesYard Turnstile timeout was accepted")
    calls = service.last_session.calls
    assert ("reveal",) in calls and ("hide",) in calls
    assert service.notifications == [True, False]


# ---------------------------------------------------------------------------
# Yandex Disk
# ---------------------------------------------------------------------------

class _YandexFixture(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).requests.append(self.path)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        public_key = (query.get("public_key") or [""])[0]
        if public_key.endswith("/good"):
            status = 200
            body = {"method": "GET",
                    "href": "https://downloader.disk.yandex.test/zip/signed"}
        else:
            status = 404
            body = {"error": "NotFoundError", "description": "Not Found"}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_yandex_uses_public_api_for_files_and_folders_and_maps_errors():
    _YandexFixture.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _YandexFixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    api = f"http://127.0.0.1:{server.server_address[1]}/download"
    try:
        with patch.object(yandex, "_API_BASE", api):
            good = "https://disk.yandex.ru/d/good"
            resolved = hp.YANDEX.resolve(
                good, WorkerContext(should_cancel=lambda: False))
            assert resolved.url == "https://downloader.disk.yandex.test/zip/signed"
            assert resolved.mode is TransferMode.DIRECT
            assert not resolved.cookies and resolved.user_agent is None
            assert "public_key=" in _YandexFixture.requests[-1]
            # The full public page URL is sent to the API, encoded safely.
            query = urllib.parse.parse_qs(
                urllib.parse.urlsplit(_YandexFixture.requests[-1]).query)
            assert query["public_key"] == [good]

            missing = "https://disk.yandex.ru/d/missing"
            try:
                hp.YANDEX.resolve(
                    missing, WorkerContext(should_cancel=lambda: False))
            except FileUnavailable as error:
                assert "not found" in str(error)
            else:
                raise AssertionError("missing Yandex link was accepted")

            before = len(_YandexFixture.requests)
            try:
                hp.YANDEX.resolve(
                    good, WorkerContext(should_cancel=lambda: True))
            except OperationCancelled:
                pass
            else:
                raise AssertionError("cancelled Yandex resolution continued")
            assert len(_YandexFixture.requests) == before
    finally:
        server.shutdown()
        server.server_close()


def test_cli_keeps_original_host_boundary():
    for domain in ("fuckingfast.co", "datanodes.to", "bzzhr.to"):
        assert cli_provider(f"https://{domain}/demo").cli_enabled
    for link in (GF_LINK, FD_LINK, FY_LINK, YD_LINK):
        try:
            cli_provider(link)
        except hp.UnsupportedLink:
            pass
        else:
            raise AssertionError("desktop-only provider entered the CLI")


def test_gofile_storage_urls_stay_direct():
    registry = default_registry()
    context = WorkerContext(should_cancel=lambda: False)
    for host in ("gofile.io", "storage.gofile.io"):
        link = f"https://{host}/download/web/demo/sample%20file.zip?test=1#sample.zip"
        provider = registry.lookup(link)
        assert provider is registry.direct
        assert not providers.needs_resolution(link)
        result = provider.resolve(link, context)
        assert result.mode is TransferMode.DIRECT and result.url == link
        assert not result.cookies and result.user_agent is None
    for link in (GF_LINK, GF_LINK + "?path=/download/web/demo/file.zip",
                 "https://gofile.io/download/web/demo/"):
        assert registry.lookup(link) is hp.GOFILE


def test_filesyard_task_cancellation_stops_countdown_and_captcha():
    for countdown, captcha, stop_after in ((180, False, 1), (0, True, 2)):
        state = {"fileId": "101", "statId": "202", "fileLink": "demoFilesyard",
                 "countdown": countdown, "captchaRequired": captcha}
        page = ScriptedPage([("countdownByFile", json.dumps(state)),
                             ("token: window.captchaToken", '{"token": ""}')])
        service = FlowRunnerService(page, user_solve_time=90)
        with ControlledClock().install() as clock:
            cutoff = clock.now + stop_after
            context = WorkerContext(should_cancel=lambda: clock.now >= cutoff,
                                    browser=service)
            try:
                hp.FILESYARD.resolve(FY_LINK, context)
            except OperationCancelled:
                pass
            else:
                raise AssertionError("expected task cancellation")
            assert cutoff <= clock.now <= cutoff + 0.5
        assert not any("/downloading" in script for script in page.evaluate_calls)
        assert service.notifications == ([True, False] if captcha else [])


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print("ok ", test.__name__)
    print(f"\n{len(tests)} passed")
