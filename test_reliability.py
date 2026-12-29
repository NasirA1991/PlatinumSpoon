"""Offline transfer, persistence and Qt integration checks."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import Mock, patch
import zipfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name
import platinumspoon as app
import downloader
import dlc
import transfer
import update_logic
import user_stats

qt = app.QApplication.instance() or app.QApplication([])


def window():
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    return win


def test_exclusive_outputs_and_resume():
    with tempfile.TemporaryDirectory() as root:
        directory = Path(root) / "files"
        directory.mkdir()
        other = directory / "demo.zip"
        other.write_bytes(b"old")
        tasks = [app.DownloadTask(f"https://example.org/{i}/demo.zip", root, "files")
                 for i in range(2)]
        for task in tasks:
            transfer.reserve_destination(task)
            Path(task.filepath).write_bytes(b"new")
        assert tasks[0].filepath != tasks[1].filepath
        assert other.read_bytes() == b"old"
        restored = app.DownloadTask.from_dict(tasks[0].to_dict())
        transfer.reserve_destination(restored)
        assert restored.filepath == tasks[0].filepath
        restored.segmented = True
        try:
            transfer.reserve_destination(restored)
        except IOError:
            pass
        else:
            raise AssertionError("missing checkpoint trusted")


def test_repeated_start_waits_for_exit():
    win = window()
    task = app.DownloadTask("https://example.org/test", _home.name)
    win.get_selected_tasks = lambda: [task]
    win.tasks = [task]
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def blocked(t):
        calls.append(t.uid)
        t.status = "Solving CAPTCHA..."
        entered.set()
        release.wait(5)

    win.download_worker = blocked
    win.start_downloads()
    win.download_manager()
    assert entered.wait(3)
    win.start_downloads()
    assert task.status == "Solving CAPTCHA..."
    win.pause_selected()
    win.start_downloads()
    win.download_manager()
    assert task.pause_flag and calls == [task.uid]
    release.set()
    win.workers[task.uid][1].join(3)
    win.download_manager()
    win.workers[task.uid][1].join(3)
    assert calls == [task.uid, task.uid]
    win.cancel_selected()
    win.download_manager()
    assert task.status == "Cancelled" and not win.workers


def test_schedule_respects_cancel_and_cutoff():
    win = window()
    task = app.DownloadTask("https://example.org/test", _home.name)
    win.tasks = [task]
    task.status = "Cancelled"
    win.schedule["keep_awake"] = False
    win._offpeak_open(app._dt.datetime.now())
    assert task.status == "Cancelled"
    task.status = "Solving CAPTCHA..."
    with patch.object(app.offpeak, "is_within_window", return_value=False):
        assert win._stopped(task) and task.pause_flag
    with patch.object(win, "_show_offpeak_summary"):
        win._offpeak_close(app._dt.datetime.now())
    task.pause_flag = False
    assert not win._stopped(task)


def test_force_redownload_declined():
    win = window()
    task = app.DownloadTask("https://example.org/file", _home.name, "force")
    Path(task.save_dir).mkdir()
    Path(task.filepath).write_bytes(b"keep")
    task.status = "Error"
    win.get_selected_tasks = lambda: [task]
    with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.No) as prompt:
        win.force_redownload_selected()
        assert task.filepath in prompt.call_args.args[2]
    assert Path(task.filepath).read_bytes() == b"keep"


def test_archive_grouping():
    win = window()
    tasks = []
    for root in ("one", "two"):
        task = app.DownloadTask("https://example.org/main.zip", os.path.join(_home.name, root), "same")
        Path(task.save_dir).mkdir(parents=True)
        Path(task.filepath).touch()
        (Path(task.save_dir) / "old.zip").touch()
        win.add_task_to_ui(task)
        tasks.append(task)
    assert win.tree.topLevelItemCount() == 2
    assert win._archive_volumes(tasks) == [tasks[0].filepath]


def test_diagnostics_and_dlc():
    item = app.DownloadTask("https://host/token", _home.name)
    item.error_message = "Failed https://host/?key=secret token=secret"
    assert "secret" not in transfer.diagnostic_text(item)
    with patch.object(dlc.urllib.request, "urlopen", return_value=io.BytesIO(b"reply")) as get:
        assert dlc.fetch_service_reply("abc") == "reply"
        assert get.call_args.args[0].full_url.startswith("https://")


def test_restore_validation_and_atomic_failure():
    for invalid in ({"max_workers": 0}, {"max_connections": True},
                    {"schedule": {"start": "25:00"}}, {"theme": []}):
        try:
            user_stats.validate_settings(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(invalid)
    assert user_stats.validate_settings({"unknown": 1, "pending_update": {}}) == {}
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "settings"
        before = {"max_workers": 2}
        user_stats.atomic_write_json(path, before)
        try:
            user_stats.persist_restore(path, root, {}, {}, before)
        except OSError:
            pass
        else:
            raise AssertionError("unwritable stats accepted")
        assert json.loads(path.read_text()) == before
        with patch.object(os, "replace", side_effect=OSError("full")):
            try:
                user_stats.atomic_write_json(path, {})
            except OSError:
                pass
        assert json.loads(path.read_text()) == before


def test_update_integrity():
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "update.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("test", b"ok")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        line = f"{digest}  PlatinumSpoon-2.0.0-windows-x86_64.zip".encode()
        for version, valid in (("v2.0.1", False), ("v2.0.0", True), ("v2.0.0", False)):
            with patch.object(update_logic.urllib.request, "urlopen", return_value=io.BytesIO(line)):
                try:
                    update_logic.extract_verified_update("owner/repo", version, path, root)
                except ValueError:
                    assert not valid
                else:
                    assert valid and (Path(root) / "test").read_bytes() == b"ok"
                    path.write_bytes(b"changed")


def test_cli_and_range_checks():
    for offset, length in ((9, 12), (10, 11)):
        try:
            start, expected = transfer.response_plan(206, {"content-range": "bytes 10-11/12"}, offset)
            assert start == 10 and expected == 12
            with tempfile.NamedTemporaryFile() as f:
                f.write(bytes(length))
                f.flush()
                transfer.check_size(f.name, expected)
        except IOError:
            continue
        raise AssertionError("bad range or length accepted")
    with tempfile.TemporaryDirectory() as root:
        links = Path(root) / "links"
        links.write_text("https://example.org/demo")
        with patch.object(downloader, "TurnstileSolver"):
            manager = downloader.DownloadManager(links)
            manager.download_file = Mock(side_effect=IOError("short transfer"))
            assert manager.run() == 1


def test_direct_server_and_bandwidth():
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    payload = b"x" * (512 * 1024)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    win = window()
    win.settings["max_connections"] = 1
    win.limiter.set_rate(1024 * 1024)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tasks = [app.DownloadTask(f"http://127.0.0.1:{server.server_port}/{n}/same.zip",
                                  _home.name, "parallel") for n in range(2)]
        start = time.monotonic()
        workers = [threading.Thread(target=win._run_worker, args=(t,)) for t in tasks]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join(5)
        elapsed = time.monotonic() - start
        server.shutdown()
    assert elapsed >= 0.95
    assert tasks[0].filepath != tasks[1].filepath
    for task in tasks:
        assert task.status == "Completed", task.error_message
        assert Path(task.filepath).read_bytes() == payload


def test_cli_download_resumes_only_its_own_file():
    with tempfile.TemporaryDirectory() as root:
        cwd = os.getcwd()
        try:
            os.chdir(root)
            link = "https://example.org/demo.zip"
            Path("links").write_text(link)
            Path("demo.zip").write_bytes(b"keep")
            with patch.object(downloader, "TurnstileSolver"):
                manager = downloader.DownloadManager("links")
            manager.solver.get_direct_link.return_value = {"direct_url": link}

            def reply(status, headers, data):
                return Mock(status_code=status, headers=headers,
                            iter_content=Mock(return_value=[data]))

            manager.dl_session.get = Mock(side_effect=[
                reply(200, {"content-length": "6"}, b"abc"),
                reply(206, {"content-range": "bytes 2-5/6"}, b"cdef"),
                reply(206, {"content-range": "bytes 3-5/6"}, b"def")])
            for _ in range(2):
                try:
                    manager.download_file(link)
                except IOError:
                    pass
                else:
                    raise AssertionError("bad transfer accepted")
            assert manager.download_file(link)
            assert Path("demo.zip").read_bytes() == b"keep"
            assert Path("demo (1).zip").read_bytes() == b"abcdef"
            assert not list(Path(".").glob(".platinumspoon-*.json"))
            manager.dl_session.close()
        finally:
            os.chdir(cwd)


def test_server_renames_do_not_collide():
    win = window()
    with tempfile.TemporaryDirectory() as root:
        tasks = [app.DownloadTask(f"https://example.org/{n}", root, "group") for n in range(2)]
        Path(tasks[0].save_dir).mkdir()
        for task in tasks:
            response = Mock(headers={"Content-Disposition": "attachment; filename=shared.bin"})
            with patch.object(app.urllib.request, "urlopen", return_value=response):
                win._adopt_server_filename(task, task.link, {})
            win._reserve(task)
        assert [t.filename for t in tasks] == ["shared.bin", "shared (1).bin"]


def test_corrupt_settings_recover_without_pending_install():
    with tempfile.TemporaryDirectory() as root:
        path = Path(root, "settings.json")
        notices = []
        with patch.object(app, "get_settings_path", return_value=str(path)):
            assert app.save_settings({"theme": "Nord", "pending_update": {"version": "test"}})
            assert "pending_update" in app.load_settings()
            path.write_text("{")
            recovered = app.load_settings(notices.append)
            assert recovered["theme"] == "Nord" and "pending_update" not in recovered
            assert len(notices) == 1 and "recovery" in notices[0]
            user_stats.persist_restore(path, Path(root, "stats"), {"theme": "Pine"}, {}, recovered)
            path.write_text("[]")
            assert app.load_settings()["theme"] == "Pine"
            Path(str(path) + ".recovery").write_text("null")
            assert app.load_settings(notices.append)["theme"] == "Dark"
            assert "defaults" in notices[-1]


def test_windows_extractor_uses_alternate_program_files():
    with tempfile.TemporaryDirectory() as root:
        exe = Path(root, "7-Zip", "7z.exe")
        exe.parent.mkdir()
        exe.touch()
        with patch.object(app.sys, "platform", "win32"), patch.dict(
                os.environ, {"ProgramW6432": "", "ProgramFiles": "", "ProgramFiles(x86)": root}):
            assert app.MainWindow._find_extractor() == ("7z", str(exe), str(exe))


def test_settings_writer_keeps_preferences():
    win = window()
    win.settings["max_workers"] = 6
    win.update_last_check_time(100)
    stored = app.load_settings()
    assert stored["max_workers"] == 6 and stored["last_update_check"] == 100


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"\n{len(tests)} passed")
