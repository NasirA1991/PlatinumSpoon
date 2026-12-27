"""Read-only archive checks for the queue's context menu."""
import os
import shutil

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QMessageBox, QPlainTextEdit,
    QProgressDialog, QVBoxLayout,
)

from archive_verification import QueuedFile, VolumeInput, analyze_filenames, verify_archive_files


def show_report(parent, title, lines):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    report = QPlainTextEdit(dialog)
    report.setReadOnly(True)
    report.setPlainText("\n\n".join(lines))
    layout.addWidget(report)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(580, 340)
    dialog.exec()
    dialog.deleteLater()


class VerificationWorker(QThread):
    progress = pyqtSignal(int)

    def __init__(self, parent, files, tool):
        super().__init__(parent)
        self.files = files
        self.tool = tool
        self.result = None

    def run(self):
        try:
            self.result = verify_archive_files(
                self.files, self.tool, on_progress=self.progress.emit,
                should_stop=self.isInterruptionRequested)
        except Exception:
            # Avoid forwarding paths or raw tool output to the GUI.
            self.result = None


def check_selection(window, *, verify):
    title = "Verify Integrity" if verify else "Check Archive Parts"
    selected = {task.uid for task in window.get_selected_tasks() if not task.is_update}
    tasks = [task for task in window.tasks if not task.is_update]
    analysis = analyze_filenames(QueuedFile(t.save_dir, t.filename) for t in tasks)
    chosen = {(t.save_dir, t.filename) for t in tasks if t.uid in selected}
    groups = [s for s in analysis.sets if any(
        (s.folder, v.filename) in chosen for v in s.volumes)]
    if not groups:
        QMessageBox.information(window, title, "Select an archive or a batch containing archives.")
        return
    members = {(s.folder, v.filename) for s in groups for v in s.volumes}
    batch = [t for t in tasks if (t.save_dir, t.filename) in members]
    if any(t.uid not in selected for t in batch):
        QMessageBox.information(window, title,
                                "Select all queued parts of each archive, including any hidden rows.")
        return
    if not verify:
        lines = []
        for group in groups:
            findings = []
            if group.missing_filenames:
                missing = ", ".join(group.missing_filenames)
                if group.missing_more:
                    missing += f" (+{group.missing_more} more)"
                findings.append("Missing parts: " + missing)
            if group.duplicates:
                findings.append("Duplicate parts: " + ", ".join(group.duplicates))
            lines.append(f"{os.path.basename(group.folder)} / {group.volumes[0].filename}\n"
                         + ("\n".join(findings) or "No gaps found."))
        lines.append("Filenames alone cannot show whether the last part is present.")
        show_report(window, title, lines)
        return
    if any(t.uid in window.workers or not (
            t.status in ("Completed", "Extracted", "Extract Cancelled")
            or t.status.startswith("Extract Error")) for t in batch):
        QMessageBox.information(window, title, "Wait for all selected archive parts to finish.")
        return

    files = tuple(VolumeInput(t.filepath, t.total_bytes or None) for t in batch)
    tool = window._find_extractor()[2]
    worker = VerificationWorker(window, files, shutil.which(tool) if tool else None)
    dialog = QProgressDialog("Testing archives with 7-Zip…", "Cancel", 0, 100, window)
    dialog.setWindowTitle(title)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.setMinimumDuration(0)
    worker.progress.connect(dialog.setValue)
    worker.finished.connect(dialog.accept)
    dialog.canceled.connect(worker.requestInterruption)
    dialog.canceled.connect(dialog.reject)
    app = QApplication.instance()
    app.aboutToQuit.connect(worker.requestInterruption)
    worker.start()
    try:
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        worker.requestInterruption()
        worker.wait()
        app.aboutToQuit.disconnect(worker.requestInterruption)
        dialog.deleteLater()
        worker.deleteLater()
    if not accepted:
        return
    result = worker.result
    if result is None:
        QMessageBox.warning(window, title, "Verification stopped unexpectedly. No files were changed.")
    elif not result.cancelled:
        lines = [f"{os.path.basename(s.folder)} / {s.entry_volume or s.base} "
                 f"({s.outcome.value})\n" + "\n".join((s.message, *s.notes))
                 for s in result.sets]
        show_report(window, title, lines)
