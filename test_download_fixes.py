"""Regression checks for the live download failures and source labels."""
import asyncio
import json
import os
import ssl
import tempfile
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ui_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _ui_home.name

from host_providers import ProviderTimeout, WorkerContext
from host_providers import filekeeper
from host_providers.datanodes import resolve_datanodes
from host_providers.types import TransientProviderError
from test_provider_behavior_browser import (
    ControlledClock, FakePageSession, FlowRunnerService, ScriptedPage,
    resolve_via_provider,
)

import packaged_tls as tls


PAGE = "https://datanodes.to/synthetic"


def test_datanodes_ready_page_continue_then_verification():
    notices = []
    session = FakePageSession(
        ScriptedPage([]), notify=notices.append, user_solve_time=90)
    result = "https://example.invalid/completed.zip"
    steps = (
        [{"waiting": "Continue"}] * 3
        + [{"clicked": "Continue"}]
        + [{"hasCaptcha": True}] * 12
        + [{"clicked": "Start Download"}, {"url": result}]
    )
    session.evaluate = AsyncMock(
        side_effect=[json.dumps(step) for step in steps])
    with ControlledClock().install():
        assert asyncio.run(resolve_datanodes(session, PAGE)) == result
    assert notices == [True]


def test_datanodes_stalled_page_is_shown_once():
    for state in (
        {"waiting": "Free Download", "hasCaptcha": True},
        {"clicked": "Continue to Download", "hasCaptcha": True},
        {},
    ):
        notices = []
        session = FakePageSession(
            ScriptedPage([]), notify=notices.append, user_solve_time=90)
        result = "https://example.invalid/test.zip"
        session.evaluate = AsyncMock(
            side_effect=[json.dumps(state)] * 20
            + [json.dumps({"url": result})])
        with ControlledClock().install():
            assert asyncio.run(resolve_datanodes(session, PAGE)) == result
        assert notices == [True]
        assert all(call.kwargs["timeout"] == 5
                   for call in session.evaluate.call_args_list)


def test_datanodes_unresponsive_tab_times_out():
    session = FakePageSession(ScriptedPage([]))
    session.evaluate = AsyncMock(side_effect=asyncio.TimeoutError())
    with ControlledClock().install():
        try:
            asyncio.run(resolve_datanodes(session, PAGE))
        except ProviderTimeout as exc:
            assert "stopped responding" in str(exc)
        else:
            raise AssertionError("expected timeout")
    assert session.evaluate.await_count == 5


def _fuckingfast_legacy(response):
    return ScriptedPage([
        ("a[hx-post", "false"),
        ("hasWidget", '{"hasWidget": false}'),
        ("fetch('/f/", json.dumps(response)),
    ])


def test_fuckingfast_path_id_and_relative_redirect():
    for suffix in ("#folder/part1.rar",
                   "/?source=one/two#part1.rar",
                   "?q=one#part1.rar"):
        page = _fuckingfast_legacy(
            {"status": 200, "hxRedirect": "/files/one.zip"})
        result = resolve_via_provider(
            "https://fuckingfast.co/demo" + suffix,
            FlowRunnerService(page))
        assert result.url == "https://fuckingfast.co/files/one.zip"
        script, = [s for s in page.evaluate_calls if "fetch('/f/" in s]
        assert "fetch('/f/demo/go'," in script
        assert "part1.rar" not in script


def test_fuckingfast_host_error_keeps_status_only():
    page = _fuckingfast_legacy({"status": 404, "bodyHead": "private"})
    try:
        resolve_via_provider("https://fuckingfast.co/demo",
                             FlowRunnerService(page))
    except TransientProviderError as exc:
        assert "HTTP 404" in str(exc) and "private" not in str(exc)
    else:
        raise AssertionError("expected host rejection")


def test_packaged_tls_ignores_missing_default_paths_and_uses_system_bundle():
    with tempfile.TemporaryDirectory() as tmp:
        system_ca = Path(tmp, "ca-certificates.crt")
        system_ca.write_text("synthetic")
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(tls.sys, "frozen", True, create=True), \
                patch.object(tls.sys, "platform", "linux"), \
                patch.object(tls, "_SYSTEM_CA_FILES", (str(system_ca),)), \
                patch.object(ssl, "get_default_verify_paths") as paths:
            paths.return_value = SimpleNamespace(
                cafile=str(Path(tmp, "missing.pem")),
                capath=str(Path(tmp, "missing-certs")))
            tls.configure_packaged_tls()
            assert os.environ.pop("SSL_CERT_FILE") == str(system_ca)
    with tempfile.TemporaryDirectory() as tmp:
        usable = Path(tmp, "roots.pem")
        usable.write_text("synthetic")
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(tls.sys, "frozen", True, create=True), \
                patch.object(tls.sys, "platform", "linux"), \
                patch.object(ssl, "get_default_verify_paths") as paths:
            paths.return_value = SimpleNamespace(
                cafile=str(usable), capath=None)
            tls.configure_packaged_tls()
            assert "SSL_CERT_FILE" not in os.environ
        with patch.dict(os.environ, {"SSL_CERT_FILE": "explicit"},
                        clear=True), \
                patch.object(tls.sys, "frozen", True, create=True), \
                patch.object(tls.sys, "platform", "linux"):
            tls.configure_packaged_tls()
            assert os.environ["SSL_CERT_FILE"] == "explicit"


def test_filekeeper_errors_are_safe_and_specific():
    url = "https://example.invalid/private"
    cases = [
        (urllib.error.URLError(ssl.SSLCertVerificationError("private")),
         "certificate verification"),
        (urllib.error.URLError(TimeoutError("private")), "timed out"),
        (urllib.error.URLError("private"), "connect"),
        (urllib.error.HTTPError(url, 503, "private", {}, None), "HTTP 503"),
    ]
    for exc, hint in cases:
        with patch.object(filekeeper, "_resolve_form_link", side_effect=exc):
            try:
                filekeeper.FILEKEEPER.resolve(
                    url, WorkerContext(should_cancel=lambda: False))
            except TransientProviderError as error:
                assert hint in str(error) and "private" not in str(error)
            else:
                raise AssertionError("expected a redacted failure")


def test_filekeeper_transfer_refusal():
    import platinumspoon as app
    qt = app.QApplication.instance() or app.QApplication([])
    win = app.MainWindow()
    try:
        for connections, name in ((1, "file.zip"), (4, "file.zip"), (4, "id")):
            win.settings["max_connections"] = connections
            for code, retry in ((401, False), (503, False), (503, True)):
                win.settings["auto_retry_errors"] = retry
                with tempfile.TemporaryDirectory() as root:
                    task = app.DownloadTask("https://filekeeper.net/" + name, root)
                    url = "https://example.invalid/private"
                    error = urllib.error.HTTPError(url, code, "private", {"Retry-After": "45"}, None)
                    with patch.object(app.urllib.request, "urlopen", side_effect=error) as get:
                        win._download_direct_file(task, url)
                    assert get.call_count == 1 and error.closed
                    assert task.downloaded_bytes == 0 and "private" not in task.error_message
                    if not retry:
                        assert task.status == "Error"
                        assert f"HTTP {code}" in task.error_message and "FileKeeper" in task.error_message
                        continue
                    assert task.status == "Pending" and task.retry_count == 1
                    assert 44 < task.retry_at - app.time.monotonic() <= 45
                    win.tasks = [task]
                    with patch.object(app.threading, "Thread") as thread:
                        win.download_manager()
                        thread.assert_not_called()
                        task.retry_at = 0
                        win.download_manager()
                        thread.return_value.start.assert_called_once()
                    win.workers.clear()
                    win.tasks.clear()
    finally:
        win.close()


def test_source_labels_and_queue_column():
    import providers

    assert providers.source_label(
        "https://fuckingfast.co/abc#Game.rar") == "FuckingFast"
    assert providers.source_label(
        "https://datanodes.to/abc/file.rar") == "DataNodes"
    assert providers.source_label(
        "https://filekeeper.net/abc/file.rar") == "FileKeeper"
    assert providers.source_label(
        "https://gofile.io/d/demoGofile") == "Gofile"
    assert providers.source_label(
        "https://fileditchfiles.st/a/b/file.rar") == "FileDitch"
    assert providers.source_label(
        "https://filesyard.com/f/demoFilesyard") == "FilesYard"
    assert providers.source_label(
        "https://disk.yandex.ru/d/demoYandex") == "Yandex Disk"
    assert providers.source_label(
        "https://example.org/file.zip") == "Direct"
    assert providers.source_label("not a url") == "Unknown"

    import platinumspoon as app
    qt = app.QApplication.instance() or app.QApplication([])
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    try:
        assert win.tree.columnCount() == 9
        assert win.tree.headerItem().text(app.SOURCE_COL) == "Source"
        assert win.tree.header().visualIndex(app.SOURCE_COL) == 2
        tasks = [
            app.DownloadTask("https://fuckingfast.co/abc#Game.rar",
                             _ui_home.name, "Sources"),
            app.DownloadTask("https://datanodes.to/abc/file.rar",
                             _ui_home.name, "Sources"),
            app.DownloadTask("https://filekeeper.net/abc/file.rar",
                             _ui_home.name, "Sources"),
        ]
        for task in tasks:
            win.add_task_to_ui(task)
        assert [t.tree_item.text(app.SOURCE_COL) for t in tasks] == [
            "FuckingFast", "DataNodes", "FileKeeper"]
        win.update_ui()
        batch = win.tree.topLevelItem(0)
        assert batch.text(app.SOURCE_COL) == "Multiple"
    finally:
        win.close()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print("ok ", test.__name__)
    print(f"\n{len(tests)} passed")
