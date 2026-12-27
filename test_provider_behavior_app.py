"""App-level behavior checks for provider routing around the real consumer
code that exists today (design rev 2 §6.3, §9; acceptance: scanner, updates).

Run: python test_provider_behavior_app.py

These checks exercise the real Qt application code paths that the migration
must keep stable, using only local HTTP fixtures, a disposable home and the
offscreen Qt platform:

- the real WebpageLinkScraperThread against a synthetic page: host links are
  recognized with or without archive extensions, misleading URLs never claim
  a host, ordinary page links are filtered out, malformed input cannot crash
  the scan, and server errors surface through scrape_failed;
- the real worker's standing update exception (§9): an update task downloads
  straight from a local server, never touches host resolution, and never
  receives `_dl_url`, while a normal task of the same shape does;
- task serialization is unchanged: the exact v1.7.2 key set, no session data
  ever persisted, and a JSON roundtrip restoring every field.

No live hosts, no credentials, no display, no new dependencies. Scanner and
worker internals will be rewired by DeepSeek's migration; these observable
behaviors must survive it, so the suite is re-run when that lands.
"""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name

import platinumspoon as app

qt = app.QApplication.instance() or app.QApplication([])


def window():
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    return win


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
        self.port = self.server.server_address[1]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/page.html"

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


# A synthetic "some forum page" with a mix of link kinds.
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
        self.port = self.server.server_address[1]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/PlatinumSpoon-update.zip"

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
        # The standing exception (§9): an update task short-circuits before
        # any host logic. If resolution were consulted, the bomb fails the
        # test — needs_resolution must never even be called.
        bomb = Mock(side_effect=AssertionError("updates must bypass resolution"))
        update = app.DownloadTask(fixture.url, _home.name, "Update Folder")
        update.is_update = True
        with patch.object(app, "needs_resolution", bomb):
            win.download_worker(update)
        assert update.status == "Completed", update.error_message
        assert Path(update.filepath).read_bytes() == payload
        assert update._dl_url is None          # never set for updates
        assert bomb.call_count == 0
        # A normal task of the same shape: same direct transport, but host
        # classification runs (returning "not a resolver host" for this plain
        # URL) and the resolved link is recorded for "Copy Direct Link".
        normal = app.DownloadTask(fixture.url, _home.name, "Normal Folder")
        win.download_worker(normal)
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
    task._dl_url = "https://resolved.example/file?sig=synthetic"
    task._dl_cookies = {"cf": "synthetic"}
    task._dl_user_agent = "synthetic-UA"
    data = task.to_dict()
    assert set(data) == baseline_keys, set(data) ^ baseline_keys
    assert "https://resolved.example" not in json.dumps(data)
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


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
