"""Headless Qt checks for the live queue search and status filters.

Run: python test_queue_filters_ui.py

Drives the real MainWindow offscreen with synthetic tasks under a
disposable HOME: visibility under search and status buckets, live updates,
expansion and order restoration, and the rule that actions never touch rows
hidden by a filter. No real files, settings or queue are used.
"""
import os
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home.name

import platinumspoon as app
import queue_filters as Q
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QShortcut, QKeySequence
from PyQt6.QtTest import QTest
from unittest.mock import patch

qt = app.QApplication.instance() or app.QApplication([])

# Index of each bucket in the status dropdown (STATUS_FILTERS order).
COMBO_ALL = 0
COMBO_ACTIVE = 1
COMBO_QUEUED = 2
COMBO_PAUSED = 3
COMBO_COMPLETED = 4
COMBO_ERRORS = 5


def window():
    # A previous window's deferred history save can run during processEvents.
    with patch.object(app.MainWindow, "load_tasks_from_history"):
        win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    # Insertion order keeps the tree stable across update_ui ticks, and no
    # desktop notification is spawned from the synthetic statuses.
    win.disable_arrangement()
    win.settings["desktop_notifications"] = False
    return win


def test_verification_button_is_bound_to_one_check():
    from threading import Event

    win = window()
    try:
        assert win.verification_btn.isHidden()
        solver = win.turnstile_solver
        first = solver.window_request = Event()
        win.update_ui()
        assert not win.verification_btn.isHidden()
        second = solver.window_request = Event()
        win.verification_btn.click()
        assert not first.is_set() and not second.is_set()
        win.update_ui()
        win.verification_btn.click()
        assert second.is_set() and win.verification_btn.isHidden()
    finally:
        win.close()


def test_tutorial_opens_only_from_help():
    for legacy in (False, True):
        settings = app.load_settings()
        settings["show_warning_dialog"] = legacy
        with patch.object(app, "load_settings", return_value=settings), patch.object(
                app.WarningDialog, "exec") as tutorial:
            win = window()
            QTest.qWait(200)
            tutorial.assert_not_called()
            assert "one per line" in win.text_links.placeholderText()
            assert "Gofile" in win.text_links.toolTip()
            action = next(a for a in win.findChildren(app.QAction)
                          if a.text().replace("&", "") == "Tutorial")
            action.trigger()
            tutorial.assert_called_once()
            win.deleteLater()


def test_download_location_and_folder_action():
    with patch.object(app.QStandardPaths, "writableLocation", return_value=_home.name), \
            patch.object(app, "get_settings_path", return_value=os.path.join(_home.name, "fresh.json")):
        assert app.load_settings()["default_save_dir"] == _home.name
        assert app.download_directory("") == _home.name
        chosen = os.path.join(_home.name, "chosen")
        assert app.download_directory(chosen) == chosen

    win = window()
    checked = add_task(win, "a.zip", "one", "Completed")
    clicked = add_task(win, "b.zip", "two", "Completed")
    checked.tree_item.setCheckState(1, Qt.CheckState.Checked)
    win.tree.expandAll()
    win.show()
    qt.processEvents()
    def trigger(menu, *args):
        next(action for action in menu.actions() if action.text() == "Open Folder").trigger()
    with patch.object(app.QMenu, "exec", trigger), patch.object(win, "open_selected_folder") as opened:
        win.show_tree_context_menu(win.tree.visualItemRect(clicked.tree_item).center())
        opened.assert_called_once_with(clicked.save_dir)
    win.hide()
    win.deleteLater()


def test_flatpak_uses_portal_with_qt_fallback():
    win = window()
    with tempfile.TemporaryDirectory(prefix="batch #") as folder, \
            patch.object(app.sys, "platform", "linux"), \
            patch.dict(os.environ, FLATPAK_ID="io.github.NasirA1991.PlatinumSpoon"), \
            patch.object(app.shutil, "which", return_value="/usr/bin/xdg-open") as which, \
            patch.object(app, "QProcess") as process, \
            patch.object(app.QDesktopServices, "openUrl", return_value=True) as fallback:
        win.open_selected_folder(folder)
        which.assert_called_with("xdg-open")
        proc = process.return_value
        proc.start.assert_called_once_with("/usr/bin/xdg-open", [folder])
        fallback.assert_not_called()
        proc.finished.connect.call_args.args[0](1, None)
        fallback.assert_called_once_with(app.QUrl.fromLocalFile(folder))


def test_linux_folder_service_and_fallback():
    win = window()
    with tempfile.TemporaryDirectory(prefix="batch #") as folder, \
            patch.object(app.sys, "platform", "linux"), \
            patch.object(app.shutil, "which", return_value="/usr/bin/busctl"), \
            patch.object(app, "QProcess") as process, \
            patch.object(app.QDesktopServices, "openUrl", return_value=True) as fallback:
        win.open_selected_folder(folder)
        proc = process.return_value
        args = proc.start.call_args.args[1]
        assert args[-5:-2] == ["ShowFolders", "ass", "1"]
        assert "%20%23" in args[-2] and app.QUrl(args[-2]).toLocalFile() == folder
        fallback.assert_not_called()
        proc.finished.connect.call_args.args[0](1, None)
        fallback.assert_called_once_with(app.QUrl.fromLocalFile(folder))
    win.deleteLater()


def add_task(win, name, folder, status, link=None):
    task = app.DownloadTask(
        link or f"https://files.example.com/{folder}/{name}",
        _home.name, folder)
    task.status = status
    win.add_task_to_ui(task)
    return task


def test_link_box_resize_paste_and_inline_actions():
    win = window()
    try:
        win.show()
        qt.processEvents()
        height = win.text_links.height()
        win.queue_splitter.setSizes([330, 180])
        qt.processEvents()
        assert win.text_links.height() > height + 50
        assert len({b.y() for b in (win.start_btn, win.copy_log_btn,
                                    win.copy_links_btn, win.delete_btn)}) == 1
        win.text_links.setPlainText("https://example.invalid/1\n")
        qt.clipboard().setText("\r\nhttps://example.invalid/2\r\n\r\n")
        win.paste_from_clipboard()
        qt.clipboard().setText("https://example.invalid/3\n")
        QTest.keyClick(win.text_links, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        assert win.text_links.toPlainText() == "\n".join(
            f"https://example.invalid/{i}" for i in range(1, 4))
        assert win.text_links.textCursor().atEnd()
        path = "/home/example/Downloads/PlatinumSpoon"
        dialog = app.SettingsDialog({"default_save_dir": path}, win)
        dialog.tabs.setCurrentIndex(1)
        dialog.show()
        qt.processEvents()
        assert dialog.dir_input.width() > dialog.dir_input.fontMetrics().horizontalAdvance(path) + 20
        assert dialog.dir_input.toolTip() == path
        dialog.close()
    finally:
        win.deleteLater()


def test_clear_completed_skips_rows_awaiting_filter_refresh():
    win = window()
    task = add_task(win, "late.zip", "late", "Downloading")
    win.queue_status_filter.setCurrentIndex(COMBO_ACTIVE)
    task.status = "Completed"
    assert win._queue_row_visible(task) and not win.queue_filter.matches(task)
    win.clear_completed()
    assert task in win.tasks
    win.deleteLater()


def test_clear_completed_buttons_keep_files_and_unfinished_entries():
    win = window()
    try:
        done = add_task(win, "show.zip", "mixed", "Completed")
        extracted = add_task(win, "show.7z", "finished", "Extracted")
        hidden = add_task(win, "hidden.zip", "mixed", "Completed")
        cancelled = add_task(win, "show-c.zip", "mixed", "Cancelled")
        paused = add_task(win, "show-p.zip", "mixed", "Paused")
        failed = add_task(win, "show-e.zip", "mixed", "Error")
        busy = add_task(win, "show-b.zip", "mixed", "Completed")
        update = add_task(win, "show-u.zip", "mixed", "Completed")
        update.is_update = True
        win.workers[busy.uid] = (busy, None)
        for task in (done, extracted, cancelled):
            path = Path(task.filepath)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"keep")
        win.queue_search_input.setText("show")
        assert win.clear_btn.text() == "Clear Done"
        completed, all_done = win.clear_btn.menu().actions()
        assert all_done.text() == "Clear Completed and Cancelled (Entire Queue)"
        assert completed.text() == "Clear Completed"
        with patch.object(win, "trigger_history_save") as save:
            completed.trigger()
            save.assert_called_once()
            completed.trigger()
            save.assert_called_once()
        assert win.tasks == [hidden, cancelled, paused, failed, busy, update]
        assert win.tree.topLevelItemCount() == 1
        assert win.queue_filter_count_label.text() == "5 of 6 shown"
        win.reset_queue_filters()
        completed.trigger()
        assert win.tasks == [cancelled, paused, failed, busy, update]
        all_done.trigger()
        assert win.tasks == [paused, failed, busy]
        for task in (done, extracted, cancelled):
            assert Path(task.filepath).read_bytes() == b"keep"
    finally:
        win.workers.clear()
        win.deleteLater()


def folder_item(win, folder_name):
    for i in range(win.tree.topLevelItemCount()):
        item = win.tree.topLevelItem(i)
        if item.text(0) == folder_name:
            return item
    raise AssertionError(f"no folder {folder_name!r}")


def visible_tasks(win):
    return [t for t in win.tasks if win._queue_row_visible(t)]


def tree_order(win):
    """(folder name, [visible child filenames]) for every visible folder."""
    rows = []
    for i in range(win.tree.topLevelItemCount()):
        folder = win.tree.topLevelItem(i)
        if folder.isHidden():
            continue
        rows.append((folder.text(0), [
            folder.child(j).text(0)
            for j in range(folder.childCount())
            if not folder.child(j).isHidden()
        ]))
    return rows


def hidden_folder_names(win):
    return [win.tree.topLevelItem(i).text(0)
            for i in range(win.tree.topLevelItemCount())
            if win.tree.topLevelItem(i).isHidden()]


def check(task, checked=True):
    task.tree_item.setCheckState(
        1, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    task.is_selected = checked


def highlight(item):
    item.setSelected(True)


def test_status_filter_shows_only_matching_rows():
    win = window()
    add_task(win, "ok-part1.rar", "batch", "Completed")
    failed = add_task(win, "bad-part2.rar", "batch", "Error")
    waiting = add_task(win, "captcha.bin", "batch",
                       "Waiting for you to solve CAPTCHA")
    add_task(win, "other.zip", "other", "Queued")

    # Errors bucket: the failed row and its folder, nothing else.
    win.queue_status_filter.setCurrentIndex(COMBO_ERRORS)
    assert visible_tasks(win) == [failed]
    assert not folder_item(win, "batch").isHidden()
    assert folder_item(win, "other").isHidden()
    assert win.queue_filter_count_label.text() == "1 of 4 shown"

    # Active bucket includes the CAPTCHA-waiting row.
    win.queue_status_filter.setCurrentIndex(COMBO_ACTIVE)
    assert visible_tasks(win) == [waiting]

    # All always restores every item.
    win.queue_status_filter.setCurrentIndex(COMBO_ALL)
    assert len(visible_tasks(win)) == 4
    assert not folder_item(win, "other").isHidden()


def test_search_matches_filename_folder_and_keeps_order():
    win = window()
    first = add_task(win, "alpha-part1.rar", "photos", "Queued")
    add_task(win, "alpha-part2.rar", "photos", "Queued")
    add_task(win, "beta.zip", "videos", "Queued")
    order_before = tree_order(win)

    win.queue_search_input.setText("part1")
    assert visible_tasks(win) == [first]

    # A folder-name match keeps the folder with its matching children.
    win.queue_search_input.setText("photos")
    assert {t.filename for t in visible_tasks(win)} == {
        "alpha-part1.rar", "alpha-part2.rar"}
    assert not folder_item(win, "photos").isHidden()
    assert folder_item(win, "videos").isHidden()

    # Host names match case-insensitively too.
    win.queue_search_input.setText("FILES.EXAMPLE")
    assert len(visible_tasks(win)) == 3

    # Relative order of the visible rows never changes.
    win.queue_search_input.setText("alpha")
    assert [t.filename for t in visible_tasks(win)] == [
        "alpha-part1.rar", "alpha-part2.rar"]
    win.queue_search_input.setText("")
    assert tree_order(win) == order_before


def test_zero_matches_hide_all_groups():
    win = window()
    add_task(win, "a.zip", "one", "Queued")
    add_task(win, "b.zip", "two", "Completed")
    # Searching for a token from the link must find nothing: link query
    # strings are not search data.
    win.queue_search_input.setText("token")
    assert visible_tasks(win) == []
    assert set(hidden_folder_names(win)) == {"one", "two"}
    assert win.queue_filter_count_label.text() == "0 of 2 shown"
    win.queue_filter_reset_btn.click()
    assert len(visible_tasks(win)) == 2


def test_clear_restores_rows_expansion_and_order():
    win = window()
    add_task(win, "a1.zip", "one", "Queued")
    add_task(win, "b1.zip", "two", "Queued")
    add_task(win, "b2.zip", "two", "Error")
    order_before = tree_order(win)
    folder_two = folder_item(win, "two")
    folder_two.setExpanded(False)

    win.queue_search_input.setText("b1")
    assert folder_two.isExpanded()  # matching folder opened up

    win.queue_search_input.setText("")
    # Clearing restores the original expansion state and queue order.
    assert not folder_two.isExpanded()
    assert tree_order(win) == order_before
    assert win._queue_filter_saved_expansions is None
    assert not win.queue_filter_count_label.isVisible()


def test_live_status_change_updates_filter():
    win = window()
    task = add_task(win, "job.zip", "live", "Queued")
    win.queue_status_filter.setCurrentIndex(COMBO_QUEUED)
    assert visible_tasks(win) == [task]

    # A failing download appears under Errors without any user action.
    task.status = "Error"
    win.update_ui()
    assert visible_tasks(win) == []
    win.queue_status_filter.setCurrentIndex(COMBO_ERRORS)
    assert visible_tasks(win) == [task]
    assert "Errors (1)" in win.queue_status_filter.currentText() or \
        win.queue_status_filter.itemText(COMBO_ERRORS) == "Errors (1)"

    # A task restored into the queue reappears under its new bucket.
    task.status = "Pending"
    win.update_ui()
    assert visible_tasks(win) == []
    win.queue_status_filter.setCurrentIndex(COMBO_QUEUED)
    win.update_ui()
    assert visible_tasks(win) == [task]


def test_delete_never_touches_hidden_checked_rows():
    win = window()
    win.settings["skip_delete_confirmation"] = True
    keep = add_task(win, "keep.zip", "d", "Queued")
    drop = add_task(win, "drop.zip", "d", "Queued")
    check(keep)
    check(drop)

    # Hide one of the two checked rows with the search filter.
    win.queue_search_input.setText("drop")
    assert win._queue_row_visible(keep) is False
    assert win._queue_row_visible(drop) is True

    # The destructive action only sees the visible checked row.
    assert win.get_selected_tasks() == [drop]
    win.delete_selected()
    assert drop not in win.tasks
    assert keep in win.tasks

    # Clearing the filter shows the survivor with its checkmark intact.
    win.queue_search_input.setText("")
    assert win._queue_row_visible(keep)
    assert keep.tree_item.checkState(1) == Qt.CheckState.Checked
    assert keep.is_selected


def test_cancel_acts_on_visible_highlight_not_hidden_checked():
    win = window()
    hidden_checked = add_task(win, "secret.zip", "c", "Pending")
    check(hidden_checked)
    shown = add_task(win, "shown.zip", "c", "Pending")
    win.queue_search_input.setText("shown")
    highlight(shown.tree_item)

    # Hidden checked rows do not lead: the visible highlight acts.
    assert win.get_selected_tasks() == [shown]
    win.cancel_selected()
    assert shown.status == "Cancelled"
    assert hidden_checked.status == "Pending"
    assert hidden_checked.is_selected  # untouched while hidden


def test_select_all_touches_only_visible_rows():
    win = window()
    a = add_task(win, "aa.zip", "s", "Queued")
    b = add_task(win, "bb.zip", "s", "Queued")
    hidden = add_task(win, "ab.zip", "s", "Queued")
    check(hidden)  # pre-existing checkmark on a soon-hidden row

    win.queue_search_input.setText("aa")  # hides bb and ab
    win.toggle_select_all()
    assert a.is_selected and not b.is_selected
    assert hidden.is_selected  # hidden row keeps its checkmark
    assert a.tree_item.checkState(1) == Qt.CheckState.Checked
    assert hidden.tree_item.checkState(1) == Qt.CheckState.Checked

    # Toggling again unchecks only the visible rows.
    win.toggle_select_all()
    assert not a.is_selected
    assert hidden.is_selected


def test_folder_checkbox_touches_only_visible_children():
    win = window()
    visible_child = add_task(win, "part1.rar", "batch", "Queued")
    hidden_child = add_task(win, "notes.txt", "batch", "Queued")
    win.queue_search_input.setText("part1")
    folder = folder_item(win, "batch")

    folder.setCheckState(1, Qt.CheckState.Checked)
    win.handle_item_clicked(folder, 1)
    assert visible_child.is_selected
    assert not hidden_child.is_selected
    assert hidden_child.tree_item.checkState(1) == Qt.CheckState.Unchecked


def test_ctrl_f_focuses_search_and_esc_clears():
    win = window()
    win.show()
    add_task(win, "x.zip", "k", "Queued")
    win.tree.setFocus()
    qt.processEvents()

    # A Ctrl+F shortcut is registered and focuses the search box...
    shortcuts = win.findChildren(QShortcut)
    assert any(s.key() == QKeySequence(QKeySequence.StandardKey.Find)
               for s in shortcuts)
    with patch.object(app.QMessageBox, "information") as blocked_dialog:
        QTest.keyClick(win.tree, Qt.Key.Key_F,
                       Qt.KeyboardModifier.ControlModifier)
        qt.processEvents()
        assert not blocked_dialog.called  # plain F no longer fires with Ctrl
    assert win.queue_search_input.hasFocus()

    # ...Esc clears the search and restores the rows.
    win.queue_search_input.setText("x")
    assert len(visible_tasks(win)) == 1
    QTest.keyClick(win.queue_search_input, Qt.Key.Key_Escape)
    assert win.queue_search_input.text() == ""
    assert len(visible_tasks(win)) == 1  # bucket still All: row stays visible

    # Esc with an empty box hands focus back to the queue.
    QTest.keyClick(win.queue_search_input, Qt.Key.Key_Escape)
    qt.processEvents()
    assert win.tree.hasFocus()


def test_new_and_removed_tasks_update_under_filter():
    win = window()
    add_task(win, "old.zip", "n", "Queued")
    win.queue_search_input.setText("new")

    fresh = add_task(win, "new-file.zip", "n", "Queued")
    assert win._queue_row_visible(fresh)
    stray = add_task(win, "other.zip", "n2", "Queued")
    assert not win._queue_row_visible(stray)
    assert folder_item(win, "n2").isHidden()  # empty group hidden

    check(fresh)
    win.settings["skip_delete_confirmation"] = True
    win.delete_selected()
    assert fresh not in win.tasks
    assert stray in win.tasks
    assert win.queue_filter_count_label.text() == "0 of 2 shown"


def test_status_counts_update_in_dropdown():
    win = window()
    add_task(win, "one.zip", "cnt", "Error")
    add_task(win, "two.zip", "cnt", "Queued")
    win.update_ui()
    texts = [win.queue_status_filter.itemText(i)
             for i in range(win.queue_status_filter.count())]
    assert texts[COMBO_ALL] == "All (2)"
    assert texts[COMBO_QUEUED] == "Queued (1)"
    assert texts[COMBO_ERRORS] == "Errors (1)"

    task = win.tasks[0]
    task.status = "Completed"
    win.update_ui()
    assert win.queue_status_filter.itemText(COMBO_ERRORS) == "Errors (0)"
    assert win.queue_status_filter.itemText(COMBO_COMPLETED) == "Completed (1)"


def test_batch_extraction_requires_consent_for_hidden_rows():
    win = window()
    first, second = [add_task(win, name, "batch", "Completed")
                     for name in ("one.zip", "two.zip")]
    check(first)
    win.queue_search_input.setText("one.zip")
    assert not win.tree.dragEnabled()
    before = win.extracted_folders.copy()
    with patch.object(win, "_already_extracted", return_value=False) as overwrite, \
            patch.object(app.threading, "Thread") as worker, \
            patch.object(app.QMessageBox, "question") as ask:
        ask.return_value = app.QMessageBox.StandardButton.Cancel
        win.manual_extract_selected()
        assert "1 hidden" in ask.call_args.args[2] and "batch" in ask.call_args.args[2]
        assert ask.call_args.args[-1] == app.QMessageBox.StandardButton.Cancel
        assert win.extracted_folders == before
        worker.assert_not_called()
        overwrite.assert_not_called()
        ask.return_value = app.QMessageBox.StandardButton.Yes
        win.manual_extract_selected()
        worker.assert_called_once_with(target=win.extract_folder, args=([first, second], True),
                                       daemon=True)
        worker.return_value.start.assert_called_once()
        assert first.status == second.status == "Extracting..."
        with patch.object(app.QMessageBox, "information"):
            win.manual_extract_selected()
        worker.return_value.start.assert_called_once()
        first.status = second.status = "Extracted"
        win.reset_queue_filters()
        assert win.tree.dragEnabled()
        ask.reset_mock()
        worker.reset_mock()
        win.manual_extract_selected()
        ask.assert_not_called()
        worker.return_value.start.assert_called_once()


def test_modified_delete_and_search_editing_leave_queue_alone():
    win = window()
    win.show()
    win.tree.setFocus()
    qt.processEvents()
    with patch.object(win, "delete_selected") as delete, \
            patch.object(win, "force_redownload_selected") as force:
        for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            QTest.keyClick(win.tree, key, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(win.tree, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(win.tree, Qt.Key.Key_Backspace)
        QTest.keyClicks(win.queue_search_input, "f")
        QTest.keyClick(win.queue_search_input, Qt.Key.Key_Backspace)
        QTest.keyClick(win.queue_search_input, Qt.Key.Key_Delete)
        force.assert_not_called()
        delete.assert_not_called()
        win.tree.setFocus()
        QTest.keyClick(win.tree, Qt.Key.Key_Delete)
        delete.assert_called_once()


def test_large_queue_stays_responsive():
    win = window()
    folders = 30
    per_folder = 20  # 600 rows: a large grouped queue
    for f in range(folders):
        for k in range(per_folder):
            status = ("Error" if k == per_folder - 1 and f % 2 == 0
                      else "Queued")
            add_task(win, f"folder{f:02d}-file{k:02d}.rar", f"folder{f:02d}",
                     status)

    started = time.perf_counter()
    win.queue_search_input.setText("file1")
    search_ms = (time.perf_counter() - started) * 1000
    # "file1" matches file10..file19 in every folder.
    assert len(visible_tasks(win)) == folders * 10

    win.queue_search_input.setText("")
    started = time.perf_counter()
    win.queue_status_filter.setCurrentIndex(COMBO_ERRORS)
    bucket_ms = (time.perf_counter() - started) * 1000

    errors = {t.filename for t in win.tasks if t.status == "Error"}
    assert {t.filename for t in visible_tasks(win)} == errors

    started = time.perf_counter()
    for _ in range(10):
        win.update_ui()
    ten_ticks_ms = (time.perf_counter() - started) * 1000

    assert len(win.tasks) == folders * per_folder
    # Ten live ticks later the same rows are still the visible ones.
    assert {t.filename for t in visible_tasks(win)} == errors
    # Generous CI bound: filtering must stay interactive well below it.
    assert search_ms < 2000, search_ms
    assert bucket_ms < 2000, bucket_ms
    assert ten_ticks_ms < 15000, ten_ticks_ms
    print(f"    600-row queue: search apply {search_ms:.0f} ms, "
          f"bucket apply {bucket_ms:.0f} ms, 10 update ticks {ten_ticks_ms:.0f} ms")

    started = time.perf_counter()
    win.reset_queue_filters()
    reset_ms = (time.perf_counter() - started) * 1000
    assert len(visible_tasks(win)) == folders * per_folder
    assert reset_ms < 2000, reset_ms
    print(f"    600-row queue: reset {reset_ms:.0f} ms")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"\n{len(tests)} passed")
