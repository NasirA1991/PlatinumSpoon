"""Offline queue checks using real Qt dialogs in a disposable home."""
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

_home = tempfile.TemporaryDirectory()
os.environ.update(QT_QPA_PLATFORM="offscreen", HOME=_home.name, USERPROFILE=_home.name)

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QApplication, QPushButton

import archive_checks_ui as ui
import platinumspoon as app

qt = QApplication.instance() or QApplication([])


def window(*names):
    # A prior dialog can process a delayed queue save while its worker runs.
    # Each fixture must contain only the tasks requested by this test.
    with patch.object(app.MainWindow, "show_warning_dialog"), \
            patch.object(app.MainWindow, "load_tasks_from_history"):
        win = app.MainWindow()
    for timer in (win.timer, win.manager_timer, win.sched_timer):
        timer.stop()
    for name in names:
        task = app.DownloadTask("https://example.invalid/" + name, _home.name, "batch")
        win.add_task_to_ui(task)
        task.tree_item.setCheckState(1, Qt.CheckState.Checked)
    return win


def test_numbering_before_download():
    win = window("set.7z.001", "set.7z.003")
    with patch.object(ui, "show_report") as report:
        ui.check_selection(win, verify=False)
        assert "set.7z.002" in report.call_args.args[-1][0]
    assert all(t.status == "Queued" for t in win.tasks)


def test_partial_selection_active_work_and_updates_are_excluded():
    win = window("set.7z.001", "set.7z.002")
    with patch.object(ui.QMessageBox, "information") as info, patch.object(ui, "VerificationWorker") as worker:
        ui.check_selection(win, verify=True)
        assert "finish" in info.call_args.args[-1]
        for t in win.tasks:
            t.status = "Completed"
        win.tasks[1].tree_item.setCheckState(1, Qt.CheckState.Unchecked)
        ui.check_selection(win, verify=True)
        assert "all queued parts" in info.call_args.args[-1]
        win.tasks[0].is_update = True
        ui.check_selection(win, verify=True)
        assert "Select an archive" in info.call_args.args[-1]
        worker.assert_not_called()


def test_real_archive_test_preserves_bytes_and_queue():
    win = window("example.zip")
    task = win.tasks[0]
    path = Path(task.filepath)
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("example.txt", b"demo")
    before = path.read_bytes()
    task.total_bytes = len(before)
    task.status = "Completed"
    tool = next(name for name in ("7z", "7zz") if shutil.which(name))
    with patch.object(win, "_find_extractor", return_value=("7z", tool, tool)), \
            patch.object(ui, "show_report") as report:
        ui.check_selection(win, verify=True)
        assert "(verified)" in report.call_args.args[-1][0]
        assert report.call_args.kwargs["summary"] == "No damage was found in the archive."
    assert path.read_bytes() == before and not (path.parent / "example.txt").exists()
    assert task.status == "Completed" and not win.workers


def test_success_dialog_and_mixed_results():
    from types import SimpleNamespace
    group = SimpleNamespace(volumes=("a.001", "a.002"), outcome=ui.Outcome.VERIFIED)
    result = SimpleNamespace(sets=[group], cancelled=False, ignored=())
    summary = ui._success_summary(result)
    assert summary == "Both parts are complete. No damage was found."

    def inspect(dialog):
        report = dialog.findChild(ui.QPlainTextEdit)
        assert report.isHidden()
        toggle = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Show details")
        toggle.click()
        assert not report.isHidden() and "a.001" in report.toPlainText()
        toggle.click()
        assert report.isHidden()
        return ui.QDialog.DialogCode.Rejected

    with patch.object(ui.QDialog, "exec", inspect):
        ui.show_report(None, "Verify Integrity", ["a.001 (verified)"], summary=summary)
    result.sets.append(SimpleNamespace(outcome=ui.Outcome.DAMAGED))
    assert ui._success_summary(result) is None


def test_cancel_stops_the_worker():
    win = window("cancel.zip")
    assert [task.filename for task in win.tasks] == ["cancel.zip"]
    win.tasks[0].status = "Completed"
    stopped = []

    def wait_for_cancel(*args, should_stop, **kwargs):
        deadline = time.monotonic() + 3
        while not should_stop() and time.monotonic() < deadline:
            time.sleep(0.01)
        stopped.append(should_stop())

    def click_cancel():
        win.findChild(ui.QProgressDialog).findChild(QPushButton).click()

    with patch.object(ui, "verify_archive_files", side_effect=wait_for_cancel), \
            patch.object(ui, "show_report") as report, patch.object(ui.QMessageBox, "warning") as warning:
        QTimer.singleShot(100, click_cancel)
        ui.check_selection(win, verify=True)
        assert stopped == [True]
        report.assert_not_called()
        warning.assert_not_called()


if __name__ == "__main__":
    for func in (test_numbering_before_download, test_partial_selection_active_work_and_updates_are_excluded,
                 test_real_archive_test_preserves_bytes_and_queue, test_success_dialog_and_mixed_results,
                 test_cancel_stops_the_worker):
        func()
        print("ok", func.__name__)
