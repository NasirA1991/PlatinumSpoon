"""App-level behavior checks around the real consumer code (design rev 2).

Run: python test_provider_behavior_app.py

These checks exercise the real application code paths — the migrated
``window.download_worker``, ``downloader.DownloadManager.run`` (CLI) and the
scanner — using fake browser services, local HTTP fixtures, a disposable
home and the offscreen Qt platform. curl_cffi is real: cookie isolation is
reproduced with actual network hops between two local servers, and the
desktop/CLI redirect paths share the same origin-scoping rules.

No live hosts, no credentials, no display, no new dependencies. Every URL,
cookie and token in here is synthetic.

Checks that depend on the migrated registry APIs (the recording registry,
the CLI eligibility gate) fail on the pre-migration standalone base; they
are reported separately and never skipped. ``provider_flow_api`` fakes are
DeepSeek's probe to own; the fakes here use the legacy ``get_direct_link``
interface, which the adapter supports for exactly that kind of service.
"""
import contextlib
import io
import json
import os
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name

import platinumspoon as app
import downloader
import transfer

from host_providers import default_registry

qt = app.QApplication.instance() or app.QApplication([])

# One baseline timeout shape, exactly as cf_turnstile.py raises it at
# line 710 (representative interpolation).
DATA_NODES_TIMEOUT = (
    "DataNodes Turnstile was not completed after 100 seconds. Your IP may "
    "be flagged, or the check in the browser window wasn't completed.")
SYNTHETIC_SECRET = "SYNTHETIC-SIGNED-URL-PRIVATE"
SYNTHETIC_SIGNED_URL = f"https://files.example/f.bin?sig={SYNTHETIC_SECRET}"


def window():
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    return win


class RecordingRegistry:
    """Registry double wrapping the real one: every lookup is recorded, so
    a test fails the moment host resolution runs where it must not."""

    def __init__(self, inner=None):
        self._inner = inner or default_registry()
        self.lookups = []

    def lookup(self, url):
        self.lookups.append(url)
        return self._inner.lookup(url)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class ScriptedSolver:
    """Fake browser service keyed by link (concurrency-safe for the CLI's
    thread pool). Records every attribute touched besides get_direct_link
    and the app-owned stop() lifecycle call — host code may use nothing else."""

    def __init__(self, script=None):
        self.script = dict(script or {})
        self.calls = []
        self.foreign = []
        self.stopped = 0

    def get_direct_link(self, link, notify=None):
        self.calls.append(link)
        item = self.script[link]
        if isinstance(item, Exception):
            raise item
        return item

    def stop(self):
        self.stopped += 1

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        self.foreign.append(name)
        raise AttributeError(name)


@contextlib.contextmanager
def captured_output():
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        yield out, err


class RecordingServer:
    """Local HTTP fixture recording each request's path and Cookie header,
    answering from a scriptable route table. HEAD mirrors GET (no body)."""

    def __init__(self):
        self.requests = []          # (path, cookie header) in arrival order
        self.routes = {}
        self.reject_ranges = False
        self.ranges = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, send_body):
                fixture.requests.append(
                    (self.path, self.headers.get("Cookie", "")))
                fixture.ranges.append(self.headers.get("Range"))
                if fixture.reject_ranges and self.headers.get("Range"):
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                for prefix, (status, headers, body) in fixture.routes.items():
                    if self.path.startswith(prefix):
                        self.send_response(status)
                        for key, value in headers.items():
                            self.send_header(key, value)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        if send_body:
                            self.wfile.write(body)
                        return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                self._answer(True)

            def do_HEAD(self):
                self._answer(False)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    @property
    def port(self):
        return self.server.server_address[1]

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def route(self, prefix, status=200, headers=None, body=b""):
        self.routes[prefix] = (status, dict(headers or {}), body)
        return self

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def cookies(self):
        return [cookie for _, cookie in self.requests]

    def paths(self):
        return [path for path, _ in self.requests]


PAYLOAD = b"PLATINUMSPOON-SYNTHETIC-PAYLOAD" * 256


class PageFixture:
    """A synthetic web page server for the real scanner thread."""

    def __init__(self, body, status=200):
        self.requests = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fixture.requests.append(self.path)
                self.send_response(status)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/page.html"

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


PAGE = """
<html><body>
<p>Get it here:</p>
<a href="https://fuckingfast.co/abc123#Game_--_example.rar">mirror one</a>
<a href="https://filekeeper.net/16moao3mygr6/Game.part01.rar">mirror two</a>
<a href="https://datanodes.to/xyz">no extension, still a host page</a>
<a href="https://cdn.danodes.to/x.rar">subdomain host link</a>
<a href="https://evil.com/datanodes.to/file.rar">misleading but .rar</a>
<a href="https://evil.com/?next=https://datanodes.to/x">misleading, no extension</a>
<a href="https://example.com/about.html">an ordinary page link</a>
<a href="https://cdn.example.net/notes.txt">a plain text file</a>
<a href="javascript:void(0)">not a link</a>
</body></html>
""".replace("danodes", "datanodes")


def test_scanner_recognizes_hosts_and_filters_ordinary_pages():
    fixture = PageFixture(PAGE.encode()).start()
    found, failed = [], []
    try:
        scraper = app.WebpageLinkScraperThread(fixture.url)
        scraper.links_found.connect(found.extend)
        scraper.scrape_failed.connect(failed.append)
        scraper.run()          # synchronous: the thread body, no event loop
    finally:
        fixture.stop()
    assert failed == [], failed
    assert sorted(found) == sorted([
        "https://fuckingfast.co/abc123#Game_--_example.rar",
        "https://filekeeper.net/16moao3mygr6/Game.part01.rar",
        "https://datanodes.to/xyz",
        "https://cdn.datanodes.to/x.rar",
        "https://evil.com/datanodes.to/file.rar",   # extension fallback only
    ]), found
    # The misleading link with no archive extension is not a candidate, an
    # ordinary page link never becomes one, and malformed input cannot crash.
    assert "https://evil.com/?next=https://datanodes.to/x" not in found
    assert "https://example.com/about.html" not in found
    assert "https://cdn.example.net/notes.txt" not in found
    assert "javascript:void(0)" not in found


def test_scanner_reports_server_errors():
    fixture = PageFixture(b"gone", status=500).start()
    found, failed = [], []
    try:
        scraper = app.WebpageLinkScraperThread(fixture.url)
        scraper.links_found.connect(found.extend)
        scraper.scrape_failed.connect(failed.append)
        scraper.run()
    finally:
        fixture.stop()
    assert found == []
    assert len(failed) == 1 and "500" in failed[0], failed


class FileFixture:
    """A plain direct-download server (no Range support, like many plain
    hosts): any GET answers the full payload."""

    def __init__(self, payload):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/PlatinumSpoon-update.zip"

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def test_update_task_bypasses_resolution_and_session_state():
    payload = b"PLATINUMSPOON-SYNTHETIC-UPDATE" * 64
    fixture = FileFixture(payload).start()
    win = window()
    try:
        # Fail-on-lookup registry injected on the real window: any host
        # resolution for an update task records itself and fails the test.
        recording = RecordingRegistry()
        win.registry = recording
        update = app.DownloadTask(fixture.url, _home.name, "Update Folder")
        update.is_update = True
        win.download_worker(update)
        assert recording.lookups == [], recording.lookups
        assert update.status == "Completed", update.error_message
        assert Path(update.filepath).read_bytes() == payload
        assert update._dl_url is None          # never set for updates
        # Positive control: a normal task of the same shape goes through the
        # registry exactly once, and its resolved link is recorded.
        normal = app.DownloadTask(fixture.url, _home.name, "Normal Folder")
        win.download_worker(normal)
        assert recording.lookups == [fixture.url], recording.lookups
        assert normal.status == "Completed", normal.error_message
        assert normal._dl_url == fixture.url
    finally:
        fixture.stop()


def test_task_serialization_unchanged_and_session_free():
    # The exact v1.7.2 serialized shape — no new keys, no session data.
    baseline_keys = {"uid", "output_id", "segmented", "added_at", "link",
                     "base_save_dir", "folder_name", "status", "error_message",
                     "downloaded_bytes", "total_bytes", "progress", "is_update",
                     "update_version", "install_handled", "filename"}
    task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "Batch")
    task._dl_url = SYNTHETIC_SIGNED_URL
    task._dl_cookies = {"cf": "synthetic"}
    task._dl_user_agent = "synthetic-UA"
    data = task.to_dict()
    assert set(data) == baseline_keys, set(data) ^ baseline_keys
    assert SYNTHETIC_SECRET not in json.dumps(data)
    # Roundtrip: every field survives, and JSON stays in the loop.
    restored = app.DownloadTask.from_dict(json.loads(json.dumps(data)))
    assert restored.uid == task.uid
    assert restored.link == task.link and restored.filename == task.filename
    assert restored.base_save_dir == task.base_save_dir
    assert restored.folder_name == task.folder_name
    assert restored.status == task.status
    assert restored.downloaded_bytes == task.downloaded_bytes
    assert restored.total_bytes == task.total_bytes
    assert restored.progress == task.progress
    assert restored.error_message == task.error_message
    assert restored.is_update == task.is_update
    assert restored.segmented == task.segmented
    # Session data never survives a restart: fresh tasks start clean.
    assert getattr(restored, "_dl_url", None) is None
    # An active task is not auto-restarted on restore (existing behavior).
    task.status = "Downloading"
    paused = app.DownloadTask.from_dict(task.to_dict())
    assert paused.status == "Paused" and paused.pause_flag
    # An update task serializes its flag and version for install-on-next-open.
    task.status = "Completed"
    task.is_update = True
    task.update_version = "v9.9.9"
    data = task.to_dict()
    assert data["is_update"] is True and data["update_version"] == "v9.9.9"
    restored = app.DownloadTask.from_dict(data)
    assert restored.is_update and restored.update_version == "v9.9.9"


# ---------------------------------------------------------------------------
# real worker integration: statuses, counters, cancellation, transfers
# ---------------------------------------------------------------------------

def test_worker_timeout_never_retries_and_keeps_counter():
    win = window()
    win.settings["auto_retry_errors"] = True
    win.turnstile_solver = ScriptedSolver({
        "https://datanodes.to/xyz": RuntimeError(DATA_NODES_TIMEOUT)})
    task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "Host A")
    win.download_worker(task)
    assert task.status == "CAPTCHA Timeout", task.status
    assert task.retry_count == 0, task.retry_count
    assert task._dl_url is None
    assert task.error_message == DATA_NODES_TIMEOUT
    # A manual restart repeats the outcome without escalating the counter.
    win.download_worker(task)
    assert task.status == "CAPTCHA Timeout" and task.retry_count == 0
    assert win.turnstile_solver.calls == ["https://datanodes.to/xyz"] * 2


def test_worker_transient_failures_retry_up_to_three():
    win = window()
    win.settings["auto_retry_errors"] = True
    win.turnstile_solver = ScriptedSolver({
        "https://fuckingfast.co/abc#Game.rar": RuntimeError("Target closed")})
    task = app.DownloadTask("https://fuckingfast.co/abc#Game.rar",
                            _home.name, "Host B")
    # The manager would re-run Pending tasks; three retries then a final Error.
    for attempt in range(1, 4):
        win.download_worker(task)
        assert task.status == "Pending", (attempt, task.status)
        assert task.retry_count == attempt, (attempt, task.retry_count)
        assert task._dl_url is None
    win.download_worker(task)                 # the 4th failure is final
    assert task.status == "Error" and task.retry_count == 3
    # With the optional retry setting off, the first failure is final.
    win.settings["auto_retry_errors"] = False
    task2 = app.DownloadTask("https://fuckingfast.co/abc#Game.rar",
                             _home.name, "Host C")
    win.download_worker(task2)
    assert task2.status == "Error" and task2.retry_count == 0
    assert task2.error_message == \
        "The browser could not resolve the download link."


def test_worker_cancellation_leaves_no_resolution_behind():
    win = window()
    solver = ScriptedSolver({
        "https://datanodes.to/xyz": {"direct_url": SYNTHETIC_SIGNED_URL,
                                    "cookies": {"cf": "1"}, "user_agent": "UA"}})
    win.turnstile_solver = solver
    for flag, status in (("cancel_flag", "Cancelled"), ("pause_flag", "Paused")):
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "Host D")
        # Session state from a previous attempt must not survive a stop.
        task._dl_url = SYNTHETIC_SIGNED_URL
        task._dl_cookies = {"stale": "1"}
        setattr(task, flag, True)
        task.status = status
        win.download_worker(task)
        assert solver.calls == [], solver.calls   # resolution never started
        assert task.status == status              # untouched by the worker
        assert task._dl_url is None and task._dl_cookies is None
    assert solver.stopped == 0                    # worker never tears the solver down


def test_resume_without_range_total_keeps_partial_and_retries_once():
    fixture = RecordingServer().start()
    fixture.route("/recover.bin", body=PAYLOAD)
    fixture.reject_ranges = True
    win = window()
    win.settings["max_connections"] = 1
    try:
        for method in (win._download_direct_file, win._download_session_file):
            with tempfile.TemporaryDirectory() as root:
                url = fixture.url("/recover.bin")
                task = app.DownloadTask(url, root)
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                original = Path(task.filepath)
                original.write_bytes(b"old")
                fixture.ranges.clear()
                method(task, url)
                assert task.status == "Completed", task.error_message
                assert original.read_bytes() == b"old"
                assert Path(task.filepath).read_bytes() == PAYLOAD
                assert [r for r in fixture.ranges if r] == ["bytes=3-"]
                assert fixture.ranges[-1] is None
    finally:
        fixture.stop()


def test_cli_416_keeps_original_and_restarts_without_range():
    fixture = RecordingServer().start()
    fixture.route("/retry", body=PAYLOAD)
    fixture.reject_ranges = True
    link = "https://datanodes.to/retry"
    script = {link: {"direct_url": fixture.url("/retry"), "cookies": {}, "user_agent": "UA"}}
    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            try:
                original = Path("retry")
                original.write_bytes(b"old")
                marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
                marker.write_text(json.dumps({"filename": original.name,
                                              "output_id": transfer.file_identity(original)}))
                with captured_output():
                    assert _cli_manager([link], script, root).run() == 0
                assert not marker.exists()
                assert original.read_bytes() == b"old"
                assert Path("retry (1)").read_bytes() == PAYLOAD
                assert fixture.ranges == ["bytes=3-", None]
            finally:
                os.chdir(cwd)
    finally:
        fixture.stop()


def test_segmented_416_keeps_checkpoint_and_restarts_sequentially():
    fixture = RecordingServer().start()
    fixture.route("/retry.bin", body=PAYLOAD)
    fixture.reject_ranges = True
    win = window()
    win.settings["max_connections"] = 1
    try:
        for reject_probe in (True, False):
            with tempfile.TemporaryDirectory() as root:
                task = app.DownloadTask(fixture.url("/retry.bin"), root)
                os.makedirs(task.save_dir)
                win._reserve(task)
                original = Path(task.filepath)
                original.write_bytes(b"x")
                task.segmented = True
                checkpoint = Path(app.segment_state_path(task.filepath))
                size = app.MIN_SEGMENT * 2
                checkpoint.write_text(json.dumps({"total": size, "segments": [[0, size, 1]]}))
                before = checkpoint.read_bytes()
                fixture.ranges.clear()
                if reject_probe:
                    win._download_direct_file(task)
                    assert checkpoint.read_bytes() == before
                else:
                    with patch.object(app, "probe_ranges", return_value=(size, True)):
                        win._download_direct_file(task)
                    assert json.loads(checkpoint.read_text())["segments"] == [[0, size, 1]]
                assert task.status == "Completed", task.error_message
                assert not task.segmented and original.read_bytes() == b"x"
                assert Path(task.filepath).read_bytes() == PAYLOAD
                assert len(fixture.ranges) == 2 and fixture.ranges[-1] is None
    finally:
        fixture.stop()


def test_script_endpoint_names_and_unowned_legacy_partials():
    fixture = RecordingServer().start()
    fixture.route("/download", headers={
        "Content-Disposition": 'attachment; filename="sample.bin"'}, body=PAYLOAD)
    win = window()
    win.settings["max_connections"] = 1
    try:
        for method in (win._download_direct_file, win._download_session_file):
            for suffix in (".php", ".do", ".action"):
                for legacy in (True, False):
                    with tempfile.TemporaryDirectory() as root:
                        task = app.DownloadTask(fixture.url("/download" + suffix), root)
                        original = Path(task.filepath)
                        if legacy:
                            original.parent.mkdir()
                            original.write_bytes(b"old")
                        method(task, task.link)
                        assert task.status == "Completed", task.error_message
                        if legacy:
                            assert original.read_bytes() == b"old"
                            assert task.filename == "download (1)" + suffix
                        else:
                            assert task.filename == "sample.bin"
                        assert Path(task.filepath).read_bytes() == PAYLOAD
    finally:
        fixture.stop()


def test_fresh_range_ignored_falls_back_to_sequential():
    fixture = RecordingServer().start()
    fixture.route("/file.bin", body=PAYLOAD)
    win = window()
    win.settings["max_connections"] = 2
    try:
        with tempfile.TemporaryDirectory() as root, patch.object(
                app, "probe_ranges", return_value=(2 * app.MIN_SEGMENT, True)):
            task = app.DownloadTask(fixture.url("/file.bin"), root)
            win._download_direct_file(task)
            assert task.status == "Completed", task.error_message
            assert any(fixture.ranges) and fixture.ranges[-1] is None
            assert not task.segmented and not os.path.exists(app.segment_state_path(task.filepath))
            assert Path(task.filepath).read_bytes() == PAYLOAD
    finally:
        fixture.stop()


def test_direct_filename_anchors_and_script_endpoint():
    assert app.filename_from_link("https://example.com/file.zip#section") == "file.zip"
    fixture = RecordingServer().start()
    fixture.route("/download.php", headers={
        "Content-Disposition": 'attachment; filename="sample.bin"'}, body=PAYLOAD)
    try:
        with tempfile.TemporaryDirectory() as root:
            task = app.DownloadTask(fixture.url("/download.php?id=1"), root, "files")
            window().download_worker(task)
            assert task.status == "Completed", task.error_message
            assert task.filename == "sample.bin", task.filename
            assert Path(task.filepath).read_bytes() == PAYLOAD
            task.filename = "download.php"
            assert not app.needs_server_filename(task)
    finally:
        fixture.stop()


def test_worker_bzzhr_downloads_direct_with_server_filename():
    fixture = RecordingServer().start()
    fixture.route("/files/", headers={
        "Content-Disposition": 'attachment; filename="Server-Name.bin"'}, body=PAYLOAD)
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://bzzhr.to/hjcobfz259jz": {
                "direct_url": fixture.url("/files/x.bin?sig=synthetic-bzzhr"),
                "cookies": {"cf": "must-not-ride-along"},
                "user_agent": "browserUA"}})
        task = app.DownloadTask("https://bzzhr.to/hjcobfz259jz",
                                _home.name, "Host E")
        win.download_worker(task)
        assert task.status == "Completed", task.error_message
        # BZZHR is BROWSER + DIRECT: the browser cookies never reach the
        # transfer, and the server-provided name replaces the id-only name.
        assert task.filename == "Server-Name.bin", task.filename
        assert task._dl_url == fixture.url("/files/x.bin?sig=synthetic-bzzhr")
        assert task._dl_cookies is None and task._dl_user_agent is None
        assert Path(task.filepath).read_bytes() == PAYLOAD
        # The plain direct downloader uses its own UA, not the browser's.
        assert "browserUA" not in " ".join(
            str(r) for r in fixture.requests)
    finally:
        fixture.stop()


def test_worker_session_transfer_completes_from_fake_resolution():
    fixture = RecordingServer().start()
    fixture.route("/files/", body=PAYLOAD)
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": fixture.url("/files/payload.bin?sig=synthetic-dn"),
                "cookies": {"cf": "synthetic"}, "user_agent": "browserUA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "Host F")
        win.download_worker(task)
        assert task.status == "Completed", task.error_message
        assert task._dl_url == fixture.url("/files/payload.bin?sig=synthetic-dn")
        assert task._dl_cookies == {"cf": "synthetic"}
        assert task._dl_user_agent == "browserUA"
        assert Path(task.filepath).read_bytes() == PAYLOAD
        assert win.turnstile_solver.foreign == []
    finally:
        fixture.stop()


def test_worker_session_transfer_adopts_server_filename_for_code_links():
    fixture = RecordingServer().start()
    fixture.route("/files/", headers={
        "Content-Disposition": 'attachment; filename="Server-Name.bin"'},
        body=PAYLOAD)
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": fixture.url("/files/payload.bin?sig=synthetic-dn"),
                "cookies": {"cf": "synthetic"}, "user_agent": "browserUA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "Host G")
        win.download_worker(task)
        assert task.status == "Completed", task.error_message
        # A code-only link has no extension; the session transport must take
        # the server's Content-Disposition name before reserving the file.
        assert task.filename == "Server-Name.bin", task.filename
        assert Path(task.filepath).read_bytes() == PAYLOAD
        assert task._dl_cookies == {"cf": "synthetic"}
    finally:
        fixture.stop()


# ---------------------------------------------------------------------------
# cookie isolation with real curl_cffi across redirects, tasks, CLI
# ---------------------------------------------------------------------------

def _redirect_pair():
    """Server A (sets example=test, redirects to B) and server B (records)."""
    a = RecordingServer().start()
    b = RecordingServer().start()
    b.route("/landing", body=PAYLOAD)
    a.route("/start", status=302, headers={
        "Set-Cookie": "example=test; Path=/",
        "Location": b.url("/landing")})
    return a, b


def test_desktop_cookies_do_not_cross_origin_or_tasks():
    a, b = _redirect_pair()
    win = window()
    try:
        # Task 1: the injected source cookie may reach A (its destination)
        # but must never reach B — a different port is a different origin.
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": a.url("/start"),
                "cookies": {"source": "injected-1"}, "user_agent": "UA"}})
        task1 = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T1")
        win.download_worker(task1)
        assert task1.status == "Completed", task1.error_message
        assert Path(task1.filepath).read_bytes() == PAYLOAD
        assert b.cookies() == ["", ""], b.requests   # HEAD + GET: no cookies
        assert all("source=injected-1" in cookie for cookie in a.cookies()[:2])
        # Task 2, independent, resolving to A with no injected cookies: A must
        # not receive the first task's cookie either — session state is
        # scoped to one task and never persists across attempts.
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {"direct_url": a.url("/start"),
                                        "cookies": {}, "user_agent": "UA"}})
        task2 = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T2")
        win.download_worker(task2)
        assert task2.status == "Completed", task2.error_message
        for cookie in a.cookies()[2:]:
            assert "example=test" not in cookie, a.requests
            assert "source=injected-1" not in cookie, a.requests
    finally:
        a.stop()
        b.stop()


def test_desktop_same_origin_redirects_keep_scoped_cookies():
    c = RecordingServer().start()
    c.route("/step1", status=302, headers={"Location": c.url("/step2")})
    c.route("/step2", body=PAYLOAD)
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": c.url("/step1"),
                "cookies": {"source": "same-origin-control"}, "user_agent": "UA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T3")
        win.download_worker(task)
        assert task.status == "Completed", task.error_message
        # Both hops share scheme, host and port: the scoped cookie rides along.
        step2 = [cookie for path, cookie in c.requests if path.startswith("/step2")]
        assert step2 and all("source=same-origin-control" in cookie
                             for cookie in step2), c.requests
    finally:
        c.stop()


def _cli_manager(links, script, root):
    links_file = Path(root) / "links"
    links_file.write_text("\n".join(links))
    with patch.object(downloader, "TurnstileSolver"):
        manager = downloader.DownloadManager(links_file)
    manager.solver = ScriptedSolver(script)
    return manager


def test_cli_mixed_inputs_complete_valid_and_reject_rest():
    fixture = RecordingServer().start()
    fixture.route("/files/", body=PAYLOAD)
    bzzhr = "https://bzzhr.to/cli-abc"
    datanodes = "https://datanodes.to/cli-xyz"
    links = [bzzhr, "not a url", "https://filekeeper.net/a/b.rar",
             "https://example.com/file.zip",
             "https://evil.com/?next=https://datanodes.to/x", datanodes]
    with tempfile.TemporaryDirectory() as root:
        old_cwd = os.getcwd()
        os.chdir(root)
        manager = _cli_manager(links, {
            bzzhr: {"direct_url": fixture.url("/files/one?sig=synthetic"),
                    "cookies": {}, "user_agent": "UA"},
            datanodes: {"direct_url": fixture.url("/files/two?sig=synthetic"),
                        "cookies": {}, "user_agent": "UA"}}, root)
        try:
            with captured_output() as (out, err):
                code = manager.run()
        finally:
            os.chdir(old_cwd)
        text = out.getvalue() + err.getvalue()
        try:
            assert code == 1
            assert "Completed 2/6" in out.getvalue(), text
            assert Path(root, "cli-abc").read_bytes() == PAYLOAD
            assert Path(root, "cli-xyz").read_bytes() == PAYLOAD
            # Four clear rejections, none echoing the offending input.
            assert err.getvalue().count("Failed:") == 4, err.getvalue()
            for secret in ("bzzhr.to", "filekeeper.net", "example.com",
                           "evil.com", "datanodes.to/x", "not a url"):
                assert secret not in err.getvalue(), secret
            assert any("desktop app" in line
                       for line in err.getvalue().splitlines())
        finally:
            fixture.stop()


def test_cli_timeout_counts_as_failure_without_url_dump():
    link = "https://datanodes.to/timeout-case"
    with tempfile.TemporaryDirectory() as root:
        old_cwd = os.getcwd()
        os.chdir(root)
        manager = _cli_manager([link], {link: {}}, root)  # missing direct_url
        try:
            with captured_output() as (out, err):
                code = manager.run()
        finally:
            os.chdir(old_cwd)
        assert code == 1
        assert "Completed 0/1" in out.getvalue()
        assert "The file host did not return a direct download link." in err.getvalue()
        assert "timeout-case" not in err.getvalue()
        assert manager.solver.stopped == 1          # the app cleans its solver up


def test_cli_cookies_do_not_cross_origin():
    a, b = _redirect_pair()
    link = "https://datanodes.to/cli-isolation"
    with tempfile.TemporaryDirectory() as root:
        old_cwd = os.getcwd()
        os.chdir(root)
        manager = _cli_manager([link], {
            link: {"direct_url": a.url("/start"),
                   "cookies": {"source": "injected-cli"},
                   "user_agent": "UA"}}, root)
        try:
            with captured_output() as (out, err):
                code = manager.run()
        finally:
            os.chdir(old_cwd)
        try:
            assert code == 0, out.getvalue() + err.getvalue()
            assert "Completed 1/1" in out.getvalue()
            assert Path(root, "cli-isolation").read_bytes() == PAYLOAD
            # The CLI makes one streamed GET (no HEAD probe): B sees exactly
            # that one request, with no cookie header at all.
            assert b.cookies() == [""], b.requests
            assert all("source=injected-cli" in cookie
                       for cookie in a.cookies()), a.requests
        finally:
            a.stop()
            b.stop()


def test_worker_rejects_invalid_redirect_target():
    marker = "file:///psp-invalid-redirect-marker-should-never-be-fetched"
    e = RecordingServer().start()
    e.route("/bad", status=302, headers={"Location": marker})
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": e.url("/bad"), "cookies": {"cf": "synthetic"},
                "user_agent": "UA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T4")
        with captured_output() as (out, err):
            win.download_worker(task)
        # A non-HTTP redirect target must fail cleanly (never be followed),
        # with a safe stored message and no URL or path in any output.
        assert task.status == "Error", task.status
        # Resolution may fail at the HEAD probe before a destination is
        # reserved, so the task path can simply not exist yet.
        assert (task.filepath is None or not os.path.exists(task.filepath)
                or not Path(task.filepath).read_bytes())
        text = out.getvalue() + err.getvalue()
        assert "psp-invalid-redirect-marker" not in text
        assert not Path("/psp-invalid-redirect-marker").exists()
    finally:
        e.stop()


def test_redirect_exhaustion_is_bounded_and_fails_cleanly():
    d = RecordingServer().start()
    d.route("/loop", status=302, headers={"Location": d.url("/loop")})
    win = window()
    try:
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": d.url("/loop"), "cookies": {"cf": "synthetic"},
                "user_agent": "UA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T5")
        with captured_output() as (out, err):
            win.download_worker(task)
        assert task.status == "Error", task.status
        # The shared policy raises a typed, bounded exhaustion error instead
        # of looping or returning a redirect as the file response.
        assert "Too many redirects" in task.error_message, task.error_message
        # Bounded redirect handling: the HEAD probe makes exactly the
        # documented limit's worth of attempts (max_redirects=10 -> 11
        # requests) and the typed failure stops the flow before the GET.
        assert len(d.requests) == 11, len(d.requests)
        # The scoped cookie only ever went to the same-origin hop.
        assert all("cf=synthetic" in cookie for _, cookie in d.requests)
    finally:
        d.stop()


def test_fake_transfer_exception_is_never_printed():
    fixture = RecordingServer().start()
    fixture.route("/files/", body=PAYLOAD)
    win = window()
    try:
        # Desktop: a transfer-layer exception whose text embeds a synthetic
        # signed URL is stored on the task (redacted on display) and must
        # never be printed — logging included.
        win.turnstile_solver = ScriptedSolver({
            "https://datanodes.to/xyz": {
                "direct_url": fixture.url("/files/p?sig=synthetic"),
                "cookies": {"cf": "synthetic"}, "user_agent": "UA"}})
        task = app.DownloadTask("https://datanodes.to/xyz", _home.name, "T6")
        synthetic = IOError(f"transfer aborted at {SYNTHETIC_SIGNED_URL}")
        with patch.object(app, "check_size", side_effect=synthetic):
            with captured_output() as (out, err):
                win.download_worker(task)
        text = out.getvalue() + err.getvalue()
        assert SYNTHETIC_SECRET not in text, text
        assert task.status == "Error"
        # The raw signed URL is redacted even where it is stored, and the
        # stored message still identifies the failure via its marker.
        assert SYNTHETIC_SECRET not in task.error_message, task.error_message
        assert "[URL]" in task.error_message, task.error_message
        diagnostic = transfer.diagnostic_text(task)
        assert SYNTHETIC_SECRET not in diagnostic and "[URL]" in diagnostic
    finally:
        fixture.stop()
    # CLI: the same guarantee for DownloadManager.run's failure handling.
    link = "https://datanodes.to/never-print"
    with tempfile.TemporaryDirectory() as root:
        old_cwd = os.getcwd()
        os.chdir(root)
        manager = _cli_manager([link], {
            link: {"direct_url": fixture.url("/files/q?sig=synthetic"),
                   "cookies": {}, "user_agent": "UA"}}, root)
        synthetic = IOError(f"reserve failed for {SYNTHETIC_SIGNED_URL}")
        try:
            with patch.object(downloader, "reserve_destination",
                              side_effect=synthetic):
                with captured_output() as (out, err):
                    manager.run()
        finally:
            os.chdir(old_cwd)
        text = out.getvalue() + err.getvalue()
        assert SYNTHETIC_SECRET not in text, text


def test_session_gzip_despite_identity_desktop_and_cli():
    import gzip
    fixture = RecordingServer().start()
    body = b"test payload" * 1000
    fixture.route("/gzip", headers={"Content-Encoding": "gzip"}, body=gzip.compress(body))
    link = "https://datanodes.to/gzip-demo"
    script = {link: {"direct_url": fixture.url("/gzip"), "cookies": {}, "user_agent": "UA"}}
    old = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            win = window()
            win.turnstile_solver = ScriptedSolver(script)
            task = app.DownloadTask(link, root, "desktop")
            win.download_worker(task)
            assert task.status == "Completed", task.error_message
            assert task.total_bytes == len(body)
            assert Path(task.filepath).read_bytes() == body
            os.chdir(root)
            try:
                with captured_output():
                    assert _cli_manager([link], script, root).run() == 0
                assert Path("gzip-demo").read_bytes() == body
            finally:
                os.chdir(old)
    finally:
        fixture.stop()


def test_denied_gofile_storage_link_requests_share():
    fixture = RecordingServer().start()
    fixture.route("/denied", status=403)
    try:
        with tempfile.TemporaryDirectory() as root:
            link = "https://storage.gofile.io/download/web/demo/sample.zip"
            task = app.DownloadTask(link, root, "sample.zip")
            window()._download_direct_file(task, fixture.url("/denied"))
            assert task.status == "Error"
            assert "gofile.io/d/" in task.error_message, task.error_message
    finally:
        fixture.stop()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
