"""Exercise removal on temporary files only."""
from pathlib import Path
from unittest.mock import patch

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
            path.write_bytes(b"demo")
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


if __name__ == "__main__":
    for test in (test_review, test_cancel_remove_and_delete):
        test()
        print("ok", test.__name__)
