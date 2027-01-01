"""Queue integration with synthetic volumes in a disposable home."""
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from test_queue_filters_ui import app, qt, window
from test_stepwise import make_set


def test_split_archive_queue():
    if not app.find_unrar():
        print("skip split archive queue (unrar unavailable)")
        return
    with tempfile.TemporaryDirectory() as root:
        source = Path(root, "source")
        source.mkdir()
        payload = os.urandom(200_000)
        paths = make_set(str(source), "demo", [("payload.bin", payload)], 10_000)
        assert len(paths) == 20
        win = window()
        assert not win.step_checkbox.isChecked()
        with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.No):
            win.step_checkbox.click()
        assert not win.step_checkbox.isChecked()
        with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.Yes):
            win.step_checkbox.click()
        assert win.step_checkbox.isChecked() and not win.extract_checkbox.isEnabled()
        names = [os.path.basename(path) for path in paths]
        for name in reversed(names):
            task = app.DownloadTask("https://example.invalid/" + name, root, "archive")
            task.status = "Pending"
            win.add_task_to_ui(task)
        dest = Path(root, "archive")
        dest.mkdir()
        calls = []

        def download(task):
            assert not list(dest.glob("*.rar"))
            calls.append(task.filename)
            win._reserve(task)
            shutil.copyfile(source / task.filename, task.filepath)
            task.total_bytes = task.downloaded_bytes = os.path.getsize(task.filepath)
            task.status = "Completed"

        win.download_worker = download
        deadline = time.monotonic() + 25
        warned = False
        try:
            while time.monotonic() < deadline:
                win.download_manager()
                assert len(win.workers) <= 1
                if win.step_runner.open_sets() and not warned and not win._step_extracting:
                    with patch.object(app.QMessageBox, "warning",
                                      return_value=app.QMessageBox.StandardButton.No) as warning:
                        assert not win.close()
                        warning.assert_called_once()
                    win.manager_timer.stop()
                    warned = True
                if not win.workers:
                    break
                qt.processEvents()
                time.sleep(0.01)
            assert calls == names, [(t.filename, t.status, t.error_message) for t in win.tasks]
            assert warned and not win.step_runner.open_sets()
            assert all(t.status == "Extracted" for t in win.tasks)
            assert not list(dest.glob("*.rar"))
            assert (dest / "payload.bin").read_bytes() == payload
        finally:
            win.step_runner.close()
            win.deleteLater()
    print("ok  20-part extraction, close warning, output and cleanup")


def test_never_extract_an_unowned_or_replaced_archive():
    from transfer import reserve_destination
    with tempfile.TemporaryDirectory() as root:
        task = app.DownloadTask("https://example.invalid/a.zip", root, "test")
        os.makedirs(task.save_dir)
        path = Path(task.filepath)
        runner = app.StepRunner(tools=lambda: (None, None))
        task.stepwise = True
        path.write_bytes(b"foreign")
        task.total_bytes = path.stat().st_size
        task.status = "Pending"
        assert runner.next_action([task]) == ("download", task)
        with patch("stepwise.extract_single") as extract:
            runner.extract(task)
            extract.assert_not_called()
        assert task.status.startswith("Extract Error") and path.read_bytes() == b"foreign"
        reserve_destination(task)
        path = Path(task.filepath)
        path.write_bytes(b"original")
        task.total_bytes = path.stat().st_size

        def replace(*args, **kwargs):
            path.rename(path.with_suffix(".old"))
            path.write_bytes(b"replaced")

        with patch("stepwise.extract_single", side_effect=replace):
            runner.extract(task)
        assert path.read_bytes() == b"replaced" and path.with_suffix(".old").read_bytes() == b"original"
        print("ok  foreign and replaced archives kept")


if __name__ == "__main__":
    test_never_extract_an_unowned_or_replaced_archive()
    test_split_archive_queue()
