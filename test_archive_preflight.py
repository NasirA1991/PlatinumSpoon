"""End-to-end preflight checks in a disposable queue."""
from pathlib import Path
from unittest.mock import patch
import zipfile

from test_archive_checks_ui import app, window
from archive_verification import VerificationResult


def completed(*names):
    win = window(*names)
    win.settings["verify_before_extract"] = True
    for task in win.tasks:
        task.status = "Completed"
        Path(task.save_dir).mkdir(parents=True, exist_ok=True)
    return win


def test_gofile_picker_warns_when_the_last_part_is_deselected():
    rows = [(str(n), f"set.part0{n}.rar", 10, "") for n in (1, 2, 3)]
    picker = app.FolderSelectionDialog(rows, "Demo", 0, None)
    assert not picker.part_warning.text()
    picker.files.topLevelItem(2).setCheckState(0, app.Qt.CheckState.Unchecked)
    assert "part03.rar" in picker.part_warning.text()
    assert picker.add.isEnabled()
    picker.select_all(app.Qt.CheckState.Checked)
    assert not picker.part_warning.text()
    picker.deleteLater()


def test_verification_setting_is_optional():
    settings = app.SettingsDialog({})
    assert not settings.get_updated_settings()["verify_before_extract"]
    settings.verify_checkbox.setChecked(True)
    restored = app.SettingsDialog(settings.get_updated_settings())
    assert restored.verify_checkbox.isChecked()
    settings.deleteLater()
    restored.deleteLater()


def test_missing_part_prevents_any_extraction():
    win = completed("split.7z.001", "split.7z.003")
    for task in win.tasks:
        Path(task.filepath).write_bytes(b"fixture")
    with patch.object(app, "run_with_progress") as extract:
        win.extract_folder(win.tasks)
        extract.assert_not_called()
    for task in win.tasks:
        assert task.status == "Extract Error (Verification)", task.status
        assert "split.7z.002" in task.error_message, task.error_message
        assert Path(task.filepath).read_bytes() == b"fixture"


def test_real_zip_round_trip_and_bad_archive():
    win = completed("sample.zip", "notes.txt")
    archive = Path(win.tasks[0].filepath)
    output = archive.parent / "inside.txt"
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr("inside.txt", b"example")
    win.extract_folder(win.tasks)
    assert output.read_bytes() == b"example"
    assert all(t.status == "Extracted" for t in win.tasks)
    archive.write_bytes(b"broken")
    output.write_bytes(b"preserve")
    with patch.object(app, "run_with_progress") as extract:
        win.extract_folder(win.tasks)
        extract.assert_not_called()
    assert output.read_bytes() == b"preserve"
    assert all(t.status == "Extract Error (Verification)" for t in win.tasks)


def test_cancel_verification_and_manual_override():
    win = completed("cancel.zip")
    path = Path(win.tasks[0].filepath)
    with zipfile.ZipFile(path, "w") as stream:
        stream.writestr("cancel.txt", b"demo")

    def cancel(*args, on_progress, should_stop):
        on_progress(30)
        win.update_ui()
        task = win.tasks[0]
        assert task.tree_item.text(2) == "Verifying..."
        assert task.extract_progress == 30
        win.cancel_selected()
        assert should_stop()
        return VerificationResult((), (), True)

    with patch.object(app, "verify_archive_files", side_effect=cancel) as verify:
        win.extract_folder(win.tasks)
        assert not (path.parent / "cancel.txt").exists()
        assert win.tasks[0].status == "Extract Cancelled"
        assert win.tasks[0].extract_progress is None and not win.tasks[0].verifying_archive
        win.extract_folder(win.tasks, force=True)
        verify.assert_called_once()
        assert (path.parent / "cancel.txt").read_bytes() == b"demo"


if __name__ == "__main__":
    for name, test in sorted(globals().copy().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
