"""Synthetic volume checks and end-to-end repair/verification UI behavior."""
from pathlib import Path
import tempfile
from unittest.mock import patch
import zipfile
import zlib

from test_archive_checks_ui import app, ui
from test_queue_filters_ui import window
from archive_headers import inspect_volume
from archive_verification import verify_archive_files, VolumeInput
from transfer import reserve_destination


def test_volume_diagnostics():
    with tempfile.TemporaryDirectory() as tmp:
        for name, payload, reason in (
            ("blank.zip", b"", "Empty"),
            ("stub.part02.rar", b"\xef\xbb\xbf  <!DOCTYPE HTML><html>error</html>", "HTML"),
            ("cut.zip", b"PK\x03\x04" + bytes(30), "Truncated ZIP"),
            ("demo.7z", b"7z\xbc\xaf\x27\x1c" + bytes(26), "7-Zip start"),
            ("old.rar", b"Rar!\x1a\x07\x00\x00\x00\x73\x00\x00\x0d\x00" + bytes(6), "RAR main"),
            ("set.part02.rar", b"Rar!\x1a\x07\x01\x00" + bytes(4) + b"\x02\x01\x00", "RAR5"),
        ):
            file = Path(tmp) / name
            file.write_bytes(payload)
            assert reason in inspect_volume(str(file), standalone=True, first=True)
        path = Path(tmp) / "stored.7z.002"
        path.write_bytes(b"<html>stored content" + bytes(80))
        assert inspect_volume(str(path), standalone=False, first=False) is None
        path = Path(tmp) / "sample.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("test.txt", b"data")
        assert not inspect_volume(str(path), standalone=True, first=True)
        path.write_bytes(path.read_bytes().replace(b"PK\x01\x02", b"BAD!"))
        result = verify_archive_files([VolumeInput(str(path))], None).sets[0]
        assert result.damaged_volumes == (path.name,) and "central directory" in result.message
        for signature, block, width in (
            (b"Rar!\x1a\x07\x00", b"\x73\x00\x00\x0d\x00" + bytes(6), 2),
            (b"Rar!\x1a\x07\x01\x00", b"\x02\x01\x00", 4),
        ):
            path = Path(tmp) / "check.rar"
            path.write_bytes(signature + zlib.crc32(block).to_bytes(4, "little")[:width] + block)
            assert inspect_volume(str(path), standalone=True, first=True) is None


def batch(root):
    win = window()
    for name, payload in (("parts.7z.001", b"keep this part"),
                          ("parts.7z.002", b"<html>error</html>")):
        task = app.DownloadTask("https://example.invalid/" + name, str(root), "batch")
        Path(task.save_dir).mkdir(exist_ok=True)
        reserve_destination(task)
        Path(task.filepath).write_bytes(payload)
        task.status = "Completed"
        task.total_bytes = len(payload)
        win.add_task_to_ui(task)
        task.tree_item.setCheckState(1, app.Qt.CheckState.Checked)
    return win


def test_decline_then_repair_one_part_and_preserve_original():
    with tempfile.TemporaryDirectory() as tmp:
        win = batch(tmp)
        good, bad = win.tasks
        original = Path(bad.filepath)
        with patch.object(ui, "show_report", return_value=False) as report:
            ui.check_selection(win, verify=True)
            assert report.call_args.kwargs["repair"]
            assert "HTML" in report.call_args.args[-1][0]
            assert original.exists() and bad.status == "Completed"
        with patch.object(ui, "show_report", return_value=True):
            ui.check_selection(win, verify=True)
        assert bad.status == "Pending" and bad.output_id is None
        assert not original.exists()
        assert next(original.parent.glob("*.damaged")).read_bytes() == b"<html>error</html>"
        assert good.status == "Completed" and Path(good.filepath).read_bytes() == b"keep this part"


def test_changed_or_unowned_files_cannot_be_repaired():
    with tempfile.TemporaryDirectory() as tmp:
        win = batch(tmp)
        bad = win.tasks[1]
        path = Path(bad.filepath)

        def external_change(*args, **kwargs):
            path.write_bytes(b"changed while confirming")
            return True

        with patch.object(ui, "show_report", side_effect=external_change), \
                patch.object(ui.QMessageBox, "warning") as warning:
            ui.check_selection(win, verify=True)
            warning.assert_called_once()
        assert bad.status == "Completed" and path.read_bytes() == b"changed while confirming"
        bad.output_id = None
        path.write_bytes(b"")
        with patch.object(ui, "show_report") as report:
            ui.check_selection(win, verify=True)
            assert not report.call_args.kwargs.get("repair")
        assert path.exists()


def test_badge_keeps_completed_bucket_and_invalidates_on_change():
    with tempfile.TemporaryDirectory() as tmp:
        win = window()
        task = app.DownloadTask("https://example.invalid/example.zip", tmp, "sample")
        path = Path(task.filepath)
        path.parent.mkdir()
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("demo.txt", "hello")
        task.status = "Completed"
        win.add_task_to_ui(task)
        task.tree_item.setCheckState(1, app.Qt.CheckState.Checked)
        with patch.object(ui, "show_report"):
            ui.check_selection(win, verify=True)
        assert task.status == "Completed" and task.tree_item.text(2) == "Completed ✓"
        assert task.tree_item.parent().text(2) == "Completed ✓"
        win.queue_status_filter.setCurrentIndex(win.queue_status_filter.findData("Completed"))
        assert not task.tree_item.isHidden()
        assert "verified_set" not in task.to_dict()
        path.write_bytes(b"changed")
        win._badge_refresh_at = 0
        win.update_ui()
        assert task.tree_item.text(2) == "Completed" and not task.verified_set


def test_split_archive_auto_repair_and_reverification():
    from test_archive_verification_7z import _make_split
    with tempfile.TemporaryDirectory() as tmp:
        win = window()
        win.settings["verify_before_extract"] = True
        win.extract_checkbox.setChecked(True)
        for path in _make_split(tmp, "Set", "7z"):
            task = app.DownloadTask("https://example.invalid/" + Path(path).name, tmp, "Set")
            Path(task.save_dir).mkdir(exist_ok=True)
            reserve_destination(task)
            payload = Path(path).read_bytes()
            Path(task.filepath).write_bytes(payload)
            task.total_bytes = task.downloaded_bytes = len(payload)
            task.status = "Completed"
            win.add_task_to_ui(task)
        target = win.tasks[1]
        part = Path(target.filepath)
        saved = part.read_bytes()
        part.write_bytes(saved[:500])
        win.extract_folder(win.tasks)
        with patch.object(ui, "show_report", return_value=True) as report:
            app.QApplication.processEvents()
            assert report.call_args.kwargs["repair"]
        assert [t for t in win.tasks if t.status == "Pending"] == [target]
        assert all(t.status == "Completed" for t in win.tasks if t != target)
        reserve_destination(target)
        part.write_bytes(saved)
        target.status = "Completed"
        target.total_bytes = target.downloaded_bytes = len(saved)
        win.extract_folder(win.tasks)
        assert all(t.status == "Extracted" and t.verified_set for t in win.tasks)
        assert (part.parent / "src-Set" / "file000.bin").read_bytes() == bytes(range(256))


if __name__ == "__main__":
    for name, test in sorted(globals().copy().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
