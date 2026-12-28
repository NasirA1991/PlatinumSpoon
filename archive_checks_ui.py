"""Archive checks and explicit repair offers for the queue."""
import os
import shutil
import stat
import tempfile

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QMessageBox, QPlainTextEdit,
    QProgressDialog, QVBoxLayout, QLabel,
)

from archive_verification import Outcome, QueuedFile, VolumeInput, analyze_filenames, verify_archive_files
from segmented import state_path


def show_report(parent, title, lines, *, repair=False, summary=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    report = QPlainTextEdit(dialog)
    report.setReadOnly(True)
    report.setPlainText("\n\n".join(lines))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    if summary:
        heading = QLabel("✓ Verification passed")
        font = heading.font()
        font.setBold(True)
        font.setPointSizeF(max(12, font.pointSizeF() + 2))
        heading.setFont(font)
        layout.addWidget(heading)
        message = QLabel(summary)
        message.setWordWrap(True)
        layout.addWidget(message)
        report.hide()
        toggle = buttons.addButton("Show details", QDialogButtonBox.ButtonRole.ActionRole)
        toggle.setAutoDefault(False)

        compact_size = dialog.size()

        def toggle_details():
            nonlocal compact_size
            expand = report.isHidden()
            if expand:
                compact_size = dialog.size()
            report.setVisible(expand)
            toggle.setText("Hide details" if expand else "Show details")
            layout.activate()
            if expand:
                dialog.resize(max(dialog.width(), 580), max(dialog.height(), 380))
            else:
                dialog.resize(compact_size)

        toggle.clicked.connect(toggle_details)
    layout.addWidget(report)
    if repair:
        button = buttons.addButton("Redownload damaged files", QDialogButtonBox.ButtonRole.ActionRole)
        button.setAutoDefault(False)
        button.clicked.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if summary:
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        dialog.resize(400, dialog.sizeHint().height())
    else:
        dialog.resize(580, 340)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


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


def _stamp(task):
    try:
        info = os.stat(task.filepath, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def snapshot(tasks):
    return {t.uid: _stamp(t) for t in tasks}


def record_verification(tasks, result, before):
    """Keep only stable, successful sets marked. No session marks go to history."""
    current = snapshot(tasks)
    by_path = {os.path.abspath(t.filepath): t for t in tasks}
    for task in tasks:
        task.verified_set = None
    if result.cancelled or before != current:
        return False
    for group in result.sets:
        if group.outcome != Outcome.VERIFIED:
            continue
        members = [by_path.get(os.path.join(group.folder, name)) for name in group.volumes]
        if all(t and current[t.uid] for t in members):
            stamps = {t.uid: current[t.uid] for t in members}
            for task in members:
                task.verified_set = stamps
    return True


def refresh_badges(tasks):
    groups = {}
    for task in tasks:
        if task.verified_set:
            groups.setdefault(id(task.verified_set), []).append(task)
    for group in groups.values():
        if (any(t.status not in ("Completed", "Extracted", "Extracting...", "Extract Cancelled")
                for t in group) or snapshot(group) != group[0].verified_set):
            for task in group:
                task.verified_set = None


def _eligible(window, task, before):
    stamp = before.get(task.uid)
    return (stamp is not None and task in window.tasks and not task.is_update
            and task.uid not in window.workers and window._queue_row_visible(task)
            and (task.status in ("Completed", "Extracted", "Extract Cancelled")
                 or task.status.startswith("Extract Error"))
            and list(stamp[:2]) == task.output_id and _stamp(task) == stamp
            and not window._shared_destination(task)
            and not os.path.lexists(state_path(task.filepath)))


def _success_summary(result):
    if (result.cancelled or not result.sets or result.ignored
            or any(group.outcome != Outcome.VERIFIED for group in result.sets)):
        return None
    if len(result.sets) > 1:
        return f"All {len(result.sets)} archives passed the check. No damage was found."
    count = len(result.sets[0].volumes)
    if count == 1:
        return "No damage was found in the archive."
    parts = "Both parts" if count == 2 else f"All {count} parts"
    return f"{parts} are complete. No damage was found."


def report_verification(window, batch, result, before, *, automatic=False):
    lines = [f"{os.path.basename(s.folder)} / {s.entry_volume or s.base} "
             f"({s.outcome.value})\n" + "\n".join((s.message, *s.notes))
             for s in result.sets]
    damaged = {os.path.join(s.folder, name) for s in result.sets
               if s.outcome is Outcome.DAMAGED for name in s.damaged_volumes}
    repair = [t for t in batch if os.path.abspath(t.filepath) in damaged
              and _eligible(window, t, before)]
    if not repair:
        if not automatic:
            show_report(window, "Verify Integrity", lines, summary=_success_summary(result))
        return
    lines.append("Redownload only these files? The old copies will be kept in the "
                 "batch folder with a .damaged suffix.\n" +
                 "\n".join(f"• {t.folder_name} / {t.filename}" for t in repair))
    window._reviewing_repair = True
    try:
        if show_report(window, "Verify Integrity", lines, repair=True) is not True:
            return
    finally:
        window._reviewing_repair = False
    restarted = []
    for task in repair:
        # A modal dialog runs an event loop. Check ownership and file identity
        # again in case another worker or an external program changed it.
        if not _eligible(window, task, before):
            continue
        try:
            fd, backup = tempfile.mkstemp(prefix=task.filename[:40] + ".", suffix=".damaged",
                                          dir=task.save_dir)
            os.close(fd)
            try:
                os.replace(task.filepath, backup)
            except OSError:
                os.unlink(backup)
                raise
        except OSError:
            continue
        window.restart_download(task)
        restarted.append(task)
    if restarted:
        repaired_dirs = {task.save_dir for task in restarted}
        for task in window.tasks:
            if task.save_dir in repaired_dirs and task.status == "Extract Error (Verification)":
                task.status = "Completed"
                task.error_message = ""
        window.trigger_history_save()
    if len(restarted) != len(repair):
        QMessageBox.warning(window, "Redownload", "Skipped files that changed, were busy or could not be backed up.")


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

    directories = {task.save_dir for task in batch}
    window._manual_checks.update(directories)
    try:
        _verify_batch(window, batch, title)
    finally:
        window._manual_checks.difference_update(directories)


def _verify_batch(window, batch, title):
    before = snapshot(batch)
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
        if not record_verification(batch, result, before):
            QMessageBox.warning(window, title, "Files changed during verification. Check them again.")
            return
        window.update_ui()
        report_verification(window, batch, result, before)
