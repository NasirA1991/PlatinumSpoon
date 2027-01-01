"""Exercise removal on temporary files only."""
from pathlib import Path
from unittest.mock import patch

from transfer import reserve_destination, removal_plan
from segmented import state_path, SegmentedDownload
from test_queue_filters_ui import add_task, app, qt, window


def sample():
    win = window()
    win.settings["skip_delete_confirmation"] = False
    for folder in ("sample1", "sample2"):
        for n in (1, 2):
            task = add_task(win, f"demo.part{n}.rar", folder, "Completed")
            task.tree_item.setCheckState(1, app.Qt.CheckState.Checked)
            path = Path(task.filepath)
            path.parent.mkdir(exist_ok=True)
            reserve_destination(task)
            Path(task.filepath).write_bytes(b"demo")
    return win


def test_review():
    win = sample()
    dialog = app.RemovalDialog(win.tasks, win)
    dialog.show()
    qt.processEvents()
    assert dialog.files.topLevelItemCount() == 2
    group = dialog.files.topLevelItem(0)
    assert group.childCount() == 2 and group.isExpanded()
    assert group.child(1).text(0).endswith("part2.rar")
    assert group.child(0).text(1) == "Completed"
    assert not dialog.disk.isChecked() and not dialog.confirm.isDefault()
    dialog.skip.click()
    dialog.disk.click()
    assert dialog.warning.isVisible() and dialog.skip.isHidden()
    assert not dialog.skip.isChecked() and dialog.confirm.text() == "Delete from disk"
    dialog.disk.click()
    assert dialog.confirm.text() == "Remove from queue" and dialog.skip.isVisible()
    dialog.reject()


def test_cancel_remove_and_delete():
    for choice in ("cancel", "remove", "delete", "changed"):
        win = sample()
        paths = [Path(t.filepath) for t in win.tasks]

        def choose(dialog):
            if choice == "cancel":
                return app.QDialog.DialogCode.Rejected
            dialog.skip.setChecked(True)
            if choice in ("delete", "changed"):
                dialog.disk.click()
            if choice == "changed":
                win.tasks[0].filepath += ".new"
            return app.QDialog.DialogCode.Accepted

        with patch.object(app.RemovalDialog, "exec", choose), patch.object(app, "save_settings"), \
                patch.object(app.QMessageBox, "warning") as warning:
            win.delete_selected()
            assert warning.called == (choice == "changed")
        assert bool(win.tasks) == (choice in ("cancel", "changed"))
        assert all(p.exists() == (choice != "delete") for p in paths)
        assert win.settings["skip_delete_confirmation"] == (choice == "remove")


def single(name, owned):
    win = window()
    win.settings["skip_delete_confirmation"] = False
    task = add_task(win, "demo.zip", name, "Completed" if owned else "Queued")
    task.tree_item.setCheckState(1, app.Qt.CheckState.Checked)
    path = Path(task.filepath)
    path.parent.mkdir(exist_ok=True)
    if owned:
        reserve_destination(task)
    path.write_bytes(b"original")
    return win, task, path


def confirm(dialog):
    dialog.disk.setChecked(True)
    return app.QDialog.DialogCode.Accepted


def test_foreign_files_and_numbered_restart():
    for force in (False, True):
        win, task, path = single("foreign" + str(force), False)
        checkpoint = Path(state_path(str(path)))
        checkpoint.write_bytes(b"unrelated")
        if force:
            with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.Yes):
                win.force_redownload_selected()
            assert task.status == "Pending"
            reserve_destination(task)
            assert Path(task.filepath) != path
        else:
            assert not app.RemovalDialog([task], win).disk.isEnabled()
            with patch.object(app.RemovalDialog, "exec", confirm):
                win.delete_selected()
            assert not win.tasks
        assert path.read_bytes() == b"original" and checkpoint.read_bytes() == b"unrelated"


def test_same_path_changes_during_review():
    for force in (False, True):
        for change in ("swap", "rewrite", "checkpoint"):
            win, task, path = single(change + str(force), True)
            def replace(*args):
                if change == "swap":
                    tmp = path.with_suffix(".new")
                    tmp.write_bytes(b"replacement")
                    tmp.replace(path)
                elif change == "rewrite":
                    path.write_bytes(b"replacement")
                else:
                    Path(state_path(str(path))).write_bytes(b"other progress")
                return app.QMessageBox.StandardButton.Yes if force else confirm(args[0])
            if force:
                with patch.object(app.QMessageBox, "warning", side_effect=replace), \
                        patch.object(app.QMessageBox, "information") as notice:
                    win.force_redownload_selected()
            else:
                with patch.object(app.RemovalDialog, "exec", replace), \
                        patch.object(app.QMessageBox, "warning") as notice:
                    win.delete_selected()
            assert notice.called and task in win.tasks and task.status == "Completed"
            assert path.read_bytes() == (b"original" if change == "checkpoint" else b"replacement")


def test_finished_while_reviewing():
    win, task, path = single("started", False)
    path.unlink()
    task.status = "Pending"
    def complete(dialog):
        reserve_destination(task)
        path.write_bytes(b"just finished")
        task.status = "Completed"
        return confirm(dialog)
    with patch.object(app.RemovalDialog, "exec", complete), patch.object(app.QMessageBox, "warning") as warning:
        win.delete_selected()
    assert warning.called and task in win.tasks and path.read_bytes() == b"just finished"


def test_only_owned_checkpoints_removed():
    for kind in ("orphan", "foreign", "copied", "legacy", "ordinary"):
        win, task, path = single(kind, True)
        task.segmented = True
        task.status = "Paused"
        checkpoint = Path(state_path(str(path)))
        if kind == "legacy":
            checkpoint.write_text('{"total":128,"segments":[[0,128,8]]}')
        elif kind == "foreign":
            checkpoint.write_bytes(b"untouched")
        else:
            worker = SegmentedDownload(task.link, str(path), 128, sequential_partial=True,
                                       should_stop=lambda: True)
            assert not worker.run()
            if kind == "copied":
                other = checkpoint.with_suffix(".new")
                other.write_bytes(checkpoint.read_bytes())
                other.replace(checkpoint)
            if kind == "orphan":
                path.unlink()
        with patch.object(app.RemovalDialog, "exec", confirm):
            win.delete_selected()
        assert not win.tasks and not path.exists()
        assert checkpoint.exists() == (kind in ("foreign", "legacy", "copied"))


def test_symlink_and_owned_force():
    win, task, path = single("symlink", True)
    target = path.with_suffix(".target")
    path.replace(target)
    try:
        path.symlink_to(target)
    except OSError:
        path.write_bytes(b"replacement")
    assert not removal_plan(task).targets
    with patch.object(app.RemovalDialog, "exec", confirm):
        win.delete_selected()
    assert path.exists() and target.read_bytes() == b"original"
    win, task, path = single("force-owned", True)
    with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.Yes):
        win.force_redownload_selected()
    assert not path.exists() and task.status == "Pending" and task.output_id is None


def test_restart_keep_partial_reserves_new_file():
    win, task, path = single("keep-partial", True)
    task.status = "Error"
    task.segmented = True
    task.downloaded_bytes = 8
    checkpoint = Path(state_path(str(path)))
    checkpoint.write_bytes(b"checkpoint")
    win.workers[task.uid] = (task, None)
    win.restart_keep_partial()
    assert task.filepath == str(path)
    win.workers.clear()
    win.restart_keep_partial()
    assert path.read_bytes() == b"original" and checkpoint.read_bytes() == b"checkpoint"
    assert task.status == "Pending" and not task.segmented and task.downloaded_bytes == 0
    assert task.output_id and Path(task.filepath) != path and Path(task.filepath).read_bytes() == b""
    restored = app.DownloadTask.from_dict(task.to_dict())
    reserve_destination(restored)
    assert restored.filepath == task.filepath and restored.output_id == task.output_id


if __name__ == "__main__":
    for test in [v for k, v in globals().items() if k.startswith("test_")]:
        test()
        print("ok", test.__name__)
